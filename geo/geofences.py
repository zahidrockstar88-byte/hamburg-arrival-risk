"""
geo/geofences.py - Which named area is a ship in?

The areas live in geo/geofences.geojson (a standard map format, so they can be opened and checked
on any online GeoJSON viewer). This file loads them, checks they are well-formed, and answers
"which area contains this point?" with a plain point-in-polygon test (no extra libraries).

When areas overlap, the port wins, then the river, then the anchorage box, so the Elbe fairway
counts as the Elbe even where the anchorage box reaches over it. A point outside every area returns None ("at sea").
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

GEOFENCES_FILE = Path(__file__).parent / "geofences.geojson"

# A point inside several areas gets the first kind in this list.
KIND_PRIORITY = ("port", "river", "anchorage")
STATUSES = ("provisional", "reviewed")


class GeofenceError(ValueError):
    """The geofence file is broken: the message says which area and what is wrong."""


@dataclass(frozen=True)
class Geofence:
    id: str
    kind: str
    name: str
    status: str
    ring: tuple[tuple[float, float], ...]     # closed outline, (lon, lat) points in GeoJSON order


def contains(fence: Geofence, lat: float, lon: float) -> bool:
    """True if the point is inside the area. Ray casting: count crossings of a line going east."""
    inside = False
    for (x1, y1), (x2, y2) in zip(fence.ring, fence.ring[1:]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def locate(fences: tuple[Geofence, ...], lat: float, lon: float) -> Geofence | None:
    """The most specific area containing the point, or None if it is in none of them."""
    matches = [f for f in fences if contains(f, lat, lon)]
    return min(matches, key=lambda f: KIND_PRIORITY.index(f.kind)) if matches else None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse_geofences(data: dict) -> tuple[Geofence, ...]:
    """Check a GeoJSON FeatureCollection and turn it into Geofence objects. Raises GeofenceError."""
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection" or not data.get("features"):
        raise GeofenceError("the file must be a GeoJSON FeatureCollection with at least one feature")

    fences, ids = [], set()
    for i, feature in enumerate(data["features"]):
        if not isinstance(feature, dict):
            raise GeofenceError(f"feature {i}: must be a GeoJSON Feature object")
        props = feature.get("properties") or {}
        geometry = feature.get("geometry") or {}
        if not isinstance(props, dict) or not isinstance(geometry, dict):
            raise GeofenceError(f"feature {i}: 'properties' and 'geometry' must be objects")
        fid = props.get("id")
        where = f"feature {i} ({fid})"
        if not isinstance(fid, str) or not fid or fid in ids:
            raise GeofenceError(f"{where}: needs a unique text 'id'")
        if props.get("kind") not in KIND_PRIORITY:
            raise GeofenceError(f"{where}: 'kind' must be one of {', '.join(KIND_PRIORITY)}")
        if props.get("status") not in STATUSES:
            raise GeofenceError(f"{where}: 'status' must be one of {', '.join(STATUSES)}")
        if not isinstance(props.get("name"), str) or not props["name"]:
            raise GeofenceError(f"{where}: needs a text 'name'")
        rings = geometry.get("coordinates")
        if geometry.get("type") != "Polygon" or not isinstance(rings, list) or len(rings) != 1:
            raise GeofenceError(f"{where}: must be a Polygon with one outline and no holes")
        raw = rings[0]
        if not isinstance(raw, list) or len(raw) < 4:
            raise GeofenceError(f"{where}: the outline needs at least 4 points (first = last)")
        ring = []
        for p in raw:
            if not (isinstance(p, list) and len(p) == 2 and all(_is_number(v) for v in p)
                    and -180 <= p[0] <= 180 and -90 <= p[1] <= 90):
                raise GeofenceError(f"{where}: every point must be [longitude, latitude] in range, got {p!r}")
            ring.append((float(p[0]), float(p[1])))
        if ring[0] != ring[-1]:
            raise GeofenceError(f"{where}: the outline is not closed (first point must equal last point)")
        ids.add(fid)
        fences.append(Geofence(id=fid, kind=props["kind"], name=props["name"], status=props["status"],
                               ring=tuple(ring)))
    return tuple(fences)


def load_geofences(path: Path = GEOFENCES_FILE) -> tuple[Geofence, ...]:
    """Read and check the geofence file."""
    with open(path, encoding="utf-8") as f:
        return parse_geofences(json.load(f))
