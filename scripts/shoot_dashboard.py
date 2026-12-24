"""Screenshots the live dashboard while a few commands run (for the README and a visual check).

Needs the agent running in another terminal:  python -m agent --dry-run --no-mic --no-browser
and the demo board open:                         python bench/target_app.py --windowed
"""
import asyncio
import os
import socket
import sys

from playwright.async_api import async_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "http://127.0.0.1:8765"


def board(cmd):
    s = socket.create_connection(("127.0.0.1", 47800))
    s.sendall((cmd + "\n").encode())
    data = s.makefile("r").readline().strip()
    s.close()
    return data


async def main(out_dir):
    async with async_playwright() as p:
        b = await p.chromium.launch(channel="msedge", headless=True)
        for w, h, name in [(1440, 900, "dashboard.png"), (960, 1000, "dashboard-narrow.png")]:
            page = await b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if w == 1440 else 1)
            await page.goto(URL)
            await page.wait_for_timeout(1500)
            if name == "dashboard.png":
                await page.fill("#cmdText", "scroll down")
                await page.press("#cmdText", "Enter")
                await page.wait_for_timeout(800)
                await page.fill("#cmdText", "click the green button")
                await page.press("#cmdText", "Enter")
                await page.wait_for_timeout(6000)
                await page.fill("#cmdText", f"click the {LABEL} button")
                await page.press("#cmdText", "Enter")
                await page.wait_for_timeout(1500)
            await page.screenshot(path=os.path.join(out_dir, name))
            print("saved", name)
        await b.close()


if __name__ == "__main__":
    reply = board("shuffle 4242")          # e.g. "reply ok Apple:red,..."
    LABEL = reply.split("ok ", 1)[1].split(",")[0].split(":")[0]
    out = os.path.join(ROOT, "docs")
    os.makedirs(out, exist_ok=True)
    asyncio.run(main(out))
