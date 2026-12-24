"""Records the session the public demo site replays: a real run on the test board, real clicks.

Starts the test board (full screen) and Oko with --record, sends a scripted set of typed
commands through the dashboard API, then stops both. Output: site/demo/session.jsonl
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from bench.run_bench import Board  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "site", "demo", "session.jsonl")
API = "http://127.0.0.1:8765"


def post(path, body):
    req = urllib.request.Request(API + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


def colours(reply):           # "ok Apple:red,Banana:blue,..." -> {"red": "Apple", ...}
    pairs = [p.split(":") for p in reply.split("ok ", 1)[1].split(",")]
    return {c: l for l, c in pairs}, [l for l, _ in pairs]


def main():
    board = Board()
    agent = subprocess.Popen([sys.executable, "-m", "agent", "--no-mic", "--no-browser", "--no-orb", "--any-app", "--record", OUT], cwd=ROOT)
    for _ in range(60):
        try:
            urllib.request.urlopen(API + "/api/status", timeout=1)
            break
        except OSError:
            time.sleep(0.5)
    time.sleep(2)
    try:
        by_colour, labels = colours(board.cmd("shuffle 2026"))
        time.sleep(1.5)
        steps = [
            (f"click the {labels[0]} button", 3),        # visible text -> local OCR
            ("click the green button", 9),                # needs vision -> model
            ("scroll down", 2),                           # no model
            (f"double click the {labels[3]} button", 3),
        ]
        for text, wait in steps:
            post("/api/command", {"text": text})
            time.sleep(wait)
        # moving target: the button jumps while the model is still generating
        by_colour, labels = colours(board.cmd("shuffle 77"))
        time.sleep(1.5)
        post("/api/command", {"text": "click the orange button"})
        board.cmd(f"move {by_colour['orange']} 250")
        time.sleep(16)
        # the same kind of command through the traditional loop, for contrast
        post("/api/mode", {"mode": "baseline"})
        post("/api/command", {"text": f"click the {labels[5]} button"})
        time.sleep(10)
        post("/api/mode", {"mode": "concurrent"})
        post("/api/command", {"text": f"click the {labels[5]} button"})
        time.sleep(3)
        board.cmd("focus")
        post("/api/command", {"text": "type good morning"})
        time.sleep(3)
    finally:
        agent.terminate()
        agent.wait(10)
        board.close()
    print("recorded", OUT)


if __name__ == "__main__":
    main()
