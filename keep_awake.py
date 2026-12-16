"""Visit the dashboard in a real browser so Streamlit Community Cloud counts it as traffic.

Community Cloud puts an app to sleep after 12 hours without a visitor; commits from the
data workflow do not count. This opens the app, presses the wake-up button if it is
asleep, and waits until the dashboard itself has loaded. Usage:

    APP_URL=https://example.streamlit.app python keep_awake.py
"""

import os
import re
import sys

from playwright.sync_api import sync_playwright

WAKE_BUTTON = re.compile(r"get this app back up|restart this space", re.I)


def app_loaded(page) -> bool:
    """The dashboard may run inside an iframe (Streamlit Cloud) or be the page itself
    (Hugging Face); it has loaded once Streamlit's app root appears in any frame."""
    return any(f.locator('[data-testid="stApp"]').count() for f in page.frames)


def main() -> int:
    """APP_URL may list several addresses separated by commas (each copy of the dashboard)."""
    urls = [u.strip() for u in (os.environ.get("APP_URL") or " ".join(sys.argv[1:])).replace(" ", ",").split(",") if u.strip()]
    if not urls:
        print("Set APP_URL to the dashboard's address.")
        return 2
    return max(visit(u) for u in urls)


def visit(url: str) -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(8_000)
        was_asleep = False
        wake = page.get_by_role("button", name=WAKE_BUTTON)
        if wake.count():
            was_asleep = True
            print("The app was asleep; pressing the wake-up button.")
            wake.first.click()
        loaded = False
        for _ in range(60):                       # up to 5 minutes; waking takes 1 to 3
            if app_loaded(page):
                loaded = True
                break
            if page.get_by_role("button", name=WAKE_BUTTON).count():
                page.get_by_role("button", name=WAKE_BUTTON).first.click()
            page.wait_for_timeout(5_000)
        if loaded:
            page.wait_for_timeout(15_000)          # stay connected long enough to count as a visit
        browser.close()

    if loaded:
        msg = f"{url} {'was asleep and is awake again' if was_asleep else 'is awake'}."
    else:
        msg = f"{url} did not finish loading within 5 minutes."
    print(msg)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(msg + "\n")
    return 0 if loaded else 1


if __name__ == "__main__":
    sys.exit(main())
