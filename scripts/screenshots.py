"""Capture README screenshots of the web UI (needs `pip install playwright`
and a Chromium/Chrome). Usage: python scripts/screenshots.py [base_url]"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8765/"
OUT = Path(__file__).resolve().parents[1] / "docs" / "images"
TASK = (
    "Start the conveyor when START is pressed, stop on STOP or emergency stop. When the box sensor sees a box, "
    "stop the conveyor for 2 seconds, then restart."
)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        kw = {}
        for exe in ("/usr/bin/google-chrome", "/usr/bin/chromium"):
            if Path(exe).exists():
                kw["executable_path"] = exe
                break
        browser = p.chromium.launch(**kw)
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page.goto(BASE)
        page.wait_for_selector("#example-chips .chip")
        page.screenshot(path=str(OUT / "ui-start.png"))
        page.fill("#task", TASK)
        page.click("#run-btn")
        page.wait_for_selector("#results:not([hidden])")
        page.wait_for_timeout(400)
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=str(OUT / "ui-result.png"), full_page=True)
        page.click(".scn >> text=Pause 2 s for each box")
        page.wait_for_timeout(300)
        page.locator(".sim").screenshot(path=str(OUT / "ui-simulation.png"))
        page.click("#example-chips .chip.danger")
        page.wait_for_selector("#verdict.fail")
        page.wait_for_timeout(400)
        page.evaluate("window.scrollTo(0, 0)")
        page.screenshot(path=str(OUT / "ui-unsafe.png"), full_page=True)
        for ex, name in (
            ("tank_level", "ui-tank.png"),
            ("traffic_light", "ui-traffic.png"),
            ("star_delta", "ui-star-delta.png"),
        ):
            page.click(f'#example-chips .chip[data-id="{ex}"]')
            page.wait_for_timeout(1500)
            page.wait_for_selector("#busy[hidden]", state="attached")
            page.locator(".sim").screenshot(path=str(OUT / name))
        # Bring-your-own-key panel (fake key, nothing is sent)
        page.evaluate("window.scrollTo(0, 0)")
        page.select_option("#provider", "groq")
        page.fill("#api-key", "gsk_example_not_a_real_key_1234")
        page.wait_for_timeout(200)
        assert page.evaluate("sessionStorage.length") == 0, "key must not be persisted unless opted in"
        page.locator("#provider-card").screenshot(path=str(OUT / "ui-provider.png"))
        browser.close()
    print("saved to", OUT)


if __name__ == "__main__":
    main()
