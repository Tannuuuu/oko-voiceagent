"""A full-screen test board the benchmark drives over a local socket.

12 labelled, coloured buttons in random places plus a text box. It reports
every click and key press with a wall-clock timestamp, so success and latency
are measured by the app itself, not by the agent's own claims.

Protocol (one line each way, on 127.0.0.1:47800):
  shuffle <seed>          -> ok <label:colour,label:colour,...>
  move <label> <delay_ms> -> ok        (moves that button after the delay)
  focus                   -> ok        (puts the cursor in the text box, clears it)
  text                    -> ok <contents of the text box>
  where <label>           -> ok x y w h  (button's screen box)
Events pushed to the client: click <label> <time_ns> | key <keysym> <time_ns>
"""
import ctypes
import queue
import random
import socket
import threading
import time
import tkinter as tk

ctypes.windll.shcore.SetProcessDpiAwareness(2)

WORDS = ["Apple", "Banana", "Cherry", "Delta", "Eagle", "Falcon", "Garnet", "Harbor", "Indigo", "Jasper",
         "Kepler", "Lotus", "Maple", "Nimbus", "Orbit", "Pebble", "Quartz", "Raven", "Saffron", "Tango",
         "Umber", "Violet", "Willow", "Xenon", "Yonder", "Zephyr", "Submit", "Cancel", "Settings", "Profile"]
# 12 colours with unambiguous names, so "click the green button" has one right answer
COLORS = {"red": "#e53935", "blue": "#1e88e5", "green": "#43a047", "orange": "#fb8c00", "purple": "#8e24aa",
          "pink": "#d81b60", "brown": "#6d4c41", "black": "#212121", "gray": "#757575", "teal": "#00897b",
          "navy": "#1a237e", "yellow": "#fdd835"}


class Board:
    def __init__(self, windowed=False):
        self.root = tk.Tk()
        self.root.title("Test board")
        if windowed:   # left half of the screen, for demos next to the dashboard
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.W, self.H = sw // 2, sh - 80
            self.root.geometry(f"{self.W}x{self.H}+0+0")
        else:
            self.root.attributes("-fullscreen", True)
            self.root.attributes("-topmost", True)
            self.W, self.H = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.configure(bg="#f4f4f4")
        self.buttons: dict[str, tk.Button] = {}
        self.entry = tk.Entry(self.root, font=("Segoe UI", 20), width=min(30, self.W // 24))
        self.entry.place(x=max(10, self.W // 2 - 250), y=40)
        self.root.bind_all("<Key>", self._key)
        self.cmds: queue.Queue = queue.Queue()
        self.client = None
        threading.Thread(target=self._serve, daemon=True).start()
        self.root.after(10, self._poll)

    _send_lock = threading.Lock()

    def emit(self, msg):
        if self.client:
            try:
                with self._send_lock:
                    self.client.sendall((msg + "\n").encode())
            except OSError:
                pass

    def _key(self, e):
        self.emit(f"key {e.keysym} {time.time_ns()}")

    def _click(self, label):
        self.emit(f"click {label} {time.time_ns()}")

    def _slots(self, rng, n, avoid=()):
        """n random spots, one per grid cell, never in a cell listed in `avoid` (so buttons never overlap)."""
        cols, rows = (6, 4) if self.W > 1200 else (3, 6)
        cw, ch = self.W // cols, (self.H - 160) // rows
        free = [(c, r) for c in range(cols) for r in range(rows) if (c, r) not in avoid]
        cells = rng.sample(free, n)
        self._last_cells = cells
        return [(c * cw + rng.randint(10, cw - 190), 140 + r * ch + rng.randint(10, ch - 80)) for c, r in cells]

    def shuffle(self, seed):
        rng = random.Random(seed)
        for b in self.buttons.values():
            b.destroy()
        labels = rng.sample(WORDS, 12)
        colors = rng.sample(list(COLORS), 12)
        self.buttons = {}
        spots = self._slots(rng, 12)
        self.cell_of = dict(zip(labels, self._last_cells))
        for label, cname, (x, y) in zip(labels, colors, spots):
            b = tk.Button(self.root, text=label, bg=COLORS[cname], fg="black" if cname == "yellow" else "white",
                          font=("Segoe UI", 16, "bold"), width=10, relief="flat",
                          command=lambda l=label: self._click(l))
            b.place(x=x, y=y)
            self.buttons[label] = b
        self.rng = rng
        return ",".join(f"{l}:{c}" for l, c in zip(labels, colors))

    def move(self, label, delay_ms):
        def go():
            b = self.buttons[label]
            x, y = self._slots(self.rng, 1, avoid=set(self.cell_of.values()))[0]   # an empty cell
            self.cell_of[label] = self._last_cells[0]
            b.place(x=x, y=y)
        self.root.after(delay_ms, go)

    def _poll(self):
        while not self.cmds.empty():
            line, reply = self.cmds.get()
            parts = line.split()
            if parts[0] == "shuffle":
                reply.put("ok " + self.shuffle(int(parts[1])))
            elif parts[0] == "move":
                self.move(parts[1], int(parts[2]))
                reply.put("ok")
            elif parts[0] == "focus":
                self.root.focus_force()
                self.entry.delete(0, "end")
                self.entry.focus_set()
                reply.put("ok")
            elif parts[0] == "where":   # real on-screen box of a button, for accuracy checks
                b = self.buttons[parts[1]]
                reply.put(f"ok {b.winfo_rootx()} {b.winfo_rooty()} {b.winfo_width()} {b.winfo_height()}")
            elif parts[0] == "text":
                reply.put("ok " + self.entry.get())
        self.root.after(5, self._poll)

    def _serve(self):
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 47800))
        srv.listen(1)
        self.client, _ = srv.accept()
        f = self.client.makefile("r")
        for line in f:
            reply: queue.Queue = queue.Queue()
            self.cmds.put((line.strip(), reply))
            self.emit("reply " + reply.get())


if __name__ == "__main__":
    import sys
    b = Board(windowed="--windowed" in sys.argv)
    if "--windowed" in sys.argv:          # standalone demo: show a board right away, Ctrl+R reshuffles
        b.shuffle(random.randrange(10**6))
        b.root.bind("<Control-r>", lambda e: b.shuffle(random.randrange(10**6)))
    b.root.mainloop()
