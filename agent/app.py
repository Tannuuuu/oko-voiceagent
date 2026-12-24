"""Wires the loops together and holds the live state the dashboard shows."""
import asyncio
import os
import base64
import io
import time

from PIL import Image

from .actions import Executor
from .brain import Brain
from .config import CFG, FLAGS
from .core import BaselineAgent, ConcurrentAgent, log
from .db import Database
from .events import BUS
from .ocr import OcrIndex
from .orchestrator import Orchestrator
from .safety import KillSwitch
from .screen import ScreenObserver

# USD per million tokens. Gemini runs on the free tier; Claude Haiku 5.5 list price.
PRICES = {"gemini": (0.0, 0.0), "anthropic": (0.10, 0.50)}


class ChromeNotOpen(Exception):
    pass


class App:
    def __init__(self, dry_run=False, mic=True):
        self.dry_run, self.mic = dry_run, mic
        self.mode = "concurrent"
        self.paused = False
        self.busy = False
        self.listener = None
        self.focus = None
        self.orb_proc = None
        self.port = 8765
        self.totals = {"commands": 0, "input_tokens": 0, "output_tokens": 0}
        self.latencies: list[int] = []     # first-action ms of this session's successful commands
        self.grounding_counts = {"local": 0, "keys": 0, "model": 0}

    async def start(self):
        loop = asyncio.get_running_loop()
        BUS.bind(loop)
        self.obs = ScreenObserver().start()
        self.brain = await Brain().start()
        self.ex = Executor(dry_run=self.dry_run)
        from . import core as _core
        _core.EXECUTOR = self.ex
        try:
            from .focus import FocusTracker
            self.focus = FocusTracker(chrome_only=not os.environ.get("AGENT_ANY_APP")).start()
            self.ex.scroll_point = self.focus.rect_center
            from . import fastpath as _fp
            _fp.TARGET = self.focus.target_info
        except Exception as e:       # not Windows: commands act on whatever is in front
            log(f"focus tracking unavailable ({e})")
            self.focus = None
        try:
            self.ocr = OcrIndex(self.obs).start()
        except Exception as e:      # no OCR language installed: everything still works via the model
            log(f"local OCR unavailable ({e}); all clicks will use the model")
            self.ocr = None
        self.concurrent = ConcurrentAgent(self.obs, self.brain, self.ex, ocr=self.ocr)
        self.baseline = BaselineAgent(self.ex)
        self.db = Database()
        self.db.start_session(CFG.model, self.mode, CFG.stt)
        self.orch = Orchestrator(self.run_instruction,
                                 can_speculate=lambda: self.mode == "concurrent" and FLAGS["speculate"])
        KillSwitch(lambda why: loop.call_soon_threadsafe(self.pause, why),
                   on_talk=lambda: loop.call_soon_threadsafe(self.listen, "start")).start()
        self._frames = asyncio.create_task(self._frame_feed())
        if self.mic:
            from .voice import VoiceListener
            self.listener = VoiceListener(lambda ev: loop.call_soon_threadsafe(self._on_voice, ev),
                                          on_level=lambda lv, sp: BUS.publish("level", v=lv, speech=sp),
                                          on_listen=lambda kind, why: BUS.publish("listen_" + kind, why=why))
            self.listener.hints_fn = self.screen_words
            await asyncio.to_thread(self.listener.load_model)
            self.listener.start_mic()
        log(f"ready: model {CFG.model}, mode {self.mode}, mic {'on' if self.mic else 'off'}")
        return self

    # ---- the floating orb ----------------------------------------------------
    def orb_running(self):
        return bool(self.orb_proc and self.orb_proc.poll() is None)

    def set_orb(self, on):
        import subprocess
        import sys
        if on and not self.orb_running():
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.orb_proc = subprocess.Popen([sys.executable, "-m", "agent.orb", "--url", f"http://127.0.0.1:{self.port}"],
                                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), creationflags=flags)
            log("orb shown")
        elif not on and self.orb_running():
            self.orb_proc.terminate()
            log("orb hidden")
        if not on:
            self.orb_proc = self.orb_proc if self.orb_running() else None
        BUS.publish("status", **self.status())

    async def stop(self):
        if self.orb_running():
            self.orb_proc.terminate()
        self._frames.cancel()
        if self.ocr:
            self.ocr.stop()
        self.obs.stop()
        await self.brain.close()

    # ---- control ------------------------------------------------------------
    def _on_voice(self, ev):
        if not self.paused:
            self.orch.handle(ev)

    def screen_words(self):
        """Single words visible on screen right now (from the OCR index), to bias speech recognition."""
        snap = self.ocr.snap if self.ocr else None
        if not snap:
            return []
        return [t for t, _ in snap.items if " " not in t and len(t) > 2 and not t.isdigit()][:200]

    def listen(self, action="start"):
        """Start (or stop) one voice turn: from the orb, Space, or Ctrl+Space anywhere."""
        if not self.listener:
            return False
        if action == "stop":
            self.listener.disarm("cancelled")
        elif not self.paused:
            self.listener.arm()
        return True

    def set_dry_run(self, on):
        self.dry_run = self.ex.dry_run = bool(on)
        log("SAFE MODE: actions are previewed only" if on else "LIVE: actions are performed")
        BUS.publish("status", **self.status())

    def set_mode(self, mode):
        if mode in ("concurrent", "baseline"):
            self.mode = mode
            BUS.publish("status", **self.status())

    def pause(self, why="paused from the dashboard"):
        self.paused = True
        self.ex.enabled = False
        self.orch.cancel(why)
        log(f"PAUSED: {why}")
        BUS.publish("status", **self.status(), why=why)

    def resume(self):
        self.paused = False
        self.ex.enabled = True
        BUS.publish("status", **self.status())

    def submit_text(self, text):
        """A typed instruction from the dashboard. Latency is timed from the moment it arrives."""
        if self.paused:
            return False
        self.orch.cancel("new typed instruction")
        self.orch.task = asyncio.create_task(self.orch._run(text, time.perf_counter(), None,
                                                            {"speculative": False, "typed": True}))
        return True

    # ---- running one instruction ---------------------------------------------
    async def run_instruction(self, text, t0, commit, meta):
        if self.paused:
            return
        self.busy = True
        try:
            if self.focus and not await asyncio.to_thread(self.focus.ensure_target):
                raise ChromeNotOpen("Open Google Chrome first: Oko works in Chrome")
            if self.focus and (self.ex.live or self.focus.chrome_only) and await asyncio.to_thread(self.focus.restore):
                BUS.publish("focus", target=self.focus.label())
            if self.mode == "concurrent":
                r = await self.concurrent.run(text, t0, commit)
            else:
                if commit is not None:          # baseline never speculates
                    await commit.wait()
                r = await asyncio.to_thread(self.baseline.run, text, t0)
            r["status"] = "ok"
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log(f"error: {type(e).__name__}: {e}")
            msg = str(e) if isinstance(e, ChromeNotOpen) else f"{type(e).__name__}: {e}"
            r = {"instruction": text, "mode": self.mode, "status": "error", "error": msg,
                 "steps": 0, "action_rows": []}
            BUS.publish("error", message=r["error"])
        finally:
            self.busy = False
        r.update({k: v for k, v in meta.items() if k in ("speculative", "transcript_ms")})
        r["spec_kept"] = bool(meta.get("speculative"))
        self.db.log_command(r)
        self.totals["commands"] += 1
        self.totals["input_tokens"] += r.get("input_tokens") or 0
        self.totals["output_tokens"] += r.get("output_tokens") or 0
        if r.get("first_action_ms") is not None:
            self.latencies.append(r["first_action_ms"])
        g = r.get("grounding")
        if g in self.grounding_counts and r.get("status") == "ok":
            self.grounding_counts[g] += 1
        public = {k: v for k, v in r.items() if not k.startswith("_") and k != "action_rows"}
        BUS.publish("done", **public)
        BUS.publish("status", **self.status())
        if r.get("first_action_ms") is not None:
            log(f"done: first action {r['first_action_ms']} ms, total {r['total_ms']} ms")
        return r

    def status(self):
        p_in, p_out = PRICES[CFG.provider]
        cost = (self.totals["input_tokens"] * p_in + self.totals["output_tokens"] * p_out) / 1e6
        lat = sorted(self.latencies)
        p50 = lat[len(lat) // 2] if lat else None
        return {"p50_ms": p50, "grounding": self.grounding_counts, "provider": CFG.provider, "model": CFG.model, "mode": self.mode, "paused": self.paused, "mic": self.mic,
                "dry_run": self.dry_run, "orb": self.orb_running(), "target": self.focus.label() if getattr(self, "focus", None) else "", "busy": self.busy, "commands": self.totals["commands"],
                "input_tokens": self.totals["input_tokens"], "output_tokens": self.totals["output_tokens"],
                "cost_usd": round(cost, 5), "flags": FLAGS}

    # ---- screen thumbnail for the dashboard (2 FPS, only when the screen changed) --
    async def _frame_feed(self):
        last = None
        while True:
            await asyncio.sleep(0.5)
            if not BUS._subs:
                continue
            f = self.obs.latest()
            if f.gen == last:
                continue
            last = f.gen
            h, w = f.full.shape[:2]
            BUS.publish("frame", jpeg=await asyncio.to_thread(self._thumb, f), w=w, h=h)

    def _thumb(self, f):
        h, w = f.full.shape[:2]
        img = Image.fromarray(f.full).resize((640, round(640 * h / w)), Image.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=62)
        return base64.b64encode(buf.getvalue()).decode()
