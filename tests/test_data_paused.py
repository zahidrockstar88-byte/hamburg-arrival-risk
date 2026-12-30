"""The page says when new ship data is paused, and an old position is not blamed on a collection that did run."""

import importlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import news  # noqa: E402
from risk import data_paused_sentence, old_positions_sentence  # noqa: E402

NEWEST = datetime(2026, 12, 28, 12, 6, tzinfo=timezone.utc)
PAUSED_TITLE = "New ship data is paused"


def test_paused_sentence_gives_the_configured_reason_and_dates_the_ships_shown():
    text = data_paused_sentence("The reason.", NEWEST, has_ships=True)
    assert text.startswith("The reason.")
    assert "28 Dec 2026 at 12:06 UTC" in text and "not the current situation" in text


def test_paused_sentence_without_ships_does_not_point_at_ships_below():
    assert "below" not in data_paused_sentence("The reason.", None, has_ships=False)
    assert "below" not in data_paused_sentence("The reason.", NEWEST, has_ships=False)     # hidden by a filter


def test_paused_sentence_says_so_when_the_age_of_the_ships_is_unknown():
    text = data_paused_sentence("The reason.", None, has_ships=True)
    assert "time of the newest is unknown" in text and "not the current situation" in text


def test_old_positions_sentence_allows_for_a_run_that_received_nothing():
    text = old_positions_sentence(46.0, NEWEST)
    assert "46 h old" in text and "28 Dec 2026 at 12:06 UTC" in text
    assert "did not happen" not in text
    assert "received no ships bound for Hamburg" in text


@pytest.fixture
def page(monkeypatch, tmp_path):
    """Run app.py on the given ships. Its reload of our modules is switched off, or it would undo the patches."""
    def run(ships: list[dict], paused: bool) -> AppTest:
        data_file = tmp_path / "ships.json"
        data_file.write_text(json.dumps({"meta": {"updated_utc": datetime.now(timezone.utc).isoformat()},
                                         "ships": {ship["mmsi"]: ship for ship in ships}}), encoding="utf-8")
        monkeypatch.setattr(importlib, "reload", lambda module: module)
        monkeypatch.setattr(config, "LIVE_DATA_FILE", data_file)
        monkeypatch.setattr(config, "DATA_PAUSED", paused)
        monkeypatch.setattr(news, "latest_headlines", lambda *args, **kwargs: ([], []))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
        assert not app.exception
        return app
    return run


def ship(hours_old: float) -> dict:
    heard = datetime.now(timezone.utc) - timedelta(hours=hours_old)
    return {"mmsi": "246188000", "name": "TEST SHIP", "lat": 57.5, "lon": 6.39, "sog": 9.6, "cog": 147.4,
            "nav_status": 0, "destination": "HAMBURG", "ship_type": 79, "length_m": 112,
            "last_position_utc": heard.isoformat()}


def shown(app: AppTest) -> str:
    return " ".join(element.value for element in [*app.title, *app.warning])


def test_page_shows_the_notice_instead_of_the_age_warning(page):
    text = shown(page([ship(46)], True))
    assert PAUSED_TITLE in text and "not the current situation" in text
    assert "older than usual" not in text
    assert "still on its way" not in text       # no verdict on ships from old data in the headline
    assert "aisstream/issues" in text           # the claim links to its source


def test_page_without_ships_shows_the_notice_not_advice_to_collect_longer(page):
    text = shown(page([], True))
    assert PAUSED_TITLE in text
    assert "Collect for longer" not in text


def test_page_that_is_not_paused_warns_about_old_positions(page):
    text = shown(page([ship(46)], False))
    assert PAUSED_TITLE not in text
    assert "older than usual" in text and "did not happen" not in text


def test_page_that_is_not_paused_and_fresh_shows_neither(page):
    text = shown(page([ship(1)], False))
    assert PAUSED_TITLE not in text and "older than usual" not in text


TABS_WITHOUT_SHIPS = ["Shipping lines", "Routes from Asia", "News and disruptions", "How it works"]


@pytest.mark.parametrize("paused", [True, False])
def test_page_without_ships_keeps_the_tabs_that_need_no_ships(page, paused):
    app = page([], paused)
    assert [tab.label for tab in app.tabs] == TABS_WITHOUT_SHIPS
    for tab in app.tabs:
        assert tab.subheader, f"{tab.label} is empty"
    assert "What could hold ships up" in [heading.value for heading in app.subheader]


def test_page_keeps_the_other_tabs_when_a_filter_hides_every_ship(page):
    app = page([ship(46)], True)
    assert [tab.label for tab in app.tabs] == ["Ships", *TABS_WITHOUT_SHIPS]
    [only_containers] = [box for box in app.checkbox if box.label.startswith("Container ships only")]
    only_containers.check().run()
    assert not app.exception
    assert [tab.label for tab in app.tabs] == TABS_WITHOUT_SHIPS
