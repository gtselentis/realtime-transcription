# Realtime Transcription

React frontend captures microphone audio and streams it over WebSocket to a
Python backend running on ECS Fargate; the backend forwards audio to Amazon
Transcribe's streaming API and relays partial/final transcript text back
over the same connection, so text appears live as you speak.

## Repo layout

- `frontend/` - React + Vite + TypeScript app. Captures mic audio via the Web
  Audio API, resamples to 16kHz PCM, streams it over WebSocket.
- `backend/` - Python (FastAPI) WebSocket server. Bridges the browser
  connection to Amazon Transcribe's async streaming SDK. Managed with `uv`.
- `terraform/` - Greenfield AWS infra for the backend: VPC, ECR, ECS
  Fargate, ALB, IAM. Frontend hosting is out of scope (run it locally, or
  host it however you like elsewhere).
- `scripts/` - Dev tooling, notably `stream_wav_to_local_ws.py` for
  exercising the backend's WS protocol without a browser.
- `docs/` - Design notes not tied to the current implementation, e.g.
  future-evolution thinking.

## WebSocket protocol

Binary frames: raw Int16 PCM LE audio, no envelope.
Text frames: JSON control/transcript messages. See
`backend/app/protocol.py` / `frontend/src/ws/protocol.ts` (kept in sync by
hand - no shared codegen).

```
client -> server: {"type": "start", "sampleRate": 16000, "languageCode": "en-US"}
server -> client: {"type": "ready"}
client -> server: <binary PCM frames>, repeated
server -> client: {"type": "partial", "text": "...", "resultId": "..."}
server -> client: {"type": "final", "text": "...", "resultId": "..."}
client -> server: {"type": "stop"}
```

## Local dev

Requires: [uv](https://docs.astral.sh/uv/), Node 20+, and AWS credentials
with `transcribe:StartStreamTranscription` (via `~/.aws/credentials`,
`AWS_PROFILE`, or env vars) in a region where Transcribe streaming is
available.

```sh
# Backend
cd backend
uv sync
uv run uvicorn app.main:app --reload --port 8000

# Frontend (separate terminal)
cd frontend
npm install
cp .env.example .env   # VITE_WS_URL=ws://localhost:8000/ws
npm run dev
```

Open the printed `localhost` URL and click "Start listening". `localhost`
is a secure-context exception, so mic access works without any local TLS
setup.

### Testing without a browser

```sh
uv run --project backend python scripts/stream_wav_to_local_ws.py path/to/audio.wav
```

Streams a WAV file over the WS protocol at realistic pacing and prints
partial/final events - useful for validating the backend end to end without
touching the frontend's audio pipeline.

### Backend tests

```sh
cd backend
uv run pytest                        # protocol/concurrency tests, mocked Transcribe, no AWS needed
RUN_LIVE_AWS_TESTS=1 uv run pytest tests/test_transcribe_stream.py  # opt-in, needs real AWS creds + a speech fixture (see tests/fixtures/README.md)
```

## Deploying the backend

```sh
cd backend
docker build -t realtime-transcription-backend .
# smoke-test locally first: docker run -p 8000:8000 -e AWS_REGION=... <AWS creds env/mount> realtime-transcription-backend

cd ../terraform
cp terraform.tfvars.example terraform.tfvars   # edit as needed
terraform init
terraform apply   # first apply: leaves container_image empty, task def uses the new repo's :latest tag

# build/push a real image, then re-apply pinned to it
aws ecr get-login-password --region <region> | docker login --username AWS --password-stdin <ecr_repo_url>
docker tag realtime-transcription-backend:latest <ecr_repo_url>:v1
docker push <ecr_repo_url>:v1
terraform apply -var="container_image=<ecr_repo_url>:v1"
```

## Testing the frontend against the deployed backend

Once the backend is deployed (above), you can run the frontend locally
and point it at the real ECS-hosted backend instead of `localhost:8000`:

```sh
cd terraform
terraform output ws_endpoint_url   # ws://<alb-dns-name>/ws

cd ../frontend
npm install                        # if you haven't already
cp .env.example .env               # if .env doesn't exist yet
# edit .env, set VITE_WS_URL to the ws_endpoint_url value above
npm run dev
```

Open the printed `localhost` URL and click "Start listening" as usual.
This only works with a frontend served from `localhost` - the deployed
ALB listener is HTTP-only (`ws://`, not `wss://`), and browsers require a
secure context for microphone access on any non-`localhost` origin. See
"Custom domain + TLS" below.

## Known follow-ups (deliberately out of scope for this first pass)

- **Custom domain + TLS (`wss://`)**: the ALB listener is HTTP-only right
  now (no domain available yet). Browsers require a secure context for mic
  access on any non-`localhost` origin, so the deployed backend only works
  with a frontend served from `localhost` until a domain + ACM cert are
  added to `terraform/alb.tf`.
- **Frontend hosting infra**: not provisioned here (S3/CloudFront/Vercel/etc
  - your choice).
- **Transcribe idle-timeout auto-restart**: Transcribe streaming sessions
  idle-timeout after ~15s of silence; `ws_handler.py` currently surfaces
  that as a fatal error to the client rather than transparently reopening a
  fresh stream. Worth adding once the core path is proven against live
  traffic.
