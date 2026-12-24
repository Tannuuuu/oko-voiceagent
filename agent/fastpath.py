"""Instructions that need no eyes skip the model entirely.

"scroll down", "press enter", "type hello world", "go back" do not depend on
what is on screen, so sending a screenshot to a model for them is pure latency.
Anything that is not an exact match here goes to the model.
"""
import re

from .actions import Action

_RULES = [
    (r"^(?:please )?scroll (down|up)(?: a lot| more)?\.?$",
     lambda m, t: [Action("SCROLL", str((10 if "lot" in t else 5) * (1 if m.group(1) == "down" else -1)))]),
    (r"^(?:please )?(?:press|hit) (enter|escape|esc|tab|space|backspace|delete)\.?$",
     lambda m, t: [Action("KEY", m.group(1))]),
    (r"^(?:please )?type (.+?)\.?$", lambda m, t: [Action("TYPE", m.group(1))]),
    (r"^(?:please )?(?:go )?back\.?$", lambda m, t: [Action("KEY", "alt+left")]),
    (r"^(?:please )?(?:copy)(?: that| it)?\.?$", lambda m, t: [Action("KEY", "ctrl+c")]),
    (r"^(?:please )?(?:paste)(?: that| it)?\.?$", lambda m, t: [Action("KEY", "ctrl+v")]),
    (r"^(?:please )?(?:undo)(?: that| it)?\.?$", lambda m, t: [Action("KEY", "ctrl+z")]),
    (r"^(?:please )?(?:new tab|open a new tab)\.?$", lambda m, t: [Action("KEY", "ctrl+t")]),
    (r"^(?:please )?(?:close (?:this|the) tab)\.?$", lambda m, t: [Action("KEY", "ctrl+w")]),
    (r"^(?:please )?(?:switch (?:the )?window|alt tab)\.?$", lambda m, t: [Action("KEY", "alt+tab")]),
]
_COMPILED = [(re.compile(p, re.I), f) for p, f in _RULES]


def match(text: str) -> list[Action] | None:
    t = text.strip().lower()
    for rx, f in _COMPILED:
        m = rx.match(t)
        if m:
            if rx.pattern.startswith("^(?:please )?type"):
                m = rx.match(text.strip())  # keep original casing for typed text
            return f(m, t)
    return None
