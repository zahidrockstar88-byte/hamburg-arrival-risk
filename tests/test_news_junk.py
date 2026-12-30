"""
Junk headlines seen on the live site on 21 Dec 2026: two clickbait video posts, republished by NewsBreak, were
shown as North Sea weather warnings. Real storm warnings must still get through. No internet needed.
"""

from datetime import datetime, timezone
from xml.sax.saxutils import escape

import pytest

from news import MAX_TITLE_LENGTH, parse_feed

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
NEWSBREAK = "NewsBreak: Local News & Alerts"
CLICKBAIT = [
    "This Is Daily Life In The North Sea Waves Taller Than The Ship Itself No Music No Talking Just The Real Sound "
    "Of The Storm Would YOU Survive #TooFunnyToScroll #FirstVideoChallenge",
    "You Re Standing On The Front Deck When The Bow Disappears Under A North Sea Wave Real Storm Real Ship Real "
    "Sound Nothing Else Follow Ocean St #UnpopularOpinion #Essential3Things",
]


def headlines(title, publisher):
    """What the page would show for one Google News item (Google adds " - Publisher" to every title)."""
    feed = (f"<rss><channel><item><title>{escape(f'{title} - {publisher}')}</title>"
            f"<source>{escape(publisher)}</source><link>https://news.google.com/rss/articles/abc</link>"
            f"<pubDate>Mon, 21 Dec 2026 08:00:00 +0000</pubDate></item></channel></rss>")
    return parse_feed(feed.encode(), "Google News (EN)", NOW)


@pytest.mark.parametrize("title", CLICKBAIT)
def test_the_clickbait_seen_on_the_site_is_dropped(title):
    assert headlines(title, NEWSBREAK) == []
    assert headlines(title, "Another site") == []      # the hashtags alone are enough


def test_a_hashtag_after_the_cut_still_counts():
    title = "North Sea storm " + "very " * 40 + "#wow"
    assert title.index("#") > MAX_TITLE_LENGTH
    assert headlines(title, "Another site") == []


def test_newsbreak_is_dropped_without_a_hashtag_too():
    assert headlines("North Sea storm warning", NEWSBREAK) == []
    assert len(headlines("North Sea storm warning", "BBC")) == 1


def test_other_spellings_are_caught_too():
    assert headlines("North Sea storm warning", "News Break") == []
    assert headlines("North Sea storm #2026Storm", "Another site") == []      # a hashtag can start with a digit


def test_words_after_the_cut_do_not_decide():
    # The reader can't see them, so they must not be the reason a headline is shown.
    assert headlines("Hamburg port " + "a " * 120 + "storm", "Another site") == []


def test_a_number_sign_is_not_a_hashtag():
    assert len(headlines("Storm shuts berth #1 at Hamburg port", "Another site")) == 1


def test_the_publisher_is_removed_before_a_long_title_is_cut():
    title = "North Sea storm warning " + "x" * (MAX_TITLE_LENGTH - 34)      # fits, but not with the publisher added
    assert len(title) < MAX_TITLE_LENGTH < len(f"{title} - Hamburger Abendblatt")
    assert [h["title"] for h in headlines(title, "Hamburger Abendblatt")] == [title]
