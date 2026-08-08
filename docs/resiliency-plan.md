# Resiliency plan: client disconnects and long-running sessions

Notes from a resiliency review triggered by wanting to reliably support
recordings up to ~1 hour (and possibly longer later). Captures the actual
network/service limits in play (sourced, not guessed), what the current code
already gets right, one live production risk found during this review, and a
proposed design for reconnect + session continuity. Not yet implemented -
this is the plan, for future reference.

## Summary of the critical finding

**The deployed ALB will silently kill any WebSocket connection at almost
exactly the 1-hour mark, even while data is actively flowing**, because of
an ALB attribute we haven't set: `client_keep_alive.seconds`, which defaults
to 3600s and is *separate* from `idle_timeout` (which we did already set to
3600s, thinking that covered us - see [`alb.tf`](../terraform/alb.tf)).
`idle_timeout` only fires on *inactivity*; `client_keep_alive` caps the
*total* connection lifetime regardless of activity, and applies to
WebSockets. This needs a one-line Terraform fix before any real 1hr+ session
is attempted against the deployed backend. See "ALB limits" below.

**Confidence:** the existence, default value (3600s), and configurable range
(60s-7 days) of `client_keep_alive.seconds` are confirmed directly from the
[primary AWS ALB attributes doc](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/application-load-balancers.html#load-balancer-attributes)
(sources 1-2 below). That it forcibly closes an already-upgraded WebSocket
connection specifically (not just HTTP/1.1 keep-alive reuse) is corroborated
by an [AWS re:Post thread](https://repost.aws/questions/QUG-YW18G6Tuys989jh3PZZw/aws-alb-connection-idle-timeout-vs-http-client-keepalive-duration)
and third-party writeups (sources 8-9), not spelled out verbatim for
WebSockets in AWS's own prose on that page. Given the cost of being wrong here (a
silent 1-hour session cutoff) versus the cost of the fix (one Terraform
line), I'd apply the fix regardless, but flagging the confidence gap since
you asked for accuracy, not just a confident-sounding answer.

## The four questions, answered

### 1. What are the actual hard limits in the network path?

| Layer | Limit | Adjustable? | Source |
|---|---|---|---|
| ALB `idle_timeout` | 1-4000s (~66 min), default 60s. Fires when *no* data flows either direction for this long. We already set this to 3600s. | Yes, via LB attribute | [ALB docs](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/application-load-balancers.html#load-balancer-attributes) |
| ALB `client_keep_alive.seconds` | **60s - 7 days, default 3600s.** Caps total connection lifetime *regardless of activity* - ALB sends a close/GOAWAY after this elapses even mid-stream. **Not currently set in our Terraform, so we're on the 1-hour default.** | Yes, via LB attribute | [ALB docs](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/application-load-balancers.html#load-balancer-attributes) |
| Amazon Transcribe streaming session | Documented as a **hard 4-hour maximum session duration**; exceeding it raises `LimitExceededException`. | **No** - explicitly called out as a hard cap, not a quota | [`LimitExceededException` reference](https://docs.aws.amazon.com/transcribe/latest/APIReference/API_streaming_StartStreamTranscription.html#API_streaming_StartStreamTranscription_Errors) (verify the "4 hours" figure directly against the DG page next time it's reachable - my fetch of the quotas page returned a stale/wrong section this session) |
| Amazon Transcribe streaming, idle audio | Disconnects if no new audio is received for **15 seconds**. Not published in AWS's formal quotas docs, but the literal error text ("Your request timed out because no new audio was received for 15 seconds") is corroborated identically across multiple independent, unrelated client implementations. | No | [GitHub issue](https://github.com/qasim9872/aws-transcribe/issues/14), [AWS re:Post](https://repost.aws/questions/QU3Fy92lJ-TeO3GCIRmH02Iw/transcribestreaming-java-sdk-error-your-request-timed-out-because-no-new-audio-was-received-for-15-seconds) - real error-message text, reproduced independently, but not a formal published spec |
| Transcribe concurrent streams | A per-account/region **soft** quota (exact default varies by account - check Service Quotas console). Exceeding it also raises `LimitExceededException`. | **Yes**, via Service Quotas increase request | [`LimitExceededException` reference](https://docs.aws.amazon.com/transcribe/latest/APIReference/API_streaming_StartStreamTranscription.html#API_streaming_StartStreamTranscription_Errors) |

**On the 15s idle-audio timeout specifically:** AWS's own streaming best
practices doc states outright - "When your audio stream contains no speech,
encode and send the same amount of silence" - which only makes sense if the
timeout is about whether *any* audio chunk arrived recently, not whether it
contained detected speech
([source](https://docs.aws.amazon.com/transcribe/latest/dg/streaming.html#best-practices),
read in full). I checked our frontend's capture path
([`audioCapture.ts`](../frontend/src/audio/audioCapture.ts)): it's an
`AudioWorkletNode` with no VAD/silence-gating - it emits fixed-size buffers
continuously and sends every one of them regardless of amplitude, which is
exactly AWS's recommended behavior. So this known bug, as currently
documented in `ws_handler.py`'s docstring, likely isn't reachable in normal
operation with a live, ungated microphone - the classic failure mode this
15s timeout catches is apps that stop *transmitting* during quiet stretches
(VAD-gated senders), which we don't do. Worth keeping the stream-rotation
fix planned below regardless (OS-level mute, a backgrounded/throttled tab,
or a stalled WS write could still produce a real gap), just not treating it
as equally urgent as the `client_keep_alive` fix.

**Action:** set `client_keep_alive.seconds` on the ALB via Terraform to
something comfortably above our real ceiling (Transcribe's own 4-hour cap is
the natural one to align to, e.g. `14400`), not just above 1 hour. Cheap,
one-line fix, no reason not to just do this now regardless of the rest of
this plan.

### 2. `LimitExceededException` - what causes it and how do we handle each cause?

Per the API docs, this single exception covers three distinct triggers, and
they need different handling:

1. **Concurrent-stream quota exceeded** (soft limit) - retryable with
   exponential backoff; can also be permanently fixed by requesting a quota
   increase.
2. **Session exceeded the max session duration** (hard limit) - not
   retryable in the sense of "try the same thing again." The only fix is to
   *not get here* - proactively rotate to a new stream before hitting the
   ceiling (see "Transcribe stream rotation" below).
3. **Quota increased too quickly** (rare) - same handling as #1.

So the backend needs to distinguish "this failed because we're bumping a
soft ceiling, back off and retry" from "this failed because a single stream
is structurally not allowed to run this long, restart it." The SDK doesn't
give us a machine-readable distinction between these three today as far as
I could tell from the docs - may need to match on the exception message text,
or just always react the same way (rotate to a fresh stream) since that's a
safe response to all three cases anyway.

### 3. Can a dropped transcription be resumed?

This splits into two genuinely different concerns, and I initially only
answered one of them. **Infra-level continuity** - is there stale
server-side state to reattach to? - is a solved problem (see below).
**Transcription-accuracy continuity at the reconnect boundary** - does the
model have the context it needs to correctly transcribe a sentence that was
interrupted mid-utterance? - is a real, distinct risk that a purely
client-side reconnect doesn't address, and deserves to be treated as such.

**Infra-level: solved, no server-side state to reattach to.** Tracing
through `ws_handler.py`, a client disconnect (clean or
`WebSocketDisconnect`) is already caught by the `asyncio.TaskGroup`, which
cancels the sibling task, and `stream.aclose()` runs unconditionally in the
`finally` block - the Transcribe stream is torn down cleanly the instant a
client disconnects, no leak, no lingering state on the ECS task. A reconnect
will always start a brand-new Transcribe stream, by construction, regardless
of which task the ALB routes it to.

**Accuracy-level: this is where your concern is real, and it's not fully
solved by fast reconnect alone.** If a sentence is split across the
disconnect boundary - half spoken into the old (torn-down) stream, half into
a brand-new stream with zero acoustic/language-model context from the
first half - Transcribe has no way to know the second half continues an
utterance it never fully heard. Concretely: the old stream's last `partial`
for the interrupted sentence likely never resolves into a `final` (the
stream died before Transcribe could settle it), and the new stream's first
result has no leading context, which can plausibly degrade accuracy right
at the seam (word-boundary garbling, number/entity formatting depending on
surrounding words, etc). This needs a real mitigation, not just "reconnect
fast and hope the gap was short."

**Does `SessionResumeWindow` fix this? Unknown, and I want to be precise
about why.** `StartStreamTranscription` accepts both `SessionId` and
`SessionResumeWindow` (1-300 minutes) -
[API reference](https://docs.aws.amazon.com/transcribe/latest/APIReference/API_streaming_StartStreamTranscription.html),
read in full - but AWS's own docs describe *what triggers* resume
eligibility (reusing the ID within the window) without ever describing
*what resuming actually preserves* at the model level. It may only
guarantee "the same ID is allowed to reconnect instead of hitting
`ConflictException`," a bookkeeping/identity concern, with no stated promise
that acoustic or language-model context carries over into the new
connection. I could not find a default value documented anywhere for when
the header is omitted entirely (which is what happens with our current SDK,
since it never sends it) - AWS describes it purely as an opt-in parameter
with a stated 1-300 range, never as "on by default" or "defaults to N."
Given that framing, the safer assumption is that omitting the header means
no resume behavior is granted, not some implicit default window - but this
is genuinely unverified either way, by me or apparently by public docs.
**Don't assume session-ID reuse alone buys any continuity, accuracy or
otherwise, until this is tested empirically against the real API with the
header actually set.**

**The SDK situation changes the calculus on how to get there.** The
currently-installed `amazon-transcribe` package (0.6.4, pinned in
`pyproject.toml`) is explicitly marked deprecated by its own maintainers:
its README states *"This SDK is deprecated. Please use the new official SDK
instead: aws-sdk-transcribe-streaming... This project was launched as a
proof of concept and is no longer actively developed... can, in rare cases,
suffer from high CPU issues"* -
[`develop` branch README](https://github.com/awslabs/amazon-transcribe-streaming-sdk/blob/develop/README.md),
read in full via direct fetch. Its designated replacement,
[`aws-sdk-transcribe-streaming`](https://github.com/aws/aws-sdk-python/tree/develop/clients/aws-sdk-transcribe-streaming)
(part of a new official async AWS SDK for Python, pre-1.0/actively
developed), **does support `session_resume_window`** - confirmed by reading
its generated
[`models.py`](https://raw.githubusercontent.com/aws/aws-sdk-python/develop/clients/aws-sdk-transcribe-streaming/src/aws_sdk_transcribe_streaming/models.py)
directly (`StartStreamTranscriptionInput.session_resume_window: int | None`,
fully wired through serialization). This reframes your proposed fallback:
**hand-rolling direct HTTP/2 streaming isn't the right next step - AWS
already ships an actively-developed official client that has the parameter
you need.** Building our own eventstream framing/signing would mean
re-implementing substantial, already-solved, AWS-specific protocol work
that this new SDK (and the old one) both already do correctly. The real
tradeoff is maturity: pre-1.0, "changes may result in breaking changes" per
its own README - a real cost, but a much smaller one than a from-scratch
HTTP/2 client, and it also gets us off a dependency its own maintainers say
is unmaintained.

**Recommendation: two complementary mitigations, not one silver bullet.**

1. **Client-side audio overlap on reconnect** (works today, no SDK change,
   moderate confidence it helps): when reconnecting, replay not just the
   gap-filling audio from the ring buffer, but also the last ~2-3 seconds of
   audio that was *already* sent to the old stream, into the new stream
   first. This gives the new stream some leading acoustic/language context
   before genuinely-new audio, at the cost of a small amount of duplicate
   processing. This is fully within our control regardless of what
   `SessionResumeWindow` turns out to do.
2. ~~Migrate to `aws-sdk-transcribe-streaming`~~ **Done** -
   `backend/app/transcribe_stream.py` now uses the new SDK, generates a
   per-connection `session_id`, and takes an explicit, configurable
   `transcribe_session_resume_window_minutes` setting (unset by default -
   still opt-in, since the empirical validation below hasn't happened yet).
   **Still outstanding: the actual empirical test** - deliberately interrupt
   mid-sentence, reconnect with the same `session_id` and the resume window
   set, and listen to whether the transcript reads as continuous across the
   seam versus without it. The migration only unlocked the *ability* to set
   the parameter; whether setting it actually helps is still unverified,
   since AWS's docs don't describe the mechanism's effect on transcription
   quality (see above). Don't flip the setting on by default until this is
   observed directly.

The only thing unambiguously and permanently lost in a disconnect/reconnect
cycle, regardless of which of the above we do, is audio spoken *before* the
ring buffer's window that was never sent to either stream.

### 4. What happens to the ECS task, and does the ALB route back to the right one?

**ECS task on disconnect:** already correct today (traced above) - clean
teardown via the `TaskGroup`/`finally` pattern, no fix needed.

**One real gap:** this only works for disconnects the server can *detect*.
A clean WS close frame or an OS-level TCP FIN triggers `WebSocketDisconnect`
promptly. But a client that vanishes without either - WiFi radio killed,
laptop put to sleep, abrupt process kill - leaves a half-open socket that
uvicorn may not notice for a long time, since there's no read timeout or
heartbeat in `_pump_in`/`_pump_out` today. Worst case, that pins an ECS
task's Transcribe stream (and a slot against the concurrent-stream quota)
open for as long as Transcribe allows, for a browser that's long gone.
**Recommend adding an application-level WS ping/pong heartbeat** (e.g. every
15-20s, disconnect if no pong within ~2 intervals) - this both frees
resources faster server-side and gives the *client* JS a reliable, fast
signal that the connection is actually dead (browsers don't always surface
a dead-but-idle connection to JS promptly without either traffic or
ping/pong), which is what should trigger its own reconnect logic.

**ALB routing on reconnect:** there's no target-group stickiness configured
today (`alb.tf` has no `stickiness` block), so a new TCP connection from a
reconnecting client can land on any healthy task in the target group, not
necessarily the one that handled the original connection. **This is fine
and doesn't need fixing.** Since there's no in-task session state worth
reattaching to (the previous Transcribe stream is already gone the moment
the disconnect was detected, per above), which task picks up the reconnect
is irrelevant - every task is equally able to start a fresh Transcribe
stream. Adding sticky sessions here would be solving a problem we don't
have, at the cost of real complexity (cookie handling, uneven load
distribution). Explicitly *not* recommending it.

**Do we need external/shared state?** Not for the core "survive a network
blip" story - see above. It *would* become relevant if we later want
durability against an ECS task dying mid-session (not just client network
issues), or a server-authoritative transcript log for the note-dictation /
knowledge-base use case from
[`voice-input-orchestrator.md`](voice-input-orchestrator.md) - e.g.
persisting transcript segments to DynamoDB as they arrive, keyed by session
ID, so a different task could reconstruct history. Worth flagging as a
natural fit for that future work, not something this plan needs to build
now.

## Proposed design

### Client reconnect behavior

- **Exponential backoff with jitter**, not a fixed retry count: base delay
  ~500ms-1s, ×2 per attempt, capped at ~15-30s between attempts. Network
  blips are bursty and duration matters more to the user than attempt count.
- **Distinguish transient from fatal.** Retry on abnormal WS closure (code
  1006), connection refused, or a missed-heartbeat timeout. Do *not* retry
  on a server-sent `{"type":"error","fatal":true}` for an actual
  application-level failure (bad `start` params, etc.) - that's not a
  network problem and retrying won't help.
- **Cut off by duration, not attempt count**, e.g. keep retrying for a few
  minutes, surface a persistent "reconnecting..." UI state after the first
  failed attempt, and if the cutoff is hit, tell the user clearly ("recording
  stopped, transcript saved up to HH:MM:SS") rather than retrying silently
  forever or giving up after an arbitrary N tries that might've been about
  to succeed.
- **Bounded local audio ring buffer** (e.g. last 30-60s) captured while
  offline, flushed to the new stream first on reconnect, before resuming
  live audio. Bounds memory and catch-up latency; audio older than the cap
  is accepted as lost - document this tradeoff rather than trying to buffer
  unboundedly.
- **Overlap, not just gap-fill**: also replay the last ~2-3 seconds of audio
  that was already sent to the *previous* stream, ahead of the genuinely-new
  buffered audio, on every reconnect - see the accuracy discussion in Q3
  above. This is the concrete mitigation for sentence-splitting-across-streams,
  independent of whatever `SessionResumeWindow` turns out to do.

### Session ID in the protocol (your idea - and it's the right one)

Yes - a session ID belongs in the channel address, and it should double as
the one ID used for both purposes rather than inventing two:

1. The app-level correlator that lets the client reconnect into "the same
   logical recording" after a network blip (what this plan needs today).
2. If/when we migrate to `aws-sdk-transcribe-streaming`, the *same* ID
   passed straight through as Transcribe's own `SessionId` (and
   `session_resume_window`) for a shot at native resume - no reason to
   maintain two separate identifiers for what's conceptually one session.

Concretely, evolve the channel from `/ws` to a parameterized
`/ws/{sessionId}` (AsyncAPI 3.0 supports channel `parameters`), where
`sessionId` is a client-generated UUID, created once at recording start and
reused on every reconnect attempt for that recording. The protocol needs one
addition beyond today's `start`/`ready`: a way for the client to say "this
is a reconnect, not a new recording" - e.g. a `resume: true` field on
`start` - so the server can, at minimum, log/correlate it as a continuation,
and could respond with a richer message than bare `ready` (e.g. echoing back
how much time has elapsed, once/if we add server-side transcript tracking).

### Transcribe stream rotation (fixes two problems at once)

Both the existing ~15s-silence idle-timeout issue (already a known README
follow-up - today it's fatal to the whole browser connection) and the
4-hour hard ceiling need the same underlying mechanism: **the backend needs
to be able to transparently swap the underlying `TranscribeStream` instance
without tearing down the client's WebSocket.** A supervisor around
`TranscribeStream` that:

- catches a Transcribe-side error or idle-timeout and opens a replacement
  stream instead of propagating the error to the client;
- proactively rotates a few minutes ahead of the known 4-hour ceiling for
  long sessions, rather than waiting to hit `LimitExceededException`;
- splices subsequent audio into the new stream and merges its result events
  into the same client-facing `partial`/`final` sequence,

turns both of these from "fatal to the session" into "invisible hiccup."
Given the 1-hour target, the idle-timeout case is the one that matters
immediately; the 4-hour rotation matters once/if sessions are expected to
run that long.

## Suggested order of work

1. **Terraform: set `client_keep_alive.seconds`** on the ALB (e.g. 14400) -
   trivial, fixes a real live gap, do this regardless of anything else here.
2. **Add WS ping/pong heartbeat** in `ws_handler.py` - closes the
   zombie-connection gap, and gives the frontend a reliable dead-connection
   signal to build reconnect logic on top of.
3. **Client reconnect logic**: backoff/jitter, transient-vs-fatal
   distinction, duration-based cutoff, local audio ring buffer.
4. **Session ID in the protocol**: `/ws/{sessionId}` path, `resume` flag on
   `start`, update `asyncapi.yaml` accordingly.
5. **Transcribe stream rotation supervisor**: fixes the existing
   idle-timeout bug first (immediate value), extend to proactive
   near-4-hour rotation later if/when sessions need to run that long.
6. ~~Migrate to `aws-sdk-transcribe-streaming`~~ **Done.** Still
   outstanding: **empirically validate `session_resume_window`** before
   relying on it - deliberately interrupt mid-sentence, reconnect with the
   same `session_id` + an explicit resume window, and check whether the
   transcript reads as continuous across the seam. It's the only way to know
   whether native resume actually helps the accuracy concern, versus just
   being a bookkeeping/identity mechanism.

## Sources

Primary AWS documentation and source code, read directly this session:

1. [`StartStreamTranscription` API reference](https://docs.aws.amazon.com/transcribe/latest/APIReference/API_streaming_StartStreamTranscription.html) -
   `SessionId`/`SessionResumeWindow` parameters, and the authoritative text
   of `LimitExceededException`'s three causes (concurrent-stream quota,
   max session duration, quota-increase rate). Read in full.
2. [ALB "Load balancer attributes" doc](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/application-load-balancers.html#load-balancer-attributes) -
   confirms `idle_timeout.timeout_seconds` (default 60s) and
   `client_keep_alive.seconds` (default 3600s, range 60s-7 days) as distinct
   attributes, read in full.
3. [`amazon_transcribe/client.py`, installed 0.6.4](../backend/.venv/lib/python3.12/site-packages/amazon_transcribe/client.py) and the
   [`develop` branch on GitHub](https://github.com/awslabs/amazon-transcribe-streaming-sdk/blob/develop/amazon_transcribe/client.py) -
   confirmed `session_id` is exposed, `session_resume_window` is not, in
   either version. Direct source inspection, not documentation.
4. [Amazon Transcribe VPC interface endpoints (PrivateLink) doc](https://docs.aws.amazon.com/transcribe/latest/dg/vpc-interface-endpoints.html) -
   confirms streaming transcription supports PrivateLink.
5. [`amazon-transcribe-streaming-sdk` `develop` README](https://github.com/awslabs/amazon-transcribe-streaming-sdk/blob/develop/README.md) -
   the currently-used SDK's own deprecation notice, fetched directly via
   `curl` (not summarized) to be certain: *"This SDK is deprecated... This
   project was launched as a proof of concept and is no longer actively
   developed... can, in rare cases, suffer from high CPU issues."*
6. [`aws-sdk-transcribe-streaming` `models.py`](https://raw.githubusercontent.com/aws/aws-sdk-python/develop/clients/aws-sdk-transcribe-streaming/src/aws_sdk_transcribe_streaming/models.py) -
   the designated official replacement SDK; confirmed
   `session_resume_window` is a real, wired-through field on
   `StartStreamTranscriptionInput` by reading the generated source directly.
7. [Transcribing streaming audio - best practices](https://docs.aws.amazon.com/transcribe/latest/dg/streaming.html#best-practices) -
   "When your audio stream contains no speech, encode and send the same
   amount of silence." Read in full.

Secondary sources (search-synthesized or community, used to corroborate
behavior not spelled out verbatim in AWS's own prose):

8. [AWS re:Post: "Connection idle timeout vs HTTP client keepalive duration"](https://repost.aws/questions/QUG-YW18G6Tuys989jh3PZZw/aws-alb-connection-idle-timeout-vs-http-client-keepalive-duration) -
   corroborates that `client_keep_alive` force-closes active WebSocket
   connections at the configured duration, not just idle HTTP/1.1
   keep-alive reuse.
9. [websocket.org: AWS ALB WebSocket guide](https://websocket.org/guides/infrastructure/aws/alb/) -
   general ALB + WebSocket operational guidance (heartbeat recommendations,
   timeout interplay).
10. [GitHub issue, `qasim9872/aws-transcribe#14`](https://github.com/qasim9872/aws-transcribe/issues/14)
    and [AWS re:Post](https://repost.aws/questions/QU3Fy92lJ-TeO3GCIRmH02Iw/transcribestreaming-java-sdk-error-your-request-timed-out-because-no-new-audio-was-received-for-15-seconds) -
    the literal "no new audio was received for 15 seconds" error text,
    reproduced identically across independent, unrelated projects/languages
    - corroborates the 15s idle-audio figure, which isn't in AWS's formal
    quotas docs.

**Not independently re-verified this session, flagged above where used:**
the commonly-cited "4 hours" figure for Transcribe's max streaming session
duration. Source 1 confirms a max session duration *exists* and is a hard
(non-adjustable) limit, in Amazon's own words - but my direct fetch of the
Transcribe "Guidelines and quotas" page returned a stale/unrelated section
this session, so the specific "4 hours" number in this doc came from search
synthesis, not a page I read myself end-to-end. Re-verify directly against
[the quotas page](https://docs.aws.amazon.com/transcribe/latest/dg/limits-guidelines.html)
before treating "4 hours" as precise (it doesn't change any recommendation
in this doc either way, since our 1-hour target is well under it regardless
of whether it's 4 hours or some other multi-hour figure).
