"""Record docs/images/demo.gif from the running web UI.

Needs Playwright + Chromium/Chrome and Pillow:
    pip install playwright pillow && python -m playwright install chromium
    plcwright serve &  python scripts/demo_gif.py
"""

import io
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8765/"
OUT = Path(__file__).resolve().parents[1] / "docs" / "images" / "demo.gif"
TASK = (
    "Start the conveyor when START is pressed, stop on STOP or emergency stop. "
    "When the box sensor sees a box, stop the conveyor for 2 seconds, then restart."
)
WIDTH = 1100


def main() -> None:
    frames: list[tuple[Image.Image, int]] = []
    with sync_playwright() as p:
        kw = {}
        for exe in ("/usr/bin/google-chrome", "/usr/bin/chromium"):
            if Path(exe).exists():
                kw["executable_path"] = exe
                break
        browser = p.chromium.launch(**kw)
        page = browser.new_page(viewport={"width": 1440, "height": 860})

        def snap(ms: int) -> None:
            img = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
            img = img.resize((WIDTH, int(img.height * WIDTH / img.width)), Image.LANCZOS)
            frames.append((img, ms))

        page.goto(BASE)
        page.wait_for_selector("#example-chips .chip")
        snap(1200)
        for i in range(0, len(TASK) + 1, 18):
            page.fill("#task", TASK[:i])
            snap(90)
        page.fill("#task", TASK)
        snap(600)
        page.click("#run-btn")
        page.wait_for_selector("#results:not([hidden])")
        page.wait_for_timeout(300)
        snap(2200)
        for y in (350, 700, 1050):
            page.evaluate(f"window.scrollTo({{top: {y}, behavior: 'instant'}})")
            page.wait_for_timeout(150)
            snap(900)
        page.evaluate("window.scrollTo({top: 1400, behavior: 'instant'})")
        page.click(".scn >> text=Emergency stop")
        page.wait_for_timeout(200)
        snap(2000)
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        page.click("#example-chips .chip.danger")
        page.wait_for_selector("#verdict.fail")
        page.wait_for_timeout(300)
        snap(1800)
        page.evaluate("window.scrollTo({top: 560, behavior: 'instant'})")
        page.wait_for_timeout(150)
        snap(2600)
        # the ideas-lab tabs: a proof with a counterexample, then fault injection
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        page.click("#tab-prove")
        page.select_option("#prove-src", "sample:sorter_restart_bug")
        snap(1200)
        page.click("#prove-btn")
        page.wait_for_selector("#prove-out:not([hidden])")
        page.wait_for_timeout(300)
        snap(1500)
        page.evaluate("window.scrollTo({top: 330, behavior: 'instant'})")
        page.wait_for_timeout(150)
        snap(3200)
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        page.click("#tab-chaos")
        page.select_option("#chaos-src", "sample:tank_no_hh")
        page.click("#chaos-btn")
        page.wait_for_selector("#chaos-out:not([hidden])")
        page.wait_for_timeout(300)
        snap(2200)
        page.evaluate("window.scrollTo({top: 560, behavior: 'instant'})")
        page.wait_for_timeout(150)
        snap(3200)
        browser.close()
    imgs = [f.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for f, _ in frames]
    imgs[0].save(OUT, save_all=True, append_images=imgs[1:], duration=[d for _, d in frames], loop=0, optimize=True)
    print(f"saved {OUT} ({OUT.stat().st_size // 1024} KB, {len(imgs)} frames)")


if __name__ == "__main__":
    main()
