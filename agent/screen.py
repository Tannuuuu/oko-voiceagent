"""Perception loop: capture at 30 FPS, keep only the newest frame.

The model can only take ~1-2 frames a second, so we never queue frames (that is
where back pressure goes wrong). A capture thread overwrites one slot. A cheap
change detector on a 64x36 thumbnail bumps a generation counter only when the
screen really changed, and the JPEG for the model is encoded right then, off the
critical path. When a command arrives the frame is already encoded and waiting.
"""
import base64
import io
import threading
import time
from dataclasses import dataclass

import mss
import numpy as np
from PIL import Image

from .config import CFG


@dataclass
class Frame:
    gen: int                 # increments on every meaningful change
    t: float                 # perf_counter at capture
    full: np.ndarray         # full-res RGB, used for the stale-click check
    jpeg_b64: str            # model-sized JPEG, ready to send
    size: tuple              # (w, h) of the model image
    scale: float             # screen px per model px


def grab_rgb(sct, mon) -> np.ndarray:
    raw = sct.grab(mon)
    # BGRA -> RGB without a PIL round trip
    return np.frombuffer(raw.bgra, np.uint8).reshape(raw.height, raw.width, 4)[:, :, 2::-1]


def encode_for_model(rgb: np.ndarray, width: int, quality: int):
    h, w = rgb.shape[:2]
    mw = min(width, w)
    mh = round(h * mw / w)
    img = Image.fromarray(rgb).resize((mw, mh), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode(), (mw, mh), w / mw


def thumb(rgb: np.ndarray) -> np.ndarray:
    h, w = rgb.shape[:2]
    # strided gray thumbnail: fast and good enough to detect change
    small = rgb[:: max(1, h // 36), :: max(1, w // 64)].mean(axis=2)
    return small.astype(np.float32)


class ScreenObserver:
    def __init__(self, cfg=CFG):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._frame: Frame | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="observe")
        self.captures = 0
        self.encodes = 0
        self.changed = threading.Event()

    def start(self):
        self._thread.start()
        while self._frame is None:
            time.sleep(0.01)
        return self

    def stop(self):
        self._stop.set()

    def latest(self) -> Frame:
        with self._lock:
            return self._frame

    def _run(self):
        period = 1.0 / self.cfg.capture_fps
        last_thumb = None
        gen = 0
        with mss.MSS() as sct:
            mon = sct.monitors[1]
            while not self._stop.is_set():
                t0 = time.perf_counter()
                rgb = grab_rgb(sct, mon)
                self.captures += 1
                th = thumb(rgb)
                if last_thumb is None or float(np.abs(th - last_thumb).mean()) > self.cfg.change_threshold:
                    last_thumb = th
                    gen += 1
                    b64, size, scale = encode_for_model(rgb, self.cfg.model_width, self.cfg.jpeg_quality)
                    self.encodes += 1
                    with self._lock:
                        self._frame = Frame(gen, t0, rgb, b64, size, scale)
                    self.changed.set()
                else:
                    # unchanged screen: refresh the full-res pixels only (cheap), keep the encoded JPEG
                    with self._lock:
                        f = self._frame
                        self._frame = Frame(f.gen, t0, rgb, f.jpeg_b64, f.size, f.scale)
                dt = time.perf_counter() - t0
                if dt < period:
                    time.sleep(period - dt)

    def patch_changed(self, ref: Frame, x: int, y: int) -> float:
        """How much the screen around (x, y) changed since `ref` was captured."""
        cur = self.latest()
        r = self.cfg.stale_patch_px
        h, w = ref.full.shape[:2]
        x0, x1 = max(0, x - r), min(w, x + r)
        y0, y1 = max(0, y - r), min(h, y + r)
        a = ref.full[y0:y1, x0:x1].astype(np.int16)
        b = cur.full[y0:y1, x0:x1].astype(np.int16)
        return float(np.abs(a - b).mean())
