"""Checks for the chokepoint notes (risk_zones.json), their review reminder and the measured lead time."""

import json
import re
from datetime import date, datetime, timezone

import config
from db.health import OK, WARN, notes_check
from history import MIN_ARRIVALS_FOR_LEAD_RANGE, lead_time_hours, lead_time_text
from voyage import NOTE_TOKENS, cape_extra_days_range, fill_note_tokens

ZONES = json.loads(config.RISK_ZONES_FILE.read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)


# --- risk_zones.json ---------------------------------------------------------------------------------------

def test_last_reviewed_is_an_iso_date():
    assert isinstance(date.fromisoformat(ZONES["last_reviewed"]), date)


def test_every_zone_has_its_fields_and_a_valid_level():
    assert ZONES["zones"]
    for zone in ZONES["zones"]:
        for key in ("name", "level", "status", "effect", "source"):
            assert key in zone, (zone.get("name"), key)
        assert zone["level"] in {"high", "medium", "low"}, zone["name"]


def test_high_and_medium_zones_have_an_https_source():
    for zone in ZONES["zones"]:
        if zone["level"] in {"high", "medium"}:
            assert zone["source"].startswith("https://") and len(zone["source"]) > len("https://"), zone["name"]


def test_only_known_tokens_appear_in_the_text():
    for zone in ZONES["zones"]:
        for key in ("status", "effect"):
            for token in re.findall(r"\{([^{}]*)\}", zone[key]):
                assert token in NOTE_TOKENS, (zone["name"], token)


# --- Cape detour days --------------------------------------------------------------------------------------

ROUTES = {"A": {"region": "x", "suez_nm": 10000, "cape_nm": 13000},
          "B": {"region": "x", "suez_nm": 12000, "cape_nm": 16500}}


def test_cape_extra_days_range_is_lowest_and_highest():
    low, high = cape_extra_days_range(ROUTES, 16)
    assert 0 < low < high
    assert abs(low - 3000 / (16 * 24)) < 1 and abs(high - 4500 / (16 * 24)) < 1


def test_cape_extra_days_range_without_routes_is_none():
    assert cape_extra_days_range({}, 16) is None


def test_fill_note_tokens_replaces_only_known_tokens():
    text = "adds {cape_extra_days} days {other} {"
    assert fill_note_tokens(text, {"cape_extra_days": "7 to 12"}) == "adds 7 to 12 days {other} {"


# --- notes review reminder ---------------------------------------------------------------------------------

def test_notes_check_warns_when_old():
    check = notes_check(date(2026, 10, 25), NOW)
    assert check.name == "Chokepoint notes reviewed" and check.level == WARN
    assert "25 Oct 2026" in check.detail and "51 days" in check.detail and "risk_zones.json" in check.detail


def test_notes_check_ok_when_recent_and_at_the_limit():
    assert notes_check(date(2026, 12, 10), NOW).level == OK
    assert notes_check(date(2026, 12, 15 - config.HEALTH_NOTES_MAX_AGE_DAYS), NOW).level == OK


def test_notes_check_warns_when_file_unreadable():
    assert notes_check(None, NOW).level == WARN


# --- lead time ---------------------------------------------------------------------------------------------

def arrival(first_seen, after, by):
    return {"first_seen": first_seen, "arrived_after": after, "arrived_by": by}


def test_lead_time_is_hours_to_the_middle_of_the_window():
    # window 10:00-14:00 -> midpoint 12:00; first seen 24 h earlier
    data = [arrival("2026-11-01T12:00:00+00:00", "2026-11-02T10:00:00+00:00", "2026-11-02T14:00:00+00:00")]
    assert lead_time_hours(data) == (24, 24, 24)


def test_lead_time_median_and_quartiles_skip_incomplete_entries():
    def a(hours):
        return arrival("2026-11-01T00:00:00+00:00", f"2026-11-01T{hours:02d}:00:00+00:00",
                       f"2026-11-01T{hours:02d}:00:00+00:00")
    data = [a(h) for h in (2, 4, 6, 8, 10)] + [{"first_seen": None, "arrived_after": "x", "arrived_by": "y"}, {}]
    low, median, high = lead_time_hours(data)
    assert (low, median, high) == (4, 6, 8)


def test_lead_time_without_data_is_none():
    assert lead_time_hours([]) is None
    assert lead_time_hours([{"first_seen": None}]) is None


# Review fixes: impossible lead times, the arrival count, the singular day and a review date in the future.
def test_impossible_lead_times_are_left_out():
    data = [{"first_seen": "2026-12-10T12:00:00+00:00", "arrived_after": "2026-12-10T00:00:00+00:00",
             "arrived_by": "2026-12-10T02:00:00+00:00"}]          # first seen after it berthed
    assert lead_time_hours(data) is None


def test_lead_time_text_names_the_count_and_drops_the_spread_when_few():
    one = [{"first_seen": "2026-12-09T00:00:00+00:00", "arrived_after": "2026-12-09T23:00:00+00:00",
            "arrived_by": "2026-12-10T01:00:00+00:00"}]
    text = lead_time_text(one)
    assert "on this arrival," in text and "24 h" in text and "half of them" not in text
    assert "half of them" in lead_time_text(one * MIN_ARRIVALS_FOR_LEAD_RANGE)


def test_notes_check_says_one_day_and_warns_on_a_future_date():
    from datetime import date, datetime, timezone
    from db.health import OK, WARN, notes_check
    now = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)
    one_day = notes_check(date(2026, 12, 15), now)
    assert one_day.level == OK and "1 day ago" in one_day.detail
    assert notes_check(date(2027, 12, 15), now).level == WARN


def test_read_last_reviewed_survives_a_missing_or_bad_file(tmp_path):
    from db.health import read_last_reviewed
    assert read_last_reviewed(tmp_path / "missing.json") is None
    bad = tmp_path / "bad.json"
    for text in ("not json", "{}", '{"last_reviewed": "soon"}'):
        bad.write_text(text, encoding="utf-8")
        assert read_last_reviewed(bad) is None
