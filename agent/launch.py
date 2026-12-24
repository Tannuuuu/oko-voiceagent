"""Opening the dashboard window (shared by the launcher, the server and the orb)."""
import os
import webbrowser


def open_dashboard(url):
    """Open the dashboard in its own app window (no tabs or address bar), so the browser
    you work in stays a separate window Oko can act on. Falls back to a normal tab."""
    import shutil
    import subprocess
    pf = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    candidates = [shutil.which("msedge"), shutil.which("chrome")]
    candidates += [os.path.join(b, "Microsoft", "Edge", "Application", "msedge.exe") for b in pf if b]
    candidates += [os.path.join(b, "Google", "Chrome", "Application", "chrome.exe") for b in pf if b]
    for exe in candidates:
        if exe and os.path.exists(exe):
            try:
                subprocess.Popen([exe, f"--app={url}", "--window-size=760,1000"])
                return
            except OSError:
                pass
    webbrowser.open(url)
