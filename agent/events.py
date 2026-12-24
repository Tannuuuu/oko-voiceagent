"""Tiny in-process pub/sub. The agent publishes; the dashboard and the DB listen.

publish() is safe to call from any thread and never blocks: a slow subscriber
loses events instead of slowing the agent down.
"""
import asyncio
import threading
import time


class EventBus:
    def __init__(self):
        self._subs: list[asyncio.Queue] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: int | None = None

    def bind(self, loop: asyncio.AbstractEventLoop):
        self._loop, self._loop_thread = loop, threading.get_ident()

    def subscribe(self, maxsize: int = 500) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize)
        self._subs.append(q)
        return q

    def unsubscribe(self, q):
        if q in self._subs:
            self._subs.remove(q)

    def publish(self, type_: str, **data):
        ev = {"type": type_, "ts": time.time(), **data}
        if self._loop is None:
            return
        if threading.get_ident() == self._loop_thread:
            self._fanout(ev)
        else:
            self._loop.call_soon_threadsafe(self._fanout, ev)

    def _fanout(self, ev):
        for q in list(self._subs):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass


BUS = EventBus()
