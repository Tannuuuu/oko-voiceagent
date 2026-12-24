"""Oko works in Google Chrome. This finds the Chrome window you last used and brings it to the
front before a command runs, so commands given from the orb or the dashboard always land in Chrome.

When you click a chip or type in the dashboard, the browser has focus, so keys and scrolling
would land in the dashboard itself. A background thread notes the last foreground window
that is not the dashboard or a console; before a command runs, Oko brings it back to the front.
"""
import ctypes
import threading
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
SKIP_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "Shell_TrayWnd",
                "Progman", "WorkerW", "Windows.UI.Core.CoreWindow"}
DASHBOARD_MARK = "Oko · say it"
ORB_MARK = "Oko orb"


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _cls(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def is_dashboard(hwnd):
    return DASHBOARD_MARK in _title(hwnd)


def is_chrome(hwnd):
    """A normal Google Chrome browser window (not Edge, not the dashboard's app window)."""
    return (_cls(hwnd) == "Chrome_WidgetWin_1" and _title(hwnd).endswith("Google Chrome")
            and DASHBOARD_MARK not in _title(hwnd))


def find_chrome():
    """The front-most visible Chrome window, or None."""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _):
        if user32.IsWindowVisible(h) and is_chrome(h):
            found.append(h)
            return False                       # EnumWindows goes front to back: the first is on top
        return True
    user32.EnumWindows(cb, 0)
    return found[0] if found else None


class FocusTracker:
    def __init__(self, poll_s=0.2, chrome_only=True):
        self.chrome_only = chrome_only
        self.poll_s = poll_s
        self.target = None          # hwnd of the last real app
        self.target_title = ""
        self.history = []           # recent (hwnd, title) targets, newest last
        self.dash = set()           # windows that have shown the dashboard: never a target

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="focus").start()
        return self

    def _run(self):
        while True:
            h = user32.GetForegroundWindow()
            t = _title(h) if h else ""
            if DASHBOARD_MARK in t and h not in self.dash:
                self.dash.add(h)          # e.g. picked up while the page was still loading: drop it
                self.history = [x for x in self.history if x[0] != h]
                self._settle()
            elif self.chrome_only:
                if h and h not in self.dash and is_chrome(h) and (h != self.target or t != self.target_title):
                    self.history = [x for x in self.history if x[0] != h][-7:] + [(h, t)]
                    self._settle()
            elif h and t and h not in self.dash and ORB_MARK not in t and _cls(h) not in SKIP_CLASSES and _cls(h) != "#32768":
                if h != self.target or t != self.target_title:
                    self.history = [x for x in self.history if x[0] != h][-7:] + [(h, t)]
                    self._settle()
            time.sleep(self.poll_s)

    def _settle(self):
        live = [x for x in self.history if user32.IsWindow(x[0])]
        self.history = live
        self.target, self.target_title = live[-1] if live else (None, "")

    def ensure_target(self):
        """Chrome mode: the remembered Chrome window, else any open one. Returns False if Chrome isn't open."""
        if not self.chrome_only:
            return True
        if self.target and user32.IsWindow(self.target) and is_chrome(self.target):
            self.target_title = _title(self.target)
            return True
        h = find_chrome()
        if not h:
            self.target, self.target_title = None, ""
            return False
        self.history = [x for x in self.history if x[0] != h][-7:] + [(h, _title(h))]
        self._settle()
        return True

    def target_info(self):
        """(title, class) of the window Oko acts on."""
        return (self.target_title, _cls(self.target)) if self.target else ("", "")

    def label(self):
        if self.chrome_only:
            return "Google Chrome" if self.target else "Chrome not open"
        t = self.target_title
        return (t.rsplit(" - ", 1)[-1] if " - " in t else t)[:40]

    def rect_center(self):
        if not self.target:
            return None
        r = wintypes.RECT()
        if not user32.GetWindowRect(self.target, ctypes.byref(r)):
            return None
        return ((r.left + r.right) // 2, (r.top + r.bottom) // 2)

    def restore(self):
        """Bring the target to the front: in Chrome mode whenever Chrome isn't in front, otherwise only
        when the dashboard is. Returns True if it switched."""
        fg = user32.GetForegroundWindow()
        if not self.target or self.target == fg or not user32.IsWindow(self.target):
            return False
        if not self.chrome_only and not is_dashboard(fg):
            return False
        if user32.IsIconic(self.target):
            user32.ShowWindow(self.target, 9)                  # SW_RESTORE
        # Windows only lets the foreground app hand focus away. Joining its input thread for a
        # moment gives us that right, without pressing any key (an Alt tap opens menus).
        k32 = ctypes.windll.kernel32
        fg_thread = user32.GetWindowThreadProcessId(fg, None)
        me = k32.GetCurrentThreadId()
        attached = fg_thread != me and user32.AttachThreadInput(me, fg_thread, True)
        try:
            user32.BringWindowToTop(self.target)
            user32.SetForegroundWindow(self.target)
        finally:
            if attached:
                user32.AttachThreadInput(me, fg_thread, False)
        for _ in range(25):                                    # wait until Windows has switched
            if user32.GetForegroundWindow() == self.target:
                time.sleep(0.12)                               # and the window is ready for keys
                return True
            time.sleep(0.02)
        return user32.GetForegroundWindow() == self.target
