"""The two pipelines that the benchmark compares. Same model, same prompt.

Baseline (the usual loop): on a command, take a screenshot, encode it, call the
model and wait for the whole reply, then run every action, then repeat.

Concurrent: perception, listening, inference and execution run at the same
time. The newest frame is already encoded when a command lands; the client is
warm; output streams and each action runs as soon as its line is complete;
non-visual commands skip the model; inference can start speculatively before
the user has finished their pause; a click is checked against the live screen
right before it fires and re-planned if the UI moved underneath it.
"""
import asyncio
import time

import mss

from . import fastpath
from .actions import Action, Executor, parse_line
from .brain import Brain, coord_scale, make_provider, user_text
from .config import CFG, FLAGS
from .events import BUS
from .screen import Frame, ScreenObserver, encode_for_model, grab_rgb


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def fresh_frame(cfg=CFG) -> Frame:
    """Capture and encode right now (what a sequential loop does on every command)."""
    with mss.MSS() as sct:
        rgb = grab_rgb(sct, sct.monitors[1])
    b64, size, scale = encode_for_model(rgb, cfg.model_width, cfg.jpeg_quality)
    return Frame(-1, time.perf_counter(), rgb, b64, size, scale)


class ConcurrentAgent:
    def __init__(self, observer: ScreenObserver, brain: Brain, executor: Executor, cfg=CFG, ocr=None):
        self.obs, self.brain, self.ex, self.cfg, self.ocr = observer, brain, executor, cfg, ocr

    async def run(self, instruction: str, t0: float, commit: asyncio.Event | None = None) -> dict:
        """Run one instruction. `t0` is when the user finished speaking (or pressed enter).
        Actions wait on `commit`, so a speculative run can think ahead but never act early."""
        stats = new_stats(instruction, "concurrent", t0)
        commit = commit or _set_event()
        self.ex.instruction = instruction

        fast = fastpath.match(instruction) if FLAGS["fastpath"] else None
        if fast:
            stats["fastpath"] = True
            stats["grounding"] = "keys"
            BUS.publish("plan_started", instruction=instruction, mode="concurrent", fastpath=True, grounding="keys")
            await commit.wait()
            for a in fast:
                await self._execute(a, stats)
            return finish(stats)

        # "click <visible text>": resolve from the on-device OCR index, no model call
        if self.ocr is not None and FLAGS["local"]:
            hit = await self.ocr.resolve(instruction)
            if hit:
                actions, snap = hit
                stats["grounding"] = "local"
                BUS.publish("plan_started", instruction=instruction, mode="concurrent", fastpath=False,
                            grounding="local")
                queue: asyncio.Queue = asyncio.Queue()
                for a in actions + [Action("DONE")]:
                    queue.put_nowait(a)
                outcome = {"done": False, "next": False, "stale": False}
                await self._exec_loop(queue, snap.frame, commit, stats, [], outcome)
                if not outcome["stale"]:
                    return finish(stats)
                stats["stale_replans"] += 1      # screen moved under the local match: ask the model

        stats["grounding"] = "model"
        BUS.publish("plan_started", instruction=instruction, mode="concurrent", fastpath=False, grounding="model")
        history: list[str] = []
        for _ in range(self.cfg.max_steps):
            stats["steps"] += 1
            frame = self.obs.latest() if FLAGS["preencode"] else await asyncio.to_thread(fresh_frame, self.cfg)
            queue: asyncio.Queue = asyncio.Queue()
            outcome = {"done": False, "next": False, "stale": False}
            exec_task = asyncio.create_task(self._exec_loop(queue, frame, commit, stats, history, outcome))
            step_stats: dict = {}
            held: list[Action] = []
            try:
                async for a in self.brain.stream_actions(instruction, frame, history, step_stats):
                    if "t_first_token" in step_stats and "t_first_token" not in stats:
                        stats["t_first_token"] = step_stats["t_first_token"]
                        BUS.publish("first_token", ms=ms_since(stats))
                    if exec_task.done():      # executor stopped early (stale frame)
                        break
                    if FLAGS["stream"]:
                        await queue.put(a)
                    else:
                        held.append(a)       # ablation: wait for the whole reply first
                for a in held:
                    await queue.put(a)
            finally:
                await queue.put(None)
                await exec_task
                for k in ("hedged", "retried"):
                    if step_stats.get(k):
                        stats[k] = True
                stats.setdefault("t_request", step_stats.get("t_request"))
                stats.setdefault("t_first_token", step_stats.get("t_first_token"))
                for k in ("input_tokens", "output_tokens", "cache_read_tokens"):
                    stats[k] = stats.get(k, 0) + step_stats.get(k, 0)
            if outcome["done"]:
                break
            if outcome["stale"]:
                stats["stale_replans"] += 1
                await asyncio.sleep(0.05)   # let the moving UI settle one frame
                continue
            # NEXT, or the model stopped without DONE: wait for the screen to react, then look again
            self.obs.changed.clear()
            await asyncio.to_thread(self.obs.changed.wait, 1.5)
            await asyncio.sleep(0.15)
        return finish(stats)

    async def _exec_loop(self, queue, frame: Frame, commit, stats, history, outcome):
        while True:
            a = await queue.get()
            if a is None:
                return
            if a.op == "DONE":
                outcome["done"] = True
                return
            if a.op == "NEXT":
                outcome["next"] = True
                return
            await commit.wait()
            if a.x is not None:
                drift = self.obs.patch_changed(frame, a.x, a.y)
                if drift > self.cfg.stale_threshold:
                    log(f"stale: screen changed under {a} (drift {drift:.0f}), re-planning on a fresh frame")
                    record_action(stats, a, stale=True)
                    BUS.publish("stale", action=str(a), x=a.x, y=a.y, drift=round(drift))
                    outcome["stale"] = True
                    return
            await self._execute(a, stats)
            history.append(str(a))

    async def _execute(self, a: Action, stats):
        if a.op == "WAIT":
            await asyncio.sleep(min(_int(a.args, 300), 3000) / 1000)
        else:
            self.ex.run(a)
            if self.ex.blocked:
                note_guard(a, self.ex.blocked)
                if self.ex.blocked == "tab":
                    a = Action("KEY", "ctrl+w")
                else:
                    return
        record_action(stats, a)


def note_guard(a, how):
    msg = ("closed the tab instead of the whole window" if how == "tab"
           else "refused: that would close the whole window (say 'close the window' if you mean it)")
    log(f"  !! guard: {a} {msg}")
    BUS.publish("guard", action=str(a), how=how, message=msg)


class BaselineAgent:
    """Capture -> encode -> request (wait for all of it) -> execute -> repeat.
    Runs in a worker thread; publishing to the bus is thread-safe."""

    def __init__(self, executor: Executor, cfg=CFG):
        self.ex, self.cfg = executor, cfg
        self.provider = make_provider(cfg)  # complete_sync opens a fresh client per call, as a simple script would

    def run(self, instruction: str, t0: float) -> dict:
        stats = new_stats(instruction, "baseline", t0)
        self.ex.instruction = instruction
        BUS.publish("plan_started", instruction=instruction, mode="baseline", fastpath=False)
        provider = self.provider
        history: list[str] = []
        for _ in range(self.cfg.max_steps):
            stats["steps"] += 1
            frame = fresh_frame(self.cfg)
            stats.setdefault("t_request", time.perf_counter())
            usage: dict = {}
            prompt = user_text(instruction, frame.size, history)
            try:
                text = provider.complete_sync(frame.jpeg_b64, prompt, usage)
            except Exception:   # same one retry on errors the concurrent pipeline gets (no hedging)
                text = provider.complete_sync(frame.jpeg_b64, prompt, usage, model=self.cfg.fallback_model)
            if "t_first_token" not in stats:
                stats["t_first_token"] = time.perf_counter()
                BUS.publish("first_token", ms=ms_since(stats))
            stats["input_tokens"] = stats.get("input_tokens", 0) + usage.get("input_tokens", 0)
            stats["output_tokens"] = stats.get("output_tokens", 0) + usage.get("output_tokens", 0)
            sx, sy = coord_scale(frame, provider.coords)
            done = False
            for line in text.splitlines():
                a = parse_line(line, sx, sy)
                if not a:
                    continue
                if a.op == "DONE":
                    done = True
                    break
                if a.op == "NEXT":
                    break
                if a.op == "WAIT":
                    time.sleep(min(_int(a.args, 300), 3000) / 1000)
                else:
                    self.ex.run(a)
                    if self.ex.blocked:
                        note_guard(a, self.ex.blocked)
                        if self.ex.blocked == "tab":
                            a = Action("KEY", "ctrl+w")
                        else:
                            continue
                record_action(stats, a)
                history.append(str(a))
            if done:
                break
            time.sleep(0.5)  # fixed wait for the UI before the next screenshot
        return finish(stats)


# ---- bookkeeping ---------------------------------------------------------------

def new_stats(instruction, mode, t0):
    return {"instruction": instruction, "mode": mode, "t0": t0, "steps": 0, "stale_replans": 0,
            "fastpath": False, "grounding": "model", "actions": [], "action_rows": []}


def ms_since(stats, t=None):
    return round(((t or time.perf_counter()) - stats["t0"]) * 1000)


EXECUTOR = None   # set by the app, so the dashboard can tell "performed" from "preview only"


def record_action(stats, a: Action, stale=False):
    now = time.perf_counter()
    args = a.args
    if a.x is not None and "(local)" not in args:
        args = f"({a.x}, {a.y})"          # show where on the screen, not the model's raw numbers
    row = {"op": a.op, "args": args, "x": a.x, "y": a.y, "at_ms": ms_since(stats, now), "stale": stale,
           "performed": bool(EXECUTOR and EXECUTOR.live and not stale)}
    stats["action_rows"].append(row)
    if not stale:
        stats.setdefault("t_first_action", now)
        stats["actions"].append(str(a))
        log(f"  -> {a.op} {args}  (+{row['at_ms']} ms)")
    BUS.publish("action", **row)


def finish(stats):
    stats["t_end"] = time.perf_counter()
    return summarize(stats)


def summarize(s: dict) -> dict:
    t0 = s["t0"]
    ms = lambda k: round((s[k] - t0) * 1000) if s.get(k) else None
    out = {k: v for k, v in s.items() if not k.startswith("t_") and k != "t0"}
    out.update({
        "request_ms": ms("t_request"),            # when the request left
        "first_token_ms": ms("t_first_token"),    # first token back (baseline: the whole reply)
        "first_action_ms": ms("t_first_action"),  # headline: end of speech -> first action
        "total_ms": ms("t_end"),
        "_t0": t0,
    })
    return out


def _set_event():
    e = asyncio.Event()
    e.set()
    return e


def _int(s, d):
    try:
        return int(str(s).split()[0])
    except (ValueError, IndexError):
        return d
