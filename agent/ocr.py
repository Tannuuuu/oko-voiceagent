"""Local grounding: read the screen's text continuously, for free, on this machine.

Windows ships an on-device OCR engine (Windows.Media.Ocr). Every time the screen
changes and settles, the full frame is OCR'd in the background (~100 ms on a
laptop CPU) and kept as an index of text -> box. A command like "click Submit"
can then be resolved from the index in well under a millisecond, with no model
call at all. Anything the index can't answer confidently (icons, colours,
"the second email", ambiguous text) goes to the model as usual.
"""
import asyncio
import re
import time
from dataclasses import dataclass, field

import numpy as np
from rapidfuzz import fuzz

from .actions import Action
from .screen import Frame, ScreenObserver

CLICK_CMD = re.compile(
    r"^(?:please |can you |now )?(double[- ]?click|right[- ]?click|click|tap|select|hit|choose)"
    r"(?: on)?(?: the)? (.+?)(?: (?:button|link|tab|menu|icon|option|item|field|box))?[.!]?$", re.I)
OPS = {"doubleclick": "DCLICK", "rightclick": "RCLICK"}


@dataclass
class Snapshot:
    gen: int
    frame: Frame
    items: list = field(default_factory=list)   # (normalised text, (x, y, w, h))
    t: float = 0.0
    ms: float = 0.0


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", s.lower()).strip()


class OcrIndex:
    def __init__(self, observer: ScreenObserver, settle_ms: int = 120):
        from winrt.windows.media.ocr import OcrEngine
        self.engine = OcrEngine.try_create_from_user_profile_languages()
        if self.engine is None:
            raise RuntimeError("No Windows OCR language installed")
        self.obs = observer
        self.settle = settle_ms / 1000
        self.snap: Snapshot | None = None
        self.fresh = asyncio.Event()
        self.runs = 0
        self._task = None

    def start(self):
        self._task = asyncio.create_task(self._loop())
        return self

    def stop(self):
        if self._task:
            self._task.cancel()

    async def _loop(self):
        last_gen = None
        while True:
            f = self.obs.latest()
            if f.gen != last_gen:
                await asyncio.sleep(self.settle)        # wait for the screen to settle
                if self.obs.latest().gen != f.gen:
                    continue                            # still changing; try again
                last_gen = f.gen
                try:
                    self.snap = await self._ocr(f)
                    self.fresh.set()
                except Exception as e:
                    print(f"[ocr] {type(e).__name__}: {e}", flush=True)
            await asyncio.sleep(0.03)

    async def _ocr(self, f: Frame) -> Snapshot:
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter
        t = time.perf_counter()
        h, w = f.full.shape[:2]

        def bgra():
            return np.dstack([f.full[:, :, ::-1], np.full((h, w), 255, np.uint8)]).tobytes()

        dw = DataWriter()
        dw.write_bytes(await asyncio.to_thread(bgra))
        bmp = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8, w, h,
                                                     BitmapAlphaMode.PREMULTIPLIED)
        result = await self.engine.recognize_async(bmp)
        items = []
        for line in result.lines:
            words = [(wd.text, wd.bounding_rect) for wd in line.words]
            # every run of 1-4 consecutive words, so "File" matches inside a "File Edit View" line
            for i in range(len(words)):
                for j in range(i + 1, min(i + 5, len(words) + 1)):
                    rs = [r for _, r in words[i:j]]
                    x0, y0 = min(r.x for r in rs), min(r.y for r in rs)
                    x1, y1 = max(r.x + r.width for r in rs), max(r.y + r.height for r in rs)
                    text = norm(" ".join(t for t, _ in words[i:j]))
                    if text:
                        items.append((text, (x0, y0, x1 - x0, y1 - y0)))
        self.runs += 1
        return Snapshot(f.gen, f, items, time.perf_counter(), (time.perf_counter() - t) * 1000)

    async def resolve(self, instruction: str, wait_ms: int = 250) -> tuple[list[Action], Snapshot] | None:
        """Turn "click X" into a click on X if the screen text makes it unambiguous."""
        m = CLICK_CMD.match(instruction.strip())
        if not m:
            return None
        op = OPS.get(re.sub(r"[- ]", "", m.group(1).lower()), "CLICK")
        target = norm(m.group(2))
        if not target or len(target) < 2:
            return None
        # make sure the index describes the screen as it is now
        if self.snap is None or self.snap.gen != self.obs.latest().gen:
            self.fresh.clear()
            try:
                await asyncio.wait_for(self.fresh.wait(), wait_ms / 1000)
            except TimeoutError:
                return None
            if self.snap.gen != self.obs.latest().gen:
                return None
        snap = self.snap
        scored = sorted(((fuzz.ratio(target, text), text, box) for text, box in snap.items), reverse=True)
        # a clear match wins at 85; a near-miss (a misheard name) is accepted only if nothing else is close
        if not scored or scored[0][0] < 75:
            return None
        if scored[0][0] < 85 and len(scored) > 1 and scored[1][0] > scored[0][0] - 15 and scored[1][1] != scored[0][1]:
            return None
        best, text, box = scored[0]
        # ambiguous: another place on screen matches about as well (e.g. two "Save" buttons)
        for score, _, b in scored[1:]:
            if score < best - 5:
                break
            if abs(b[0] - box[0]) > 20 or abs(b[1] - box[1]) > 20:
                return None
        x, y = round(box[0] + box[2] / 2), round(box[1] + box[3] / 2)
        a = Action(op, f"{text!r} (local)", x, y)
        return [a], snap
