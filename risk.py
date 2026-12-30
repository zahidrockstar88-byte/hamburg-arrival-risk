"""
risk.py - The "brain" of the project.

For every ship heading to Hamburg it answers three questions:
  1. How far is the ship from Hamburg, following the real sea route?
  2. When will it arrive if it keeps its current speed? (the "calculated ETA")
  3. Is the ship's own ETA realistic, or is it likely to be late?

No live data is needed to use this file. collector.py feeds it live data,
app.py shows the results.
"""

from __future__ import annotations

import math
from functools import cache
import re
from datetime import datetime, timedelta, timezone

import config
from geo.geofences import Geofence, load_geofences, locate

# ---------------------------------------------------------------------------
# 1. Is the ship going to Hamburg?
# ---------------------------------------------------------------------------
# Crews type the destination by hand, so it can look like:
#   "HAMBURG", "DEHAM", "DE HAM", "NLRTM>DEHAM", "HAMBURG GERMANY", "DE HAM OPL"
# "DEHAM" is the official UN/LOCODE for Hamburg.
# "A>B" means "from A to B", so we only look at the part after the last ">".

HAMBURG_PATTERNS = ("DEHAM", "HAMBURG", "HAMBURGO", "HAMBOURG")


def final_destination(raw: str | None) -> str:
    """Return the cleaned final destination text (the part after the last '>')."""
    if not raw:
        return ""
    text = raw.upper().strip()
    if ">" in text:
        text = text.split(">")[-1]
    return text.strip()


def is_bound_for_hamburg(raw: str | None) -> bool:
    """True if the destination the crew typed means Hamburg."""
    text = re.sub(r"[^A-Z]", "", final_destination(raw))  # drop spaces, dots, dashes
    return any(pattern in text for pattern in HAMBURG_PATTERNS)


# ---------------------------------------------------------------------------
# 2. Distances
# ---------------------------------------------------------------------------
EARTH_RADIUS_NM = 3440.065  # Earth's radius in nautical miles


def distance_nm(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight-line ('great circle') distance between two points, in nautical miles."""
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_NM * math.asin(math.sqrt(h))


# ---------------------------------------------------------------------------
# 3. Where is the ship? (rough sea areas, good enough for routing)
# ---------------------------------------------------------------------------
def sea_area(lat: float, lon: float) -> str:
    """Name the sea area a position is in."""
    if 53.35 <= lat <= 54.05 and 8.1 <= lon <= 10.05:
        return "Elbe river"
    if 53.35 <= lat <= 53.65 and 10.05 < lon <= 10.6:
        return "Elbe river"        # the eastern Port of Hamburg and the upper Elbe (inland ships)
    if lon > 10.2 and lat > 53.8:
        return "Baltic / Kattegat"
    if lat > 57.0 and 7.5 < lon <= 10.2:
        return "Skagerrak"
    if 30 <= lat <= 44.5 and -5.4 <= lon <= 16 and not (lat > 43.3 and lon < 3):
        return "Mediterranean"
    if lat < 34 and lon < -8:
        return "Off West Africa"
    if lat < 43.3 and lon < -5.4:
        return "Off Portugal / Spain"
    if 43.3 <= lat < 48.7 and lon < -1.0:
        return "Bay of Biscay"
    if lat >= 48.7 and lon < -5.6:
        return "Atlantic, west of the Channel"
    if 48.5 <= lat <= 51.3 and -5.6 <= lon < 1.5:
        return "English Channel"
    return "North Sea"


# The waypoints still ahead of a ship, depending on where it is now.
ROUTES_FROM_AREA = {
    "Off West Africa": ["Cape Finisterre", "Ushant", "Dover Strait", "Elbe entrance"],
    "Mediterranean": ["Gibraltar", "Cape Finisterre", "Ushant", "Dover Strait", "Elbe entrance"],
    "Off Portugal / Spain": ["Cape Finisterre", "Ushant", "Dover Strait", "Elbe entrance"],
    "Bay of Biscay": ["Ushant", "Dover Strait", "Elbe entrance"],
    "Atlantic, west of the Channel": ["Channel entrance", "Dover Strait", "Elbe entrance"],
    "English Channel": ["Dover Strait", "Elbe entrance"],
    "North Sea": ["Elbe entrance"],
    "Skagerrak": ["Hanstholm", "Elbe entrance"],
}

EXTRA_WAYPOINTS = {
    "Channel entrance": (49.80, -5.80),
    "Hanstholm": (57.30, 7.90),
}

KIEL_CANAL_SPEED_KN = 8.0
RIVER_WINDING_FACTOR = 1.05  # the river bends, so it is a bit longer than a straight line


def _point(name: str) -> tuple[float, float]:
    return config.WAYPOINTS.get(name) or EXTRA_WAYPOINTS[name]


def route_to_hamburg(lat: float, lon: float) -> dict:
    """
    Distance still to go, split into parts that are sailed at different speeds:
      sea_nm   - open sea, sailed at the ship's own speed
      slow_nm  - River Elbe (and Kiel Canal), sailed at a fixed low speed
    """
    area = sea_area(lat, lon)
    here = (lat, lon)

    if area == "Elbe river":
        river = distance_nm(here, config.HAMBURG) * RIVER_WINDING_FACTOR
        return {"area": area, "sea_nm": 0.0, "slow_nm": river, "slow_hours": river / config.ELBE_RIVER_SPEED_KN,
                "via": ["River Elbe"]}

    if area == "Baltic / Kattegat":
        kiel_east, kiel_west = _point("Kiel Canal (east end)"), _point("Kiel Canal (west end)")
        sea = distance_nm(here, kiel_east)
        canal = distance_nm(kiel_east, kiel_west) * 1.3   # the canal is not straight
        river = distance_nm(kiel_west, config.HAMBURG) * RIVER_WINDING_FACTOR
        hours = canal / KIEL_CANAL_SPEED_KN + river / config.ELBE_RIVER_SPEED_KN
        return {"area": area, "sea_nm": sea, "slow_nm": canal + river, "slow_hours": hours,
                "via": ["Kiel Canal", "River Elbe"]}

    # Everything else: sail waypoint to waypoint until the Elbe entrance, then up the river.
    via = ROUTES_FROM_AREA.get(area, ["Elbe entrance"])
    sea, previous = 0.0, here
    for name in via:
        nxt = _point(name)
        sea += distance_nm(previous, nxt)
        previous = nxt
    river = distance_nm(config.ELBE_ENTRANCE, config.HAMBURG) * RIVER_WINDING_FACTOR
    return {"area": area, "sea_nm": sea, "slow_nm": river, "slow_hours": river / config.ELBE_RIVER_SPEED_KN,
            "via": via[:-1] + ["River Elbe"]}


# ---------------------------------------------------------------------------
# 4. Times
# ---------------------------------------------------------------------------
def parse_time(value: str | None) -> datetime | None:
    """Read a time saved by the collector (ISO format, UTC)."""
    if not value:
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


# Collection age (GLOSSARY.md): how long ago the newest ship position arrived. Not a single ship's stale position.
COLLECTION_FRESH, COLLECTION_AGING, COLLECTION_MISSED, COLLECTION_UNKNOWN = "fresh", "aging", "missed", "unknown"


def newest_position(ships: list[dict]) -> datetime | None:
    """
    When the newest ship position arrived. The file's own save time is no use for this: the collector saves at
    the end of every run, also a run that heard nothing (e.g. during an AISStream outage).
    """
    return max(filter(None, (parse_time(s.get("last_position_utc")) for s in ships)), default=None)


def collection_age(newest: datetime | None, now: datetime) -> tuple[str, float | None]:
    """
    (level, hours since the newest position). "fresh" only means younger than COLLECTION_AGING_HOURS: the
    collector runs a few times a day, so nothing on the page is live (docs/adr/0002).
    """
    if newest is None:
        return COLLECTION_UNKNOWN, None
    hours = max(0.0, (now - newest).total_seconds() / 3600)
    if hours >= config.COLLECTION_MISSED_HOURS:
        return COLLECTION_MISSED, hours
    if hours >= config.COLLECTION_AGING_HOURS:
        return COLLECTION_AGING, hours
    return COLLECTION_FRESH, hours


def age_text(hours: float) -> str:
    """A plain age, rounded half up: '25 min', '7 h', '2 days'."""
    minutes = int(hours * 60 + 0.5)
    if minutes < 60:
        return f"{max(1, minutes)} min"
    if hours < 47.5:
        return f"{int(hours + 0.5)} h"
    return f"{int(hours / 24 + 0.5)} days"


def _received(newest: datetime) -> str:
    return f"{newest:%d %b %Y at %H:%M} UTC"


def old_positions_sentence(age_h: float, newest: datetime) -> str:
    """The warning when the newest position is older than COLLECTION_MISSED_HOURS. The cause is not known here."""
    return (f"The newest ship position is {age_text(age_h)} old (received {_received(newest)}). That is older than "
            f"usual: positions normally arrive about every {config.TYPICAL_COLLECTION_GAP_HOURS} hours. Either a "
            "collection did not run, or it ran but received no ships bound for Hamburg. The positions, flags and "
            "ETAs below may be out of date.")


def data_paused_sentence(reason: str, newest: datetime | None, has_ships: bool) -> str:
    """The notice while config.DATA_PAUSED is on. Ships shown with it are dated, so they never look current."""
    if not has_ships:
        return reason
    age = f"newest: {_received(newest)}" if newest else "the time of the newest is unknown"
    return (f"{reason} The ships below come from the last positions we received ({age}). "
            "They are not the current situation.")


def parse_ais_eta(eta: dict | None, now: datetime) -> datetime | None:
    """
    Ships send their ETA as month/day/hour/minute in UTC, with NO year.
    Month 0 or day 0 means "not set". We guess the year that makes sense:
    an ETA in January seen in December belongs to next year.
    """
    if not eta:
        return None
    month, day = int(eta.get("Month", 0) or 0), int(eta.get("Day", 0) or 0)
    hour, minute = int(eta.get("Hour", 24) or 0), int(eta.get("Minute", 60) or 0)
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    hour = 0 if hour >= 24 else hour
    minute = 0 if minute >= 60 else minute

    for year in (now.year, now.year + 1, now.year - 1):
        try:
            candidate = datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
        except ValueError:          # e.g. 31 February
            return None
        if now - timedelta(days=60) <= candidate <= now + timedelta(days=300):
            return candidate
    return None


def nice_time(t: datetime | None) -> str:
    return t.strftime("%a %d %b, %H:%M UTC") if t else "—"


# ---------------------------------------------------------------------------
# 5. Where did the ship come from? (based on where we first saw it)
# ---------------------------------------------------------------------------
def route_note(ship: dict) -> str:
    if ship.get("seen_off_west_africa"):
        return ("Came up from the South Atlantic: likely the Cape of Good Hope route "
                "(or from West Africa / South America).")
    if ship.get("seen_in_mediterranean"):
        return "Came through the Mediterranean: Suez Canal route or a Mediterranean port."
    return "Earlier route unknown (first seen close to northern Europe)."


# ---------------------------------------------------------------------------
# 6. Is it a container ship, and which shipping line runs it?
# ---------------------------------------------------------------------------
# AIS only says "cargo ship" (type 70-79). It does not say what is on board,
# and it never says who owns the containers or the cargo (that is in the
# confidential bill of lading). So this is an educated GUESS, and we say so.

# The three answers "Container ship?" can give. One place, so the app and the tests use the same words.
CONTAINER_LIKELY = "Likely"
CONTAINER_UNKNOWN = "Unknown"
CONTAINER_UNLIKELY = "Unlikely"


def _name_words(name: str | None) -> list[str]:
    """
    Split a ship name into words. Dots, hyphens and other symbols count as spaces:
    'CMA CGM  GEMINI' -> ['CMA', 'CGM', 'GEMINI'],  'MAERSK-SEOUL' -> ['MAERSK', 'SEOUL'].
    """
    return re.sub(r"[^A-Z0-9]", " ", (name or "").upper()).split()


def shipping_line(name: str | None) -> tuple[str, str] | None:
    """
    Guess the shipping line from the ship's name.
    Returns (line name, matched word) or None. Whole words only, so "EVERGREEN" does not match "EVER".
    """
    words = _name_words(name)
    for position, word, line_name in config.SHIPPING_LINE_NAMES:
        pattern = _name_words(word)               # "X-PRESS" -> ["X", "PRESS"], same rule as the name
        if len(words) <= len(pattern):            # the name must have something besides the line's word
            continue
        name_part = words[: len(pattern)] if position == "start" else words[-len(pattern):]
        if name_part == pattern:
            return line_name, word
    return None


def container_terminal(lat: float | None, lon: float | None) -> str | None:
    """Name of the Hamburg container terminal at this position, or None."""
    if lat is None or lon is None:
        return None
    for terminal, ((south, west), (north, east)) in config.CONTAINER_TERMINALS.items():
        if south <= lat <= north and west <= lon <= east:
            return terminal
    return None


def is_cargo_type(ship_type) -> bool | None:
    """True for AIS cargo types 70-79, False for other known types, None if unknown."""
    if ship_type in (None, 0):
        return None
    try:
        return 70 <= int(ship_type) <= 79
    except (TypeError, ValueError):
        return None


def usable_speed(sog) -> float:
    """The ship's own speed if it looks real (3-26 knots), otherwise the typical speed of 14 knots."""
    if sog is None or sog != sog or not config.MIN_VALID_SPEED_KN <= sog <= config.MAX_VALID_SPEED_KN:
        return config.TYPICAL_SPEED_KN                 # (sog != sog is how Python spots "not a number")
    return float(sog)


# AIS navigational status codes and the "not moving" speed, shared with state/port_calls.py.
NAV_AT_ANCHOR = 1
NAV_MOORED = 5
STOPPED_KN = 0.5


def is_moored(ship: dict) -> bool:
    """
    True if the ship says it is moored (AIS status 5), or is not moving (under 0.5 knots) and is NOT at anchor.
    An anchored ship (AIS status 1) is waiting, not moored, even inside the port (GLOSSARY.md: Arrived, Waiting).
    """
    if ship.get("nav_status") == NAV_AT_ANCHOR:
        return False
    sog = ship.get("sog")
    return ship.get("nav_status") == NAV_MOORED or (sog is not None and sog < STOPPED_KN)


@cache
def hamburg_geofences() -> tuple[Geofence, ...]:
    """The named areas (geo/geofences.geojson), read on first use. The "port" area is the Port of Hamburg:
    a provisional box drawn around past moored positions, not yet checked on a map (CLAUDE.md)."""
    return load_geofences()


def in_port_of_hamburg(lat: float, lon: float, fences: tuple[Geofence, ...] | None = None) -> bool:
    """True if the point is inside the Port of Hamburg area."""
    fence = locate(fences or hamburg_geofences(), lat, lon)
    return fence is not None and fence.kind == "port"


def is_arrived(ship: dict, fences: tuple[Geofence, ...] | None = None) -> bool:
    """
    The one Arrived rule (GLOSSARY.md: Arrived), used by the dashboard and by state/port_calls.py:
    moored, or not moving and not at anchor (is_moored), inside the Port of Hamburg area.
    """
    return is_moored(ship) and in_port_of_hamburg(ship["lat"], ship["lon"], fences)


def container_guess(ship: dict) -> dict:
    """
    Decide 'Container ship?' for one ship, with the reason, in plain words.
    Rules, first match wins:
      1. Reported type is not cargo (tug, ferry, tanker...)       -> Unlikely
      2. Name starts/ends with a container line's word            -> Likely (line from the name)
         (weak words like EXPRESS only count for reported cargo types)
      3. Cargo or unknown-type ship moored at a container terminal -> Likely (line unknown)
      4. Anything else                                             -> Unknown
    Returns: label (shown in the table), verdict (Likely/Unknown/Unlikely), likely (True/False),
    line (or None), reason.
    """
    cargo = is_cargo_type(ship.get("ship_type"))
    match = shipping_line(ship.get("name"))

    if cargo is False:
        return {"label": f"{CONTAINER_UNLIKELY}, type {ship.get('ship_type')}", "verdict": CONTAINER_UNLIKELY,
                "likely": False, "line": None,
                "reason": f"The ship reports AIS type {ship.get('ship_type')}, which is not a cargo ship. "
                          "Crews set this type themselves, so it can be wrong."}

    if match:
        line_name, matched_word = match
        if matched_word not in config.WEAK_LINE_WORDS or cargo is True:
            return {"label": f"{CONTAINER_LIKELY}, by name", "verdict": CONTAINER_LIKELY, "likely": True,
                    "line": line_name,
                    "reason": f"The name contains \"{matched_word}\", a word used by {line_name} container ships."}

    terminal = container_terminal(ship.get("lat"), ship.get("lon"))
    if terminal and is_moored(ship):
        kind = "Cargo ship" if cargo else "Ship with no reported type"
        return {"label": f"{CONTAINER_LIKELY}, berth at {terminal.split(' (')[0]}", "verdict": CONTAINER_LIKELY,
                "likely": True, "line": None,
                "reason": f"{kind} moored at the {terminal} container terminal. "
                          "The berth does not tell us the shipping line."}

    return {"label": CONTAINER_UNKNOWN, "verdict": CONTAINER_UNKNOWN, "likely": False, "line": None,
            "reason": "AIS does not say what a ship carries, and neither the name nor the berth gives a clue."}


# ---------------------------------------------------------------------------
# 7. The main check: one row of results per ship
# ---------------------------------------------------------------------------
# The risk flags (see GLOSSARY.md). The symbols are internal codes; app.py turns them into coloured labels.
#   🔴 Likely late   🟡 Check (Waiting, No ETA, Data too old)   🟢 On track
#   ⚫ In another port (moored elsewhere, working cargo: normal)   ⚪ Arriving (final approach)   🔵 Arrived (moored in Hamburg)
FLAG_ORDER = {"🔴": 0, "🟡": 1, "🟢": 2, "⚫": 3, "⚪": 4, "🔵": 5}
LIKELY_LATE, CHECK, ON_TRACK = "🔴", "🟡", "🟢"
IN_ANOTHER_PORT, ARRIVING, ARRIVED = "⚫", "⚪", "🔵"
ARRIVAL_FLAGS = (ARRIVING, ARRIVED)   # ships at or very close to Hamburg: nothing left to judge
NO_ETA_TO_JUDGE = ARRIVAL_FLAGS + (IN_ANOTHER_PORT,)   # ...plus ships still in another port (departure unknown)
CHART_FLAGS = (LIKELY_LATE, CHECK, ON_TRACK, IN_ANOTHER_PORT)   # ships still to come, shown on the approach chart


def assess_ship(ship: dict, now: datetime | None = None, settings: dict | None = None) -> dict:
    """Run all checks on one ship and return one row for the dashboard table."""
    now = now or datetime.now(timezone.utc)
    s = {
        "late_threshold_h": config.LATE_THRESHOLD_HOURS,
        "stale_after_h": config.STALE_AFTER_HOURS,
        **(settings or {}),
    }

    lat, lon = ship["lat"], ship["lon"]
    last_seen = parse_time(ship.get("last_position_utc")) or now
    age_h = max(0.0, (now - last_seen).total_seconds() / 3600)
    route = route_to_hamburg(lat, lon)
    total_nm = route["sea_nm"] + route["slow_nm"]

    # --- Which speed do we trust? ---
    sog = ship.get("sog")
    moored_here = is_moored(ship)                      # status "moored", or not moving at all
    in_another_port = ship.get("nav_status") == NAV_MOORED      # the crew says "moored" (used when not in Hamburg)
    waiting = (sog is not None and sog < 1.0) or ship.get("nav_status") == NAV_AT_ANCHOR
    stopped = waiting or in_another_port               # not moving, for whatever reason (used by eta_model.py)
    speed = usable_speed(sog)
    speed_note = "current speed" if speed == sog else "typical speed (current speed not usable)"

    # --- Calculated ETA: from the time of the last position, not from now ---
    hours_to_go = route["sea_nm"] / speed + route["slow_hours"] + config.PILOT_AND_BERTH_BUFFER_HOURS
    calc_eta = last_seen + timedelta(hours=hours_to_go)
    reported_eta = parse_ais_eta(ship.get("eta"), now)
    delay_h = (calc_eta - reported_eta).total_seconds() / 3600 if reported_eta else None

    # --- Decide the flag (first rule that matches wins) ---
    near_hamburg = total_nm <= config.ARRIVED_WITHIN_NM
    at_anchor = ship.get("nav_status") == NAV_AT_ANCHOR
    stale = age_h > s["stale_after_h"]
    if near_hamburg and is_arrived(ship):
        flag, label = "🔵", "Arrived"
        reason = (f"Ship is moored, or not moving (under {STOPPED_KN} kn) and not at anchor, inside the Port of "
                  f"Hamburg area (a rough outline, not the berths), within {config.ARRIVED_WITHIN_NM} nm of Hamburg.")
    elif near_hamburg and at_anchor:
        flag, label = "🟡", "Waiting"
        reason = ("Ship is at anchor close to Hamburg, probably waiting for a berth, the tide or a pilot. "
                  "It has not arrived until it is moored.")
    elif near_hamburg:
        flag, label = "⚪", "Arriving"
        reason = ("Ship is not moving close to Hamburg, but outside the Port of Hamburg area (for example on the "
                  "Elbe off Wedel), so we don't count it as arrived." if moored_here
                  else "Ship is on its final approach, close to the Port of Hamburg.")
    elif stale:
        flag, label = "🟡", "Data too old"
        reason = f"Last position is {age_h:.0f} h old. The ship may have left our receiver range."
    elif in_another_port:
        flag, label = "⚫", "In another port"
        reason = ("Ship is moored at a berth in another port, probably working cargo before it sails on to "
                  "Hamburg. Its departure time is unknown, so we can't judge its ETA yet.")
    elif waiting:
        flag, label = "🟡", "Waiting"
        reason = ("Ship is at anchor or not moving at sea. It may be waiting for a berth, the tide or a pilot, "
                  "so add waiting time to any ETA.")
    elif reported_eta is None:
        flag, label = "🟡", "No ETA sent"
        reason = "The crew has not entered a valid ETA, so we can't compare."
    elif reported_eta < last_seen:
        # Judged at the last position, not now: an ETA that passed since then proves nothing about the ship.
        passed_reason = (f"Its reported ETA had already passed when we last saw it, {total_nm:.0f} nm from "
                         f"Hamburg. At {speed:.1f} kn it needs {hours_to_go:.0f} h more, about {delay_h:.0f} h "
                         f"after that ETA")
        if delay_h > s["late_threshold_h"]:
            flag, label, reason = "🔴", f"Likely late (~{delay_h:.0f} h)", passed_reason + "."
        else:
            flag, label = "🟡", "Reported ETA passed, under the late limit"
            reason = f"{passed_reason}, within the late limit of {s['late_threshold_h']:.0f} h."
    elif delay_h > s["late_threshold_h"]:
        flag, label = "🔴", f"Likely late (~{delay_h:.0f} h)"
        reason = (f"At {speed:.1f} kn it needs {hours_to_go:.0f} h for {total_nm:.0f} nm. "
                  f"That is {delay_h:.0f} h later than the ETA the crew reported.")
    elif delay_h < -2 * s["late_threshold_h"]:
        flag, label = "🟢", "On track (may be early)"
        reason = (f"At {speed:.1f} kn it could arrive {abs(delay_h):.0f} h before its reported ETA. "
                  "It may slow down to save fuel or match its berth window.")
    else:
        flag, label = "🟢", "On track"
        reason = f"Reported ETA fits the distance at {speed:.1f} kn (difference {delay_h:+.0f} h)."
    if near_hamburg and stale:     # keeps its flag (nothing left to judge), but must not look current
        label = f"{label}, last seen {age_text(age_h)} ago"
        since = "left" if flag in ARRIVAL_FLAGS else "berthed or left"     # at anchor: not arrived yet
        reason += f" We last saw it {age_text(age_h)} ago, so it may have {since} since."

    container = container_guess(ship)

    return {
        "Flag": flag,
        "Status": label,
        "Ship": ship.get("name") or f"MMSI {ship.get('mmsi')}",
        "Container ship?": container["label"],
        "Shipping line": container["line"] or "—",
        "Container reason": container["reason"],
        "Container verdict": container["verdict"],
        "container_likely": container["likely"],
        "calc_hours": round(hours_to_go, 2),      # used by the experimental ML estimate (eta_model.py)
        "stopped": bool(stopped),
        "calc_eta_utc": calc_eta,
        "length_m": ship.get("length_m"),          # ship size, for unloading and delay-cost estimates
        "Where": route["area"],
        "Distance (nm)": round(total_nm),
        "Speed (kn)": round(sog, 1) if sog is not None else None,
        "Reported ETA": nice_time(reported_eta),
        "Calculated ETA": nice_time(calc_eta),
        "Difference (h)": round(delay_h) if delay_h is not None else None,
        "Why": reason,
        "Route note": route_note(ship),
        "Route ahead": " → ".join(route["via"]),
        "Speed used": speed_note,
        "Position age (h)": round(age_h, 1),
        "stale_position": stale,                  # older than the position-age limit (unrounded)
        "Destination typed": ship.get("destination", ""),
        "MMSI": ship.get("mmsi"),
        "IMO": ship.get("imo") or None,
        "lat": lat,
        "lon": lon,
        "_sort": (FLAG_ORDER.get(flag, 9), -(delay_h or 0)),
    }


def assess_all(ships: list[dict], now: datetime | None = None, settings: dict | None = None) -> list[dict]:
    rows = [assess_ship(s, now, settings) for s in ships if s.get("lat") is not None]
    rows.sort(key=lambda r: r["_sort"])
    for r in rows:
        r.pop("_sort")
    return rows


# ---------------------------------------------------------------------------
# 8. Sentences the page writes about its own results and method
# ---------------------------------------------------------------------------
# Pure functions, so a test can check that every number in a sentence comes from the data or from config.py.
def ships_on_their_way(flags: list[str]) -> int:
    """Ships still to come: everything except Arriving and Arrived. Ships in another port are still on their way."""
    return sum(1 for flag in flags if flag not in ARRIVAL_FLAGS)


def stale_near_hamburg(rows: list[dict]) -> int:
    """Arriving or Arrived ships whose last position is older than the position-age limit (they keep their flag)."""
    return sum(1 for row in rows if row["Flag"] in ARRIVAL_FLAGS and row["stale_position"])


def headline_sentence(late: int, on_their_way: int) -> str:
    """The page's headline: the answer itself, in one sentence. Counts only ships still on their way."""
    if on_their_way == 0:
        return "No ships are still on their way to Hamburg."
    if on_their_way == 1:
        return ("The one ship still on its way looks likely to berth late." if late
                else "The one ship still on its way does not look likely to berth late.")
    if late == 0:
        return f"None of the {on_their_way} ships still on their way look likely to berth late."
    verb = "looks" if late == 1 else "look"
    return f"{late} of the {on_their_way} ships still on their way {verb} likely to berth late."


def late_rule_sentence(limit_h: float) -> str:
    """The rule behind 'likely late', written under the headline."""
    return f"Likely late = our calculated ETA is more than {limit_h:g} h after the ETA the crew reported."


def lede_sentence(check: int, on_track: int, another_port: int, reaching: int, stale_near: int, limit_h: float,
                  containers: int, total: int) -> str:
    """The line under the headline. With the late ships in the headline, its numbers add up to the legend total."""
    def counted(n: int, one: str, many: str) -> str:
        return f"{n} {one if n == 1 else many}"

    parts = [counted(check, "needs a closer look", "need a closer look"),
             counted(on_track, "is on track", "are on track"),
             counted(another_port, "is still in another port", "are still in another port")]
    if reaching:     # left out when none are shown (e.g. hidden by a sidebar filter): "0 more" would read as none exist
        old = f" ({stale_near} of them last seen over {limit_h:g} h ago)" if stale_near else ""
        parts.append(counted(reaching, "more has reached or is reaching", "more have reached or are reaching")
                     + f" Hamburg{old}")
    containers_text = counted(containers, f"of the {total} is likely a container ship",
                              f"of the {total} are likely container ships")
    return f"{', '.join(parts[:-1])}, and {parts[-1]}. {containers_text}."


def pilot_station_hours() -> float:
    """
    Hours the river leg and the pilot and berthing buffer add after the Elbe entrance. A ship that reports the
    time it reaches the pilot station (not the berth) uses this much of the late limit even when punctual.
    """
    return route_to_hamburg(*config.ELBE_ENTRANCE)["slow_hours"] + config.PILOT_AND_BERTH_BUFFER_HOURS


def ml_is_better(model: dict | None) -> bool:
    """True when the ML ETA's measured error is smaller than the calculated ETA's."""
    return bool(model and model["model_mae_h"] is not None and model["calculated_mae_h"] is not None
                and model["model_mae_h"] < model["calculated_mae_h"])


def _ml_verdict(model: dict) -> str:
    """Says only what was measured: a lower average error on these ships, not "more accurate" in general."""
    if ml_is_better(model):
        return f"lower average error on these {model['ships']} ships"
    return "not lower yet, so trust the calculated ETA"


def ml_accuracy(model: dict | None) -> str:
    """One line comparing the ML ETA's measured error with the calculated ETA's, shown wherever ML ETAs appear."""
    if not model or model["model_mae_h"] is None or model["calculated_mae_h"] is None:
        return "The ML ETA needs more arrivals before its accuracy can be measured."
    return (f"The experimental ML ETA is off by {model['model_mae_h']:.1f} h on average, against "
            f"{model['calculated_mae_h']:.1f} h for the calculated ETA ({_ml_verdict(model)}). "
            f"It learned from {model['ships']} ships.")


def eta_error_caption(model: dict | None, max_days: float) -> str:
    """How far off the ETAs have been, for the line under the ships table. max_days: longest lead time counted."""
    if not model or model["calculated_mae_h"] is None:
        return "The error of the calculated ETA is not measured yet."
    window = f"Averaged over sightings up to {max_days:g} days before arrival."
    if model["model_mae_h"] is None:
        return f"The calculated ETA has been off by {model['calculated_mae_h']:.1f} h on average. {window}"
    return (f"On average the calculated ETA has been off by {model['calculated_mae_h']:.1f} h and the experimental "
            f"ML ETA by {model['model_mae_h']:.1f} h ({_ml_verdict(model)}). {window}")
