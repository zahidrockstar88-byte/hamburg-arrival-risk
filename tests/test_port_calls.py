"""
Checks for state/port_calls.py. Run with:  python -m pytest
The main case is a real ship: COSCO SHIPPING LEO, which the dashboard wrongly showed as a late Hamburg-bound
ship on 18 Nov 2026 after it had already left Hamburg.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from geo.geofences import load_geofences  # noqa: E402
from state.port_calls import (AT_SEA, BERTHED, IN_ANOTHER_PORT, RIVER, WAITING, Sighting,  # noqa: E402
                              TimeWindow, is_hamburg_bound_now, replay, step)

FENCES = load_geofences()
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "cosco_shipping_leo.json").read_text(encoding="utf-8"))
T0 = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)

# Real positions used to build small voyages.
SEA = (53.30, 4.60)            # off the Dutch coast
BIGHT = (54.20, 6.97)          # German Bight, outside the anchorage
ANCHORAGE = (54.10, 7.43)
RIVER_POINT = (53.86, 9.04)    # Lower Elbe near Brunsbuettel
BERTH_A = (53.5308, 9.9528)
BERTH_B = (53.54, 9.98)
PORT_WATER = (53.54, 9.90)
BRUNSBUETTEL = (53.89, 9.14)   # Kiel Canal locks, inside the Lower Elbe area


def at(hours, where, sog=12.0, nav=0, destination="DEHAM"):
    lat, lon = where
    return Sighting(ts=T0 + timedelta(hours=hours), lat=lat, lon=lon, sog=sog, nav_status=nav,
                    destination=destination)


def moored(hours, where, destination="DEHAM"):
    return at(hours, where, sog=0.0, nav=5, destination=destination)


def kinds(events):
    return [e.kind for e in events]


# ---------------------------------------------------------------------------
# The real case
# ---------------------------------------------------------------------------
def fixture_sightings():
    return [Sighting(ts=datetime.fromisoformat(r["ts"]), lat=r["lat"], lon=r["lon"], sog=r["sog"],
                     nav_status=r["nav_status"], destination=r["destination"]) for r in FIXTURE["sightings"]]


def test_cosco_shipping_leo_voyage_goes_through_the_expected_states():
    track, states = None, []
    for s in sorted(fixture_sightings(), key=lambda x: x.ts):
        track, _ = step(track, s, FENCES)
        if not states or states[-1] != track.state:
            states.append(track.state)
    # Rotterdam, North Sea, Lower Elbe, Hamburg berth, North Sea again.
    assert states == [IN_ANOTHER_PORT, AT_SEA, RIVER, BERTHED, AT_SEA]


def test_cosco_shipping_leo_has_left_hamburg_and_is_not_hamburg_bound():
    track, events = replay(fixture_sightings(), FENCES)

    assert kinds(events) == ["arrived", "departed"]
    arrived, departed = events
    # Berthed between the Elbe sighting (14 Nov 01:43) and the first moored sighting (14 Nov 10:53).
    assert arrived.window.earliest == datetime(2026, 11, 14, 1, 43, 51, tzinfo=timezone.utc)
    assert arrived.window.latest == datetime(2026, 11, 14, 10, 53, 10, tzinfo=timezone.utc)
    assert arrived.window.precision_h == 9.16
    # Left between the last moored sighting (16 Nov 19:53) and the German Bight sighting (17 Nov 16:21).
    assert departed.window.earliest == datetime(2026, 11, 16, 19, 53, 20, tzinfo=timezone.utc)
    assert departed.window.latest == datetime(2026, 11, 17, 16, 21, 29, tzinfo=timezone.utc)
    assert departed.window.precision_h == 20.47

    assert track.state == AT_SEA
    assert track.destination == "DE HAM"
    assert track.destination_stale is True
    assert is_hamburg_bound_now(track) is False


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------
def test_duplicate_and_out_of_order_sightings_change_nothing():
    voyage = [at(0, SEA), at(10, RIVER_POINT), moored(14, BERTH_A)]
    track, events = replay(voyage, FENCES)
    again, more = replay([at(10, RIVER_POINT), at(5, SEA), moored(14, BERTH_A)], FENCES, track)
    assert more == [] and again == track
    assert kinds(events) == ["arrived"]


def test_moving_between_hamburg_berths_is_not_a_departure():
    voyage = [at(0, RIVER_POINT), moored(3, BERTH_A), at(20, PORT_WATER, sog=4.0), moored(22, BERTH_B)]
    track, events = replay(voyage, FENCES)
    assert kinds(events) == ["arrived"]
    assert track.state == BERTHED and track.open_call is not None
    track, events = replay([at(40, BIGHT)], FENCES, track)
    # It left Hamburg from the second berth, so the window starts at the last moored sighting there.
    assert events[0].window == TimeWindow(T0 + timedelta(hours=22), T0 + timedelta(hours=40))


def test_anchored_in_port_is_waiting_not_arrived():
    track, events = replay([at(0, RIVER_POINT), at(3, PORT_WATER, sog=0.0, nav=1)], FENCES)
    assert track.state == WAITING and events == []
    track, events = replay([moored(6, BERTH_A)], FENCES, track)
    assert kinds(events) == ["arrived"]
    assert events[0].window.earliest == T0 + timedelta(hours=3)


def test_changing_the_destination_clears_the_stale_flag():
    voyage = [at(0, RIVER_POINT), moored(3, BERTH_A), at(30, BIGHT)]
    track, _ = replay(voyage, FENCES)
    assert track.destination_stale is True
    track, _ = replay([at(34, SEA, destination="NLRTM")], FENCES, track)
    assert track.destination_stale is False and is_hamburg_bound_now(track) is False


def test_coming_back_into_the_elbe_clears_the_stale_flag():
    voyage = [at(0, RIVER_POINT), moored(3, BERTH_A), at(30, BIGHT), at(60, ANCHORAGE, sog=0.0, nav=1)]
    track, _ = replay(voyage, FENCES)
    assert track.state == WAITING and track.destination_stale is True
    track, _ = replay([at(70, RIVER_POINT)], FENCES, track)
    assert track.state == RIVER and track.destination_stale is False and is_hamburg_bound_now(track) is True


def test_anchoring_in_the_elbe_on_the_way_out_keeps_the_stale_flag():
    voyage = [at(0, RIVER_POINT), moored(3, BERTH_A), at(30, RIVER_POINT, sog=0.0, nav=1),
              at(33, RIVER_POINT), at(36, BIGHT)]
    track, _ = replay(voyage, FENCES)
    assert track.destination_stale is True and is_hamburg_bound_now(track) is False


def test_sailing_out_past_elbe_1_keeps_the_stale_flag():
    # The anchorage box reaches over the Elbe 1 fairway; passing through it is still leaving the Elbe.
    voyage = [at(0, RIVER_POINT), moored(3, BERTH_A), at(10, (53.87, 8.70)), at(13, (54.05, 8.137)),
              at(14, (54.0, 8.2)), at(16, BIGHT)]
    track, _ = replay(voyage, FENCES)
    assert track.destination_stale is True and is_hamburg_bound_now(track) is False


def test_departure_window_ends_at_the_first_sighting_off_the_berth():
    # Moving in the port at hour 10 means it had already left the berth; the North Sea sighting comes much later.
    voyage = [at(0, RIVER_POINT), moored(3, BERTH_A), at(10, PORT_WATER, sog=6.0), at(30, BIGHT)]
    _, events = replay(voyage, FENCES)
    assert kinds(events) == ["arrived", "departed"]
    assert events[1].window == TimeWindow(T0 + timedelta(hours=3), T0 + timedelta(hours=10))
    assert events[1].window.precision_h == 7.0


def test_moored_in_the_elbe_outside_hamburg_is_in_another_port():
    track, events = replay([at(0, SEA), moored(10, BRUNSBUETTEL)], FENCES)
    assert track.state == IN_ANOTHER_PORT and events == [] and is_hamburg_bound_now(track) is True
    # On the way out, a stop at the Kiel Canal locks does not make the old destination fresh again.
    voyage = [at(0, RIVER_POINT), moored(3, BERTH_A), moored(30, BRUNSBUETTEL), at(33, RIVER_POINT)]
    track, _ = replay(voyage, FENCES)
    assert track.destination_stale is True and is_hamburg_bound_now(track) is False


def test_ship_already_berthed_when_first_seen_has_no_arrival_time():
    track, events = replay([moored(0, BERTH_A), at(20, BIGHT)], FENCES)
    assert kinds(events) == ["departed"]
    assert track.last_call.berthing_window is None


def test_precision_rounds_halves_up_like_the_database():
    # 9 h 0 min 18 s is exactly 9.005 h. Float rounding gives 9.0; Postgres round(numeric) gives 9.01.
    assert TimeWindow(T0, T0 + timedelta(hours=9, seconds=18)).precision_h == 9.01
    assert TimeWindow(T0, T0).precision_h == 0.0


def test_timestamps_without_timezone_are_rejected():
    with pytest.raises(ValueError):
        Sighting(ts=datetime(2026, 11, 20, 12, 0), lat=53.5, lon=9.9)
