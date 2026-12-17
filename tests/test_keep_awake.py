"""
The keep-awake check (tools/keep_awake.py) decides from the page text alone whether the online dashboard
is awake, asleep or something else. These tests pin that decision, and check that every title the dashboard
can show is one the check recognises, so a wording change can't silently turn every run into a failure.
"""

from pathlib import Path

import pytest

from risk import headline_sentence
from tools.keep_awake import ASLEEP, AWAKE, AWAKE_MARKERS, UNKNOWN, WAKE_BUTTON, page_state

APP_SOURCE = (Path(__file__).parent.parent / "app.py").read_text(encoding="utf-8")
HEADLINE_CASES = [(0, 0), (0, 1), (1, 1), (0, 5), (2, 5), (5, 5)]     # (late, still on their way)
SLEEP_PAGE = f"Zzzz\nThis app has gone to sleep due to inactivity. Would you like to wake it back up?\n{WAKE_BUTTON}"


def test_dashboard_text_in_any_frame_means_awake():
    # The dashboard runs in an iframe inside Streamlit's own page, so its text arrives as a second frame.
    assert page_state(["Streamlit", "4 of the 32 ships still on their way look likely to berth late."]) == AWAKE


def test_sleep_page_means_asleep():
    assert page_state([SLEEP_PAGE]) == ASLEEP


def test_dashboard_wins_when_both_show():
    # Right after the wake click the old sleep text can still be on screen while the dashboard loads.
    assert page_state([SLEEP_PAGE, "None of the 9 ships still on their way look likely to berth late."]) == AWAKE


@pytest.mark.parametrize("texts", [
    [],
    [""],
    ["Verify you are human by completing the action below."],      # a challenge page: never get past it
    ["Oh no.\nError running app. If you need help, try the Streamlit docs and forums."],
    ["Your app is in the oven"],                                    # still starting: not done yet
])
def test_anything_else_is_unknown(texts):
    assert page_state(texts) == UNKNOWN


@pytest.mark.parametrize("late, on_their_way", HEADLINE_CASES)
def test_every_headline_is_recognised(late, on_their_way):
    assert page_state([headline_sentence(late, on_their_way)]) == AWAKE


def test_every_marker_comes_from_the_dashboard():
    # A marker the dashboard can no longer show would be dead code; one that only the headline shows is checked above.
    headlines = " ".join(headline_sentence(late, n) for late, n in HEADLINE_CASES)
    for marker in AWAKE_MARKERS:
        assert marker in headlines or f'st.title("{marker}' in APP_SOURCE, marker


def test_the_other_titles_are_recognised():
    # The two titles the dashboard shows instead of the headline when there is no data to count.
    for title in ("No ship data yet", "No ships bound for Hamburg in this data"):
        assert f'st.title("{title}")' in APP_SOURCE
        assert page_state([title]) == AWAKE
