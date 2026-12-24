"""Print benchmark tables (markdown) straight from data/agent.db, so every number is traceable.

    python scripts/bench_report.py            # all runs
    python scripts/bench_report.py --last 3   # most recent runs only
"""
import argparse
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent.db import query  # noqa: E402


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(p / 100 * (len(xs) - 1)))] if xs else None


def fmt(v):
    return "–" if v is None else f"{v:,}"


def table(trials, group_by):
    out = ["| pipeline | " + group_by + " | n | success | p50 ms | p90 ms | mean ms |", "|---|---|---|---|---|---|---|"]
    for pipe in ("baseline", "concurrent"):
        rows = [t for t in trials if t["pipeline"] == pipe]
        if not rows:
            continue
        for key in ["all"] + sorted({t[group_by] or "-" for t in rows}):
            rs = [t for t in rows if key == "all" or (t[group_by] or "-") == key]
            lat = [t["app_first_action_ms"] for t in rs if t["app_first_action_ms"] is not None]
            succ = sum(t["success"] for t in rs)
            mean = round(statistics.mean(lat)) if lat else None
            label = f"**{key}**" if key == "all" else key
            out.append(f"| {pipe} | {label} | {len(rs)} | {succ}/{len(rs)} | {fmt(pct(lat, 50))} | {fmt(pct(lat, 90))} | {fmt(mean)} |")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--last", type=int, default=0)
    a = ap.parse_args()
    runs = query("SELECT * FROM bench_runs ORDER BY id")
    if a.last:
        runs = runs[-a.last:]
    for r in runs:
        flags = json.loads(r["flags"] or "{}")
        off = [k for k, v in flags.items() if not v]
        trials = query("SELECT * FROM bench_trials WHERE run_id=?", (r["id"],))
        print(f"### Run {r['id']}: {r['input']} input, {r['model']}" + (f", without {', '.join(off)}" if off else ""))
        print(f"_{r['started_at']} · {r['notes'] or ''}_\n")
        print(table(trials, "kind"))
        print()


if __name__ == "__main__":
    main()
