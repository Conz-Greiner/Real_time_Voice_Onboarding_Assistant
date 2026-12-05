# Ava - Real-Time Voice Assistant for Customer Onboarding

A production-grade, fully local, sub-500 ms voice-to-voice assistant.
Everything runs on your own GPU with free, open-weight models - no paid APIs.

```
Browser (Next.js + AudioWorklet, 16 kHz PCM over WebSocket)
   |                          ^
   | mic chunks              | 24 kHz audio frames + JSON events
   v                          |
FastAPI WebSocket session  -> Silero VAD -> turn taking + barge-in
   |                          ^
   v                          |
faster-whisper (STT) -> Qwen2.5-7B via vLLM (streaming + tool calls)
                              |
                              v
                    sentence chunker -> Kokoro TTS (streams audio back
                    while the LLM is still generating)
```

## Features

- **Always-listening mode** driven by server-side Silero VAD (plus a
  push-to-talk mode, toggleable in the UI)
- **Barge-in**: talk over the assistant - playback stops, the turn is
  cancelled, listening resumes
- **Streaming everything**: LLM tokens are split into sentences on the fly and
  each sentence is synthesized and shipped while generation continues
- **Agentic tool calling** with policy gating in code, not in the prompt
  (`lookup_user`, `get_account_info`, `escalate_to_human`, `end_call`)
- **Latency HUD**: per-stage timings for every turn (VAD hangover, STT, LLM
  TTFT, first sentence, TTS, response) with a 500 ms budget bar
- **Call summaries** persisted to SQLite, browsable at `/history`
- **Session resume**: refresh the page mid-call and the conversation continues

## Stack (all free / open weights)

| Layer | Choice | License | Where |
|---|---|---|---|
| VAD | Silero VAD v5 | MIT | CPU, per session |
| STT | faster-whisper `small.en` | MIT | GPU (CTranslate2 int8_float16) |
| LLM | Qwen2.5-7B-Instruct via vLLM | Apache-2.0 | GPU (~24 GB @ util 0.55) |
| TTS | Kokoro-82M | Apache-2.0 | GPU (82 M params, ~100x realtime) |
| API | FastAPI + uvicorn (WebSockets) | MIT | CPU |
| DB | SQLite (aiosqlite, WAL) | Public domain | CPU |
| UI | Next.js 15 + React 19 + AudioWorklet | MIT | browser |

Llama-3.1-8B-Instruct also works: `VLLM_MODEL=meta-llama/Llama-3.1-8B-Instruct
VLLM_PARSER=llama3-json bash scripts/start_vllm.sh`.

## Quickstart (Ubuntu 22.04/24.04, NVIDIA driver >= 550)

```bash
# 0. prerequisites: NVIDIA driver + CUDA 12 capable GPU (24 GB+ VRAM)
bash scripts/install.sh          # venvs, system deps, DB seed, npm install

# 1. LLM server (downloads ~15 GB of weights on first run)
bash scripts/start_vllm.sh       # port 8000

# 2. voice backend (loads Whisper + Kokoro, warms everything)
bash scripts/start_backend.sh    # port 8001

# 3. web UI
bash scripts/start_web.sh        # port 3000
```

Open http://localhost:3000, allow the microphone, press **Start session**,
and say: *"Hi, I'm John Doe - what's my balance?"*

Optional verification of the whole stack:

```bash
.venv-backend/bin/python server/scripts/smoke_test.py
```

## Demo users (seeded in SQLite)

| Name | Balance | Last order |
|---|---|---|
| John Doe | $5,400.00 | MacBook Pro 14-inch M4 Pro |
| Sarah Chen | $12,850.50 | Sony WH-1000XM6 Wireless Headphones |
| Marcus Webb | $320.75 | Anker 737 Power Bank |

## Latency model

Two numbers matter (both shown in the HUD):

- **Engine response** - VAD end-of-speech trigger to first audio byte sent:
  STT + LLM TTFT + first sentence + TTS. Target **< 350 ms**.
- **Perceived round trip** - the user's last word to first audio heard:
  engine response + VAD hangover + network/playback. Target **< 700 ms**
  default profile, **< 500 ms** with the aggressive profile below.

Tuning levers (`server/.env`):

| Lever | Default | Aggressive | Effect |
|---|---|---|---|
| `VA_VAD_END_SILENCE_MS` | 300 | 220 | biggest single win; too low cuts off slow speakers |
| `VA_STT_MODEL` | small.en | base.en | ~2x faster STT, slight accuracy drop |
| `VA_LLM_MAX_TOKENS` | 160 | 96 | shorter replies finish sooner |
| `VA_BARGE_IN_FRAMES` | 4 | 3 | how quickly interrupts register |

## Configuration

All settings live in `server/config.py` with defaults; override via
`server/.env` (see `server/.env.example`) or `VA_*` environment variables.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `libcublas.so.12: cannot open shared object file` | start the backend via `scripts/start_backend.sh` (sets LD_LIBRARY_PATH for the pip-installed CUDA libs) |
| First turn is slow (~1-2 s) | normal - vLLM warmup runs at backend startup; keep `VA_WARMUP_LLM=true` |
| Assistant interrupts itself | use headphones, or raise `VA_BARGE_IN_FRAMES`; browser echo cancellation handles most speaker echo |
| Mic button does nothing on LAN | `getUserMedia` needs HTTPS (or chrome://flags unsafely-treat-insecure-origin-as-secure) |
| Names transcribed wrong | keep `VA_STT_INITIAL_PROMPT` in sync with the users table |
| vLLM OOM | lower `VLLM_GPU_UTIL` (Whisper + Kokoro share the GPU) |
| `kokoro` import error | `sudo apt-get install espeak-ng` then reinstall the venv |

## Production notes

- systemd units in `deploy/` (edit paths, then `systemctl enable --now`).
- Two venvs on purpose: vLLM pins its own torch; the backend stack is isolated.
- The LLM never enforces policy: `get_account_info` refuses unverified
  callers in `server/agent/tools.py` regardless of what the model tries.
- For multi-session production, give each session its own Silero instance
  (already done - the model keeps recurrent state and cannot be shared).

## Repository layout

```
server/          FastAPI app, engines (vad/stt/llm/tts), agent, db, tests, scripts
web/             Next.js 15 UI (App Router, TypeScript, AudioWorklet capture)
scripts/         install + start scripts
deploy/          systemd units
```
