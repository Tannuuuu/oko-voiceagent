"""Benchmark: concurrent pipeline vs the traditional sequential loop, same model.

    python -m bench.run_bench                 # voice mode, both pipelines
    python -m bench.run_bench --input text    # skip speech, time from the command
    python -m bench.run_bench --trials 10 --only concurrent

Voice mode synthesizes each instruction with Windows' built-in speech engine and
plays it into the same VAD + Whisper pipeline the live agent uses, so runs are
repeatable. Latency t0 is the end of speech (last voiced audio frame).
Success and click time are reported by the test board itself.
"""
import argparse
import asyncio
import ctypes
import json
import os
import socket
import statistics
import subprocess
import sys
import threading
import time
import queue

ctypes.windll.shcore.SetProcessDpiAwareness(2)

from agent.actions import Executor
from agent.brain import Brain
from agent.config import CFG, FLAGS
from agent.db import Database
from agent.core import BaselineAgent, ConcurrentAgent, log
from agent.orchestrator import Orchestrator
from agent.screen import ScreenObserver

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WAVS = os.path.join(ROOT, "bench", "wavs")
OUT = os.path.join(ROOT, "bench", "results")
# perf_counter -> wall clock, so app timestamps (time_ns) line up with agent timestamps
OFFSET_NS = time.time_ns() - time.perf_counter_ns()
PACE = 2.0  # seconds between trials, to stay inside free-tier rate limits


class Board:
    def __init__(self):
        self.proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "bench", "target_app.py")])
        for _ in range(100):
            try:
                self.sock = socket.create_connection(("127.0.0.1", 47800))
                break
            except OSError:
                time.sleep(0.1)
        self.replies, self.events = queue.Queue(), queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        time.sleep(1.0)

    def _read(self):
        try:
            for line in self.sock.makefile("r"):
                line = line.strip()
                if line.startswith("reply "):
                    self.replies.put(line[6:])
                else:
                    self.events.put(line)
        except OSError:
            pass  # board closed

    def cmd(self, s):
        self.sock.sendall((s + "\n").encode())
        return self.replies.get(timeout=5)

    def drain(self):
        while not self.events.empty():
            self.events.get()

    def close(self):
        self.proc.terminate()


CLICKY = ("click", "color", "moving")


def make_tasks(n_click, n_color, n_move, n_keys):
    """click: by visible label (local OCR can answer). color: by colour (needs the model).
    moving: by colour (model path), and the button jumps 250 ms after the command, while the model is
    still generating. key/text: no screen needed."""
    tasks = []
    for i in range(n_click):
        tasks.append({"kind": "click", "seed": 100 + i})
    for i in range(n_color):
        tasks.append({"kind": "color", "seed": 300 + i})
    for i in range(n_move):
        tasks.append({"kind": "moving", "seed": 500 + i})
    keys = [("press enter", "key", "Return"), ("type good morning", "text", "good morning")]
    for i in range(n_keys):
        phrase, kind, expect = keys[i % len(keys)]
        tasks.append({"kind": kind, "seed": 900 + i, "phrase": phrase, "expect": expect})
    return tasks


def prepare(board, task):
    pairs = [p.split(":") for p in board.cmd(f"shuffle {task['seed']}")[3:].split(",")]
    if task["kind"] in CLICKY:
        label, color = pairs[task["seed"] % len(pairs)]
        task["target"] = label
        # colour needs the model, so a moving target moves while the model is still generating
        task["phrase"] = f"click the {color} button" if task["kind"] in ("color", "moving") else f"click the {label} button"
    else:
        board.cmd("focus")
    time.sleep(0.4)  # let the board paint
    board.drain()


def tts(phrase):
    """Synthesize a phrase to a 16 kHz mono WAV with Windows System.Speech (cached)."""
    os.makedirs(WAVS, exist_ok=True)
    path = os.path.join(WAVS, phrase.replace(" ", "_") + ".wav")
    if not os.path.exists(path):
        ps = ("Add-Type -AssemblyName System.Speech;"
              "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
              "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,"
              "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono);"
              f"$s.SetOutputToWaveFile('{path}',$f);$s.Speak('{phrase}');$s.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    return path


def judge(board, task, t0_perf, timeout=12.0):
    """Wait for the board to report the expected event. Returns (success, app_ms)."""
    t0_ns = t0_perf * 1e9 + OFFSET_NS
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            ev = board.events.get(timeout=0.1)
        except queue.Empty:
            continue
        parts = ev.split()
        if task["kind"] in CLICKY and parts[0] == "click":
            return parts[1] == task["target"], round((int(parts[2]) - t0_ns) / 1e6)
        if task["kind"] == "key" and parts[0] == "key" and parts[1] == task["expect"]:
            return True, round((int(parts[2]) - t0_ns) / 1e6)
        if task["kind"] == "text" and parts[0] == "key":
            first = round((int(parts[2]) - t0_ns) / 1e6)
            time.sleep(1.0)
            return board.cmd("text")[3:].strip().lower() == task["expect"], first
    return False, None


async def run_concurrent(board, tasks, voice, results):
    obs = ScreenObserver().start()
    brain = await Brain().start()
    from agent.ocr import OcrIndex
    ocr = OcrIndex(obs).start()
    agent = ConcurrentAgent(obs, brain, Executor(), ocr=ocr)
    loop = asyncio.get_running_loop()
    listener = None
    if voice:
        from agent.voice import VoiceListener
        box = {}

        async def runner(text, t0, commit, meta):
            r = await agent.run(text, t0, commit)
            r.update(meta)
            box["r"] = r

        orch = Orchestrator(runner, can_speculate=lambda: FLAGS["speculate"])
        listener = VoiceListener(lambda ev: loop.call_soon_threadsafe(orch.handle, ev), push_to_talk=False)
        await asyncio.to_thread(listener.load_model)
    for task in tasks:
        prepare(board, task)
        await asyncio.sleep(0.15)  # observer picks up the new board
        log(f"[concurrent] {task['kind']}: {task['phrase']!r}")
        if voice:
            box.clear()
            orch.task = None
            wav = tts(task["phrase"])
            silence = os.path.join(WAVS, "_silence.wav")
            feeder = asyncio.create_task(asyncio.to_thread(
                lambda: (listener.feed_wav(wav), listener.feed_wav(silence))))
            while orch.task is None and "r" not in box:   # wait for end of speech
                await asyncio.sleep(0.005)
            if task["kind"] == "moving":
                board.cmd(f"move {task['target']} 250")
            for _ in range(1500):
                if "r" in box:
                    break
                await asyncio.sleep(0.01)
            await feeder
            r = box.get("r") or {"error": "timeout"}
            t0 = r.get("_t0", time.perf_counter())
        else:
            t0 = time.perf_counter()
            if task["kind"] == "moving":
                board.cmd(f"move {task['target']} 250")
            r = await agent.run(task["phrase"], t0)
        ok, app_ms = await asyncio.to_thread(judge, board, task, r.get("_t0", t0))
        results.append(record("concurrent", task, r, ok, app_ms))
        await asyncio.sleep(PACE)
    ocr.stop()
    obs.stop()
    await brain.close()


def run_baseline(board, tasks, voice, results):
    agent = BaselineAgent(Executor())
    listener, finals = None, queue.Queue()
    if voice:
        from agent.voice import VoiceListener
        listener = VoiceListener(lambda ev: finals.put(ev) if ev.kind == "final" else None, push_to_talk=False)
        listener.load_model()
    for task in tasks:
        prepare(board, task)
        log(f"[baseline] {task['kind']}: {task['phrase']!r}")
        if voice:
            threading.Thread(target=lambda: (listener.feed_wav(tts(task["phrase"])),
                                             listener.feed_wav(os.path.join(WAVS, "_silence.wav"))),
                             daemon=True).start()
            ev = finals.get(timeout=20)
            t0, text = ev.t_speech_end, ev.text
        else:
            t0, text = time.perf_counter(), task["phrase"]
        if task["kind"] == "moving":
            board.cmd(f"move {task['target']} 250")
        out = {}
        th = threading.Thread(target=lambda: out.setdefault("r", agent.run(text, t0)), daemon=True)
        th.start()
        ok, app_ms = judge(board, task, t0)
        th.join(timeout=15)
        results.append(record("baseline", task, out.get("r", {"error": "timeout"}), ok, app_ms))
        time.sleep(PACE)


def record(mode, task, r, ok, app_ms):
    row = {"mode": mode, "kind": task["kind"], "phrase": task["phrase"], "success": ok,
           "app_first_action_ms": app_ms, **{k: v for k, v in r.items() if not k.startswith("_")}}
    log(f"   success={ok} first_action={app_ms} ms grounding={r.get('grounding')}")
    return row


def write_silence():
    import wave
    os.makedirs(WAVS, exist_ok=True)
    p = os.path.join(WAVS, "_silence.wav")
    if not os.path.exists(p):
        with wave.open(p, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 16000)  # 1 s
    return p


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(p / 100 * (len(xs) - 1)))]


def report(results, path):
    lines = [f"model: {CFG.model}", "",
             "| pipeline | task | n | success | p50 ms | p90 ms | mean ms |", "|---|---|---|---|---|---|---|"]
    for mode in ("baseline", "concurrent"):
        rows = [r for r in results if r["mode"] == mode]
        for kind in ["all"] + sorted({r["kind"] for r in rows}):
            rs = [r for r in rows if kind == "all" or r["kind"] == kind]
            lat = [r["app_first_action_ms"] for r in rs if r["app_first_action_ms"] is not None]
            if not rs:
                continue
            succ = sum(r["success"] for r in rs)
            if lat:
                lines.append(f"| {mode} | {kind} | {len(rs)} | {succ}/{len(rs)} | {pct(lat, 50)} | {pct(lat, 90)} | "
                             f"{round(statistics.mean(lat))} |")
            else:
                lines.append(f"| {mode} | {kind} | {len(rs)} | {succ}/{len(rs)} | - | - | - |")
    text = "\n".join(lines)
    print("\n" + text)
    with open(path.replace(".json", ".md"), "w", encoding="utf-8") as f:
        f.write(text + "\n")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", choices=["voice", "text"], default="voice")
    p.add_argument("--trials", type=int, default=10, help="click-by-label tasks per pipeline")
    p.add_argument("--color", type=int, default=6, help="click-by-colour tasks (always need the model)")
    p.add_argument("--moving", type=int, default=4)
    p.add_argument("--keys", type=int, default=4)
    p.add_argument("--only", choices=["baseline", "concurrent"])
    p.add_argument("--ablate", choices=list(FLAGS), action="append", default=[],
                   help="turn one latency technique off (repeatable); implies --only concurrent")
    p.add_argument("--notes", default="")
    a = p.parse_args()
    for f in a.ablate:
        FLAGS[f] = False
    if a.ablate:
        a.only = "concurrent"
    voice = a.input == "voice"
    write_silence()
    tasks = make_tasks(a.trials, a.color, a.moving, a.keys)
    if voice:
        for t in tasks:
            if "phrase" in t:
                tts(t["phrase"])
    board = Board()
    results = []
    try:
        if a.only != "concurrent":
            run_baseline(board, [dict(t) for t in tasks], voice, results)
        if a.only != "baseline":
            asyncio.run(run_concurrent(board, [dict(t) for t in tasks], voice, results))
    finally:
        board.close()
        os.makedirs(OUT, exist_ok=True)
        tag = ("_no-" + "-".join(a.ablate)) if a.ablate else ""
        path = os.path.join(OUT, f"{a.input}_{CFG.model}{tag}_{time.strftime('%Y%m%d_%H%M%S')}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1)
        report(results, path)
        run_id = Database().save_bench(CFG.model, a.input, dict(FLAGS), a.notes, results)
        print("saved", path, "| db run", run_id)


if __name__ == "__main__":
    main()
