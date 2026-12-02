# Collection, storage and hosting: free now, own server later

Date: 2026-11-25

## Context

Until now the collector listens to AISStream for 15 minutes every 3 hours in GitHub Actions and commits
`data/ships.json` to git. Training replays the git history. That has three limits:

- **Arrival times are coarse.** A berthing is seen only in the next snapshot, so its time is known to within
  a window of up to 3 hours. Every accuracy figure and every model label inherits that error.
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
- The collector keeps its current pace in GitHub Actions (15 minutes every 3 hours).
- It writes positions, static data and events to a free hosted Postgres database (Neon) instead of git.
- A port-call state machine with geofences turns positions into arrival and departure events (waiting events come with the congestion work in P3).
- Every event stores its time window and its precision in hours, so coarse early labels can be weighted
  or left out later.
- The dashboard reads the database through one data-access module, cached for about an hour
  (the data only changes every 3 hours).
- Schema changes are numbered SQL files in `db/migrations`, applied in order by `db/migrate.py`.
  They are forward only: a file that has run is never edited, and changes go in a new file.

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

- Berthing times from stage 1 stay coarse (window up to 3 hours). Short-horizon ETA accuracy (0–6 h)
  is only meaningful from stage 2 onward.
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
