# Architecture

Oko is a voice-driven computer-use agent. It sees the screen, listens and acts, with
perception, speech recognition, inference and execution running **at the same time** instead
of one after another.

## The problem with the usual loop

```
speak ─► wait for silence ─► transcribe ─► screenshot ─► encode ─► open connection ─► model ─► wait for the full reply ─► act
```

Every stage waits for the one before it, so their latencies add up. Most of that time is not
the model thinking: it is idle waiting that can be overlapped or removed without changing the
model. And many commands ("click Submit", "scroll down") don't need a model at all.

## The design

One Python process: an asyncio event loop plus three worker threads.

```
 Mic ────► [Listen thread]  VAD + speech-to-text ───── speech_start / tentative / final ───┐
                                                                                           ▼
 Screen ─► [Observe thread] 30 FPS, newest-frame slot, encode on change ──┐         [Orchestrator]
                    │                                                     │       speculate · commit · cancel
                    └─► [OCR thread] Windows OCR on change → text index   │                │
                                                                          ▼                ▼
                                    ┌──── 1. no-model shortcut ("scroll down", "press enter") ──┐
                       instruction ─┼──── 2. local OCR match ("click <visible text>") ──────────┼─► [Execute] stale check → mouse/keys
                                    └──── 3. model: Gemini stream, one action per line ─────────┘
                                                                          │
                                           event bus ─► FastAPI + WebSocket ─► dashboard
                                                     └► SQLite writer (background)
```

| Loop | Runs on | What it does | Code |
|---|---|---|---|
| **Observe** | thread | Captures at 30 FPS into a **one-frame slot**: the newest frame wins and nothing queues. Change detection on a 64x36 thumbnail; the 1024-px JPEG for the model is encoded only when the screen changes, so it is ready before a command arrives. | `agent/screen.py` |
| **Read** | thread | When the screen settles after a change, Windows' built-in OCR reads it (~93 ms at 1920x1080) into an index of word n-grams and their boxes. | `agent/ocr.py` |
| **Listen** | thread | WebRTC VAD on 30 ms frames. Push-to-talk turns (orb, `Ctrl`+`Space`). Vosk draws a live preview on its own thread; at a 210 ms pause on-device Moonshine makes an early guess (`tentative`); at 420 ms Groq Whisper large-v3-turbo, primed with the words on screen, gives the words that run (`final`), with Moonshine as the fallback. | `agent/voice.py` |
| **Think** | asyncio | Routes the instruction down the cheapest path that can answer it (above). The model path streams over a **warm** connection, with hedged requests and a fallback model. | `agent/core.py`, `agent/brain.py` |
| **Act** | asyncio | Runs actions as they arrive. Before each click it checks that the screen under the target hasn't changed. | `agent/core.py`, `agent/actions.py` |

## The four problems from the challenge

### 1. Back pressure: a 30 FPS screen vs a model at 1–2 requests a second
The observer never queues. It overwrites one slot with the newest frame, so the model always
sees the present and work never piles up. Encoding is driven by change, not by requests: an
idle screen costs almost nothing, and when a command arrives its image already exists
(measured: 69 ms saved per request).

### 2. The UI changes while the model is generating coordinates
The model plans on frame N and its click arrives some time later. Right before every click
the executor compares a 96x96 patch around the target in the frame the model saw with the
same patch now (`ScreenObserver.patch_changed`). If it differs, the click is dropped and the
step re-plans on a fresh frame. The test board's moving-target task exercises this: the
button jumps 250 ms after the command, while the model is still generating.

### 3. The user changes the instruction mid-sentence
Two silence thresholds (`agent/orchestrator.py`):
- **tentative** (210 ms): the on-device model reads the words so far, so planning starts right
  away. Its actions are held behind a commit gate.
- **final** (420 ms): the accurate words (Groq Whisper, or Moonshine as fallback). If they mean
  the same command (case, punctuation and spacing ignored), the gate opens and the held actions
  run; otherwise the guess is cancelled and the agent re-plans on the final words.
- **new speech** before the final event: the speculative plan is cancelled and the agent
  waits for the new end of the sentence.

The prompt tells the model to follow the final intent ("click red, no wait, blue" → blue).
Nothing touches the mouse until the commit, so a correction can't cause a wrong click.

### 4. Staying aware without burning inference credits
Watching is local: capture, change detection, encoding and OCR cost CPU, never tokens. The
model is called only for an instruction, and only when neither the shortcut table nor the
OCR index can answer it. An idle agent spends zero tokens.

## The three answer paths

| Path | Handles | Typical latency after the transcript |
|---|---|---|
| **Shortcut** (`agent/fastpath.py`) | keys, typing, scrolling, tabs, copy/paste: no screen needed | 2–5 ms |
| **Local OCR** (`agent/ocr.py`) | "click / double-click / right-click / open <visible text>". Fuzzy match (score ≥ 85) over the index; ambiguous or stale matches fall through to the model | 30–90 ms |
| **Model** (`agent/brain.py`) | everything else: colours, icons, "the second link", multi-step tasks | 1.1–2 s on the Gemini free tier |

## The model path

- **Same model on both pipelines:** `gemini-3.1-flash-lite` by default, chosen by measuring
  the free models for first-token time and click accuracy. `AGENT_PROVIDER=anthropic` switches
  both pipelines to Claude Haiku 5.5.
- **Speed settings:** minimal thinking, low media resolution (fastest with no accuracy loss:
  8/8 hits in the test), a 1024-px image, a short system prompt, 256 max tokens.
- **Warm connection:** one client created at start-up and pinged every 20 s. Measured 302 ms vs
  618 ms per round trip on a new connection.
- **Streaming lines:** the reply is a plain action language, one action per line, so each
  action runs as soon as its line is complete instead of when the reply ends.
- **Hedged requests:** if no token has arrived after 0.9 s, an identical backup request goes
  out and the first to answer wins. An error retries on the fallback model
  (`gemini-3.5-flash-lite`), up to 3 attempts. This cuts the free tier's tail (10–18 s outliers).
- **Box grounding:** the model returns the target's bounding box (`CLICK ymin xmin ymax xmax`,
  0–1000), the format Gemini is trained to ground objects in, and the click lands at its
  centre. Point coordinates hit 8/10 in testing; boxes hit 10/10.

Action language:

```
CLICK y0 x0 y1 x1 | DCLICK … | RCLICK … | TYPE text | KEY combo | SCROLL n | WAIT ms | NEXT | DONE
```

`NEXT` means "act, then look again", for multi-step tasks (up to 6 steps per instruction).

## Baseline pipeline (for comparison)

`BaselineAgent` in `agent/core.py`. On each step: wait for the final pause → capture → encode
→ new client → request → wait for the whole reply → execute every action → wait 0.5 s →
repeat. It uses the same model, prompt, image size and speech recognizer, and gets one retry
on the fallback model, so the difference measured is the pipeline alone.

## Backend API

FastAPI on the same event loop (`agent/server.py`), at `http://127.0.0.1:8765`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | dashboard |
| WS | `/ws` | live events: `level`, `speech_start`, `transcript`, `plan_started`, `first_token`, `action`, `cancelled`, `done`, `error`, `status`, `frame` |
| GET | `/api/status` | model, mode, paused, session median, path counts, spend |
| POST | `/api/mode` | `{"mode": "concurrent" \| "baseline"}`, switch live |
| POST | `/api/command` | `{"text": "..."}`, a typed instruction |
| POST | `/api/pause`, `/api/resume` | kill switch |
| GET | `/api/commands?limit=` | history with timings |
| GET | `/api/bench` | benchmark runs with p50/p90 |

The event bus (`agent/events.py`) is thread-safe and never blocks the agent: a slow browser
tab drops events rather than slowing an action.

## Frontend

`agent/web/`: plain HTML, CSS and JS with no build step, served by the backend. It shows:
- a mic orb that follows your voice level;
- the live transcript (grey while tentative, struck through when cancelled);
- the stage tracker (Heard → Grounded → First token → Acted, with ms);
- the latency bar against a 1 s marker;
- which path answered;
- the streamed action log;
- the screen thumbnail with a ripple where it clicked;
- session stats, history and benchmark tabs;
- a Concurrent / Baseline switch;
- a command bar (`/` to focus).

## Database

SQLite at `data/agent.db` (WAL mode). All writes go through one background thread
(`agent/db.py`), so logging never adds latency.

```sql
sessions(id, started_at, model, mode, stt, host_info)
commands(id, session_id, created_at, instruction, mode, grounding, speculative, spec_kept, fastpath,
         steps, stale_replans, transcript_ms, request_ms, first_token_ms, first_action_ms, total_ms,
         input_tokens, output_tokens, status, error)
actions(id, command_id, seq, op, args, x, y, at_ms, stale_skipped)
bench_runs(id, started_at, model, input, flags, notes)
bench_trials(id, run_id, pipeline, kind, phrase, success, grounding, app_first_action_ms,
             first_token_ms, total_ms, steps, stale_replans)
```

All timings are milliseconds from the end of speech. `scripts/bench_report.py` builds the
BENCHMARKS.md tables straight from `bench_trials`.

## Safety

- **Kill switch:** press Esc twice within 0.6 s, or move the mouse into the top-left corner.
  Either pauses the agent and cancels what is in flight (`agent/safety.py`). The dashboard's
  Pause button does the same.
- `--dry-run` plans and shows everything but never touches the mouse or keyboard.
- An API error or timeout ends that command, shows on the dashboard and is logged; the agent
  keeps running.
- At most 6 steps per instruction; `WAIT` is capped at 3 s.
- The process is DPI-aware, so screenshot pixels and mouse pixels agree under display scaling.

## Files

```
agent/config.py        settings (env overridable) and technique flags for ablations
agent/screen.py        observe loop, change detection, stale-patch check
agent/ocr.py           background OCR index and local click resolution
agent/voice.py         VAD, push-to-talk turns, Vosk preview, Moonshine early guess, Groq Whisper words
agent/focus.py         finds Google Chrome and brings it to the front before acting
agent/orb.py           the floating orb (its own process; never takes focus)
agent/launch.py        opens the dashboard as an app window
agent/orchestrator.py  speculate, commit, cancel
agent/brain.py         Gemini / Claude providers, prompt, hedged streaming, line parser
agent/fastpath.py      no-model shortcuts (keys, sites, search, tabs, YouTube keys, closing the active tab)
agent/core.py          ConcurrentAgent, BaselineAgent, timing
agent/actions.py       action language, executor, close guard (never closes the whole window by mistake)
agent/events.py        in-process event bus
agent/db.py            SQLite writer
agent/safety.py        kill switch
agent/server.py        FastAPI + WebSocket
agent/app.py           wiring
agent/web/             dashboard
bench/target_app.py    test board (the judge)
bench/run_bench.py     benchmark runner
scripts/               setup, reports, per-stage measurements, demo recorder
```
