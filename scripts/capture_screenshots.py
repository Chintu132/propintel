"""Capture the README screenshots from a running PropIntel server.

    python scripts/capture_screenshots.py http://127.0.0.1:8000

Needs Playwright and a Chromium or Chrome browser. Set PROPINTEL_CHROME to a browser path to use it,
and PROPINTEL_CHARTJS to a local copy of chart.umd.js when the CDN is not reachable.
"""
import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
OFFLINE = {"mode": "unavailable", "answer_markdown": "", "evidence": [], "follow_ups": []}


def shoot(page, name, height=None):
    page.wait_for_timeout(900)
    page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
    page.wait_for_timeout(300)
    page.screenshot(path=str(OUT / name), full_page=height is None, clip=None if height is None else {"x": 0, "y": 0, "width": page.viewport_size["width"], "height": height})


def main(base):
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        options = {"executable_path": os.environ["PROPINTEL_CHROME"], "args": ["--no-sandbox"]} if os.getenv("PROPINTEL_CHROME") else {}
        browser = p.chromium.launch(**options)
        for label, size in (("desktop", {"width": 1440, "height": 900}), ("mobile", {"width": 375, "height": 812})):
            page = browser.new_page(viewport=size)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            if os.getenv("PROPINTEL_CHARTJS"):
                page.route("https://cdn.jsdelivr.net/**", lambda r: r.fulfill(body=Path(os.environ["PROPINTEL_CHARTJS"]).read_text(), content_type="application/javascript"))
            page.route("**/api/ask", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(OFFLINE)))
            tall = label == "desktop"

            page.goto(base)
            page.wait_for_selector("#property-card tbody tr")
            shoot(page, f"dashboard-{label}.png", 1500 if tall else 1700)

            page.goto(f"{base}/#/property/cedar-commons")
            page.wait_for_selector("#prop-queue table")
            page.wait_for_selector("#prop-changed .findings")
            shoot(page, f"property-{label}.png", 1700 if tall else 1900)

            page.goto(f"{base}/#/ask")
            page.click("text=Rank properties by delinquency")
            page.click(".offer .btn")
            page.wait_for_selector(".badge.mode.analysis")
            page.wait_for_selector(".msg.bot canvas")
            shoot(page, f"ask-{label}.png", 1500 if tall else 1800)

            page.goto(f"{base}/#/report")
            page.wait_for_selector("#download-md")
            shoot(page, f"report-{label}.png", 1700 if tall else 1900)
            print(label, "console errors:", errors)
            page.close()
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000")
