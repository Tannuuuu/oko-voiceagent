"""Speech-to-text bake-off on YOUR voice.

  python scripts/stt_bakeoff.py record   # a small window shows 12 commands; read each aloud (about 1 minute)
  python scripts/stt_bakeoff.py compare  # word error rate and speed of each recognizer on those clips

Clips are saved to bench/voice_samples/ on this computer only.
"""
import json
import os
import sys
import time
import wave

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "bench", "voice_samples")
RATE = 16000
PHRASES = [
    "click the File menu",
    "type good morning",
    "scroll down",
    "click the green button",
    "open a new tab",
    "double click the Cancel button",
    "click the Submit button",
    "press enter",
    "click the Falcon button",
    "type see you tomorrow at five",
    "click the settings icon",
    "right click the Downloads folder",
]
# words a user might see on screen while saying these (used for the "with screen hints" runs)
SCREEN_WORDS = "File Edit View Submit Cancel Falcon Settings Downloads Tango Indigo Xenon Lotus Zephyr Willow"


def record():
    import tkinter as tk
    import sounddevice as sd
    os.makedirs(OUT, exist_ok=True)
    root = tk.Tk()
    root.title("Oko voice samples")
    root.geometry("760x300+80+80")
    root.configure(bg="#eef0fc")
    root.attributes("-topmost", True)
    top = tk.Label(root, text="", font=("Segoe UI", 12), bg="#eef0fc", fg="#6b6f88")
    top.pack(pady=(28, 6))
    big = tk.Label(root, text="", font=("Georgia", 30), bg="#eef0fc", fg="#16172a", wraplength=700)
    big.pack(pady=10)
    hint = tk.Label(root, text="", font=("Segoe UI", 13), bg="#eef0fc", fg="#4f6df5")
    hint.pack(pady=10)

    btn = tk.Button(root, text="Start", font=("Segoe UI", 13, "bold"), bg="#17181f", fg="white",
                    activebackground="#2a2c38", activeforeground="white", relief="flat", padx=26, pady=8)

    def run():
        btn.pack_forget()
        big.config(text="Get ready…")
        root.update(); time.sleep(1.5)
        for i, p in enumerate(PHRASES, 1):
            top.config(text=f"{i} of {len(PHRASES)}")
            big.config(text=p, fg="#9aa0b8"); hint.config(text="get ready…")
            root.update(); time.sleep(0.9)
            big.config(fg="#16172a"); hint.config(text="● recording, say it now")
            root.update()
            audio = sd.rec(int(3.6 * RATE), samplerate=RATE, channels=1, dtype="int16")
            for _ in range(36):
                root.update(); time.sleep(0.1)
            sd.wait()
            with wave.open(os.path.join(OUT, f"{i:02d}.wav"), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
                w.writeframes(audio.tobytes())
        json.dump(PHRASES, open(os.path.join(OUT, "phrases.json"), "w"), indent=1)
        big.config(text="Done, thank you!"); hint.config(text="You can close this window.")
        top.config(text="")
        root.update(); time.sleep(3)
        root.destroy()

    top.config(text="12 short commands. Read each aloud in your normal voice while it says 'recording'.")
    big.config(text="Press Start when you're ready")
    btn.config(command=run)
    btn.pack(pady=6)
    root.mainloop()
    print("saved", len(PHRASES), "clips to", OUT)


def load(i):
    with wave.open(os.path.join(OUT, f"{i:02d}.wav")) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def trim(pcm):
    """Cut leading/trailing silence with the same VAD Oko uses, keeping 0.3 s of lead-in."""
    import webrtcvad
    vad, n = webrtcvad.Vad(2), RATE * 30 // 1000
    frames = [pcm[i:i + n] for i in range(0, len(pcm) - n + 1, n)]
    voiced = [k for k, f in enumerate(frames) if vad.is_speech(f.tobytes(), RATE)]
    if not voiced:
        return pcm
    a, b = max(0, voiced[0] - 10), min(len(frames), voiced[-1] + 14)
    return np.concatenate(frames[a:b])


def wer(ref, hyp):
    import re
    r = re.sub(r"[^a-z0-9 ]", "", ref.lower().replace("-", " ")).split()
    h = re.sub(r"[^a-z0-9 ]", "", hyp.lower().replace("-", " ")).split()
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(1, len(r))


def compare():
    from agent.config import CFG
    from agent.voice import GroqSTT, MoonshineSTT, VoskSTT, WhisperSTT, command_prompt
    phrases = json.load(open(os.path.join(OUT, "phrases.json")))
    clips = [trim(load(i)) for i in range(1, len(phrases) + 1)]
    rows = []

    def run(name, make, prompt=None):
        stt = make()
        errs, times, outs = [], [], []
        for ref, pcm in zip(phrases, clips):
            stt.reset()
            if prompt is not None and hasattr(stt, "hints"):
                stt.hints = prompt
            n = RATE * 30 // 1000
            t_feed = 0.0
            for k in range(0, len(pcm) - n + 1, n):
                t = time.perf_counter(); stt.feed(pcm[k:k + n]); t_feed += time.perf_counter() - t
            t = time.perf_counter(); hyp = stt.flush(); dt = (time.perf_counter() - t) * 1000
            errs.append(wer(ref, hyp)); times.append(dt); outs.append(hyp)
        w = sum(errs) / len(errs)
        exact = sum(e == 0 for e in errs)
        rows.append((name, w, exact, sorted(times)[len(times) // 2], max(times)))
        print(f"{name:<32} WER {w*100:5.1f}%   exact {exact:>2}/{len(errs)}   ready p50 {rows[-1][3]:6.0f} ms   max {rows[-1][4]:6.0f} ms")
        for ref, hyp, e in zip(phrases, outs, errs):
            if e:
                print(f"     said {ref!r:<40} heard {hyp!r}")

    run("vosk small (old default)", lambda: VoskSTT(CFG))
    for m in ("tiny", "base"):
        cfg = type(CFG)(**{**CFG.__dict__, "moonshine_model": m})
        run(f"moonshine {m}", lambda: MoonshineSTT(cfg))
    if os.environ.get("GROQ_API_KEY"):
        run("groq whisper-large-v3-turbo", lambda: GroqSTT(CFG), prompt="")
        run("groq whisper-large-v3-turbo + screen words", lambda: GroqSTT(CFG), prompt=command_prompt(SCREEN_WORDS.split()))
    if os.environ.get("BAKEOFF_QUICK"):          # skip the slow local Whisper runs
        json.dump(rows, open(os.path.join(OUT, "results.json"), "w"), indent=1)
        return
    for m in ("tiny.en", "base.en", "small.en"):
        cfg = type(CFG)(**{**CFG.__dict__, "whisper_model": m})
        run(f"whisper {m}", lambda: WhisperSTT(cfg), prompt="")
        run(f"whisper {m} + screen hints", lambda: WhisperSTT(cfg), prompt=command_prompt(SCREEN_WORDS.split()))
    json.dump(rows, open(os.path.join(OUT, "results.json"), "w"), indent=1)


if __name__ == "__main__":
    {"record": record, "compare": compare}[sys.argv[1] if len(sys.argv) > 1 else "record"]()
