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
    (r"^(?:please )?select all\.?$", lambda m, t: [Action("KEY", "ctrl+a")]),
    (r"^(?:please )?save(?: it| this| the file)?\.?$", lambda m, t: [Action("KEY", "ctrl+s")]),
    (r"^(?:please )?(?:minimi[sz]e)(?: the| this)?(?: window)?\.?$", lambda m, t: [Action("KEY", "win+down")]),
]
_COMPILED = [(re.compile(p, re.I), f) for p, f in _RULES]


TARGET = None   # callable -> (window title, window class) of the app Oko acts on; set by the app
_BROWSERS = {"Chrome_WidgetWin_1", "MozillaWindowClass"}


def _close_active_tab(t):
    """'close youtube' while the browser's active tab is YouTube: ctrl+w, no model needed."""
    m = re.match(r"^(?:please )?close (?:the )?(.+?)(?: tab| page)?\.?$", t)
    if not m or not TARGET:
        return None
    try:
        title, cls = TARGET()
    except Exception:
        return None
    name = m.group(1).strip()
    page = title.rsplit(" - ", 1)[0].lower() if " - " in title else title.lower()
    if cls in _BROWSERS and len(name) >= 3 and name in page:
        return [Action("KEY", "ctrl+w")]
    return None


SITES = {
    "youtube": "youtube.com", "gmail": "mail.google.com", "google": "google.com", "github": "github.com",
    "linkedin": "linkedin.com", "twitter": "x.com", "netflix": "netflix.com", "amazon": "amazon.in",
    "chatgpt": "chatgpt.com", "claude": "claude.ai", "wikipedia": "wikipedia.org", "reddit": "reddit.com",
    "instagram": "instagram.com", "facebook": "facebook.com", "whatsapp": "web.whatsapp.com",
    "google maps": "maps.google.com", "maps": "maps.google.com", "google drive": "drive.google.com",
    "drive": "drive.google.com", "google docs": "docs.google.com", "calendar": "calendar.google.com",
    "spotify": "open.spotify.com", "stack overflow": "stackoverflow.com", "notion": "notion.so",
}
_P = r"^(?:please |can you |could you )?"


def _target():
    try:
        return TARGET() if TARGET else ("", "")
    except Exception:
        return ("", "")


def _browser_rules(t, orig):
    """Commands that only make sense in a browser; None when the target app isn't one."""
    title, cls = _target()
    if cls not in _BROWSERS:
        return None
    go = lambda url: [Action("KEY", "ctrl+l"), Action("TYPE", url), Action("KEY", "enter")]
    m = re.match(_P + r"(?:go to|open|visit|take me to|launch)(?: the)? (.+?)(?: website| site| page)?\.?$", t)
    if m:
        name = m.group(1).strip()
        if name in SITES:
            return go(SITES[name])
        if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?", name.replace(" dot ", ".")):
            return go(name.replace(" dot ", "."))
    m = re.match(_P + r"search (?:youtube|on youtube) for (.+?)\.?$", t) or re.match(_P + r"search for (.+?) on youtube\.?$", t)
    if m:
        return go("youtube.com/results?search_query=" + m.group(1).strip().replace(" ", "+"))
    m = re.match(_P + r"(?:search|google|look up)(?: google)?(?: for)? (.+?)(?: on google)?\.?$", orig.strip(), re.I)
    if m:
        return go(m.group(1).strip())
    simple = {
        r"(?:refresh|reload)(?: the| this)?(?: page)?": "f5",
        r"go forward": "alt+right",
        r"(?:go to the )?next tab|switch to the next tab": "ctrl+tab",
        r"(?:go to the )?previous tab|last tab": "ctrl+shift+tab",
        r"(?:reopen|restore)(?: the)?(?: last)?(?: closed)? tab": "ctrl+shift+t",
        r"zoom in": "ctrl+=", r"zoom out": "ctrl+-", r"reset zoom": "ctrl+0",
        r"scroll to the top|go to the top|top of the page": "home",
        r"scroll to the bottom|go to the bottom|bottom of the page": "end",
    }
    for rx, key in simple.items():
        if re.fullmatch(_P + r"(?:" + rx + r")\.?", t):
            return [Action("KEY", key)]
    if "youtube" in title.lower():           # YouTube's own keys
        yt = {
            r"(?:pause|play|resume|stop)(?: the)?(?: video| it| this)?": "k",
            r"(?:mute|unmute)(?: the)?(?: video| it| sound)?": "m",
            r"(?:go |make it )?full ?screen|exit full ?screen": "f",
            r"(?:skip|go|jump|fast forward)(?: ahead| forward)?(?: 10| ten)?(?: seconds)?": "l",
            r"(?:go |skip |jump )?back(?:wards)? (?:10|ten) seconds|rewind": "j",
            r"(?:next|play the next) video": "shift+n",
        }
        for rx, key in yt.items():
            if re.fullmatch(_P + r"(?:" + rx + r")\.?", t):
                return [Action("KEY", key)]
    return None


def match(text: str) -> list[Action] | None:
    t = text.strip().lower().rstrip(".!?")
    hit = _close_active_tab(t) or _browser_rules(t, text.strip().rstrip(".!?"))
    if hit:
        return hit
    for rx, f in _COMPILED:
        m = rx.match(t)
        if m:
            if rx.pattern.startswith("^(?:please )?type"):
                m = rx.match(text.strip())  # keep original casing for typed text
            return f(m, t)
    return None
