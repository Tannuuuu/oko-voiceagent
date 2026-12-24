"""Run the agent.

    python -m agent              # dashboard + microphone (opens http://127.0.0.1:8765)
    python -m agent --no-mic     # dashboard only; type instructions there
    python -m agent --no-ui      # microphone only, logs in the terminal
    python -m agent --dry-run    # plan and show everything, never touch mouse/keyboard
"""
import argparse
import asyncio
import ctypes
import os
import sys
import webbrowser

ctypes.windll.shcore.SetProcessDpiAwareness(2)  # screen pixels == mouse pixels on scaled displays

from .app import App
from .launch import open_dashboard


async def record(path, app):
    """Write every event the dashboard would see, with its offset in seconds, one JSON object per line."""
    import json
    import time
    from .events import BUS
    q = BUS.subscribe(maxsize=5000)
    t0 = time.time()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": 0.0, "type": "status", **app.status()}) + "\n")
        while True:
            ev = await q.get()
            ev = dict(ev)
            ev["t"] = round(ev.pop("ts", time.time()) - t0, 3)
            fh.write(json.dumps(ev) + "\n")
            fh.flush()


async def main():
    p = argparse.ArgumentParser(description="Voice-driven computer-use agent")
    p.add_argument("--no-mic", action="store_true", help="don't listen; type instructions in the dashboard")
    p.add_argument("--no-ui", action="store_true", help="no dashboard")
    p.add_argument("--dry-run", action="store_true", help="never move the mouse or press keys")
    p.add_argument("--baseline", action="store_true", help="start in the sequential baseline mode")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="don't open the dashboard automatically")
    p.add_argument("--no-orb", action="store_true", help="don't show the floating orb")
    p.add_argument("--any-app", action="store_true", help="act in whatever app is in front (default: Google Chrome only)")
    p.add_argument("--record", metavar="FILE", help="save every dashboard event to FILE (JSON lines) for the replay site")
    args = p.parse_args()
    if args.any_app:
        os.environ["AGENT_ANY_APP"] = "1"
    if args.no_mic and args.no_ui:
        p.error("--no-mic and --no-ui together leave no way to give instructions")

    app = await App(dry_run=args.dry_run, mic=not args.no_mic).start()
    recorder = asyncio.create_task(record(args.record, app)) if args.record else None
    if args.baseline:
        app.set_mode("baseline")
    try:
        if args.no_ui:
            await asyncio.Event().wait()
        else:
            from .server import serve
            url = f"http://127.0.0.1:{args.port}"
            print(f"\n  Oko is running.  Dashboard: {url}\n"
                  f"  Keep this window open: closing it stops Oko.\n"
                  f"  Stop actions any time: press Esc twice, or move the mouse to the top-left corner.\n", flush=True)
            app.port = args.port
            if not args.no_browser:
                open_dashboard(url)
            if not args.no_orb and app.mic:
                asyncio.get_running_loop().call_later(1.5, app.set_orb, True)   # once the server is up
            await serve(app, args.port)
    finally:
        if recorder:
            recorder.cancel()
        await app.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
