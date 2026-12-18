"""Independent browser E2E test using Playwright against live backend and frontend."""

import os
import time
import pytest
from playwright.sync_api import sync_playwright

BASE_URL = os.environ.get("EXPRESSER_TEST_WEB", "http://127.0.0.1:5173")
API_URL = os.environ.get("EXPRESSER_TEST_API", "http://127.0.0.1:8000")


def test_browser_e2e_all_workflows():
    # Verify both servers are responsive
    import httpx
    try:
        r_api = httpx.get(f"{API_URL}/api/health", timeout=3)
        assert r_api.status_code == 200, f"API not running: {r_api.status_code}"
    except Exception as e:
        if os.getenv('CI') == 'true':
            raise
        pytest.skip(f"API server not running on {API_URL}: {e}")

    try:
        r_web = httpx.get(BASE_URL, timeout=3, follow_redirects=True)
        assert r_web.status_code == 200, f"Frontend not running: {r_web.status_code}"
    except Exception as e:
        if os.getenv('CI') == 'true':
            raise
        pytest.skip(f"Frontend server not running on {BASE_URL}: {e}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        if password := os.environ.get('EXPRESSER_TEST_PASSWORD'):
            reply = context.request.post(f'{BASE_URL}/auth/login', form={'password': password},
                                         headers={'Origin': BASE_URL}, max_redirects=0)
            assert reply.status == 303
        page = context.new_page()

        console_errors = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        # 1. Overview Page
        page.goto(f"{BASE_URL}/#overview")
        page.wait_for_selector("h1:has-text('Expresser')", timeout=10000)
        assert "Expresser" in page.title() or page.locator("h1:has-text('Expresser')").is_visible()
        assert page.locator("nav.sidebar").is_visible()
        assert page.locator("html").get_attribute("lang") == "en"
        assert page.locator("html").get_attribute("data-theme") == "dark"
        page.locator(".summary-band").wait_for()

        assert page.locator(".top-status").is_visible()
        assert not page.locator(".mode-switch, .mobile-mode, .archive-nav").count()
        assert page.locator(".brand").evaluate("""brand => {
            const center = el => el.getBoundingClientRect().top + el.getBoundingClientRect().height / 2
            return Math.abs(center(brand) - center(document.querySelector('.mast'))) < 1
        }""")

        # 2. Matches Page
        page.click("nav.sidebar button:has-text('Matches')")
        page.wait_for_selector("h2:has-text('Matches')", timeout=10000)
        page.wait_for_selector(".match-card", timeout=10000)
        cards = page.locator(".match-card")
        assert cards.count() > 0

        # Each summary shows pre-match probabilities, including display-only outcomes.
        summary = page.locator(".preview .popular-markets")
        summary.wait_for()
        assert page.locator(".preview .league-rows tbody tr").count() > 2
        assert page.locator('.preview .league-rows tbody tr[data-side="home"]').count() == 1
        assert page.locator('.preview .league-rows tbody tr[data-side="away"]').count() == 1
        assert page.locator(".preview .compact-h2h").count() == 1
        assert summary.locator("dd").count() == 8
        assert all("%" in text for text in summary.locator("dd").all_inner_texts())
        for index, rows in enumerate((6, 8, 11)):
            group = summary.locator("details").nth(index)
            group.locator("summary").press("Enter")
            group.locator("tbody").first.wait_for()
            assert group.locator("tbody tr").count() == rows
        assert "Push" in summary.locator(".handicap-lines").inner_text()
        zero_line = summary.locator(".handicap-lines tbody tr").nth(5)
        assert zero_line.locator("td").nth(1).inner_text() == summary.locator("dd").nth(1).inner_text()
        page.set_viewport_size({"width": 360, "height": 800})
        cards.first.locator(".match-select").click()
        sheet = page.locator("dialog .popular-markets")
        sheet.wait_for()
        sheet.locator("summary").last.click()
        assert sheet.locator(".handicap-lines").is_visible()
        assert sheet.evaluate("el => el.scrollWidth <= el.clientWidth")
        page.locator("dialog button[aria-label='Close']").click()
        page.set_viewport_size({"width": 1280, "height": 800})

        # Favorites use an independent calendar and never reuse ticket picks.
        initial_date = page.locator(".date-title").inner_text()
        page.locator(".favorites-nav").click()
        page.wait_for_selector(".page-favorites")
        with page.expect_response(lambda r: "/api/fixtures?" in r.url and "favorites_only=true" in r.url
                                  and "offset=0" in r.url) as response:
            page.get_by_role("button", name="Next 7 days", exact=True).click()
        assert response.value.ok
        page.locator(".page-favorites .match-card, .page-favorites .empty:not([role])").first.wait_for()
        assert cards.count() == page.locator(".favorite-odds").count()
        for label in page.locator(".favorite-odds").all_inner_texts():
            assert "Win" in label or "Double chance" in label
        threshold = page.locator(".favorite-controls input")
        threshold.fill("65")
        with page.expect_response(lambda r: "favorites_only=true" in r.url and "min_win_percent=65" in r.url) as changed:
            threshold.press("Enter")
        assert changed.value.ok
        expected = changed.value.json()["total_capped"]
        if expected:
            page.locator(".favorite-controls > button").filter(has_text=f"({expected})").wait_for()
            page.locator(".group-head").first.click()
            page.evaluate("Object.defineProperty(navigator, 'clipboard', {value:{writeText: async t => window.copied = t}})")
            page.locator(".favorite-controls > button").click()
            page.wait_for_function("typeof window.copied === 'string'")
            lines = page.evaluate("window.copied").splitlines()
            assert len(lines) == expected + 2 and "65%" in lines[1]
            assert all("%" in line and ("Win" in line or "Double chance" in line) for line in lines[2:])
        page.locator(".matches-nav").click()
        page.wait_for_selector(".page-matches .match-card")
        assert page.locator(".favorite-controls").count() == 0
        assert page.locator(".date-title").inner_text() == initial_date
        assert page.locator(".favorite-odds").count() == 0

        # Click first match "Compare" button to open analysis
        compare_btn = page.locator(".page-matches .match-card button.analyze").first
        compare_btn.wait_for(state="visible", timeout=10000)
        assert compare_btn.get_attribute("aria-label").startswith("Compare teams")
        compare_btn.click()

        # 3. Analysis Page
        page.wait_for_selector("text=Team comparison", timeout=10000)
        assert page.locator(".comparison").is_visible()
        assert page.locator(".analysis .popular-markets").is_visible()
        assert page.locator("text=Previous meetings").is_visible()

        assert page.locator(".comparison .league-rows tbody tr").count() > 2
        assert page.locator('.comparison .league-rows tbody tr[data-side]').count() == 2
        page.locator(".heatmap tbody tr").first.wait_for()
        assert page.locator(".heatmap tbody td").count() == 36
        assert page.locator(".modes tbody tr").count() == 3
        page.locator(".tickets-nav").click()
        page.wait_for_selector(".slip-form")
        assert not page.locator(".builder-tabs, ul.simple-list").count()
        assert page.get_by_label("Maximum win probability, %").input_value() == "92"
        page.locator("#leg-count").fill("20")
        page.get_by_role("button", name="Next 7 days", exact=True).click()
        with page.expect_response("**/api/tickets/generate", timeout=30000) as generation:
            page.get_by_role("button", name="Build accumulator", exact=True).click()
        assert generation.value.ok
        assert generation.value.request.post_data_json["max_probability"] == .92
        result = generation.value.json()
        if result["tickets"]:
            ticket = result["tickets"][0]
            page.wait_for_selector(".slip-leg")
            assert len(ticket["legs"]) == page.locator(".leg-price strong").count()
            assert all(1.15 <= leg["price"] <= 3 and leg["p_full_win"] >= .6 for leg in ticket["legs"])
            assert all(leg["p_full_win"] <= .92 for leg in ticket["legs"])
            assert ticket["total_odds"] > 1
            page.reload()
            page.wait_for_selector(".slip-leg")
            assert len(ticket["legs"]) == page.locator(".slip-leg").count()
            page.get_by_role("button", name="Clear", exact=True).click()
            assert page.locator(".slip-empty").is_visible()
        else:
            page.wait_for_selector(".slip-form [role=alert]")

        page.get_by_label("Require current odds").uncheck()
        with page.expect_response("**/api/tickets/generate", timeout=30000) as unpriced:
            page.get_by_role("button", name="Build accumulator", exact=True).click()
        assert unpriced.value.ok
        payload = unpriced.value.request.post_data_json
        assert payload["min_odds"] is None and payload["max_odds"] is None
        if unpriced.value.json()["tickets"]:
            page.locator(".slip-leg").first.wait_for()
            page.get_by_role("button", name="Clear", exact=True).click()

        # 6. Settings Page
        page.click("nav.sidebar button:has-text('Settings')")
        page.wait_for_selector("h2:has-text('Settings')", timeout=10000)
        page.wait_for_selector("label:has-text('Browser time zone')", timeout=8000)
        assert page.locator("label:has-text('Browser time zone')").is_visible()
        status = page.get_by_role("region", name="Data & model status")
        status.get_by_text("class-poisson-v3", exact=True).wait_for()

        # 7. Model Quality direct route
        page.goto(f"{BASE_URL}/#models")
        page.wait_for_selector("h2:has-text('Model performance')", timeout=10000)
        page.wait_for_selector("text=Historical accumulator simulation", timeout=8000)
        assert page.locator("text=Historical accumulator simulation").is_visible()

        # 8. Mobile Viewport Check (390px iPhone width)
        page.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.5)
        # Check that topbar and main content fit without breaking
        assert page.locator(".topbar").is_visible()
        assert page.locator("main").is_visible()

        for width in (360, 390, 768, 1024, 1440):
            page.set_viewport_size({"width": width, "height": 844})
            assert page.locator("main").evaluate("el => el.scrollWidth <= el.clientWidth")
            assert page.locator("nav.sidebar").evaluate("el => el.scrollWidth <= el.clientWidth")
        # Check console errors
        assert len(console_errors) == 0, f"Console errors observed: {console_errors}"

        browser.close()
