"""Kill switch (Esc twice, or the mouse in the top-left corner) and the Ctrl+Space talk hotkey."""
import time

from pynput import keyboard, mouse


class KillSwitch:
    def __init__(self, on_kill, double_ms: int = 600, on_talk=None):
        self.on_kill = on_kill
        self.on_talk = on_talk            # Ctrl+Space anywhere: start a voice turn
        self._ctrl = False
        self.double_s = double_ms / 1000
        self._last_esc = 0.0
        self._last_fire = 0.0

    def _fire(self, why):
        if time.time() - self._last_fire > 1.0:
            self._last_fire = time.time()
            self.on_kill(why)

    def _on_release(self, key):
        if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            self._ctrl = False

    def _on_key(self, key):
        if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            self._ctrl = True
        elif key == keyboard.Key.space and self._ctrl and self.on_talk:
            self.on_talk()
        if key == keyboard.Key.esc:
            t = time.time()
            if t - self._last_esc < self.double_s:
                self._fire("Esc pressed twice")
            self._last_esc = t

    def _on_move(self, x, y):
        if x <= 1 and y <= 1:
            self._fire("mouse moved to the top-left corner")

    def start(self):
        keyboard.Listener(on_press=self._on_key, on_release=self._on_release).start()
        mouse.Listener(on_move=self._on_move).start()
        return self
