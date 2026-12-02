"""
Checks for state/job.py (no database). Run with:  python -m pytest
The main case is COSCO SHIPPING LEO's real track, processed in one run and split across two runs:
both must end with the same single Hamburg call, so the job can resume where it stopped.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from geo.geofences import load_geofences
from state.job import advance
from state.port_calls import AT_SEA, BERTHED, Sighting

FENCES = load_geofences()
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "cosco_shipping_leo.json").read_text(encoding="utf-8"))
T0 = datetime(2026, 11, 20, tzinfo=timezone.utc)
RIVER_POINT, BERTH_A, BERTH_B, PORT_WATER, BIGHT = (53.86, 9.04), (53.5308, 9.9528), (53.54, 9.98), (53.54, 9.90), \
    (54.20, 6.97)


def cosco():
    return [Sighting(ts=datetime.fromisoformat(r["ts"]), lat=r["lat"], lon=r["lon"], sog=r["sog"],
                     nav_status=r["nav_status"], destination=r["destination"]) for r in FIXTURE["sightings"]]


def at(hours, where, sog=12.0, nav=0):
    return Sighting(ts=T0 + timedelta(hours=hours), lat=where[0], lon=where[1], sog=sog, nav_status=nav,
                    destination="DEHAM")


def moored(hours, where):
    return at(hours, where, sog=0.0, nav=5)


def test_cosco_in_one_run_gives_one_finished_call_and_a_stale_destination():
    progress = advance(None, None, None, cosco(), FENCES)
    assert list(progress.calls) == ["new-1"] and progress.open_key is None and progress.last_key == "new-1"
    call = progress.calls["new-1"]
    assert call.berthing_window.precision_h == 9.16 and call.departure_window.precision_h == 20.47
    assert progress.track.state == AT_SEA and progress.track.destination_stale is True


def test_cosco_split_across_two_runs_ends_the_same_as_one_run():
    sightings = cosco()
    first = advance(None, None, None, sightings[:6], FENCES)            # stops while berthed in Hamburg
    assert first.track.state == BERTHED and first.open_key == "new-1"
    # The first run saved the open call as id 41; the second run continues from the saved track.
    second = advance(first.track, 41, None, sightings[6:], FENCES)
    whole = advance(None, None, None, sightings, FENCES)
    assert list(second.calls) == [41] and second.last_key == 41 and second.open_key is None
    assert second.calls[41] == whole.calls["new-1"]
    assert second.track == whole.track


def test_sightings_the_track_has_already_seen_change_nothing():
    whole = advance(None, None, None, cosco(), FENCES)
    again = advance(whole.track, None, 41, cosco(), FENCES)
    assert again.calls == {} and again.track == whole.track and again.last_key == 41


def test_moving_to_another_hamburg_berth_updates_the_same_call():
    progress = advance(None, None, None, [at(0, RIVER_POINT), moored(3, BERTH_A), at(20, PORT_WATER, sog=4.0),
                                          moored(22, BERTH_B)], FENCES)
    assert list(progress.calls) == ["new-1"] and progress.open_key == "new-1"
    assert progress.calls["new-1"].last_berthed == T0 + timedelta(hours=22)


def test_two_visits_in_one_run_give_two_calls():
    progress = advance(None, None, None, [at(0, RIVER_POINT), moored(3, BERTH_A), at(30, BIGHT),
                                          at(60, RIVER_POINT), moored(64, BERTH_B)], FENCES)
    assert list(progress.calls) == ["new-1", "new-2"]
    assert progress.calls["new-1"].departure_window is not None and progress.last_key == "new-1"
    assert progress.open_key == "new-2"


def test_a_saved_track_whose_open_call_has_no_id_is_refused():
    first = advance(None, None, None, [at(0, RIVER_POINT), moored(3, BERTH_A)], FENCES)
    with pytest.raises(ValueError, match="disagree"):
        advance(first.track, None, None, [at(30, BIGHT)], FENCES)
