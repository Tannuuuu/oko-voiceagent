"""Turns voice events into agent runs.

speech_start -> cancel whatever is running (the user is changing the instruction)
tentative    -> start thinking now, actions held back
final        -> same words: release the held actions; different words: restart
"""
import asyncio
import time

from .core import log
from .events import BUS


class Orchestrator:
    def __init__(self, runner, can_speculate=lambda: True):
        """runner(text, t0, commit_event_or_None, meta) -> awaitable"""
        self.runner = runner
        self.can_speculate = can_speculate
        self.task: asyncio.Task | None = None
        self.spec = None  # (utt, text, commit_event)

    def cancel(self, why):
        if self.task and not self.task.done():
            self.task.cancel()
            log(f"cancelled ({why})")
            BUS.publish("cancelled", why=why)
        self.task, self.spec = None, None

    def handle(self, ev):
        lag = round((time.perf_counter() - ev.t_speech_end) * 1000) if ev.t_speech_end else None
        if ev.kind == "speech_start":
            BUS.publish("speech_start")
            self.cancel("user is speaking")
        elif ev.kind == "partial":          # live preview while the user is still talking; nothing runs
            BUS.publish("transcript", text=ev.text, final=False, partial=True, ms=None)
        elif ev.kind == "tentative":
            BUS.publish("transcript", text=ev.text, final=False, ms=lag)
            if not self.can_speculate():
                return
            log(f"heard (tentative): {ev.text!r}, thinking ahead")
            commit = asyncio.Event()
            self.spec = (ev.utt, ev.text, commit)
            self.task = asyncio.create_task(self._run(ev.text, ev.t_speech_end, commit,
                                                      {"speculative": True, "transcript_ms": lag}))
        elif ev.kind == "final":
            BUS.publish("transcript", text=ev.text, final=True, ms=lag, stt=getattr(ev, "stt", None))
            if self.spec and self.spec[0] == ev.utt and same_words(self.spec[1], ev.text):
                log(f"heard: {ev.text!r} (speculative plan kept)")
                self.spec[2].set()
            else:
                if self.spec:
                    self.cancel("final transcript differs")
                log(f"heard: {ev.text!r}")
                self.task = asyncio.create_task(self._run(ev.text, ev.t_speech_end, None,
                                                          {"speculative": False, "transcript_ms": lag}))
            self.spec = None

    async def _run(self, text, t0, commit, meta):
        try:
            await self.runner(text, t0, commit, meta)
        except asyncio.CancelledError:
            pass


def same_words(a: str, b: str) -> bool:
    """The early guess and the accurate transcript mean the same command (case, punctuation and
    spacing ignored: "Close you tube." == "close YouTube")."""
    import re
    norm = lambda x: re.sub(r"[^a-z0-9]", "", x.lower())
    return norm(a) == norm(b)
