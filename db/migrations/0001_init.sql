-- 0001_init.sql - First schema: ships, their AIS reports, and the port-call state machine's output.
--
-- Forward only (docs/adr/0002): once this file has run on any database, never edit it.
-- Change the schema with a new file (0002_...). db/migrate.py stops if an applied file changed.
-- There is no "down" migration; in development, drop the tables by hand to start again.
--
-- AIS text (name, callsign, destination) is untrusted: it is cleaned by safety.py before insert.
-- Tables only arrive with the code that needs them. Later phases add their own migrations
-- (ingest gaps with the B4 collector; predictions, outcomes, schedules and weather later).

-- One row per ship, keyed by its 9-digit radio ID (MMSI). Static details are the latest known.
CREATE TABLE vessels (
    mmsi        integer PRIMARY KEY CHECK (mmsi BETWEEN 1 AND 999999999),
    imo         integer CHECK (imo BETWEEN 1 AND 9999999),
    name        text,
    callsign    text,
    ship_type   smallint CHECK (ship_type BETWEEN 0 AND 99),   -- 70-79 = cargo ships
    length_m    smallint CHECK (length_m BETWEEN 20 AND 460),  -- same range as collector.py
    first_seen  timestamptz NOT NULL,
    last_seen   timestamptz NOT NULL,
    CHECK (first_seen <= last_seen)
);

-- Position reports. The collector keeps at most one per ship per minute (ADR 0002, Neon storage limit).
-- Ranges match safety.py: SPEED_RANGE, COURSE_RANGE, and navigational status 0-15.
CREATE TABLE ais_positions (
    mmsi        integer NOT NULL REFERENCES vessels (mmsi),
    ts          timestamptz NOT NULL,
    lat         double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon         double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
    sog         real CHECK (sog BETWEEN 0 AND 102.2),          -- speed over ground, knots
    cog         real CHECK (cog BETWEEN 0 AND 359.9),          -- course over ground, degrees
    nav_status  smallint CHECK (nav_status BETWEEN 0 AND 15),
    PRIMARY KEY (mmsi, ts)                                     -- also serves "one ship's track in time order"
);
-- "Everything since the last run" and the retention delete scan by time. Rows arrive roughly in time
-- order, so a small BRIN index is enough. Retention is a DELETE, not monthly partitions: simpler at
-- about 1M rows a month, but deleted space is only reused, never handed back to Neon's 1 GB limit.
-- Switch to partitions if storage ever gets tight.
CREATE INDEX ais_positions_ts_brin ON ais_positions USING brin (ts);

-- Voyage data the crew types in. A new row only when something changed.
CREATE TABLE ais_static (
    mmsi          integer NOT NULL REFERENCES vessels (mmsi),
    ts            timestamptz NOT NULL,
    destination   text,
    eta_reported  timestamptz,      -- the reported ETA, given a year with risk.parse_ais_eta at time ts;
                                    -- an ETA that function can't read is stored as NULL
    draught_m     real CHECK (draught_m BETWEEN 0 AND 25.5),
    PRIMARY KEY (mmsi, ts)
);

-- One row per Hamburg call (state/port_calls.HamburgCall). Every event keeps its time window and the
-- window's width in hours (the precision), because sightings can be hours apart.
CREATE TABLE hamburg_calls (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    mmsi                integer NOT NULL REFERENCES vessels (mmsi),
    -- Berthing window (GLOSSARY.md). Both NULL when the ship was already berthed when first seen.
    berth_earliest      timestamptz,
    berth_latest        timestamptz,
    berth_precision_h   numeric GENERATED ALWAYS AS
                            (round(extract(epoch FROM berth_latest - berth_earliest) / 3600, 2)) STORED,
    last_berthed        timestamptz NOT NULL,   -- last sighting moored in Hamburg
    left_berth          timestamptz,            -- first sighting after that, no longer moored
    -- Departure window. Both NULL while the call is still open.
    depart_earliest     timestamptz,
    depart_latest       timestamptz,
    depart_precision_h  numeric GENERATED ALWAYS AS
                            (round(extract(epoch FROM depart_latest - depart_earliest) / 3600, 2)) STORED,
    CHECK ((berth_earliest IS NULL) = (berth_latest IS NULL)),
    CHECK (berth_earliest <= berth_latest),
    CHECK (berth_latest <= last_berthed),
    CHECK ((depart_earliest IS NULL) = (depart_latest IS NULL)),
    CHECK (depart_earliest <= depart_latest),
    CHECK (left_berth >= last_berthed),
    UNIQUE (id, mmsi)                           -- lets vessel_tracks check a call belongs to its own ship
);
CREATE INDEX hamburg_calls_mmsi ON hamburg_calls (mmsi);
-- A ship is in at most one Hamburg call at a time.
CREATE UNIQUE INDEX hamburg_calls_one_open_per_ship ON hamburg_calls (mmsi) WHERE depart_latest IS NULL;

-- Where each ship is now (state/port_calls.Track), so the state machine can resume after old
-- positions are deleted. The allowed words are the state and area constants in the Python code;
-- tests/test_db_schema.py checks that both lists stay exactly the same.
CREATE TABLE vessel_tracks (
    mmsi               integer PRIMARY KEY REFERENCES vessels (mmsi),
    state              text NOT NULL CHECK (state IN
                           ('at sea', 'waiting', 'in another port', 'river', 'port area', 'berthed')),
    area               text CHECK (area IN ('port', 'river', 'anchorage')),   -- NULL = outside every area
    last_seen          timestamptz NOT NULL,
    destination        text,
    destination_stale  boolean NOT NULL DEFAULT false,
    open_call_id       bigint,
    last_call_id       bigint,
    FOREIGN KEY (open_call_id, mmsi) REFERENCES hamburg_calls (id, mmsi),   -- the ship's own calls only
    FOREIGN KEY (last_call_id, mmsi) REFERENCES hamburg_calls (id, mmsi)
);
CREATE INDEX vessel_tracks_open_call ON vessel_tracks (open_call_id);
CREATE INDEX vessel_tracks_last_call ON vessel_tracks (last_call_id);
