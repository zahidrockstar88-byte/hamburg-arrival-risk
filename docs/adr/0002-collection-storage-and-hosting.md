# Collection, storage and hosting: free now, own server later

Date: 2026-11-25

## Context

Until now the collector listens to AISStream for 15 minutes, scheduled every 3 hours, in GitHub Actions
and commits `data/ships.json` to git. Training replays the git history. That has three limits:

- **Arrival times are coarse.** A berthing is seen only in the next snapshot, so its time is only known to
  within the gap between two runs. Every accuracy figure and every model label inherits that error.
  The schedule says every 3 hours, but GitHub delays or drops scheduled runs when it is busy. Measured
  over 18 Nov to 2 Dec 2026: 36 runs in 15 days (1 to 3 a day, not 8), a typical gap of 8.9 hours and
  a longest gap of 21.1 hours (a 25.9-hour gap followed on 3-4 Dec). One run (29 Nov, 17:57 UTC) also failed when AISStream refused
  connections with HTTP 503; the B4 collector retries instead of crashing.
- **No voyage state.** A ship counts as "bound for Hamburg" only because its destination text says so.
  A ship that has already left Hamburg but still broadcasts `DE HAM` is shown as Hamburg-bound and likely late
  (COSCO SHIPPING LEO, 17–18 Nov 2026).
- **Git is the database.** Every snapshot is a commit, so the repository grows forever and training slows down.

The budget is €0 a month for now and about €20 a month from roughly late February 2027.
GitHub's terms say Actions should not be used "as part of a serverless application" or for load that is
disproportionate to its benefit, so a near-continuous collector on Actions is not an option.

## Decision

Two stages, one codebase.

**Stage 1 (now, €0)**
- The collector keeps its current pace in GitHub Actions (15 minutes, scheduled every 3 hours; in practice
  1 to 3 runs a day, see Context).
- It writes positions, static data and events to a free hosted Postgres database (Neon) instead of git.
- A port-call state machine with geofences turns positions into arrival and departure events (waiting events come with the congestion work in P3).
- Every event stores its time window and its precision in hours, so coarse early labels can be weighted
  or left out later.
- The dashboard reads the database through one data-access module, cached for about an hour
  (the data only changes a few times a day).
- Schema changes are numbered SQL files in `db/migrations`, applied in order by `db/migrate.py`.
  They are forward only: a file that has run is never edited, and changes go in a new file.

> Status (Dec 2026): the collector writes to Neon as well as git; the dashboard still reads data/ships.json
> and uses the database only for ships that already left Hamburg; history and the ML model still read git.
> Moving those to the database is still to do.

**Stage 2 (from about late February 2027, about €20)**
- The same collector runs continuously on a small EU server as a systemd service.
- Postgres moves to that server (one `pg_dump`/restore; same schema).
- A read-only API with a bearer token sits between the server and the dashboard;
  only the data-access module changes.

## Considered options

- **Keep JSON in git.** Rejected: coarse labels, no voyage state, ever-growing repository.
- **Run the collector near-continuously in GitHub Actions.** Rejected: conflicts with GitHub's Actions terms.
- **Neon for continuous writes (stage 2).** Rejected: the free plan's 100 compute-hours a month are used up
  by a database that is written to around the clock.
- **Paid AIS data (MarineTraffic/Kpler).** Deferred: price by quote only; revisit after the model's own error
  is measured.

## Consequences

- Berthing times from stage 1 stay coarse: a berthing window is typically about 9 hours wide and can
  exceed 20 hours. The ingest_sessions table records every listening session, so the real gaps are
  measured rather than assumed. Short-horizon ETA accuracy (0–6 h) is only meaningful from stage 2 onward.
- Neon free-plan limits (checked 25 Nov 2026: 1 GB storage per project, 100 compute-hours a month)
  require downsampling to one position per minute per ship and a retention limit on raw positions.
- Hamburg is one port polygon, not one box per terminal (decided 25 Nov 2026): all 5,486 moored sightings
  of Hamburg-bound ships fall inside it, and nothing needs the terminal yet. Arrival records therefore say
  "berthed in Hamburg", not at which terminal; per-terminal areas come back if a feature needs them.
- No user accounts and no `organization_id` yet: the dashboard is public and holds no customer data.
  Accounts, tenancy and per-user authorization come with alerts (roadmap P5).
- The Neon project must be created on Postgres 16, the version CI tests against, so the move to the
  server stays one `pg_dump`/restore into the same major version.
- Every data source gets a licence record ([docs/licences.md](../licences.md)); Global Fishing Watch is
  not used because the app may become commercial. AISStream's terms for commercial use are not yet confirmed.
