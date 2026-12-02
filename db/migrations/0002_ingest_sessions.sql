-- 0002_ingest_sessions.sql - When the collector was listening.
--
-- Forward only (docs/adr/0002): never edit this file once it has run; add a new one instead.
--
-- One row per websocket connection. Until the own server exists (ADR 0002) the collector listens
-- 15 minutes every 3 hours, so most of the time nobody is listening: an arrival seen at 12:15 may
-- have happened any time since the last session. Gaps are the time between sessions.
CREATE TABLE ingest_sessions (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at         timestamptz NOT NULL,
    -- Moved forward at every save, so a collector that was killed still shows roughly when it stopped.
    listened_until     timestamptz NOT NULL,
    -- NULL while listening, or if the collector was killed before it could say why it stopped.
    end_reason         text CHECK (end_reason IN ('time up', 'connection lost', 'stopped', 'refused')),
    messages_received  integer NOT NULL DEFAULT 0 CHECK (messages_received >= 0),
    positions_saved    integer NOT NULL DEFAULT 0 CHECK (positions_saved >= 0),
    CHECK (started_at <= listened_until)
);
