"""Builds the public demo site in site/: the real dashboard in replay mode.

    python scripts/build_site.py --recording runs/session.jsonl \
        --repo https://github.com/<user>/oko --video https://youtu.be/...

Copies agent/web, makes its links relative (GitHub Pages serves it under /oko/), fills in the
banner links, turns the recording into demo/session.json and exports benchmarks.json from the DB.
"""
import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agent.server import bench_runs  # noqa: E402

WEB, SITE = os.path.join(ROOT, "agent", "web"), os.path.join(ROOT, "site")
MAX_GAP = 2.5   # seconds: idle stretches in the recording are shortened to this
SKIP = {"level"}  # mic loudness is too chatty for a static file


def load_events(path):
    out, shift, prev = [], 0.0, None
    for line in open(path, encoding="utf-8"):
        ev = json.loads(line)
        if ev["type"] in SKIP:
            continue
        t = ev["t"]
        if prev is not None and t - prev > MAX_GAP:
            shift += (t - prev) - MAX_GAP
        prev = t
        ev["t"] = round(t - shift, 3)
        out.append(ev)
    if out:   # start the first command 1.5 s in
        first = next((e["t"] for e in out if e["type"] in ("transcript", "plan_started", "speech_start")), 0)
        lead = max(0.0, first - 1.5)
        for e in out:
            e["t"] = round(max(0.0, e["t"] - lead), 3)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recording", default=os.path.join(ROOT, "site", "demo", "session.jsonl"))
    ap.add_argument("--repo", default="#")
    ap.add_argument("--video", default="#")
    a = ap.parse_args()
    release = a.repo + "/releases/latest" if a.repo != "#" else "#"

    for name in os.listdir(WEB):
        shutil.copy2(os.path.join(WEB, name), os.path.join(SITE, name))
    html = open(os.path.join(SITE, "index.html"), encoding="utf-8").read()
    html = (html.replace('"/static/', '"./').replace("{{REPO_URL}}", a.repo)
                .replace("{{VIDEO_URL}}", a.video).replace("{{RELEASE_URL}}", release))
    open(os.path.join(SITE, "index.html"), "w", encoding="utf-8").write(html)

    events = load_events(a.recording)
    with open(os.path.join(SITE, "demo", "session.json"), "w", encoding="utf-8") as fh:
        json.dump(events, fh, separators=(",", ":"))
    with open(os.path.join(SITE, "benchmarks.json"), "w", encoding="utf-8") as fh:
        json.dump(bench_runs(), fh)
    open(os.path.join(SITE, ".nojekyll"), "w").close()
    size = os.path.getsize(os.path.join(SITE, "demo", "session.json")) / 1e6
    print(f"site built: {len(events)} events, {events[-1]['t'] if events else 0:.0f} s, {size:.1f} MB")


if __name__ == "__main__":
    main()
