"""REST + WebSocket API for the dashboard. Runs inside the agent's event loop."""
import asyncio
import os
import statistics

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db
from .events import BUS

WEB = os.path.join(os.path.dirname(__file__), "web")


class ModeIn(BaseModel):
    mode: str


class CommandIn(BaseModel):
    text: str


class ListenIn(BaseModel):
    action: str = "start"


class DryRunIn(BaseModel):
    on: bool


class OrbIn(BaseModel):
    on: bool


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(p / 100 * (len(xs) - 1)))] if xs else None


def bench_runs(limit=20):
    """Benchmark runs, newest first, each with p50/p90/success per pipeline (also used by the static site)."""
    out = []
    for r in db.query("SELECT * FROM bench_runs ORDER BY id DESC LIMIT ?", (limit,)):
        trials = db.query("SELECT * FROM bench_trials WHERE run_id=?", (r["id"],))
        summary = {}
        for pipe in sorted({t["pipeline"] for t in trials}):
            ts = [t for t in trials if t["pipeline"] == pipe]
            lat = [t["app_first_action_ms"] for t in ts if t["app_first_action_ms"] is not None]
            summary[pipe] = {"n": len(ts), "success": sum(t["success"] for t in ts),
                             "p50": pct(lat, 50), "p90": pct(lat, 90),
                             "mean": round(statistics.mean(lat)) if lat else None}
        out.append({**r, "summary": summary})
    return out


def create_app(state) -> FastAPI:
    api = FastAPI(title="Voice computer-use agent")
    api.mount("/static", StaticFiles(directory=WEB), name="static")

    @api.get("/")
    async def index():
        return FileResponse(os.path.join(WEB, "index.html"))

    @api.get("/api/status")
    async def status():
        return state.status()

    @api.post("/api/mode")
    async def mode(body: ModeIn):
        state.set_mode(body.mode)
        return state.status()

    @api.post("/api/command")
    async def command(body: CommandIn):
        return {"accepted": state.submit_text(body.text.strip())}

    @api.post("/api/pause")
    async def pause():
        state.pause()
        return state.status()

    @api.post("/api/resume")
    async def resume():
        state.resume()
        return state.status()

    @api.post("/api/dryrun")
    async def dryrun(body: DryRunIn):
        state.set_dry_run(body.on)
        return state.status()

    @api.post("/api/orb")
    async def orb(body: OrbIn):
        state.set_orb(body.on)
        return state.status()

    @api.post("/api/open_dashboard")
    async def open_dash():
        from .launch import open_dashboard
        open_dashboard(f"http://127.0.0.1:{state.port}")
        return {"ok": True}

    @api.post("/api/quit")
    async def quit_oko():
        """From the orb's menu: stop everything (the console window closes too)."""
        async def bye():
            await asyncio.sleep(0.3)
            try:
                await state.stop()
            finally:
                os._exit(0)
        asyncio.create_task(bye())
        return {"ok": True}

    @api.post("/api/listen")
    async def listen(body: ListenIn):
        return {"ok": state.listen(body.action)}

    @api.get("/api/commands")
    async def commands(limit: int = 50):
        return await asyncio.to_thread(
            db.query, "SELECT * FROM commands ORDER BY id DESC LIMIT ?", (min(limit, 500),))

    @api.get("/api/bench")
    async def bench():
        return await asyncio.to_thread(bench_runs)

    @api.websocket("/ws")
    async def ws(sock: WebSocket):
        await sock.accept()
        q = BUS.subscribe()
        try:
            await sock.send_json({"type": "status", **state.status()})
            while True:
                await sock.send_json(await q.get())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            BUS.unsubscribe(q)

    return api


async def serve(state, port=8765):
    config = uvicorn.Config(create_app(state), host="127.0.0.1", port=port, log_level="warning")
    await uvicorn.Server(config).serve()
