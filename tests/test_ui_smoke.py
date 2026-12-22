"""Browser smoke test for the web interface. Skipped when Playwright or a browser is missing."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parent.parent


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def base_url(settings):
    port = _free_port()
    env = {**os.environ, "PROPINTEL_READER_DSN": settings.reader_dsn, "PROPINTEL_WRITER_DSN": settings.writer_dsn}
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(50):
            try:
                urlopen(f"{url}/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.2)
        else:
            pytest.skip("The test server did not start")
        yield url
    finally:
        server.terminate()
        server.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with playwright_sync.sync_playwright() as p:
        attempts = [{}, {"channel": "chrome"}]
        if os.getenv("PROPINTEL_CHROME"):
            attempts.insert(0, {"executable_path": os.environ["PROPINTEL_CHROME"], "args": ["--no-sandbox"]})
        for options in attempts:
            try:
                instance = p.chromium.launch(**options)
                break
            except Exception:
                continue
        else:
            pytest.skip("No Chromium or Chrome browser is available")
        yield instance
        instance.close()


LIVE_ANSWER = {
    "mode": "live",
    "answer_markdown": "**Cedar Commons** lost occupancy.\n\n- Vacant not ready went from 5 to 18\n\n<script>alert(1)</script>",
    "evidence": [{"evidence_id": "ev-test", "function": "trend", "rows": [
        {"month": "2026-03", "occupancy_pct": 94.09}, {"month": "2026-06", "occupancy_pct": 88.71}],
        "definitions": [{"id": "occupancy_pct", "label": "Physical occupancy", "definition": "Occupied over rentable."}]}],
    "chart": {"evidence_id": "ev-test", "type": "line", "x": "month", "y": "occupancy_pct", "title": "Occupancy"},
    "follow_ups": ["How about Lakeshore?"],
    "usage": {"model_calls": 2, "tool_calls": 3, "input_tokens": 100, "output_tokens": 50, "cost_usd": 0.001},
    "message": None, "trace_id": "t-1", "suggestions": [],
}
OFFLINE = {
    "mode": "unavailable", "answer_markdown": "Live AI is off.", "message": "Live AI is off.", "evidence": [], "chart": None,
    "follow_ups": [], "usage": {}, "trace_id": None,
    "suggestions": [{"label": "Properties needing attention", "path": "/api/watchlist"}],
}


@pytest.fixture
def page(browser, base_url):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
    page = context.new_page()
    problems = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    page.problems = problems
    yield page
    context.close()


def test_portfolio_and_property_flow(page, base_url):
    page.goto(base_url)
    page.wait_for_selector(".kpi")
    assert page.locator(".kpi").count() == 7
    page.wait_for_selector("#property-card tbody tr")
    assert page.locator("#property-card tbody tr").count() == 24
    assert page.locator(".site-footer").inner_text().startswith("Designed & Developed by Laxmiprasad Nalgonda")
    page.select_option("select >> nth=0", "2026-03")
    page.wait_for_selector(".page-head p:has-text('Mar 2026')")
    page.click("#property-card button.sort:has-text('Delinquency')")
    page.click("#property-card a:has-text('Cedar Commons')")
    page.wait_for_selector("h1:has-text('Cedar Commons')")
    page.wait_for_selector("#prop-changed table")
    page.select_option("#prop-changed select >> nth=0", "2026-03")
    page.select_option("#prop-changed select >> nth=1", "2026-06")
    page.wait_for_selector("#prop-changed .findings li")
    assert "occupancy" in page.inner_text("#prop-changed").lower()
    page.wait_for_selector("#prop-queue table")
    assert page.problems == []


def test_ask_shows_analysis_and_live_answer(page, base_url):
    answers = [OFFLINE, LIVE_ANSWER]
    page.route("**/api/ask", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(answers.pop(0))))
    page.route("**/api/recorded", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(
        [{**LIVE_ANSWER, "mode": "recorded", "question": "A saved question about Cedar Commons"}])))
    page.goto(f"{base_url}/#/ask")
    page.wait_for_selector("#ask-status:not(:has-text('Checking'))")
    page.click("text=A saved question about Cedar Commons")
    page.wait_for_selector("text=Recorded answer")
    page.click("text=Which properties need attention this month and why?")
    page.wait_for_selector(".badge.mode.warn")
    page.click(".offer .btn")
    page.wait_for_selector(".badge.mode.analysis")
    # Wait for the analysis to finish before reading its text.
    page.wait_for_selector(".msg.bot >> nth=2 >> text=flags across")
    assert "flags across" in page.inner_text(".msg.bot >> nth=2")
    page.fill("#ask-input", "Why did Cedar Commons occupancy drop?")
    page.click("button:has-text('Ask')")
    page.wait_for_selector(".badge.mode.live")
    assert page.locator(".msg.bot >> nth=3 >> script").count() == 0
    page.click(".msg.bot >> nth=3 >> summary:has-text('Evidence')")
    assert "ev-test" in page.inner_text(".msg.bot >> nth=3")
    assert page.locator(".chips.follow button").count() >= 1
    assert page.problems == []


def test_ask_against_the_real_server(page, base_url):
    page.goto(f"{base_url}/#/ask")
    page.wait_for_selector("#ask-status:not(:has-text('Checking'))")
    status = page.inner_text("#ask-status")
    assert status.startswith("Live AI")
    page.fill("#ask-input", "Rank properties by delinquency")
    page.click("button:has-text('Ask')")
    page.wait_for_selector(".msg.bot .badge.mode")
    if "offline" in page.inner_text(".msg.bot").lower() or "allowance" in page.inner_text(".msg.bot").lower() or "limit" in page.inner_text(".msg.bot").lower():
        page.click(".offer .btn >> nth=0")
        page.wait_for_selector(".badge.mode.analysis")
    assert page.problems == []


def test_every_community_tile_exists_in_the_profile(base_url):
    import re
    source = (ROOT / "app" / "static" / "property.js").read_text(encoding="utf-8")
    tiles = re.findall(r'"([a-z0-9_]+)"', re.search(r"const TILES = \[(.*?)\];", source, re.S).group(1))
    assert tiles
    with urlopen(f"{base_url}/api/property/cedar-commons", timeout=10) as response:
        metrics = {row["metric"] for row in json.load(response)["rows"]}
    assert set(tiles) <= metrics, f"missing from the profile: {set(tiles) - metrics}"


def test_community_page_shows_every_tile(page, base_url):
    page.goto(f"{base_url}/#/property/cedar-commons")
    page.wait_for_selector("#prop-all table")
    page.wait_for_selector(".kpi-grid .kpi")
    assert page.locator(".kpi-grid .kpi").count() == 8
    assert "n/a" not in page.inner_text(".kpi-grid")
    assert page.locator(".kpi-label:has-text('Renewal conversion (3-month)')").count() == 1


def test_report_download(page, base_url):
    page.goto(f"{base_url}/#/report")
    page.wait_for_selector("#download-md")
    with page.expect_download() as info:
        page.click("#download-md")
    path = info.value.path()
    text = Path(path).read_text(encoding="utf-8")
    assert text.startswith("# Monthly operations report, Jun 2026")
    assert "## Needs attention" in text
    assert page.problems == []


def test_phone_shows_community_cards(browser, base_url):
    context = browser.new_context(viewport={"width": 375, "height": 812})
    page = context.new_page()
    page.goto(base_url)
    page.wait_for_selector(".prop-card")
    assert page.locator(".prop-card").count() == 24
    assert not page.locator(".property-table").is_visible()
    page.click(".prop-card a:has-text('Harbor Point')")
    page.wait_for_selector("h1:has-text('Harbor Point')")
    context.close()


def test_mobile_has_no_sideways_scroll(browser, base_url):
    context = browser.new_context(viewport={"width": 375, "height": 812})
    page = context.new_page()
    for route in ("", "#/property/harbor-point", "#/ask", "#/report", "#/health"):
        page.goto(f"{base_url}/{route}")
        page.wait_for_selector("h1")
        page.wait_for_timeout(500)
        assert page.evaluate("document.documentElement.scrollWidth") <= 376
    context.close()


def test_triage_page_and_try_box(page, base_url):
    page.goto(f"{base_url}/#/triage")
    page.wait_for_selector("#urgent-card .flag-card")
    page.wait_for_selector("#category-card table")
    page.fill("#try-card textarea", "water is pouring through my ceiling <b>now</b>")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    page.wait_for_selector("#try-card .flag-card.high")
    assert "Safety rule: flooding" in page.inner_text("#try-card")
    assert page.problems == []
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_community_page_and_report_show_actions(page, base_url):
    page.goto(f"{base_url}/#/property/cedar-commons")
    page.wait_for_selector("#prop-actions .action-list li")
    assert "Clear the make-ready backlog" in page.inner_text("#prop-actions .action-list li:first-child")
    page.wait_for_selector("#prop-peers table")
    assert page.locator("#prop-peers tbody tr").count() == 6
    page.goto(f"{base_url}/#/property/aspen-ridge")
    page.wait_for_selector("#prop-actions .ok-banner")
    page.goto(f"{base_url}/#/property/willow-creek-flats")
    page.select_option(".page-head select >> nth=1", "2026-01")
    page.wait_for_function("document.querySelector('#prop-actions')?.innerText.includes('flags above still need a look')")
    page.goto(f"{base_url}/#/report")
    page.wait_for_selector("#report-actions table")
    with page.expect_download() as download:
        page.click("#download-md")
    assert "## Recommended actions" in open(download.value.path(), encoding="utf-8").read()
    assert page.problems == []


def test_propose_and_approve_with_the_keyboard(page, base_url):
    page.goto(f"{base_url}/#/property/cedar-commons")
    page.focus("#prop-actions button:has-text('Propose this action') >> nth=0")
    page.keyboard.press("Enter")
    page.wait_for_selector(".proposal")
    assert "Nothing outside PropIntel changes" in page.inner_text(".proposal")
    page.focus(".proposal button:has-text('Approve')")
    page.keyboard.press("Enter")
    page.wait_for_selector(".proposal .pill:has-text('Approved')")
    assert page.locator(".proposal button").count() == 0
    page.goto(f"{base_url}/#/ask")
    page.wait_for_selector("#my-proposals .proposal")
    page.goto(f"{base_url}/#/health")
    page.wait_for_selector("#eval-card table")
    assert "Not run" in page.inner_text("#eval-card") or "passed with" in page.inner_text("#eval-card")
    assert page.problems == []


def test_screens_that_change_are_never_shown_from_memory(page, base_url):
    """Leave Ask and AI Health and come back without reloading: both must show what happened in between."""
    asked = []
    page.on("request", lambda r: asked.append(r.url.split("/api/")[-1]) if "/api/" in r.url and r.method == "GET" else None)
    page.goto(f"{base_url}/#/ask")
    page.wait_for_selector(".badge.mode")
    page.goto(f"{base_url}/#/health")
    page.wait_for_selector("#eval-card table")
    page.goto(f"{base_url}/#/property/cedar-commons")
    page.click("#prop-actions button:has-text('Propose this action') >> nth=0")
    page.wait_for_selector(".proposal")
    page.goto(f"{base_url}/#/ask")
    page.wait_for_selector("#my-proposals .pill:has-text('Waiting for a decision')")
    page.click("#my-proposals button:has-text('Approve')")
    page.wait_for_selector("#my-proposals .pill:has-text('Approved')")
    page.goto(f"{base_url}/#/health")
    page.wait_for_selector("#eval-card table")
    page.goto(f"{base_url}/#/ask")
    page.wait_for_selector("#my-proposals .pill:has-text('Approved')")
    assert page.locator("#my-proposals button").count() == 0
    assert asked.count("ai-health") == 2 and asked.count("ask/status") == asked.count("proposals") == 3
    assert page.problems == []
