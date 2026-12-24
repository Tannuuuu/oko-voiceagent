# Oko

_Say it, it's done._

**A voice-driven computer-use agent that listens, watches the screen and acts at the same time.**

[Live demo]({{SITE_URL}}) · [Download for Windows]({{RELEASE_URL}}) · [Demo video]({{VIDEO_URL}})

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

![Dashboard](docs/dashboard.png)

## What makes it fast

| Technique | What it removes |
|---|---|
| **Streaming speech recognition** (Vosk, on-device) | Transcription after you stop talking: the words are decoded while you speak (22 ms after you stop vs 466–865 ms for Whisper on this CPU). |
| **Speculative start** | Waiting for a long pause: planning starts at 150 ms of silence, actions are released at 400 ms, and new speech cancels. |
| **Newest-frame-only perception** | Capture and encoding at request time: a 30 FPS observer keeps one pre-encoded frame, so back pressure can't build up. |
| **On-device text grounding** (Windows OCR) | The model, for "click <visible text>": the screen is read in the background (~100 ms per change) and the click resolves locally. |
| **Warm connection + streamed actions** | Connection setup and waiting for the whole reply: each action runs as soon as its line arrives. |
| **Hedged requests** | Free-tier tail latency: a backup request goes out if the first hasn't answered in 1.2 s; first one wins. |
| **Stale-click guard** | Clicking where a button *used* to be: the target patch is compared with the live screen right before the click, and the step re-plans if it moved. |
| **No-model shortcuts** | "scroll down", "press enter", "type hello" act in milliseconds. |

Details: [ARCHITECTURE.md](ARCHITECTURE.md) · Numbers: [BENCHMARKS.md](BENCHMARKS.md)

## Try it

**In your browser, nothing to install:** [live demo]({{SITE_URL}}). It is the real dashboard replaying a recorded
session, with the real timings.

**On your Windows PC (10/11, Python 3.11+):**

1. Download [Oko for Windows]({{RELEASE_URL}}) and unzip it, or `git clone` this repo.
2. Double-click **`Start Oko.bat`**. The first run installs everything (a few minutes) and asks once
   for a free [Gemini API key](https://aistudio.google.com/apikey).
3. The dashboard opens at `http://127.0.0.1:8765`. Keep the black window open: closing it stops Oko.

Want to look before it touches anything? Use **`Start Oko (safe mode).bat`**: it plans and shows
every action but never moves the mouse.

## Use it

1. Put the dashboard on one half of the screen and the app you want to control on the other.
2. Speak normally, then pause for a moment:

   | Say | What happens | Path |
   |---|---|---|
   | "click Sign in", "open the File menu" | clicks the visible text | on-device, ~0.4 s |
   | "scroll down", "press enter", "type hello world", "new tab" | keys and typing | on-device, instant |
   | "click the green button", "click the settings icon" | finds it by looking | AI model, ~1–2 s |

3. Changed your mind? Keep talking ("click red, no wait, blue"). Nothing is clicked until you stop.
4. No mic, or a noisy room: type the command in the bar at the bottom (press `/`).
5. Compare: switch **Concurrent / Baseline** at the top and give the same command twice.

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

Built with Python 3.13, FastAPI, Vosk, Windows OCR, Gemini (free tier) or Claude.
