"""Exercise the compiled demo using a static server with the Pages response headers."""

import json
import os
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.fixture
def demo_url():
    output = os.getenv("EXPRESSER_TEST_DEMO_DIST")
    if not output:
        pytest.skip("Set EXPRESSER_TEST_DEMO_DIST to the compiled demo directory")
    dist = Path(output).resolve()
    headers = (dist / "_headers").read_text().splitlines()[1:]
    assert any("connect-src 'none'" in line for line in headers)
    assert {entry.name for entry in dist.iterdir()} == {"index.html", "_headers", "assets", "mark.svg", "licenses"}
    assert all(
        asset.suffix in {".js", ".css", ".svg", ".woff2"}
        for asset in (dist / "assets").iterdir()
    )
    assert all(
        path.is_file() and path.suffix == ".txt"
        for path in (dist / "licenses").iterdir()
    )

    class Handler(SimpleHTTPRequestHandler):
        def end_headers(self):
            for line in headers:
                key, _, value = line.strip().partition(":")
                self.send_header(key, value.strip())
            super().end_headers()

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=dist)) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


def test_demo_without_backend(demo_url):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id="UTC")
        unexpected, errors = [], []

        def check_request(route):
            url = urlsplit(route.request.url)
            if url.netloc != urlsplit(demo_url).netloc or not (
                url.path in ("/", "/index.html", "/mark.svg") or url.path.startswith("/assets/")
            ):
                unexpected.append(route.request.url)
                route.abort()
            else:
                route.continue_()

        context.route("**/*", check_request)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
        page.clock.set_fixed_time(datetime(2037, 8, 20, 23, 45, tzinfo=timezone.utc))
        page.goto(demo_url)
        nav = page.get_by_role("navigation", name="Main navigation")
        cards = page.locator(".match-card")
        expect(page.get_by_text("Demo Mode", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
        expect(page.locator(".summary-band")).to_contain_text("Example log loss")
        expect(page.get_by_role("button", name="Refresh data")).to_have_count(0)
        expect(cards.first).to_be_visible()

        nav.get_by_role("button", name="Matches", exact=True).click()
        expect(cards).to_have_count(10)
        page.get_by_role("button", name="Finished", exact=True).click()
        expect(cards).to_have_count(10)
        page.get_by_role("button", name="All", exact=True).click()
        page.get_by_role("button", name="Next day").click()
        expect(cards).to_have_count(10)
        page.get_by_role("button", name="Upcoming", exact=True).click()
        expect(cards).to_have_count(10)
        page.get_by_label("Competition catalog").select_option(label="German First Division")
        expect(cards).to_have_count(2)
        page.get_by_role("searchbox", name="Search", exact=True).fill("missing club")
        expect(cards).to_have_count(0)
        page.get_by_role("searchbox", name="Search", exact=True).fill("german")
        page.get_by_label("Sort", exact=True).select_option("probability")
        expect(cards).to_have_count(2)
        expect(page.get_by_role("heading", name="Match overview")).to_be_visible()
        expect(page.get_by_role("region", name="Market probabilities")).to_be_visible()
        standings = page.get_by_role("table", name="Competition standings")
        expect(standings.locator("tbody tr")).to_have_count(6)
        expect(standings.locator('tbody tr[data-side="home"]')).to_have_count(1)
        expect(standings.locator('tbody tr[data-side="away"]')).to_have_count(1)
        page.get_by_role("button", name="Match analysis", exact=True).click()
        expect(page.get_by_role("heading", name="Match analysis")).to_be_visible()
        for tab, heading in (
            ("Team form", "Team comparison"), ("Statistics", "Last 10 matches"),
            ("Head-to-head", "Previous meetings"), ("Model", "Score probabilities"), ("Sources", "Match details"),
        ):
            page.get_by_role("button", name=tab, exact=True).click()
            expect(page.get_by_role("heading", name=heading)).to_be_visible()
        expect(page.get_by_text("Provider Synthetic demo data")).to_be_visible()

        nav.get_by_role("button", name="Strong Favorites").click()
        page.get_by_role("button", name="Next 7 days", exact=True).click()
        expect(cards.first).to_be_visible()
        page.get_by_role("button", name="Double chance ≥ 90%", exact=True).click()
        expect(cards.first.locator(".favorite-odds")).to_contain_text("Double chance")
        page.locator(".favorite-controls input").fill("65")
        page.locator(".favorite-controls input").press("Enter")
        expect(page.get_by_role("button", name="Win ≥ 65%", exact=True)).to_be_visible()

        nav.get_by_role("button", name="Accumulator").click()
        page.get_by_role("button", name="Build accumulator", exact=True).click()
        expect(page.locator(".slip-leg")).to_have_count(5)
        page.reload()
        expect(page.locator(".slip-leg")).to_have_count(5)
        page.locator(".slip-leg").first.click()
        expect(page.get_by_role("heading", name="Match analysis")).to_be_visible()
        page.get_by_role("button", name="Back to accumulator").click()
        page.get_by_role("button", name="Saved predictions").click()
        expect(page.locator(".archive-row").first).to_be_visible()
        page.get_by_role("button", name="Saved accumulators").click()
        page.locator(".archive-row summary").first.click()
        with page.expect_download() as downloaded:
            page.get_by_role("button", name="Export JSON").click()
        assert json.loads(downloaded.value.path().read_text())["data_source"] == "Synthetic demo data"
        with page.expect_download() as downloaded:
            page.get_by_role("button", name="Export CSV").click()
        assert "Synthetic demo data" in downloaded.value.path().read_text()
        page.get_by_role("button", name="Back to builder").click()
        page.get_by_role("button", name="Advanced filters and presets").click()
        page.get_by_label("Min. matches", exact=True).fill("2")
        page.get_by_label("Max. matches", exact=True).fill("2")
        page.get_by_text("Filter presets", exact=False).click()
        page.get_by_label("Preset name").fill("Two sample matches")
        page.get_by_role("button", name="Save preset").click()
        page.get_by_role("button", name="Build accumulator", exact=True).click()
        expect(page.locator(".slip-leg")).to_have_count(2)
        page.reload()
        expect(page.locator(".slip-leg")).to_have_count(2)
        page.get_by_text("Filter presets", exact=False).click()
        expect(page.get_by_role("button", name="Two sample matches", exact=True)).to_be_visible()

        nav.get_by_role("button", name="Performance").click()
        expect(page.get_by_text("Synthetic example · Illustrative metrics")).to_be_visible()
        page.get_by_role("button", name="Competition", exact=True).click()
        expect(page.get_by_role("region", name="Competition results")).to_contain_text("European Champions Cup")
        expect(page.get_by_role("button", name="Calibrate and evaluate")).to_have_count(0)

        page.get_by_label("Theme Dark").click()
        page.get_by_role("button", name="Light", exact=True).click()
        expect(page.locator("html")).to_have_attribute("data-theme", "light")
        page.reload()
        expect(page.locator("html")).to_have_attribute("data-theme", "light")
        nav.get_by_role("button", name="Settings").click()
        if os.getenv("EXPRESSER_TEST_DEMO_DIST"):
            expect(page.get_by_role("region", name="Data & model status")).to_contain_text("Illustrative probabilities")
        page.get_by_label("Browser time zone or chosen region").fill("Asia/Baku")
        page.get_by_role("button", name="Save", exact=True).click()
        expect(page.get_by_text("Settings saved")).to_be_visible()
        page.reload()
        expect(page.get_by_label("Browser time zone or chosen region")).to_have_value("Asia/Baku")

        page.set_viewport_size({"width": 360, "height": 800})
        nav.get_by_role("button", name="Matches", exact=True).click()
        page.get_by_role("button", name="Filters", exact=True).click()
        filters = page.get_by_role("dialog")
        filters.get_by_role("button", name="Reset", exact=True).first.click()
        filters.get_by_role("button", name="Show matches").click()
        page.locator(".date-title").click()
        dates = page.get_by_role("dialog")
        dates.get_by_label("From", exact=True).fill("2045-04-12")
        dates.get_by_role("button", name="Apply").click()
        expect(cards.first).to_be_visible()
        cards.first.locator(".match-select").click()
        expect(page.get_by_role("dialog").get_by_role("region", name="Market probabilities")).to_be_visible()
        expect(page.get_by_role("dialog").get_by_role("table", name="Competition standings").locator("tbody tr")).to_have_count(6)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
        page.get_by_label("Theme Light").click()
        page.get_by_role("button", name="Dark", exact=True).click()
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")

        assert not unexpected, unexpected
        assert not errors, errors
