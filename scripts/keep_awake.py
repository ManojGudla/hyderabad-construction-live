"""Keeps the live app awake on Streamlit Community Cloud.

Streamlit Community Cloud puts a free app to sleep after 12 hours with no visitors, and the next visitor sees
"This app has gone to sleep" and a wake-up button. A plain web request does not count as a visit (it only gets the
page's empty shell), so this opens the app in a real headless browser, presses "Yes, get this app back up!" if the
app is already asleep, and waits until the app itself has loaded.

.github/workflows/keep-awake.yml runs it every 4 hours. To run it by hand:
    pip install playwright && python -m playwright install chromium
    python scripts/keep_awake.py
"""

from __future__ import annotations

import os
import sys

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

APP_URL = os.environ.get("APP_URL", "https://hyderabad-construction-live.streamlit.app/")
APP_TITLE = os.environ.get("APP_TITLE", "Hyderabad Construction Live")  # in the browser tab once the app is up
WAKE_BUTTON = "Yes, get this app back up!"


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(APP_URL, wait_until="domcontentloaded", timeout=120_000)

        woke = False
        for _ in range(12):  # the sleep page or the app shows within a few seconds
            if APP_TITLE in page.title():
                break
            wake = page.get_by_role("button", name=WAKE_BUTTON)
            if wake.count():
                print("The app was asleep. Pressing the wake-up button.")
                wake.first.click()
                woke = True
                break
            page.wait_for_timeout(2_500)

        try:  # waking takes about half a minute; a cold start after a code change can take a few minutes
            page.wait_for_function("t => document.title.includes(t)", arg=APP_TITLE, timeout=300_000)
        except PlaywrightTimeout:
            print(f"The app did not load within 5 minutes. Page title: {page.title()!r}")
            browser.close()
            return 1

        page.wait_for_timeout(20_000)  # stay a little, like a visitor, so the visit counts
        print("The app " + ("was woken up and " if woke else "") + f"is up: {page.title()!r}")
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
