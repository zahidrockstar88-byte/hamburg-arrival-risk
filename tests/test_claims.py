"""
Checks for the sentences the page writes about its own method (claims audit, group C).
The numbers in these sentences must come from config.py and code constants, never from typing.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import config  # noqa: E402
from risk import (ARRIVED, ARRIVING, CHECK, IN_ANOTHER_PORT, LIKELY_LATE, ON_TRACK,  # noqa: E402
                  eta_error_caption, headline_sentence, lede_sentence, ml_accuracy, ml_is_better,
                  pilot_station_hours, route_to_hamburg, ships_on_their_way, stale_near_hamburg)

MODEL = {"ships": 12, "examples": 40, "model_mae_h": 20.0, "calculated_mae_h": 30.0}


def test_ships_on_their_way_leaves_out_arriving_and_arrived_but_keeps_other_port():
    flags = [LIKELY_LATE, CHECK, ON_TRACK, IN_ANOTHER_PORT, ARRIVING, ARRIVED, ARRIVED]
    assert ships_on_their_way(flags) == 4
    assert ships_on_their_way([]) == 0


def test_headline_uses_ships_still_on_their_way():
    assert headline_sentence(2, 9) == "2 of the 9 ships still on their way look likely to berth late."
    assert headline_sentence(1, 9) == "1 of the 9 ships still on their way looks likely to berth late."
    assert headline_sentence(0, 9) == "None of the 9 ships still on their way look likely to berth late."


def test_headline_singular_and_empty():
    assert headline_sentence(1, 1) == "The one ship still on its way looks likely to berth late."
    assert headline_sentence(0, 1) == "The one ship still on its way does not look likely to berth late."
    assert headline_sentence(0, 0) == "No ships are still on their way to Hamburg."


def test_stale_near_hamburg_counts_only_old_arrival_flags():
    rows = [{"Flag": ARRIVED, "stale_position": True}, {"Flag": ARRIVING, "stale_position": False},
            {"Flag": ARRIVED, "stale_position": True}, {"Flag": ON_TRACK, "stale_position": True}]
    assert stale_near_hamburg(rows) == 2


def test_lede_numbers_add_up_with_headline_and_legend():
    # 2 late + 3 check + 4 on track + 1 in another port + 5 reaching = 15 ships in the legend
    text = lede_sentence(3, 4, 1, 5, 2, 24, 6, 15)
    assert text == ("3 need a closer look, 4 are on track, 1 is still in another port, and 5 more have reached or "
                    "are reaching Hamburg (2 of them last seen over 24 h ago). 6 of the 15 are likely container ships.")


def test_lede_leaves_out_the_bracket_when_no_old_positions():
    assert "(" not in lede_sentence(0, 0, 2, 3, 0, 24, 0, 5)


def test_pilot_station_hours_is_the_river_leg_plus_buffer_from_the_code():
    expected = route_to_hamburg(*config.ELBE_ENTRANCE)["slow_hours"] + config.PILOT_AND_BERTH_BUFFER_HOURS
    assert pilot_station_hours() == expected
    assert 5 < pilot_station_hours() < 15


def test_ml_label_names_how_many_ships_the_comparison_used():
    assert ml_is_better(MODEL)
    text = ml_accuracy(MODEL)
    assert "lower average error on these 12 ships" in text
    assert "more accurate" not in text


def test_ml_label_when_not_better_or_unmeasured():
    worse = {**MODEL, "model_mae_h": 40.0}
    assert "not lower yet" in ml_accuracy(worse)
    assert "needs more arrivals" in ml_accuracy(None)


def test_eta_error_caption_gives_both_errors_and_the_days_window():
    text = eta_error_caption(MODEL, 14)
    assert "30.0 h" in text and "20.0 h" in text
    assert "up to 14 days before arrival" in text


def test_eta_error_caption_without_a_model_says_not_measured():
    assert "not measured yet" in eta_error_caption(None, 14)
    assert "not measured yet" in eta_error_caption({**MODEL, "calculated_mae_h": None}, 14)


def test_lede_says_one_ship_in_the_singular():
    assert lede_sentence(1, 1, 1, 1, 1, 24, 1, 6) == (
        "1 needs a closer look, 1 is on track, 1 is still in another port, and 1 more has reached or is reaching "
        "Hamburg (1 of them last seen over 24 h ago). 1 of the 6 is likely a container ship.")


def test_lede_leaves_out_ships_near_hamburg_when_none_are_shown():
    # e.g. "Ships arriving or arrived" unticked: they are hidden, not absent, so "0 more" would mislead
    assert lede_sentence(2, 3, 4, 0, 0, 24, 1, 10) == (
        "2 need a closer look, 3 are on track, and 4 are still in another port. 1 of the 10 is likely a container ship.")


def test_the_stale_count_uses_the_same_unrounded_age_as_the_label():
    from datetime import datetime, timedelta, timezone
    from risk import assess_ship
    now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    moored = {"mmsi": "1", "lat": 53.5399, "lon": 9.9070, "sog": 0, "nav_status": 5, "destination": "DEHAM",
              "last_position_utc": (now - timedelta(hours=24, minutes=2)).isoformat()}
    row = assess_ship(moored, now, {"stale_after_h": 24})
    assert row["Position age (h)"] == 24.0 and "last seen" in row["Status"]      # rounds to 24.0 but is older
    assert stale_near_hamburg([row]) == 1


def test_eta_caption_without_an_ml_error():
    model = {"calculated_mae_h": 40.0, "model_mae_h": None, "ships": 10}
    assert eta_error_caption(model, 14) == ("The calculated ETA has been off by 40.0 h on average. "
                                            "Averaged over sightings up to 14 days before arrival.")
