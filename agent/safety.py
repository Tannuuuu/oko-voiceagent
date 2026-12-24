"""Kill switch: press Esc twice quickly, or slam the mouse into the top-left corner."""
import time

from pynput import keyboard, mouse


class KillSwitch:
    def __init__(self, on_kill, double_ms: int = 600):
        self.on_kill = on_kill
        self.double_s = double_ms / 1000
        self._last_esc = 0.0
        self._last_fire = 0.0

    def _fire(self, why):
        if time.time() - self._last_fire > 1.0:
            self._last_fire = time.time()
            self.on_kill(why)

    def _on_key(self, key):
        if key == keyboard.Key.esc:
            t = time.time()
            if t - self._last_esc < self.double_s:
                self._fire("Esc pressed twice")
            self._last_esc = t

    def _on_move(self, x, y):
        if x <= 1 and y <= 1:
            self._fire("mouse moved to the top-left corner")

    def start(self):
        keyboard.Listener(on_press=self._on_key).start()
        mouse.Listener(on_move=self._on_move).start()
        return self
