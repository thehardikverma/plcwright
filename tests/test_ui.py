"""Browser smoke and accessibility tests for the web UI.

Skipped unless Playwright and a Chromium/Chrome are available:
    pip install playwright && python -m playwright install chromium
Accessibility rules use axe-core when ``AXE_JS`` points at ``axe.min.js`` (CI installs it with npm)."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from plcwright.web.server import make_server  # noqa: E402

TOKEN = "ui-test-token"


@pytest.fixture(scope="module")
def base():
    httpd = make_server("127.0.0.1", 0, token=TOKEN, rate_limit=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}/"
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        kw = {}
        for exe in (os.environ.get("CHROME_PATH", ""), "/usr/bin/google-chrome", "/usr/bin/chromium"):
            if exe and Path(exe).exists():
                kw["executable_path"] = exe
                break
        try:
            b = p.chromium.launch(**kw)
        except Exception as e:  # pragma: no cover - no browser installed
            pytest.skip(f"no Chromium available: {e}")
        yield b
        b.close()


@pytest.fixture
def page(browser, base):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900})
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(base + "#token=" + TOKEN)
    pg.wait_for_selector("#example-chips .chip")
    yield pg
    assert not errors, errors
    ctx.close()


def test_token_link_is_consumed_and_example_runs(page):
    assert "token" not in page.url  # removed from the address bar
    page.click("#example-chips .chip >> nth=0")
    page.wait_for_selector("#results:not([hidden])")
    assert page.locator("#verdict .big").inner_text()
    page.wait_for_function("document.querySelector('#sr-status').textContent.includes('scenarios passed')")


def test_missing_token_prompts_and_retries(browser, base):
    ctx = browser.new_context()
    pg = ctx.new_page()
    asked = []

    def answer(dialog):
        asked.append(dialog.message)
        dialog.accept(TOKEN)

    pg.on("dialog", answer)
    pg.goto(base)
    pg.wait_for_selector("#example-chips .chip")
    assert asked and "access token" in asked[0]
    ctx.close()


def test_keyboard_navigation(page):
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.className") == "skip-link"
    page.click("#example-chips .chip >> nth=0")
    page.wait_for_selector(".scn")
    # scenario buttons keep focus and expose their state
    page.focus(".scn >> nth=0")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.dataset.i") == "0"
    assert page.get_attribute(".scn >> nth=0", "aria-pressed") == "true"
    # the code editor indents with Tab, and Esc then Tab leaves it (no keyboard trap)
    page.focus("#code")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") == "code"
    page.keyboard.press("Escape")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") != "code"


def test_finding_line_links_are_buttons(page):
    page.click("#example-chips .chip.danger")
    page.wait_for_selector("#verdict.fail")
    ln = page.locator("#findings button.ln:not([disabled])").first
    ln.focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id") == "code"


AXE = os.environ.get("AXE_JS", "")


@pytest.mark.skipif(not (AXE and Path(AXE).is_file()), reason="set AXE_JS to axe.min.js to run axe-core")
def test_axe_finds_no_serious_violations(browser, base):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900}, bypass_csp=True)  # to inject axe
    page = ctx.new_page()
    page.goto(base + "#token=" + TOKEN)
    page.wait_for_selector("#example-chips .chip")
    page.add_script_tag(path=AXE)
    script = "async () => await axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa']}})"
    bad = []

    def scan(state):
        for v in page.evaluate(script)["violations"]:
            if v["impact"] in ("serious", "critical"):
                bad.append((state, v["id"], [n["target"] for n in v["nodes"]][:3]))

    scan("start")
    page.click("#example-chips .chip >> nth=0")
    page.wait_for_selector("#results:not([hidden])")
    scan("passing result")
    page.click("#example-chips .chip.danger")
    page.wait_for_selector("#verdict.fail")
    page.click("#backup summary")
    page.click("details.adv summary >> nth=0")
    scan("failing result, settings open")
    ctx.close()
    assert not bad, bad
