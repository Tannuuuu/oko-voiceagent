"""Action language and executor.

The model answers in a tiny line-based language instead of JSON tool calls, so
each action can run the moment its line is complete, while the rest of the
response is still streaming.

    CLICK x y        left click at model-image pixel (x, y)
    DCLICK x y       double click
    RCLICK x y       right click
    TYPE text        type text
    KEY combo        e.g. enter, ctrl+l, alt+tab, win
    SCROLL n         n>0 scrolls down, n<0 up
    WAIT ms          pause before the next action
    DONE             the instruction is complete
    NEXT             act, then look at the screen again and continue
"""
import re
import time
from dataclasses import dataclass

from pynput.keyboard import Controller as KB, Key
from pynput.mouse import Button, Controller as Mouse

LINE = re.compile(r"^\s*(CLICK|DCLICK|RCLICK|TYPE|KEY|SCROLL|WAIT|DONE|NEXT)\b\s*(.*)$", re.I)


@dataclass
class Action:
    op: str
    args: str = ""
    x: int | None = None   # screen pixels after scaling
    y: int | None = None

    def __str__(self):
        return f"{self.op} {self.args}".strip()


def parse_line(line: str, sx: float = 1.0, sy: float | None = None) -> Action | None:
    sy = sx if sy is None else sy
    m = LINE.match(line.strip().strip('`'))
    if not m:
        return None
    op, args = m.group(1).upper(), m.group(2).strip()
    a = Action(op, args)
    if op in ("CLICK", "DCLICK", "RCLICK"):
        nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", args)]
        if len(nums) >= 4:
            # bounding box "ymin xmin ymax xmax" (Gemini's native grounding format): click its centre
            y0, x0, y1, x1 = nums[:4]
            a.x, a.y = round((x0 + x1) / 2 * sx), round((y0 + y1) / 2 * sy)
        elif len(nums) >= 2:
            a.x, a.y = round(nums[0] * sx), round(nums[1] * sy)
        else:
            return None
    return a


_SPECIAL = {
    "enter": Key.enter, "return": Key.enter, "tab": Key.tab, "esc": Key.esc, "escape": Key.esc,
    "space": Key.space, "backspace": Key.backspace, "delete": Key.delete, "up": Key.up,
    "down": Key.down, "left": Key.left, "right": Key.right, "home": Key.home, "end": Key.end,
    "pageup": Key.page_up, "pagedown": Key.page_down, "ctrl": Key.ctrl, "control": Key.ctrl,
    "alt": Key.alt, "shift": Key.shift, "win": Key.cmd, "cmd": Key.cmd, "super": Key.cmd,
    **{f"f{i}": getattr(Key, f"f{i}") for i in range(1, 13)},
}


class Executor:
    def __init__(self, dry_run: bool = False):
        self.mouse = Mouse()
        self.kb = KB()
        self.dry_run = dry_run
        self.enabled = True   # the kill switch turns this off

    def run(self, a: Action):
        if self.dry_run or not self.enabled:
            return
        if a.op in ("CLICK", "DCLICK", "RCLICK"):
            self.mouse.position = (a.x, a.y)
            btn = Button.right if a.op == "RCLICK" else Button.left
            self.mouse.click(btn, 2 if a.op == "DCLICK" else 1)
        elif a.op == "TYPE":
            self.kb.type(a.args)
        elif a.op == "KEY":
            keys = [_SPECIAL.get(k.strip().lower(), k.strip().lower()) for k in a.args.split("+") if k.strip()]
            for k in keys:
                self.kb.press(k)
            for k in reversed(keys):
                self.kb.release(k)
        elif a.op == "SCROLL":
            try:
                n = int(a.args.split()[0])
            except (ValueError, IndexError):
                n = 3
            self.mouse.scroll(0, -n)
        elif a.op == "WAIT":
            try:
                time.sleep(min(int(a.args.split()[0]), 3000) / 1000)
            except (ValueError, IndexError):
                pass
