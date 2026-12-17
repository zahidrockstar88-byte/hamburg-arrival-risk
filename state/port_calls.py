"""
state/port_calls.py - Where is a ship in its voyage, and has it already been to Hamburg?

The destination a crew types is often out of date. COSCO SHIPPING LEO berthed in Hamburg on 14 Nov 2026,
left around 17 Nov and was off Belgium on 18 Nov, still broadcasting "DE HAM". Treating the destination
text as the truth made it look like a late Hamburg-bound ship. This module follows each ship from sighting
to sighting and remembers its Hamburg calls, so a ship that has already left gets a stale destination
(GLOSSARY.md) and is no longer counted as Hamburg-bound.

Everything here is a pure function: the same sightings always give the same result, no files or network.

Arrival = the first sighting moored inside the Port of Hamburg area (ADR 0001: arrival means berthing).
Departure = leaving the last Hamburg berth of a call, confirmed by a sighting outside the port area.
Sightings can be many hours apart (until stage 2 the collector listens 15 minutes, 1 to 3 times a day, ADR 0002),
so every event carries a time window [earliest, latest] and its precision in hours instead of pretending
to know the exact minute. For an arrival that window is the berthing window (GLOSSARY.md).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from geo.geofences import Geofence, locate
from risk import NAV_AT_ANCHOR, NAV_MOORED, STOPPED_KN, is_arrived, is_bound_for_hamburg

# Where the ship is, from its position and AIS status. WAITING and IN_ANOTHER_PORT are GLOSSARY.md terms.
AT_SEA = "at sea"                     # under way, outside the Elbe
WAITING = "waiting"                   # at anchor anywhere, or stopped inside an anchorage area
IN_ANOTHER_PORT = "in another port"   # moored outside the Port of Hamburg area (Rotterdam, Brunsbuettel, ...)
RIVER = "river"                       # under way on the Lower Elbe
PORT_AREA = "port area"               # inside the Port of Hamburg area, under way: arriving, shifting berth or leaving
BERTHED = "berthed"                   # moored inside the Port of Hamburg area
ALL_STATES = (AT_SEA, WAITING, IN_ANOTHER_PORT, RIVER, PORT_AREA, BERTHED)   # the database allows exactly these

# Areas that count as "in the Elbe". Coming into them from anywhere else starts a fresh voyage.
ELBE_AREAS = ("river", "port")


@dataclass(frozen=True)
class Sighting:
    ts: datetime               # time of the position report, timezone-aware
    lat: float
    lon: float
    sog: float | None = None   # speed over ground, knots
    nav_status: int | None = None
    destination: str | None = None   # already cleaned by safety.clean_ais_text (AIS text is untrusted);
                                     # None = no static message with this sighting: keep the last known one

    def __post_init__(self):
        if self.ts.tzinfo is None:
            raise ValueError("Sighting.ts must be timezone-aware (UTC)")


@dataclass(frozen=True)
class TimeWindow:
    earliest: datetime
    latest: datetime

    @property
    def precision_h(self) -> float:
        """
        Width of the window in hours, to 0.01 h: how precisely we know when the event happened.
        Exact arithmetic, halves rounded up, so it equals the database's *_precision_h columns
        (round(numeric) in db/migrations/0001_init.sql); float round() would give 9.00 for 9 h 0 min 18 s.
        """
        microseconds = (self.latest - self.earliest) // timedelta(microseconds=1)
        hours = Decimal(microseconds) / Decimal(3_600_000_000)
        return float(hours.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class Event:
    kind: str                  # "arrived" or "departed"
    window: TimeWindow


@dataclass(frozen=True)
class HamburgCall:
    berthing_window: TimeWindow | None   # None if the ship was already berthed when we first saw it
    last_berthed: datetime               # last sighting moored in Hamburg
    left_berth: datetime | None = None   # first sighting after last_berthed that was no longer moored
    departure_window: TimeWindow | None = None


@dataclass(frozen=True)
class Track:
    state: str
    area: str | None           # kind of area of the last sighting ("port", "river", "anchorage") or None
    last_seen: datetime
    destination: str | None = None
    open_call: HamburgCall | None = None     # in Hamburg now
    last_call: HamburgCall | None = None     # the most recent finished Hamburg call
    destination_stale: bool = False          # left Hamburg but still says Hamburg (GLOSSARY.md)


def classify(s: Sighting, fences: tuple[Geofence, ...]) -> tuple[str, str | None]:
    """The ship's state for one sighting, and the kind of area it is in (None = outside every area)."""
    fence = locate(fences, s.lat, s.lon)
    area = fence.kind if fence else None
    if is_arrived({"lat": s.lat, "lon": s.lon, "nav_status": s.nav_status, "sog": s.sog}, fences):
        return BERTHED, area
    if s.nav_status == NAV_MOORED:
        return IN_ANOTHER_PORT, area
    stopped = s.sog is not None and s.sog < STOPPED_KN
    if s.nav_status == NAV_AT_ANCHOR or (area == "anchorage" and stopped):
        return WAITING, area
    if area == "port":
        return PORT_AREA, area
    if area == "river":
        return RIVER, area
    return AT_SEA, area


def step(track: Track | None, s: Sighting, fences: tuple[Geofence, ...]) -> tuple[Track, list[Event]]:
    """
    Apply one new sighting. Returns the updated track and any events it caused.
    A sighting that is not newer than the last one (duplicate or out of order) changes nothing.
    """
    if track is not None and s.ts <= track.last_seen:
        return track, []

    state, area = classify(s, fences)
    destination = s.destination if s.destination is not None else (track.destination if track else None)
    events: list[Event] = []

    if track is None:
        call = HamburgCall(berthing_window=None, last_berthed=s.ts) if state == BERTHED else None
        return Track(state=state, area=area, last_seen=s.ts, destination=destination, open_call=call), events

    open_call, last_call, stale = track.open_call, track.last_call, track.destination_stale

    if state == BERTHED:
        if open_call is None:
            window = TimeWindow(track.last_seen, s.ts)
            open_call = HamburgCall(berthing_window=window, last_berthed=s.ts)
            events.append(Event("arrived", window))
            stale = False
        else:   # still berthed, or berthed again after shifting to another Hamburg berth
            open_call = replace(open_call, last_berthed=s.ts, left_berth=None)
    elif open_call is not None and area == "port":
        if open_call.left_berth is None:
            open_call = replace(open_call, left_berth=s.ts)
    elif open_call is not None:
        # Out of the port area: the call is over. It left its berth before the first unmoored sighting.
        window = TimeWindow(open_call.last_berthed, open_call.left_berth or s.ts)
        last_call = replace(open_call, departure_window=window)
        open_call = None
        events.append(Event("departed", window))
        stale = is_bound_for_hamburg(destination)

    # Coming into the Elbe from outside again: whatever it says now is a fresh voyage.
    if track.area not in ELBE_AREAS and area in ELBE_AREAS:
        stale = False
    if not is_bound_for_hamburg(destination):
        stale = False

    return Track(state=state, area=area, last_seen=s.ts, destination=destination, open_call=open_call,
                 last_call=last_call, destination_stale=stale), events


def replay(sightings: list[Sighting], fences: tuple[Geofence, ...],
           track: Track | None = None) -> tuple[Track | None, list[Event]]:
    """Apply many sightings in time order, starting from an existing track if given."""
    events: list[Event] = []
    for s in sorted(sightings, key=lambda x: x.ts):
        track, new = step(track, s, fences)
        events.extend(new)
    return track, events


def is_hamburg_bound_now(track: Track) -> bool:
    """
    True if the ship still counts as a Hamburg-bound ship that has not arrived yet: its destination means
    Hamburg, that destination is not stale, and it is not in the middle of a Hamburg call.
    """
    return (is_bound_for_hamburg(track.destination) and not track.destination_stale
            and track.open_call is None)
