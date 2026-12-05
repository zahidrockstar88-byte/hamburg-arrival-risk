# System design

## What the product does

A public dashboard that watches cargo and container ships bound for the Port of Hamburg, checks whether the
ETA each crew reports is realistic, and flags ships likely to berth late. It adds the cost of a delay, an
after-berth timeline, route scenarios and disruption news. "Arrival" always means moored at a Hamburg berth
([ADR 0001](adr/0001-arrival-means-berthing.md)).

## Users and workflows

| User | Workflow |
|---|---|
| Importer or forwarder | See which Hamburg-bound ships will be late, and when containers are likely ready |
| Terminal or port planner | Watch the queue at anchor and arrivals in the next days |
| Procurement | Compare how reliably shipping lines meet their reported ETAs |
| Recruiter or examiner | Understand the method and its measured accuracy |

There are no accounts today. Everyone sees the same public data.

## Tenancy and data sensitivity

- Single tenant, no `organization_id`, no logins (see [ADR 0002](adr/0002-collection-storage-and-hosting.md)).
- Data is broadcast AIS from commercial ships, public water levels and weather, and public news headlines.
  Small private boats (AIS class B) are not stored.
- AIS text is untrusted input: it is cleaned on ingest and escaped on display (`safety.py`).

## Scale (year one)

- A few hundred tracked ships at a time near Hamburg; about 15–25 berthings a day (estimate).
- Stage 1: about 3–4 MB of positions a day in a free hosted Postgres.
- Stage 2: about 18 MB a day on a small server, raw positions kept 13 months.

## Components

| Component | Stage 1 (€0) | Stage 2 (~€20) |
|---|---|---|
| AIS collector | GitHub Actions, 15 min, scheduled every 3 h (1–3 runs a day in practice) | systemd service, continuous |
| Database | Neon free Postgres | Postgres 16 on the server |
| Port-call state machine (`state/`) | Runs after each collection | Runs every 5 min |
| Geofences (`geo/`) | GeoJSON in the repo | Same |
| Dashboard | Streamlit Community Cloud; reads data/ships.json, and the database only for ships that already left Hamburg (reading positions from the database is planned) | Same, reads a read-only API |

## Out of scope for now

- User accounts, alerts, payments, multi-tenancy (P5 at the earliest)
- Paid AIS data and open-ocean (satellite) tracking of Asia legs
- Ports other than Hamburg
- Container- or cargo-level tracking (bills of lading are confidential)
- Language-model features (P5, cost-capped, only from computed data)
