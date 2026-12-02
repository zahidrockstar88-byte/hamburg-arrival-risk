"""
state/job.py - Runs the port-call state machine on a ship's new sightings and says what to save.

Pure, like state/port_calls.py: no database here (db/tracks.py loads the saved track, calls this, and
saves the result). Sightings go through port_calls.step() one at a time, so a ship that arrives and
leaves between two runs still ends up with one complete Hamburg call holding both time windows.

Calls are identified by a key: the database id of a call that is already saved, or "new-1", "new-2"
for calls this run created. db/tracks.py turns the new keys into ids when it saves them.
"""

from __future__ import annotations

from dataclasses import dataclass

from geo.geofences import Geofence
from state.port_calls import HamburgCall, Sighting, Track, step

CallKey = int | str     # saved id, or "new-N"


@dataclass(frozen=True)
class Progress:
    track: Track | None                    # None only if there were no sightings for a new ship
    calls: dict[CallKey, HamburgCall]      # every call created or changed, in its latest version
    open_key: CallKey | None               # the call the ship is in now
    last_key: CallKey | None               # its most recent finished call


def advance(track: Track | None, open_id: int | None, last_id: int | None,
            sightings: list[Sighting], fences: tuple[Geofence, ...]) -> Progress:
    """
    Apply new sightings to a saved track. `open_id` and `last_id` are the database ids of the track's
    open_call and last_call (None if it has none). Sightings that are not newer than the track change nothing.
    """
    if track is not None and (track.open_call is None) != (open_id is None):
        raise ValueError("the saved track and its open call id disagree")
    open_key, last_key = open_id, last_id
    calls: dict[CallKey, HamburgCall] = {}
    created = 0
    for s in sorted(sightings, key=lambda x: x.ts):
        before = track.open_call if track else None
        track, _ = step(track, s, fences)
        after = track.open_call
        if before is None and after is not None:          # arrived (or already berthed when first seen)
            created += 1
            open_key = f"new-{created}"
            calls[open_key] = after
        elif before is not None and after is None:        # departed: the call is finished
            calls[open_key] = track.last_call
            open_key, last_key = None, open_key
        elif after is not None and after != before:       # still in Hamburg: berthed again, or left the berth
            calls[open_key] = after
    return Progress(track=track, calls=calls, open_key=open_key, last_key=last_key)
