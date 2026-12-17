"""
Keeps the online dashboard from going to sleep. Streamlit Community Cloud puts an app to sleep after 12 hours
without visitors, and the next visitor then sees a "wake it up" page instead of the dashboard.
Run every hour by .github/workflows/keep-awake.yml: it opens the page in a headless browser, and if the sleep
page shows, clicks its wake button and waits until the dashboard has loaded.

Exit 0: the dashboard was seen (it was awake, or it was woken). Exit 1: it wasn't, which fails the run so GitHub
emails the owner. That covers an app error, a page we don't recognise, and a challenge page ("are you human?"),
which this script never tries to get past.

Delete it, with the workflow, when the dashboard moves to our own server (~Feb 2027, docs/adr/0002).
"""

import sys
import time

APP_URL = "https://hamburg-arrival-risk.streamlit.app/"

# Text only the loaded dashboard shows: its headline (risk.headline_sentence) or one of the two titles app.py
# shows when there is nothing to count. tests/test_keep_awake.py checks every one of them is recognised.
AWAKE_MARKERS = ("still on their way", "still on its way", "No ship data yet", "No ships bound for Hamburg")
WAKE_BUTTON = "Yes, get this app back up!"      # the button on Streamlit's sleep page

AWAKE, ASLEEP, UNKNOWN = "awake", "asleep", "unknown"

LOAD_WAIT_S = 90        # how long to wait for either page to show after opening the URL
WAKE_WAIT_S = 180       # how long a woken app may take to start
POLL_S = 5
OPEN_TIMEOUT_MS = 60_000        # Playwright counts in milliseconds
FRAME_READ_TIMEOUT_MS = 2_000


def page_state(frame_texts: list[str]) -> str:
    """AWAKE if any frame shows the dashboard, else ASLEEP if one shows the wake button, else UNKNOWN."""
    if any(marker in text for text in frame_texts for marker in AWAKE_MARKERS):
        return AWAKE
    if any(WAKE_BUTTON in text for text in frame_texts):
        return ASLEEP
    return UNKNOWN


def _frame_texts(page) -> list[str]:
    """The visible text of the page and of every frame in it (the dashboard runs in an iframe)."""
    texts = []
    for frame in page.frames:
        try:
            texts.append(frame.locator("body").inner_text(timeout=FRAME_READ_TIMEOUT_MS))
        except Exception:       # a frame can reload or vanish while it is read; the next poll reads it again.
            # Anything else caught here only makes the state UNKNOWN, which fails the run: it can't fake "awake".
            pass
    return texts


def _wait_for(page, wanted: set[str], seconds: int) -> str:
    """Read the page every POLL_S seconds until its state is one of `wanted` or time runs out; returns the last state."""
    deadline = time.monotonic() + seconds
    while True:
        state = page_state(_frame_texts(page))
        if state in wanted or time.monotonic() >= deadline:
            return state
        page.wait_for_timeout(POLL_S * 1_000)


def _click_wake_button(page) -> bool:
    """Click the wake button in whichever frame has it; False if none does."""
    for frame in page.frames:
        button = frame.get_by_role("button", name=WAKE_BUTTON)
        if button.count():
            button.first.click()
            return True
    return False


def visit() -> tuple[int, str]:
    """Open the dashboard, wake it if it sleeps; returns the exit code and the result to log."""
    # Imported here so the tests can import page_state without Playwright, which only the workflow installs.
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(APP_URL, wait_until="domcontentloaded", timeout=OPEN_TIMEOUT_MS)

        state = _wait_for(page, {AWAKE, ASLEEP}, LOAD_WAIT_S)
        if state == AWAKE:
            return 0, "awake (the dashboard loaded; nothing to do)"
        if state == UNKNOWN:
            return 1, f"unknown (neither the dashboard nor the sleep page showed within {LOAD_WAIT_S} s)"

        print("Sleep page found; clicking the wake button")
        if not _click_wake_button(page):
            return 1, "unknown (the sleep page showed, but its wake button could not be found)"
        if _wait_for(page, {AWAKE}, WAKE_WAIT_S) == AWAKE:
            return 0, "woke it (the dashboard loaded after the wake click)"
        return 1, f"unknown (clicked the wake button, but the dashboard didn't load within {WAKE_WAIT_S} s)"


def main() -> int:
    try:
        code, result = visit()
    except Exception as error:      # browser failed to start, page didn't open, click timed out, ...
        code, result = 1, f"unknown ({type(error).__name__}: {error})"
    print(f"Result: {result}")      # always the last line, so runs can be counted by result
    return code


if __name__ == "__main__":
    sys.exit(main())
