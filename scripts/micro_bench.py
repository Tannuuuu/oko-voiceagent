"""Measures what each latency technique saves, directly, one stage at a time.

End-to-end ablations on a free-tier model are noisy (one reply varies by about a second), so the
smaller techniques are measured where they act:
  speech-to-text   Vosk (streaming) vs Whisper tiny/base, time after the audio ends
  pre-encode       capture + resize + JPEG done at request time vs already done
  warm connection  first byte over a reused connection vs a new one (TCP + TLS)
  streaming        first action line vs the end of the reply, on real model calls
  local OCR        one OCR pass over the full screen, and a lookup in the index

    python scripts/micro_bench.py
"""
import asyncio
import ctypes
import json
import os
import statistics
import sys
import time
import wave

ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import aiohttp  # noqa: E402
import numpy as np  # noqa: E402

from agent.brain import Brain  # noqa: E402
from agent.config import CFG  # noqa: E402
from agent.core import fresh_frame  # noqa: E402
from agent.screen import ScreenObserver  # noqa: E402

med = lambda xs: round(statistics.median(xs)) if xs else None
rows = []


def row(stage, without, with_, note=""):
    rows.append((stage, without, with_, note))
    print(f"{stage:28s} {str(without):>10s} {str(with_):>10s}  {note}", flush=True)


def stt():
    import vosk
    from faster_whisper import WhisperModel
    vosk.SetLogLevel(-1)
    wavs = [os.path.join(ROOT, "bench", "wavs", f) for f in os.listdir(os.path.join(ROOT, "bench", "wavs"))
            if f.startswith("click_the_") and f.endswith(".wav")][:6]
    pcm = []
    for p in wavs:
        with wave.open(p) as w:
            pcm.append(np.frombuffer(w.readframes(w.getnframes()), np.int16))
    vm = vosk.Model(CFG.vosk_model)
    v = []
    for a in pcm:
        rec = vosk.KaldiRecognizer(vm, 16000)
        for i in range(0, len(a), 480):
            rec.AcceptWaveform(a[i:i + 480].tobytes())   # done while the user speaks
        t = time.perf_counter()
        rec.FinalResult()
        v.append((time.perf_counter() - t) * 1000)
    out = {}
    for name in ("tiny.en", "base.en"):
        m = WhisperModel(name, device="cpu", compute_type="int8",
                         download_root=os.path.join(os.environ.get("HF_HOME", r"D:\.cache\huggingface"), "whisper"))
        m.transcribe(np.zeros(8000, np.float32), language="en")
        ts = []
        for a in pcm:
            t = time.perf_counter()
            list(m.transcribe(a.astype(np.float32) / 32768, language="en", beam_size=1, without_timestamps=True)[0])
            ts.append((time.perf_counter() - t) * 1000)
        out[name] = med(ts)
    row("speech to text, after audio", f"{out['tiny.en']} ms", f"{med(v)} ms",
        f"Whisper tiny (base: {out['base.en']} ms) vs streaming Vosk, n={len(pcm)}")


def preencode():
    fresh_frame()
    ts = []
    for _ in range(15):
        t = time.perf_counter()
        fresh_frame()
        ts.append((time.perf_counter() - t) * 1000)
    row("capture + encode at request", f"{med(ts)} ms", "0 ms", "observer has it ready; n=15")


async def warm():
    url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1&key=" + os.environ["GEMINI_API_KEY"]
    cold, hot = [], []
    async with aiohttp.ClientSession() as s:
        await (await s.get(url)).read()
        for _ in range(6):
            t = time.perf_counter()
            await (await s.get(url)).read()
            hot.append((time.perf_counter() - t) * 1000)
            await asyncio.sleep(0.3)
    for _ in range(6):
        async with aiohttp.ClientSession() as s:
            t = time.perf_counter()
            await (await s.get(url)).read()
            cold.append((time.perf_counter() - t) * 1000)
        await asyncio.sleep(0.3)
    row("API round trip", f"{med(cold)} ms", f"{med(hot)} ms", "new connection vs reused; n=6")


async def streaming(obs):
    brain = await Brain().start()
    gaps = []
    for i in range(5):
        st, first = {}, None
        t = time.perf_counter()
        async for a in brain.stream_actions("click the green button, then press tab, then type hi", obs.latest(), [], st):
            if first is None and a.op not in ("DONE", "NEXT"):
                first = time.perf_counter()
        end = time.perf_counter()
        if first:
            gaps.append((end - first) * 1000)
        await asyncio.sleep(2)
    await brain.close()
    row("first action vs full reply", f"+{med(gaps)} ms", "0 ms", "3-action reply, acting on line 1; n=5")


async def ocr(obs):
    from agent.ocr import OcrIndex
    idx = OcrIndex(obs)
    f = obs.latest()
    ts = []
    for _ in range(6):
        t = time.perf_counter()
        snap = await idx._ocr(f)
        ts.append((time.perf_counter() - t) * 1000)
    idx.snap = snap
    t = time.perf_counter()
    for _ in range(100):
        await idx.resolve("click the " + (snap.items[0][0] if snap.items else "x") + " button")
    lookup = (time.perf_counter() - t) * 10  # ms per lookup
    row("OCR pass (background)", "-", f"{med(ts)} ms", f"full 1920x1080 screen, {len(snap.items)} text items; n=6")
    row("local lookup per command", "-", f"{lookup:.2f} ms", "fuzzy match over the index; n=100")


async def main():
    from bench.run_bench import Board
    stt()
    preencode()
    await warm()
    board = Board()
    board.cmd("shuffle 42")
    await asyncio.sleep(0.8)
    obs = ScreenObserver().start()
    await asyncio.sleep(0.3)
    await ocr(obs)
    await streaming(obs)
    obs.stop()
    board.close()
    with open(os.path.join(ROOT, "bench", "results", "micro.json"), "w") as fh:
        json.dump(rows, fh, indent=1)


if __name__ == "__main__":
    print(f"{'stage':28s} {'without':>10s} {'with':>10s}  note")
    asyncio.run(main())
