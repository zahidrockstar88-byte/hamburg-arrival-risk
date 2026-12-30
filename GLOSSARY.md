# Hamburg Arrival Risk Monitor

Watches ships on their way to the Port of Hamburg and flags the ones whose own arrival time doesn't fit
the distance still to go.

## Ships

**Hamburg-bound ship**:
A ship whose crew-entered final destination means Hamburg. A voyage that only passes through Hamburg on the
way somewhere else is not Hamburg-bound.
_Avoid_: Inbound ship, arriving ship

**Container ship (likely)**:
A Hamburg-bound ship judged to probably carry containers, from its name or from being moored at a container
terminal. Always a judgement, never a fact reported by the ship.
_Avoid_: Box ship, containership (as a certain fact)

**Shipping line**:
The carrier that runs a ship's service and sells its cargo space, such as MSC or Maersk. Not the ship's owner,
not the owner of the containers, and not the owner of the cargo.
_Avoid_: Carrier (in UI text), operator, owner, company

## Arrival

**Arrival**:
The moment a Hamburg-bound ship is moored at a berth in the Port of Hamburg. Every ETA, every accuracy check and
every "late" judgement refers to this moment.
_Avoid_: Arrival at the pilot station, entering the port area, reaching the Elbe

**Arriving**:
A Hamburg-bound ship on its final approach, close to Hamburg, that is not yet moored inside the Port of Hamburg area:
still moving, or stopped just outside that area (e.g. on the Elbe off Wedel).
_Avoid_: Arrived (unless moored inside the Port of Hamburg area)

**Arrived**:
A Hamburg-bound ship that has made its arrival: moored at a Hamburg berth. The dashboard can't yet check the
berth itself, so its Arrived flag means moored, or not moving (under 0.5 kn) and not at anchor, inside the Port
of Hamburg area (a rough, provisional box in geo/geofences.geojson). The dashboard and the port-call records use this same rule.
_Avoid_: In port (ambiguous: anchored ships are also "in port")

**Reported ETA**:
The arrival time the ship's crew entered themselves and broadcasts.
_Avoid_: ETA (on its own), crew ETA, AIS ETA

**Calculated ETA**:
The arrival time worked out from the distance still to go along the sea route and the ship's speed.
_Avoid_: Predicted ETA, real ETA, correct ETA

**ML ETA**:
An experimental arrival time that corrects the calculated ETA using what happened to earlier ships. Always shown
as experimental, next to its measured error.
_Avoid_: Predicted ETA, AI ETA

## Not moving

**Waiting**:
A Hamburg-bound ship that is not moving at sea or at anchor, usually waiting for a berth, the tide or a pilot.
A delay signal.
_Avoid_: Stopped, idle, anchored (when the reason is unknown)

**In another port**:
A Hamburg-bound ship moored at a berth somewhere else, working cargo before it sails on to Hamburg. Normal, not
a delay signal.
_Avoid_: Stopped, waiting, delayed

**Promised ETA**:
The reported ETA a ship gave the first time we saw it before it reached Hamburg (any sighting that is not yet
Arriving or Arrived, which may be in another port or at anchor). The shipping-line scorecard checks arrivals
against it.
_Avoid_: Scheduled arrival (the published schedule is something else)

**Schedule reliability**:
The share of judged arrivals that berthed within a day of their promised ETA, per shipping line.
_Avoid_: On-time performance (when it means something measured differently)

**Berthing window**:
The time span in which a ship must have berthed: after the last time we saw it not yet Arrived (it may
already have been Arriving), and no later than the first time we saw it Arrived.
_Avoid_: Arrival time (when only the window is known)

## After the berth

**Container availability**:
The time from which a container unloaded in Hamburg can be collected by truck: after unloading and yard
release.
_Avoid_: Discharge time (that's when it leaves the ship)

**Delay cost**:
The estimated cost of a ship that is likely to berth later than the ETA its crew reports now: the ship's time
plus the capital tied up in its Hamburg cargo.
_Avoid_: Demurrage, detention (fees for containers left at the terminal or returned late, after unloading)

## Routes and emissions

**Cape detour**:
The extra distance and time of sailing from Asia to Hamburg around the Cape of Good Hope instead of through
the Suez Canal.
_Avoid_: Diversion, rerouting (when the specific detour is meant)

**EU ETS cost**:
What a ship pays for its CO2 under the EU Emissions Trading System: half of the emissions on a voyage into
the EU, all of them between EU ports.
_Avoid_: Carbon tax

**Slow steaming**:
Sailing deliberately slower than a ship can, to burn less fuel and emit less CO2, at the cost of arriving later.
_Avoid_: Delay (it is a choice, not a disruption)

## Risk

**Risk flag**:
The judgement shown for each ship: Likely late, Check, On track, In another port, Arriving or Arrived.
It is a warning, not a forecast.
Check covers a stale position away from Hamburg, a ship waiting, no reported ETA, and a reported ETA that had
already passed but is within the late limit.
_Avoid_: Prediction, status (when meaning the flag)

**Stale position**:
A ship's last known position that is too old to trust for judging its arrival.
Ships near Hamburg (Arrived, Arriving or Waiting) keep their flag with a stale position; their status says when
we last saw them.
_Avoid_: Old data, lost ship

**Collection age**:
How long ago the newest ship position arrived, across all ships. A high age means that
collections did not run, or that they ran but received no ships bound for Hamburg;
a single ship can still have a stale position when the collection age is small.
_Avoid_: Live data, real-time

**Paused data**:
A period in which the data source delivers (almost) no ships near Hamburg. The page then says so and gives no
verdict in its headline. It is switched on and off by hand (`DATA_PAUSED` in `config.py`).
_Avoid_: Offline, outage

**Stale destination**:
A destination that still means Hamburg after the ship has already left Hamburg on this voyage. The ship no
longer counts as Hamburg-bound until it changes its destination or comes back into the Elbe from outside.
_Avoid_: Wrong destination, false destination

## Route

**Chokepoint**:
A narrow or exposed passage on the way to Hamburg where conflict, closure or congestion can change routes and
arrival times, such as the Red Sea or the Strait of Hormuz.
_Avoid_: Risk zone, hotspot

**Disruption**:
A reported event that can delay ships on the way to Hamburg: a storm, strike, closure, congestion, accident or
attack.
_Avoid_: Incident, news (when meaning the event itself)

## Data

**Snapshot**:
One saved picture of every Hamburg-bound ship at a moment in time. Snapshots taken one after another are the
project's only record of what happened to a ship.
_Avoid_: Run, dump, export
