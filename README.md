<h1 align="center">Oko</h1>

<p align="center"><em>Say it, it's done.</em></p>

<p align="center"><strong>A voice-driven computer-use agent that listens, watches the screen and acts at the same time.</strong></p>

<p align="center"><img src="docs/dashboard.png" alt="The Oko dashboard after a voice command" width="100%"></p>

[Download for Windows](https://github.com/Tannuuuu/oko-voiceagent/archive/refs/heads/main.zip) · [Architecture](ARCHITECTURE.md) · [Benchmarks](BENCHMARKS.md)

Say "click the Submit button" and it clicks. Perception, speech recognition, inference and
execution run as concurrent loops instead of one after another, and anything the laptop can
answer by itself never waits for a model.

| Same model (Gemini 3.1 Flash-Lite), spoken commands | Sequential loop | Oko |
|---|---|---|
| Median, end of speech to first action | 2.57 s | **0.46 s** |
| Click on visible text | 2.89 s | **0.44 s** |
| Needs vision (click by colour) | 2.06 s | **1.34 s** |
| Target moves mid-generation, success | 0/4 | **3/4** |
| Tasks completed | 17/24 | **21/24** |

<sub>Laptop CPU, free-tier model, 24 tasks per pipeline judged by a separate test board. Method and every number: [BENCHMARKS.md](BENCHMARKS.md).</sub>

## What makes it fast

| Technique | What it removes |
|---|---|
| **Dictation-grade speech** (Groq Whisper large-v3-turbo, free; on-device Moonshine fallback) | On a real voice, 12 of 12 commands heard exactly with Groq (on-device Moonshine: 11, Vosk: 9). An on-device early guess starts the agent 0.35 s after you stop talking; Groq's words confirm it. No key, offline or rate-limited: Moonshine reads it instead. Set `GROQ_API_KEY` (free at console.groq.com) to turn it on. |
| **Speculative start** | Waiting for a long pause: an on-device guess starts planning at a 210 ms pause, the accurate words release the actions at 420 ms, and new speech cancels. |
| **Newest-frame-only perception** | Capture and encoding at request time: a 30 FPS observer keeps one pre-encoded frame, so back pressure can't build up. |
| **On-device text grounding** (Windows OCR) | The model, for "click <visible text>": the screen is read in the background (~100 ms per change) and the click resolves locally. |
| **Warm connection + streamed actions** | Connection setup and waiting for the whole reply: each action runs as soon as its line arrives. |
| **Hedged requests** | Free-tier tail latency: a backup request goes out if the first hasn't answered in 0.9 s; first one wins. |
| **Stale-click guard** | Clicking where a button *used* to be: the target patch is compared with the live screen right before the click, and the step re-plans if it moved. |
| **No-model shortcuts** | "go to YouTube", "search for …", "refresh", "next tab", YouTube's "pause" or "mute", "scroll down", "type hello": a few milliseconds after the words are heard. |

Details: [ARCHITECTURE.md](ARCHITECTURE.md) · Numbers: [BENCHMARKS.md](BENCHMARKS.md)

## Try it

**Replay a recorded session (any OS, needs only Python):** the real dashboard replaying a real session,
with the real timings. From the repo folder, run this and open `http://localhost:8000/?replay`:

```
python -m http.server 8000 --directory site
```

**On your Windows PC (10/11, Python 3.11+):**

1. Download [Oko for Windows](https://github.com/Tannuuuu/oko-voiceagent/archive/refs/heads/main.zip) and unzip it, or `git clone` this repo.
2. Double-click **`Start Oko.bat`**. The first run installs everything (a few minutes) and asks once
   for a free [Gemini API key](https://aistudio.google.com/apikey).
3. The dashboard opens at `http://127.0.0.1:8765`. Keep the black window open: closing it stops Oko.

Want to look before it touches anything? Use **`Start Oko (safe mode).bat`**: it plans and shows
every action but never moves the mouse.

## Use it

1. Start Oko. A small **floating orb** appears at the bottom right of your screen, on top of every app.
   It never takes focus. Oko works in **Google Chrome**: every command lands in your Chrome window,
   even if another app is in front (`--any-app` turns this off, for the test board).
   Drag it anywhere; right-click it for Live / Safe, Pause, the dashboard or Quit.
   (Hidden it? Dashboard → **Get started with Oko** → Show the orb.)
2. Open Chrome, then **tap the orb** or press **`Ctrl`+`Space`**, and speak.
   The orb turns blue while listening, shows the words it heard, then "✓ … · 18 ms" when it's done.
   Oko listens for one command and stops by itself when you stop talking, so background noise
   can't trigger or cancel anything. If it hears nothing for 6 s it says so and goes back to idle.

   | Say | What happens | Path |
   |---|---|---|
   | "click Sign in", "open the File menu" | clicks the visible text | on-device, ~0.4 s |
   | "scroll down", "press enter", "type hello world", "new tab" | keys and typing | on-device, instant |
   | "click the green button", "click the settings icon" | finds it by looking | AI model, ~1–2 s |

3. Changed your mind? Keep talking ("click red, no wait, blue"). Nothing is clicked until you stop.
4. No mic, or a noisy room: type the command in the bar under the orb (press `/`), or tap a suggestion.
5. **Live / Safe** (top right): Live clicks and types for real; Safe only shows what Oko would do.
   Commands given from the dashboard act on the app you last used, not on the dashboard itself.
6. Compare: switch **Concurrent / Baseline** at the top and give the same command twice.

**Stop it any time:** press Esc twice, move the mouse into the top-left corner, or press Pause.

To practise, open the test board: `.\.venv\Scripts\python bench\target_app.py --windowed`
(Ctrl+R shuffles it).

**Command line**, if you prefer it to the start files:

```powershell
.\setup.ps1                                  # venv, dependencies, 40 MB offline speech model
setx GEMINI_API_KEY "your-key"               # free key, then open a new terminal
.\.venv\Scripts\python -m agent              # dashboard + microphone
.\.venv\Scripts\python -m agent --no-mic     # type instructions instead
.\.venv\Scripts\python -m agent --dry-run    # never touch mouse or keyboard
```

Claude works too: `setx AGENT_PROVIDER anthropic` and set `ANTHROPIC_API_KEY` (Claude Haiku 5.5 by default).

## Benchmark

```powershell
.\.venv\Scripts\python -m bench.run_bench                    # voice input, both pipelines
.\.venv\Scripts\python -m bench.run_bench --input text       # typed input
.\.venv\Scripts\python -m bench.run_bench --ablate local     # switch one technique off
.\.venv\Scripts\python scripts\bench_report.py               # tables from data/agent.db
```

A full-screen test board judges every trial itself (which button was clicked, and when), so
success and latency never rely on the agent's own report. Both pipelines use the same model,
prompt, image size and speech recognizer.

## Project layout

```
agent/    the agent: loops, pipelines, API server, dashboard (agent/web)
site/     the public demo: the dashboard in replay mode (scripts/build_site.py)
bench/    test board and benchmark runner
scripts/  setup helpers, report generator, demo recorder
```

Built with Python 3.13, FastAPI, Groq Whisper, Moonshine and Vosk, Windows OCR, Gemini (free tier) or Claude.
