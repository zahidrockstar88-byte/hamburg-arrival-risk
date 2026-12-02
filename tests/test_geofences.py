"""
Checks for geo/geofences.py. Run with:  python -m pytest
The places below are real positions: ports, anchorages and river points ships actually used.
"""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from geo.geofences import GEOFENCES_FILE, GeofenceError, load_geofences, locate, parse_geofences  # noqa: E402

FENCES = load_geofences()


def kind_at(lat, lon):
    fence = locate(FENCES, lat, lon)
    return fence.kind if fence else None


def test_file_loads_and_every_area_is_still_provisional():
    assert {f.kind for f in FENCES} == {"port", "anchorage", "river"}
    # Reminder: switch an area to "reviewed" only after checking it on a nautical chart.
    assert all(f.status == "provisional" for f in FENCES)


@pytest.mark.parametrize("lat, lon, expected", [
    (53.5308, 9.9528, "port"),        # COSCO SHIPPING LEO's berth, 14-16 Nov 2026
    (53.45, 10.07, "port"),           # south-east corner of the moored sightings
    (53.56, 9.75, "port"),            # west end of the moored sightings, near Wedel
    (54.10, 7.43, "anchorage"),       # German Bight, ships reporting "at anchor"
    (53.895, 7.849, "anchorage"),
    (54.05, 8.137, "river"),          # Elbe 1 fairway: the river wins where the anchorage box overlaps it
    (53.87, 8.70, "river"),           # off Cuxhaven
    (53.89, 9.14, "river"),           # Brunsbuettel, Kiel Canal locks
    (53.8625, 9.0412, "river"),       # COSCO SHIPPING LEO heading upriver, 14 Nov
    (53.55, 8.58, None),              # Bremerhaven (Weser) must not count as the Elbe
    (53.52, 8.13, None),              # Wilhelmshaven (Jade) must not count as the Elbe
    (54.1978, 6.9721, None),          # COSCO SHIPPING LEO heading out, 17 Nov
    (51.976, 4.029, None),            # Rotterdam
])
def test_real_places_are_classified(lat, lon, expected):
    assert kind_at(lat, lon) == expected


def broken(change):
    data = json.loads(GEOFENCES_FILE.read_text(encoding="utf-8"))
    change(data["features"][0])
    return data


@pytest.mark.parametrize("change, message", [
    (lambda f: f["geometry"]["coordinates"][0].pop(), "not closed"),
    (lambda f: f["properties"].update(kind="harbour"), "'kind'"),
    (lambda f: f["properties"].update(status="draft"), "'status'"),
    (lambda f: f["geometry"]["coordinates"][0].__setitem__(1, [9.9, 95.0]), "in range"),
    (lambda f: f["geometry"]["coordinates"].append(copy.deepcopy(f["geometry"]["coordinates"][0])), "no holes"),
])
def test_broken_files_fail_loudly(change, message):
    with pytest.raises(GeofenceError, match=message):
        parse_geofences(broken(change))


def test_duplicate_ids_fail():
    data = json.loads(GEOFENCES_FILE.read_text(encoding="utf-8"))
    data["features"].append(copy.deepcopy(data["features"][0]))
    with pytest.raises(GeofenceError, match="unique"):
        parse_geofences(data)


def test_a_feature_that_is_not_an_object_fails_with_a_clear_message():
    data = json.loads(GEOFENCES_FILE.read_text(encoding="utf-8"))
    data["features"][0] = "deham-port"
    with pytest.raises(GeofenceError, match="Feature object"):
        parse_geofences(data)
