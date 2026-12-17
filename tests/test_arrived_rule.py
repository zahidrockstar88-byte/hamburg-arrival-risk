"""
One Arrived rule for the whole app (GLOSSARY.md: Arrived): moored, or not moving and not at anchor, INSIDE the
Port of Hamburg area (geo/geofences.geojson). The dashboard (risk.assess_ship, and through it history.py) and
the port-call state machine (state/port_calls.py) both use risk.is_arrived, so they can't disagree.
A ship stopped close to Hamburg but outside the port area (e.g. on the Elbe off Wedel) is Arriving, not Arrived.
"""

from datetime import datetime, timezone

from geo.geofences import load_geofences
from risk import assess_ship, in_port_of_hamburg, is_arrived
from state.port_calls import BERTHED, Sighting, classify

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
IN_PORT = (53.5399, 9.9070)        # Waltershof, inside the Port of Hamburg area
OUTSIDE_PORT = (53.585, 9.69)      # on the Elbe off Wedel: 11 nm by assess_ship's route, west of the port box (lon 9.74)
MOORED, ANCHORED, MOVING = {"nav_status": 5, "sog": 0.0}, {"nav_status": 1, "sog": 0.0}, {"nav_status": 0, "sog": 8.0}


def ship(lat, lon, **extra):
    return {"mmsi": "1", "name": "TEST", "lat": lat, "lon": lon, "last_position_utc": NOW.isoformat(),
            "destination": "DEHAM", **extra}


def test_the_port_area_comes_from_the_geofence_file():
    assert in_port_of_hamburg(*IN_PORT)
    assert not in_port_of_hamburg(*OUTSIDE_PORT)
    assert not in_port_of_hamburg(50.35, -1.2)      # the English Channel


def test_arrived_needs_both_moored_and_inside_the_port():
    assert is_arrived(ship(*IN_PORT, **MOORED))
    assert is_arrived(ship(*IN_PORT, nav_status=0, sog=0.2))     # not moving and not at anchor
    assert not is_arrived(ship(*IN_PORT, **ANCHORED))             # at anchor is waiting, even in the port
    assert not is_arrived(ship(*IN_PORT, **MOVING))
    assert not is_arrived(ship(*OUTSIDE_PORT, **MOORED))


def test_the_dashboard_uses_the_rule():
    inside = assess_ship(ship(*IN_PORT, **MOORED), NOW)
    assert (inside["Flag"], inside["Status"]) == ("🔵", "Arrived")
    assert "inside the Port of Hamburg area" in inside["Why"]


def test_stopped_outside_the_port_area_is_arriving_and_says_why():
    outside = assess_ship(ship(*OUTSIDE_PORT, **MOORED), NOW)
    assert (outside["Flag"], outside["Status"]) == ("⚪", "Arriving")
    assert "outside the Port of Hamburg area" in outside["Why"]


def test_the_port_call_state_machine_agrees_with_the_dashboard():
    fences = load_geofences()
    for (lat, lon), motion in [(IN_PORT, MOORED), (IN_PORT, ANCHORED), (IN_PORT, MOVING), (OUTSIDE_PORT, MOORED)]:
        sighting = Sighting(ts=NOW, lat=lat, lon=lon, **motion)
        berthed = classify(sighting, fences)[0] == BERTHED
        assert berthed == is_arrived(ship(lat, lon, **motion)), (lat, lon, motion)
