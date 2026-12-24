"""The floating Oko orb: a small always-on-top button to talk to Oko without leaving your app.

Runs as its own process (Tk needs its own main thread; a crash here can't touch the agent).
It listens to the agent's event stream (/ws) and calls its REST API.
The window never takes focus (WS_EX_NOACTIVATE), so tapping it keeps your app active.

    python -m agent.orb [--url http://127.0.0.1:8765]
"""
import asyncio
import ctypes
import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
import urllib.request

from PIL import Image, ImageDraw, ImageFilter, ImageTk

URL = "http://127.0.0.1:8765"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POS_FILE = os.path.join(ROOT, "data", "orb.json")
KEY = "#010203"                       # transparent colour of both windows
TITLE = "Oko orb"

COLORS = {                            # (light, deep) like the dashboard blob
    "idle":      ((168, 217, 107), (92, 158, 51)),
    "listening": ((133, 173, 255), (64, 92, 219)),
    "thinking":  ((250, 204, 107), (219, 133, 41)),
    "acting":    ((115, 224, 158), (41, 158, 102)),
    "done":      ((115, 224, 158), (41, 158, 102)),
    "error":     ((255, 140, 140), (204, 61, 71)),
    "off":       ((199, 201, 219), (133, 138, 163)),
}
SCALES = [0.80 + i * 0.02 for i in range(11)]   # 0.80 .. 1.00


# ---------------------------------------------------------------- drawing
def sphere(size, light, deep, scale):
    """A glossy sphere inside a soft glass ring, drawn at 4x and reduced for smooth edges."""
    S = size * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = S / 2
    ring = S * 0.49
    d.ellipse([c - ring, c - ring, c + ring, c + ring], fill=(236, 239, 252, 255))   # glass ring
    r = S * 0.43 * scale
    # body: radial gradient from the light colour (top-left) to the deep colour
    body = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    steps = 60
    for i in range(steps):
        t = i / (steps - 1)
        rr = r * (1 - t * 0.92)
        ox, oy = -r * 0.28 * t, -r * 0.30 * t
        col = tuple(int(deep[k] + (light[k] - deep[k]) * t ** 0.8) for k in range(3)) + (255,)
        bd.ellipse([c + ox - rr, c + oy - rr, c + ox + rr, c + oy + rr], fill=col)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse([c - r, c - r, c + r, c + r], fill=255)
    img.paste(body, (0, 0), mask)
    # highlights: a soft glint and a small sharp one
    glint = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glint)
    gd.ellipse([c - r * 0.62, c - r * 0.70, c - r * 0.10, c - r * 0.30], fill=(255, 255, 255, 120))
    glint = glint.filter(ImageFilter.GaussianBlur(S * 0.03))
    img.alpha_composite(glint)
    gd = ImageDraw.Draw(img)
    gd.ellipse([c - r * 0.46, c - r * 0.58, c - r * 0.26, c - r * 0.42], fill=(255, 255, 255, 235))
    small = img.resize((size, size), Image.LANCZOS)
    # Tk transparency is all-or-nothing: put edge pixels onto the ring colour, drop the rest
    bg = Image.new("RGBA", (size, size), (1, 2, 3, 255))
    a = small.split()[3]
    solid = Image.new("RGBA", (size, size), (236, 239, 252, 255))
    solid.alpha_composite(small)
    bg.paste(solid, (0, 0), a.point(lambda v: 255 if v > 110 else 0))
    return bg.convert("RGB")


def rounded(w, h, r, fill):
    img = Image.new("RGB", (w, h), (1, 2, 3))
    ImageDraw.Draw(img).rounded_rectangle([0, 0, w - 1, h - 1], r, fill=fill, outline=(214, 219, 242), width=1)
    return img


# ---------------------------------------------------------------- windows helpers
user32 = ctypes.windll.user32


def no_activate(win):
    """Never take focus, never show in the taskbar or Alt-Tab."""
    win.update_idletasks()
    hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
    GWL_EXSTYLE, NOACT, TOOL, APP = -20, 0x08000000, 0x00000080, 0x00040000
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style | NOACT | TOOL) & ~APP)
    return hwnd


def api(path, body=None):
    try:
        req = urllib.request.Request(URL + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.loads(r.read() or b"{}")
    except Exception:
        return {}


# ---------------------------------------------------------------- the orb
class Orb:
    def __init__(self):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        self.scale = user32.GetDpiForSystem() / 96 if hasattr(user32, "GetDpiForSystem") else 1.0
        self.size = int(76 * self.scale)
        self.root = tk.Tk()
        self.root.title(TITLE)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=KEY)
        self.root.attributes("-transparentcolor", KEY)
        self.canvas = tk.Canvas(self.root, width=self.size, height=self.size, bg=KEY, highlightthickness=0, cursor="hand2")
        self.canvas.pack()
        self.frames = {st: [ImageTk.PhotoImage(sphere(self.size, *COLORS[st], s)) for s in SCALES] for st in COLORS}
        self.item = self.canvas.create_image(0, 0, anchor="nw", image=self.frames["idle"][-1])

        self.cap = tk.Toplevel(self.root)
        self.cap.title(TITLE + " caption")
        self.cap.overrideredirect(True)
        self.cap.attributes("-topmost", True)
        self.cap.configure(bg=KEY)
        self.cap.attributes("-transparentcolor", KEY)
        self.cap_canvas = tk.Canvas(self.cap, bg=KEY, highlightthickness=0)
        self.cap_canvas.pack()
        self.cap.withdraw()
        self.cap_until = 0.0

        self.state, self.level, self.listening, self.paused, self.dry_run = "idle", 0.0, False, False, False
        self.t0 = time.time()
        self.events: queue.Queue = queue.Queue()
        self.last_seen = time.time()
        self.connected_once = False

        x, y = self._load_pos()
        self.root.geometry(f"{self.size}x{self.size}+{x}+{y}")
        self.root.update_idletasks()
        no_activate(self.root)
        no_activate(self.cap)

        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Button-3>", self._menu)
        self.menu = tk.Menu(self.root, tearoff=0, font=("Segoe UI", 10))
        threading.Thread(target=self._ws_thread, daemon=True).start()
        self.caption("Oko is ready · tap me or press Ctrl+Space", 4)
        self._tick()

    # -- position ------------------------------------------------------
    def _load_pos(self):
        try:
            p = json.load(open(POS_FILE))
            return int(p["x"]), int(p["y"])
        except Exception:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            return sw - self.size - int(28 * self.scale), sh - self.size - int(90 * self.scale)

    def _save_pos(self):
        os.makedirs(os.path.dirname(POS_FILE), exist_ok=True)
        json.dump({"x": self.root.winfo_x(), "y": self.root.winfo_y()}, open(POS_FILE, "w"))

    # -- mouse -----------------------------------------------------------
    def _press(self, e):
        self.press = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y())
        self.dragged = False

    def _drag(self, e):
        dx, dy = e.x_root - self.press[0], e.y_root - self.press[1]
        if abs(dx) + abs(dy) > 4:
            self.dragged = True
        if self.dragged:
            self.root.geometry(f"+{self.press[2] + dx}+{self.press[3] + dy}")
            self._place_caption()

    def _release(self, e):
        if self.dragged:
            self._save_pos()
            return
        if self.paused:
            self.caption("Paused · right-click to resume", 3)
            return
        threading.Thread(target=api, args=("/api/listen", {"action": "stop" if self.listening else "start"}), daemon=True).start()

    def _menu(self, e):
        m = self.menu
        m.delete(0, "end")
        m.add_command(label="Open dashboard", command=lambda: api("/api/open_dashboard", {}))
        m.add_separator()
        m.add_command(label=("✓ " if not self.dry_run else "    ") + "Live: perform actions", command=lambda: api("/api/dryrun", {"on": False}))
        m.add_command(label=("✓ " if self.dry_run else "    ") + "Safe: preview only", command=lambda: api("/api/dryrun", {"on": True}))
        m.add_command(label="Resume" if self.paused else "Pause", command=lambda: api("/api/resume" if self.paused else "/api/pause", {}))
        m.add_separator()
        m.add_command(label="Hide orb", command=lambda: (api("/api/orb", {"on": False}), self.quit()))
        m.add_command(label="Quit Oko", command=lambda: (api("/api/quit", {}), self.quit()))
        m.tk_popup(e.x_root, e.y_root)

    # -- caption ---------------------------------------------------------
    def caption(self, text, seconds=3.0, tone="ink"):
        text = text if len(text) <= 64 else text[:61] + "…"
        font = ("Segoe UI", 10)
        c = self.cap_canvas
        c.delete("all")
        tmp = c.create_text(0, 0, text=text, font=font, anchor="nw")
        x0, y0, x1, y1 = c.bbox(tmp)
        c.delete(tmp)
        pad_x, pad_y = int(14 * self.scale), int(9 * self.scale)
        w, h = (x1 - x0) + pad_x * 2, (y1 - y0) + pad_y * 2
        self._bubble = ImageTk.PhotoImage(rounded(w, h, h // 2, (247, 248, 255)))
        c.config(width=w, height=h)
        c.create_image(0, 0, anchor="nw", image=self._bubble)
        color = {"ink": "#16172a", "ok": "#1f9d63", "warn": "#b06d0f", "bad": "#c43c3c", "muted": "#6b6f88"}[tone]
        c.create_text(pad_x, pad_y, text=text, font=font, anchor="nw", fill=color)
        self.cap_w, self.cap_h = w, h
        self._place_caption()
        self.cap.deiconify()
        self.cap.attributes("-topmost", True)
        self.cap_until = time.time() + seconds if seconds else float("inf")

    def _place_caption(self):
        if not hasattr(self, "cap_w"):
            return
        ox, oy = self.root.winfo_x(), self.root.winfo_y()
        gap = int(8 * self.scale)
        x = ox - self.cap_w - gap
        if x < 0:                                   # orb at the left edge: caption on the right
            x = ox + self.size + gap
        y = oy + (self.size - self.cap_h) // 2
        self.cap.geometry(f"{self.cap_w}x{self.cap_h}+{x}+{y}")

    # -- events ----------------------------------------------------------
    def _ws_thread(self):
        import websockets

        async def run():
            while True:
                try:
                    async with websockets.connect(URL.replace("http", "ws") + "/ws", max_size=None) as ws:
                        self.connected_once = True
                        async for msg in ws:
                            ev = json.loads(msg)
                            if ev.get("type") != "frame":
                                self.events.put(ev)
                            self.last_seen = time.time()
                except Exception:
                    await asyncio.sleep(1)

        asyncio.run(run())

    def _handle(self, ev):
        t = ev.get("type")
        if t == "status":
            self.paused, self.dry_run = ev.get("paused", False), ev.get("dry_run", False)
            if self.paused:
                self.state = "off"
            elif self.state == "off":
                self.state = "idle"
            if not ev.get("orb", True):
                self.quit()
        elif t == "level":
            self.level = max(self.level, min(1.0, ev.get("v", 0) * 1.6))
        elif t == "listen_start":
            self.listening, self.state = True, "listening"
            self.caption("Listening…", 0, "muted")
        elif t == "listen_end":
            self.listening = False
            if ev.get("why") == "no_speech":
                self.state = "error"
                self.caption("Didn't catch that · tap to try again", 3, "bad")
            elif ev.get("why") in ("done", "too_long"):
                self.state = "thinking"
            else:
                self.state = "idle"
                self.cap.withdraw()
        elif t == "transcript":
            self.caption(ev.get("text", ""), 0, "muted" if not ev.get("final") else "ink")
        elif t == "plan_started":
            self.state = "thinking" if ev.get("grounding") == "model" else "acting"
            self.caption(ev.get("instruction", ""), 0)
        elif t == "action" and not ev.get("stale"):
            self.state = "acting"
        elif t == "error":
            self.state = "error"
            self.caption(ev.get("message", "Something went wrong")[:60], 4, "bad")
        elif t == "done":
            ok = ev.get("status") != "error" and ev.get("first_action_ms") is not None
            ms = ev.get("first_action_ms")
            took = "" if ms is None else (f" · {ms} ms" if ms < 1000 else f" · {ms / 1000:.2f} s")
            if ok and self.dry_run:
                self.state = "done"
                self.caption(f"Preview only: {ev.get('instruction', '')}{took}", 3.5, "warn")
            elif ok:
                self.state = "done"
                self.caption(f"✓ {ev.get('instruction', '')}{took}", 3, "ok")
            else:
                self.state = "error"
                self.caption(f"Couldn't do that: {ev.get('instruction', '')}", 3.5, "bad")
            self.back_to_idle = time.time() + 2.5

    # -- animation loop (~30 fps) ------------------------------------------
    def _tick(self):
        while not self.events.empty():
            self._handle(self.events.get())
        now = time.time()
        if getattr(self, "back_to_idle", 0) and now > self.back_to_idle and self.state in ("done", "error"):
            self.state, self.back_to_idle = ("off" if self.paused else "idle"), 0
        st = self.state
        t = now - self.t0
        if st == "listening":
            s = 0.86 + 0.14 * self.level
            self.level *= 0.82
        elif st in ("thinking", "acting"):
            s = 0.90 + 0.07 * (0.5 + 0.5 * math.sin(t * 7))
        elif st == "off":
            s = 0.88
        else:                                              # idle / done / error: slow breathing
            s = 0.93 + 0.05 * (0.5 + 0.5 * math.sin(t * 1.6))
        i = min(len(SCALES) - 1, max(0, round((s - SCALES[0]) / 0.02)))
        self.canvas.itemconfig(self.item, image=self.frames[st][i])
        if self.cap_until and now > self.cap_until:
            self.cap.withdraw()
            self.cap_until = 0
        # the agent is gone: close quietly
        if self.connected_once and now - self.last_seen > 15:
            if not api("/api/status"):
                self.quit()
                return
            self.last_seen = now
        self.root.after(33, self._tick)

    def quit(self):
        try:
            self.root.destroy()
        except Exception:
            pass


def main():
    global URL
    if "--url" in sys.argv:
        URL = sys.argv[sys.argv.index("--url") + 1].rstrip("/")
    Orb().root.mainloop()


if __name__ == "__main__":
    main()
