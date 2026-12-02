"""
collector.py - Listens to live ship signals (AIS) and saves ships heading to Hamburg.

How to run it (in the VS Code terminal):
    python collector.py              -> listens for 15 minutes, then saves
    python collector.py --minutes 30 -> listens for 30 minutes
    python collector.py --forever    -> listens until stopped (for the own server, docs/adr/0002)

It always saves data/ships.json (the dashboard reads it). When DATABASE_URL is set (in .env or the
environment) it also writes to the database every few seconds (db/store.py).

You need a free API key from https://aisstream.io, saved in a file called .env:
    AISSTREAM_API_KEY=your_key_here

What AIS is: every large ship broadcasts its position, speed, destination and ETA
by radio. AISStream.io collects these signals from land-based receivers and
sends them to us over the internet.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import websockets
from dotenv import load_dotenv

import config
from db.store import CONNECTION_LOST, REFUSED, STOPPED, TIME_UP, TIMEOUT_S, DatabaseSink, last_heard
from risk import is_bound_for_hamburg, sea_area
from safety import COURSE_RANGE, SPEED_RANGE, clean_ais_text, clean_eta, clean_saved_ship, to_float, to_int


# ---------------------------------------------------------------------------
# Saving and loading
# ---------------------------------------------------------------------------
def load_store() -> dict:
    """
    Load ships saved by earlier runs, so data builds up over time.
    Each saved ship is checked again (safety.clean_saved_ship), because the file
    may contain ships saved by an older version without these checks.
    """
    if not config.LIVE_DATA_FILE.exists():
        return {}
    with open(config.LIVE_DATA_FILE, encoding="utf-8") as f:
        saved = json.load(f).get("ships", {})
    ships = {}
    for ship in (saved.values() if isinstance(saved, dict) else []):
        clean = clean_saved_ship(ship)
        if clean and clean["mmsi"]:
            ships[clean["mmsi"]] = clean
    return ships


def save_store(ships: dict) -> int:
    """
    Save only ships heading to Hamburg (keeps the file small)
    and forget ships we have not heard from for a long time.
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=config.FORGET_AFTER_HOURS)
    keep = {}
    for mmsi, ship in ships.items():
        if not is_bound_for_hamburg(ship.get("destination")) or ship.get("lat") is None:
            continue
        last = ship.get("last_position_utc")
        if last and datetime.fromisoformat(last) < cutoff:
            continue
        keep[mmsi] = ship

    config.DATA_DIR.mkdir(exist_ok=True)
    payload = {
        "meta": {"updated_utc": now.isoformat(timespec="seconds"), "source": "AISStream.io (live AIS)"},
        "ships": keep,
    }
    temp = config.LIVE_DATA_FILE.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)
    temp.replace(config.LIVE_DATA_FILE)   # replace in one step, so a crash never leaves half a file
    return len(keep)


# ---------------------------------------------------------------------------
# Reading one AIS message
# ---------------------------------------------------------------------------
def _meta_value(meta: dict, *names):
    """AISStream sometimes uses 'latitude', sometimes 'Latitude'. Accept both."""
    for name in names:
        if name in meta and meta[name] not in (None, ""):
            return meta[name]
    return None


def _length_from_dimension(dimension) -> int | None:
    """Ship length in metres from the AIS Dimension field (A + B), or None if missing or impossible."""
    dimension = _as_dict(dimension)
    bow, stern = to_int(dimension.get("A"), 0, 511), to_int(dimension.get("B"), 0, 511)
    if bow is None or stern is None:
        return None
    return to_int(bow + stern, 20, 460)          # the biggest ships are ~400 m


def _as_dict(value) -> dict:
    """Return the value if it is a dictionary, otherwise an empty one (so .get() never crashes)."""
    return value if isinstance(value, dict) else {}


def handle_message(ships: dict, msg: dict) -> None:
    """
    Update our list of ships with one incoming message.
    Everything in the message is untrusted (see safety.py), so every value is
    checked and cleaned before we keep it.
    """
    if not isinstance(msg, dict):
        return
    kind = msg.get("MessageType")
    meta = _as_dict(msg.get("MetaData"))
    body = _as_dict(_as_dict(msg.get("Message")).get(kind))

    # MMSI = the ship's 9-digit radio ID. We use it as the key, so it must be a real number.
    mmsi = to_int(_meta_value(meta, "MMSI") or body.get("UserID"), 1, 999_999_999)
    if mmsi is None:
        return
    mmsi = str(mmsi)
    ship = ships.setdefault(mmsi, {"mmsi": mmsi})

    name = clean_ais_text(_meta_value(meta, "ShipName", "shipname"), "name")
    if name:
        ship["name"] = name

    if kind == "PositionReport":
        lat = to_float(body.get("Latitude"), -90, 90)      # 91/181 means "position not available"
        lon = to_float(body.get("Longitude"), -180, 180)
        if lat is None or lon is None:
            return
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        ship.update({
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "sog": to_float(body.get("Sog"), *SPEED_RANGE),    # speed over ground, knots
            "cog": to_float(body.get("Cog"), *COURSE_RANGE),   # course over ground, degrees
            "nav_status": to_int(body.get("NavigationalStatus"), 0, 15),
            "last_position_utc": now,
        })
        if "first_seen_utc" not in ship:
            ship.update({"first_seen_utc": now, "first_seen_lat": lat, "first_seen_lon": lon})
        # Remember the areas the ship passed through, to guess its route later.
        area = sea_area(lat, lon)
        if area == "Mediterranean":
            ship["seen_in_mediterranean"] = True
        elif area == "Off West Africa":
            ship["seen_off_west_africa"] = True

    elif kind == "ShipStaticData":
        ship.update({
            "destination": clean_ais_text(body.get("Destination"), "destination"),
            "eta": clean_eta(body.get("Eta")),                 # {"Month":..,"Day":..,"Hour":..,"Minute":..}
            "ship_type": to_int(body.get("Type"), 0, 99),        # 70-79 = cargo ships (incl. container ships)
            "imo": to_int(body.get("ImoNumber"), 1, 9_999_999),  # 7-digit ship ID
            "callsign": clean_ais_text(body.get("CallSign"), "callsign"),
            "draught_m": to_float(body.get("MaximumStaticDraught"), 0, 25.5),
            # Length = distance from the GPS antenna to the bow (A) + to the stern (B). Used to estimate size.
            "length_m": _length_from_dimension(body.get("Dimension")),
            "name": clean_ais_text(body.get("Name"), "name") or ship.get("name", ""),
            "last_static_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })


# ---------------------------------------------------------------------------
# Listening loop
# ---------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(timezone.utc)


def forget_old(ships: dict, now: datetime) -> None:
    """
    Drop ships not heard from for FORGET_AFTER_HOURS, so a collector that never stops doesn't grow forever.
    Used only by --forever; a 15-minute run keeps everything it loaded, as before.
    """
    cutoff = now - timedelta(hours=config.FORGET_AFTER_HOURS)
    for mmsi in list(ships):
        heard = last_heard(ships[mmsi])
        if heard is None or heard < cutoff:
            del ships[mmsi]


def reconnect_wait(failures: int) -> float:
    """Seconds to wait after the given number of failed connections in a row: 5, 10, 20 ... up to 300."""
    return min(config.RECONNECT_FIRST_WAIT_S * 2 ** (failures - 1), config.RECONNECT_MAX_WAIT_S)


async def listen(api_key: str, minutes: float | None, sink=None,
                 connect=websockets.connect, sleep=asyncio.sleep) -> None:
    """
    Listen for `minutes`, or forever when minutes is None (the own server, docs/adr/0002).
    Saves the JSON file every minute. With a database sink (db/store.py) it also writes to the
    database every DB_FLUSH_SECONDS and logs each connection as a listening session.
    `connect` and `sleep` are parameters so tests can use a fake websocket and skip the waits.
    """
    ships = load_store()
    print(f"Loaded {len(ships)} Hamburg-bound ships from earlier runs.")
    if sink:
        sink.already_written(ships)
    end_time = None if minutes is None else time.monotonic() + minutes * 60
    last_save = time.monotonic()
    received = 0
    failures = 0      # failed connections in a row

    def time_is_up() -> bool:
        return end_time is not None and time.monotonic() >= end_time

    subscription = {
        "APIKey": api_key,
        "BoundingBoxes": config.BOUNDING_BOXES,
        "FilterMessageTypes": ["PositionReport", "ShipStaticData"],
    }

    while not time_is_up():
        listening = False
        reason = TIME_UP
        session_messages = 0
        try:
            async with connect(config.AISSTREAM_URL, max_size=2**22,
                               open_timeout=config.AISSTREAM_OPEN_TIMEOUT_S) as ws:
                await ws.send(json.dumps(subscription))   # must be sent within 3 seconds
                print("Connected. Listening for ships... (press Ctrl+C to stop early)")
                listening = True
                if sink:
                    sink.start_session(_now())
                last_flush = time.monotonic()
                while not time_is_up():
                    timeout = 30 if end_time is None else max(0.1, min(30, end_time - time.monotonic()))
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                    except asyncio.TimeoutError:
                        raw = None
                    try:
                        msg = json.loads(raw) if raw is not None else None
                    except (TypeError, ValueError):
                        msg = None                            # not valid JSON: ignore it
                    if isinstance(msg, dict) and "error" in msg:
                        reason = REFUSED
                        sys.exit(f"AISStream refused the connection: {str(msg['error'])[:200]!r}\n"
                                 "Check that your API key in .env is correct.")
                    if isinstance(msg, dict):
                        handle_message(ships, msg)
                        received += 1
                        session_messages += 1
                        failures = 0

                    if sink and time.monotonic() - last_flush >= config.DB_FLUSH_SECONDS:
                        sink.flush(ships, session_messages, _now())
                        last_flush = time.monotonic()
                    if time.monotonic() - last_save > 60:   # save every minute
                        if end_time is None:
                            forget_old(ships, _now())
                        saved = save_store(ships)
                        left = "" if end_time is None else f" | {(end_time - time.monotonic()) / 60:.0f} min left"
                        print(f"  {received:,} messages | {len(ships):,} ships seen | "
                              f"{saved} heading to Hamburg{left}")
                        last_save = time.monotonic()
        # InvalidHandshake: AISStream answered but refused the websocket (e.g. HTTP 503 during an outage).
        # A handshake that takes longer than AISSTREAM_OPEN_TIMEOUT_S raises TimeoutError, a kind of OSError.
        except (websockets.ConnectionClosed, websockets.InvalidHandshake, OSError) as error:
            reason = CONNECTION_LOST
            failures += 1
            print(f"Connection lost ({error}). Reconnecting in {reconnect_wait(failures):.0f} seconds...")
        except BaseException:                 # Ctrl+C, a stopped job, or the refusal above
            if reason != REFUSED:
                reason = STOPPED
            raise
        finally:
            if sink and listening:
                sink.flush(ships, session_messages, _now())
                sink.end_session(reason, _now())
        if reason == CONNECTION_LOST:
            wait = reconnect_wait(failures)
            if end_time is not None:          # never wait past the end of a timed run
                wait = min(wait, max(0.0, end_time - time.monotonic()))
            await sleep(wait)

    saved = save_store(ships)
    print(f"\nDone. {received:,} messages received. {saved} Hamburg-bound ships saved to {config.LIVE_DATA_FILE}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect live AIS data for ships heading to Hamburg.")
    parser.add_argument("--minutes", type=float, default=config.DEFAULT_RUN_MINUTES,
                        help=f"How long to listen (default {config.DEFAULT_RUN_MINUTES})")
    parser.add_argument("--forever", action="store_true",
                        help="Listen until stopped (for the own server, docs/adr/0002); --minutes is ignored")
    args = parser.parse_args()

    load_dotenv(config.PROJECT_DIR / ".env")
    api_key = os.getenv("AISSTREAM_API_KEY", "").strip()
    if not api_key or api_key == "paste_your_key_here":
        sys.exit("No API key found.\n"
                 "1. Get a free key at https://aisstream.io\n"
                 "2. Open the file .env in this folder\n"
                 "3. Put your key after AISSTREAM_API_KEY=  and save the file.")

    sink = None
    database_url = os.getenv("DATABASE_URL", "").strip()
    if database_url:
        import psycopg   # only needed when writing to the database
        # prepare_threshold=None: no server-side prepared statements, which some connection poolers reject.
        sink = DatabaseSink(lambda: psycopg.connect(database_url, autocommit=True, prepare_threshold=None,
                                                    connect_timeout=TIMEOUT_S))
        print("DATABASE_URL is set: also writing to the database.")

    try:
        asyncio.run(listen(api_key, None if args.forever else args.minutes, sink))
    except KeyboardInterrupt:
        print("\nStopped early. Data saved up to the last minute is kept.")
    finally:
        if sink:
            sink.close()


if __name__ == "__main__":
    main()
