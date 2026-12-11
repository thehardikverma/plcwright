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


def test_tabs_follow_the_aria_pattern(page):
    tabs = page.locator("[role=tab]")
    assert tabs.count() == 3 and page.get_attribute("#tab-verify", "aria-selected") == "true"
    assert page.get_attribute("#tab-prove", "tabindex") == "-1"  # roving tabindex
    page.focus("#tab-verify")
    page.keyboard.press("ArrowRight")
    assert page.evaluate("document.activeElement.id") == "tab-prove"
    assert page.get_attribute("#tab-prove", "aria-selected") == "true" and page.is_visible("#panel-prove")
    assert page.is_hidden("#panel-verify") and page.is_hidden("#panel-chaos")
    page.keyboard.press("End")
    assert page.evaluate("document.activeElement.id") == "tab-chaos" and page.is_visible("#panel-chaos")
    page.keyboard.press("ArrowRight")  # wraps around
    assert page.evaluate("document.activeElement.id") == "tab-verify"
    page.keyboard.press("ArrowLeft")
    assert page.evaluate("document.activeElement.id") == "tab-chaos"
    page.keyboard.press("Home")
    assert page.is_visible("#panel-verify")


def test_prove_tab_shows_the_counterexample_on_a_timeline(page):
    page.click("#tab-prove")
    assert page.input_value("#prove-src") == "sample:sorter_restart_bug"  # nothing in the editor yet
    assert page.locator("#prove-src option[value=editor]").is_disabled()
    page.click("#prove-btn")
    page.wait_for_selector("#prove-out:not([hidden])")
    assert "1 rule violated" in page.inner_text("#prove-verdict")
    names = page.locator("#prove-list .scn")
    assert names.count() >= 3
    texts = names.all_inner_texts()
    assert any("PROVED" in t for t in texts) and any("VIOLATED" in t for t in texts)
    # the violated rule is preselected and its input sequence is drawn and listed
    assert page.get_attribute("#prove-list .scn.active", "aria-pressed") == "true"
    assert "VIOLATED" in page.inner_text("#prove-list .scn.active")
    assert page.is_visible("#prove-chart svg")
    assert "rule broken here" in page.inner_text("#prove-detail > .trace tr.bad")
    assert page.locator("#prove-detail > .trace tbody tr").count() == 3
    assert page.get_attribute("#prove-chart svg", "role") == "img"
    page.locator("#sr-status", has_text="1 violated").wait_for(state="attached")
    # keyboard: choose a proved rule, focus stays on the button and the counterexample goes away
    page.focus("#prove-list .scn >> nth=0")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.dataset.i") == "0"
    assert "PROVED" in page.inner_text("#prove-detail h3") and page.locator("#prove-chart").count() == 0
    # a reachability witness is a timeline too
    page.click("#prove-list .scn >> text=can turn ON")
    assert page.is_visible("#prove-chart svg")


def test_prove_tab_uses_the_editor_and_custom_rules(page):
    page.click("#example-chips .chip[data-id=motor_start_stop]")
    page.wait_for_selector("#results:not([hidden])")
    page.click("#tab-prove")
    assert page.input_value("#prove-src") == "editor"
    page.click("#panel-prove details summary")
    page.fill("#prove-specs", "MOTOR must never run while E_STOP is pressed")
    page.fill("#prove-props", "STOP_PB -> NOT MOTOR")
    page.click("#prove-btn")
    page.wait_for_selector("#prove-out:not([hidden])")
    out = page.inner_text("#prove-list")
    assert "your rule" in out and "your plain-English rule" in out


def test_prove_errors_are_reported_not_thrown(page):
    page.click("#tab-prove")
    page.click("#panel-prove details summary")
    page.fill("#prove-props", "THIS IS ((( NOT A PROPERTY")
    page.click("#prove-btn")
    page.wait_for_selector("#toast.error:not([hidden])")
    assert page.is_hidden("#prove-out") and page.is_enabled("#prove-btn")


def test_chaos_tab_shows_faults_findings_and_score(page):
    page.click("#tab-chaos")
    assert page.input_value("#chaos-src") == "sample:tank_no_hh"
    page.click("#chaos-btn")
    page.wait_for_selector("#chaos-out:not([hidden])")
    assert "Safety score" in page.inner_text("#chaos-verdict")
    meter = page.locator("#chaos-verdict [role=meter]")
    assert 0 < int(meter.get_attribute("aria-valuenow")) < 100
    assert page.locator("#chaos-faults-table tbody tr").count() >= 10
    assert "stuck" in page.inner_text("#chaos-faults-table")
    findings = page.inner_text("#chaos-findings")
    assert "ERROR" in findings and "Fix:" in findings and "overflowed" in findings
    page.locator("#sr-status", has_text="Safety score").wait_for(state="attached")
    # a safe program has no findings
    page.select_option("#chaos-src", "example:tank_level")
    page.click("#panel-chaos details summary")
    page.fill("#chaos-faults", "stuck:LEVEL_HIGH=0@30s")
    page.click("#chaos-btn")
    page.locator("#chaos-verdict", has_text="No unsafe behaviour").wait_for()
    assert "100%" in page.inner_text("#chaos-verdict")


def test_theme_follows_the_system_and_the_toggle_overrides_it(browser, base):
    def bg(pg):
        return pg.evaluate("getComputedStyle(document.body).backgroundColor")

    ctx = browser.new_context(color_scheme="dark")
    pg = ctx.new_page()
    pg.goto(base + "#token=" + TOKEN)
    pg.wait_for_selector("#example-chips .chip")
    assert pg.get_attribute("html", "data-theme") is None and "Auto" in pg.inner_text("#theme-btn")
    assert bg(pg) == "rgb(11, 18, 32)"  # follows the system
    pg.click("#theme-btn")  # auto -> light
    assert pg.get_attribute("html", "data-theme") == "light" and bg(pg) == "rgb(243, 245, 249)"
    assert "Light" in pg.get_attribute("#theme-btn", "aria-label") and "dark" in pg.get_attribute(
        "#theme-btn", "aria-label"
    )
    pg.click("#theme-btn")  # light -> dark
    assert pg.get_attribute("html", "data-theme") == "dark" and bg(pg) == "rgb(11, 18, 32)"
    pg.reload()  # the choice is remembered, before first paint
    pg.wait_for_selector("#example-chips .chip")
    assert pg.get_attribute("html", "data-theme") == "dark"
    pg.click("#theme-btn")  # dark -> auto again
    assert (
        pg.get_attribute("html", "data-theme") is None
        and pg.evaluate("localStorage.getItem('plcwright.theme')") is None
    )
    ctx.close()
    ctx = browser.new_context(color_scheme="light")  # explicit light stays light under a light system and vice versa
    pg = ctx.new_page()
    pg.goto(base + "#token=" + TOKEN)
    pg.wait_for_selector("#example-chips .chip")
    assert bg(pg) == "rgb(243, 245, 249)"
    pg.click("#theme-btn")
    pg.click("#theme-btn")
    assert bg(pg) == "rgb(11, 18, 32)"
    ctx.close()


AXE = os.environ.get("AXE_JS", "")


@pytest.mark.skipif(not (AXE and Path(AXE).is_file()), reason="set AXE_JS to axe.min.js to run axe-core")
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_axe_finds_no_serious_violations(browser, base, scheme):
    ctx = browser.new_context(
        viewport={"width": 1400, "height": 900}, bypass_csp=True, color_scheme=scheme
    )  # axe needs script injection
    page = ctx.new_page()
    page.goto(base + "#token=" + TOKEN)
    page.wait_for_selector("#example-chips .chip")
    page.add_script_tag(path=AXE)
    script = "async () => await axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa']}})"
    bad = []

    def scan(state):
        for v in page.evaluate(script)["violations"]:
            if v["impact"] in ("serious", "critical"):
                bad.append((scheme, state, v["id"], [n["target"] for n in v["nodes"]][:3]))

    scan("start")
    page.click("#example-chips .chip >> nth=0")
    page.wait_for_selector("#results:not([hidden])")
    scan("passing result")
    page.click("#example-chips .chip.danger")
    page.wait_for_selector("#verdict.fail")
    page.click("#backup summary")
    page.click("details.adv summary >> nth=0")
    scan("failing result, settings open")
    page.click("#tab-prove")
    scan("prove tab, empty")
    page.click("#panel-prove details summary")
    page.click("#prove-btn")
    page.wait_for_selector("#prove-out:not([hidden])")
    scan("prove tab, counterexample")
    page.click("#prove-list .scn >> nth=0")
    scan("prove tab, proved rule")
    page.click("#tab-chaos")
    scan("chaos tab, empty")
    page.click("#chaos-btn")
    page.wait_for_selector("#chaos-out:not([hidden])")
    scan("chaos tab, results")
    page.click("#theme-btn")
    page.click("#theme-btn")  # auto -> light -> dark (explicit), whatever the system says
    scan("chaos tab, forced dark")
    ctx.close()
    assert not bad, bad
