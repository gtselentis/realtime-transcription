# Evolving toward a general voice input orchestrator

Notes from an architecture discussion on generalizing this app beyond
meeting transcription. Not a committed plan - captured here for future
reference when this work is actually picked up.

## The problem

Three anticipated use cases for voice input, all sharing a browser mic ->
WebSocket -> backend shape, but differing in what happens to the audio/text
downstream:

1. **Meeting transcription** (current implementation) - audio -> Amazon
   Transcribe -> partial/final text back to the client.
2. **Agent prompting** - audio -> transcribed instruction -> Bedrock
   AgentCore agent (with configured skills/tools) -> a reply back to the
   client.
3. **Note dictation** - audio -> transcribed text -> written into a
   knowledge base.

Open question going in: should each use case be its own ECS
service/codebase, or one service handling all three?

## Decision: one service, route-based dispatch (modular monolith)

Single FastAPI app, single ECS service, one WS route per use case
(`/record_meeting`, `/dictate_notes`, `/prompt_agent`), each dispatching
into a pluggable "mode handler." Not separate ECS services per use case,
at least not initially.

**Why:** the three use cases share the expensive, fiddly part - WS
lifecycle management, audio frame handling, auth, the
`asyncio.TaskGroup` pump-in/pump-out pattern, observability, IAM
plumbing, VPC/ALB/ECS infra. They differ only in the downstream sink and
the message shapes for that sink. Splitting into separate ECS services
today means duplicating all of that shared plumbing across repos (or
extracting a shared library and now maintaining a library *and* three
deployables) for zero benefit until something concretely needs
independent scaling, deploy cadence, or a security boundary.

IAM is not a reason to split either: a single ECS task role can hold the
union of `transcribe:StartStreamTranscription`, Bedrock AgentCore invoke
permissions, and KB-write permissions without issue.

Infra stays simple too: same app, same port -> one ALB target group. No
per-route target groups needed; the ALB just needs to route by path (or
not even that, if a single default action covers all three routes on the
same service).

### When to actually split into separate services later

Real triggers, not hypothetical ones:

- Agent prompting (calls Bedrock AgentCore) turns out to have a very
  different latency/concurrency/cost profile than Transcribe streaming,
  and needs different autoscaling/instance sizing.
- Different teams/ownership or different deploy cadence (e.g. agent
  tooling changes weekly, meeting transcription is stable) - splitting
  reduces blast radius.
- A hard security/compliance boundary (e.g. notes-KB write access
  shouldn't live in the same process as an agent that can execute
  arbitrary tools).

None of these are true yet. Build the mode-handler abstraction now so
that extracting a mode into its own service later is mechanical, not a
rewrite.

## Proposed layering

```
backend/app/
  ws_handler.py          # generic: accept, dispatch by path to a mode handler,
                          # run the same pump-in/pump-out TaskGroup, parameterized
  modes/
    base.py              # SessionMode protocol: on_start, on_audio_chunk, on_control, on_stop
    meeting_transcription.py   # wraps existing TranscribeStream logic
    note_dictation.py          # wraps TranscribeStream + KB ingestion on finalize
    agent_prompt.py             # wraps AgentCore client, handles turn-taking
  integrations/
    transcribe.py         # existing TranscribeStream, unchanged
    agentcore.py           # new: Bedrock AgentCore invoke/streaming client
    knowledge_base.py      # new: note ingestion client
  protocol/
    common.py             # shared base messages (audio start fields, error, closed)
    meeting.py / notes.py / agent.py   # per-route message models
```

`ws_handler.py` stops knowing anything about Transcribe specifically - it
just knows "accept connection -> resolve mode handler for this path ->
run pump-in (audio+control -> handler) / pump-out (handler events ->
client) -> teardown." That's the actual "orchestrator" part: a thin,
generic connection/session core, with modes as plugins.

## AsyncAPI evolution

Three channels - `/record_meeting`, `/dictate_notes`, `/prompt_agent` -
mirroring the `modes/` split. Shared base schema (`AudioStartMessage`
with `sampleRate`/`languageCode`) that each route's `start` message
extends, plus per-route result messages:

- meeting: `partial` / `final` (unchanged from today)
- notes: `noteSaved { noteId }` on finalize
- agent: `agentReply` (shape depends on the open question below)

## Open design questions (need deciding before `agent_prompt.py`)

**Agent prompting has a different session lifecycle than the other two.**
Meeting transcription and note dictation are both *single continuous
stream -> single sink*: one `start`, a long run of audio, one `stop`.
Agent prompting is naturally *conversational/multi-turn*: the user
speaks, the agent replies, the user speaks again, potentially several
times in one session. That needs turn-boundary signaling (push-to-talk
`start`/`stop` *within* an open connection, or server-side VAD) rather
than one `start`...`stop` per WS connection - a genuinely different
protocol shape, not just a new sink.

**Text vs. spoken replies.** Does the agent reply as text (render in a
chat-style UI) or as synthesized speech? If speech, the protocol needs a
server -> client audio channel, which doesn't exist today - the server
only ever sends JSON text frames. Real protocol extension, worth
deciding deliberately rather than discovering mid-implementation.

## Suggested order of work

1. Refactor current single-mode code into the `ws_handler` (generic) /
   `modes/meeting_transcription.py` (specific) split - no behavior
   change, just extracting the seam. Cheap, low-risk, proves the
   abstraction fits.
2. Add `note_dictation.py` + `integrations/knowledge_base.py` - closest
   in shape to what exists (still single-stream), good second case to
   validate the abstraction.
3. Design the agent-prompt turn-taking protocol explicitly (decide
   text-vs-voice reply) before writing `agent_prompt.py` - this is the
   part with real unknowns.
4. Update AsyncAPI + Terraform (path-based routing, updated IAM policy)
   alongside each step.
