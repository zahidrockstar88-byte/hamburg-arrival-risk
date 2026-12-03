"""
db/read.py - What the dashboard reads from the database (ADR 0002: one data-access module).

For now one question: which ships have already left Hamburg but still broadcast it as their destination?
The state job (db/tracks.py) marks them in vessel_tracks.destination_stale (GLOSSARY.md: Stale destination).
The dashboard leaves them out, so a ship that has gone can't show up as a late Hamburg-bound ship.
"""

from __future__ import annotations

STALE_DESTINATIONS = "SELECT mmsi, destination FROM vessel_tracks WHERE destination_stale"
TIMEOUT = "10s"      # a slow database must not hold up the page


def ships_that_left_hamburg(conn) -> dict[str, str]:
    """{mmsi: the destination it was still broadcasting when the state job last saw it}."""
    with conn.transaction():
        conn.execute("SELECT set_config('statement_timeout', %s, true)", (TIMEOUT,))
        return {str(mmsi): destination for mmsi, destination in conn.execute(STALE_DESTINATIONS)}


def split_left_hamburg(ships: list[dict], left: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """
    (still Hamburg-bound, already left Hamburg). A ship only counts as "already left" while its destination is
    the same text the state job flagged: if the crew has typed a new one since, the flag no longer applies
    (GLOSSARY.md: "until it changes its destination"). Note the state job is stricter: it keeps the flag while
    the new text still means Hamburg (e.g. "DE HAM" to "DEHAM"), so here such a ship is counted again.
    """
    still, gone = [], []
    for ship in ships:
        flagged = left.get(str(ship.get("mmsi")))
        (gone if flagged is not None and flagged == ship.get("destination") else still).append(ship)
    return still, gone
