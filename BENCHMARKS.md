# Benchmarks

**Same model on both sides. With spoken commands, the median time from the end of speech to the
first action went from 2.57 s with the sequential loop to 0.46 s with the concurrent pipeline,
about 5.5x faster. Success went from 17/24 to 21/24.**

Every number below comes from `data/agent.db` and can be regenerated with
`python scripts/bench_report.py`. Raw logs are in `bench/results/`.

## Setup

| | |
|---|---|
| Laptop | AMD Ryzen 5 7530U (6 cores), 16 GB RAM, no GPU, Windows 11, 1920x1080 |
| Model | `gemini-3.1-flash-lite` (Google AI Studio free tier) for **both** pipelines; fallback `gemini-3.5-flash-lite` for both |
| Image | 1024x576 JPEG, low media resolution, same prompt for both |
| Speech | Windows SAPI voice rendered to 16 kHz WAV, played in real time through the real VAD and Vosk pipeline |
| Judge | `bench/target_app.py`: a full-screen board of 12 coloured, labelled buttons at random positions. It reports which button was clicked and what was typed, on its own clock, so the agent never grades itself. |
| Date | 23 Dec 2026, 2 s between trials (free-tier rate limit) |

**What is timed:** end of speech (the last voiced audio frame) to the moment the test board
receives the first correct click or key. For typed input, from the moment the text is submitted.

**Tasks per pipeline (24):**
- 10 clicks by visible label ("click the Falcon button").
- 6 clicks by colour ("click the green button"), which need vision.
- 4 moving targets: by colour, and the button jumps to an empty spot 250 ms after the command,
  while the model is still generating.
- 2 key presses and 2 typing tasks.

**Baseline:** the traditional loop. Wait for the final pause, then capture, encode, open a new
connection, wait for the full reply, act, wait 0.5 s. It runs the same model, prompt, image and
speech recognizer, and gets one retry on the fallback model.

## Results: voice input (run 9)

| Task | Sequential p50 | Concurrent p50 | Sequential success | Concurrent success |
|---|---|---|---|---|
| **All tasks** | **2,568 ms** | **464 ms** | 17/24 | 21/24 |
| Click visible text | 2,893 ms | 441 ms | 10/10 | 10/10 |
| Click by colour (model) | 2,063 ms | 1,335 ms | 5/6 | 4/6 |
| Moving target (model) | – | 3,494 ms | 0/4 | 3/4 |
| Key press | 1,808 ms | 478 ms | 2/2 | 2/2 |
| Typing | – | 434 ms | 0/2 | 2/2 |

p90, all tasks: sequential 3,899 ms, concurrent 3,158 ms.

## Results: typed input (run 10)

This removes the speech stages and shows the pipeline on its own.

| Task | Sequential p50 | Concurrent p50 | Sequential success | Concurrent success |
|---|---|---|---|---|
| **All tasks** | **2,357 ms** | **103 ms** | 19/24 | 23/24 |
| Click visible text | 2,357 ms | 85 ms | 10/10 | 10/10 |
| Click by colour (model) | 2,459 ms | 1,145 ms | 4/6 | 6/6 |
| Moving target (model) | 5,841 ms | 3,114 ms | 1/4 | 3/4 |
| Key press | 2,172 ms | 2 ms | 2/2 | 2/2 |
| Typing | 1,969 ms | 5 ms | 2/2 | 2/2 |

## Where the time goes

Per-stage measurements (`scripts/micro_bench.py`). End-to-end ablations on a free-tier model
vary by about a second from one call to the next, so each technique is also measured directly
where it acts:

| Stage | Without the technique | With it | Technique |
|---|---|---|---|
| Speech to text, after the audio ends | 466 ms (Whisper tiny; base: 865 ms) | 22 ms (Vosk) / ~250 ms (Moonshine, now default) | runs 1-3 used streaming Vosk; real-voice accuracy moved the default to Moonshine (see below) |
| Capture + encode at request time | 69 ms | 0 ms | observer keeps a pre-encoded newest frame |
| API round trip | 618 ms | 302 ms | warm, reused connection |
| Finding a visible target | a model call (1.1–2.4 s) | 0.02 ms lookup + 93 ms background OCR pass | Windows OCR index |
| First action vs end of reply | +1 ms | 0 ms | streaming lines (replies here are one action long, so this barely matters) |

**End-to-end ablations** (concurrent pipeline with one technique switched off; runs 3–8, small
samples):

| Switched off | Effect |
|---|---|
| Local OCR (run 4) | Visible-text clicks: 85 ms → 1,189 ms p50, now going to the model. The biggest single win. |
| Hedged requests (run 5) | Colour clicks: 1,145 ms → 6,559 ms p50, 10,526 ms p90, 4/6 success. Free-tier tail latency takes over. |
| Warm connection (run 7) | Colour clicks: 1,145 ms → 2,140 ms p50. |
| Pre-encoding (run 8) | Colour clicks: 1,145 ms → 2,003 ms p50 (mostly noise; the direct measurement is 69 ms). |
| Streaming (run 6) | No measurable change, as expected for one-line replies. |
| Speculation (run 3, voice) | No measurable change in this run (450 vs 441 ms on text clicks, 1,283 vs 1,335 ms on colour). Actions still wait for the 400 ms commit, and model time is 3–6x the 250 ms window it can hide. Kept for safety on corrections rather than speed. |

## What the numbers say

- **Under 1 s from the end of speech, whenever the laptop can answer.** Clicks on visible text,
  keys and typing land in 430–480 ms with voice. Most of that is the 400 ms pause used to decide
  that you have stopped speaking; the pipeline itself adds 2–90 ms.
- **When the model is needed, the free tier sets the floor.** Gemini's free tier takes
  0.8–1.7 s to the first token with a screenshot, so vision tasks land at 1.1–1.3 s median,
  still 35–55% faster than the sequential loop on the same model. On a paid low-latency
  tier the same pipeline would remove the same overhead.
- **Moving targets are where the sequential loop breaks.** It missed 7 of 8 attempts, acting on
  where the button used to be. The stale-click check caught every move in the concurrent pipeline,
  re-planned on a fresh frame and hit 6 of 8.
- **The sequential loop is also less reliable.** Two typing tasks failed with voice because the
  model first clicked the text box, and one took 98 s on a free-tier stall. The concurrent
  pipeline never sends those tasks to the model.

## Speech recognition on a real voice

The benchmark runs above used a synthetic Windows voice, which every recognizer hears easily. A real
voice is harder, so the recognizer was chosen on 12 commands recorded by a real user on this laptop's
microphone (`scripts/stt_bakeoff.py record`, then `compare`). "Exact" means every word was right.

| Recognizer | Exact (of 12) | Word errors | Time to read a command |
|---|---|---|---|
| Vosk small (the earlier default) | 9 | 23.8% | 55 ms (streams while you talk) |
| Whisper tiny.en | 9 | 5.1% | 603 ms |
| Whisper tiny.en + on-screen words as a prompt | 11 | 1.4% | 617 ms |
| Whisper base.en + on-screen words | 11 | 1.4% | 1,257 ms |
| Whisper small.en + on-screen words | 11 | 1.4% | 3,703 ms |
| Moonshine tiny | 7 | 23.5% | 127 ms |
| Moonshine base (on-device fallback) | 11 | 2.1% | 186 ms |
| **Groq Whisper large-v3-turbo + on-screen words (default with a key)** | **12** | **0%** | **319 ms (cloud, free tier)** |

Whisper always processes a fixed 30 s window, so even a 2 s command costs 0.6 s or more on this CPU.
Moonshine's cost grows with the length of the audio, so it matches Whisper's accuracy at a third of
the time. Vosk now only draws the live preview while you speak, on its own thread.

With a free Groq key, the words that run come from Whisper large-v3-turbo on Groq, primed with the
command words and the words on screen: 12 of 12 exact on the same clips (it hears "Submit" and
"Cancel" where every on-device model wrote "summit" and "Cancer"). It costs about 0.26 s more than
Moonshine after you stop talking (final words at ~0.82 s), but the early guess, made on-device at a
0.21 s pause, still starts the agent at ~0.35 s and matched Groq's words 9 times out of 12. The free
tier allows about 10 requests a minute; past that, or when Groq is slow or offline, the command is
read on-device instead, without the user noticing.

Two findings from running it inside the live listener:
- Moonshine needs about 0.36 s of silence after the last word: cut at 150 ms it got 9/12, at 360 ms 11/12.
  The end-of-speech pause is therefore 360 ms (commit at 420 ms) when Moonshine is in use.
- Vosk costs 15 ms per 30 ms of audio on this CPU. Sharing the listening thread, it delayed every
  command by about 0.35 s; on its own thread the end-of-speech to words time fell from ~1.0 s to 0.64 s.

What it still mishears ("Cancer" for Cancel, "summit" for Submit) is repaired by snapping to text that
is visible on screen, and common command-word slips ("try to click" for "right click") are fixed by rule.

## Failures and limits

- **Colour confusion:** the board has both "blue" and "navy"; the model picked the wrong one
  in 2 of 6 voice trials. A naming issue, not a pipeline one.
- **One moving target missed** in each mode after a correct re-plan: the second click landed
  just off the button.
- **Small sample:** 24 tasks per pipeline per mode on a rate-limited free tier. The direction
  is consistent across runs; individual model-path medians can move by a few hundred ms.
- **The speech model's vocabulary is fixed:** "type hello scogo" was heard as "school go", so
  the typing test uses common words.
- **Windows only** for local OCR and the input layer.

## Reproduce

```powershell
.\.venv\Scripts\python -m bench.run_bench                    # voice, both pipelines (about 6 min)
.\.venv\Scripts\python -m bench.run_bench --input text
.\.venv\Scripts\python -m bench.run_bench --input text --ablate local --trials 4 --color 6 --moving 0 --keys 0
.\.venv\Scripts\python scripts\micro_bench.py
.\.venv\Scripts\python scripts\bench_report.py
```

The board takes over the screen while a run is going. Don't touch the mouse.
