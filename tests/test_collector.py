"""
Checks for collector.py: values from the ship's radio signal are cleaned before they are saved, and the
listening loop (run against a fake websocket instead of AISStream) reconnects and logs sessions.
Run with:  python -m pytest
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
import websockets

import collector
from collector import handle_message


def test_ship_length_from_the_radio_signal_is_checked():
    def length_from(dimension):
        ships = {}
        handle_message(ships, {"MessageType": "ShipStaticData", "MetaData": {"MMSI": 211000009},
                               "Message": {"ShipStaticData": {"Name": "TEST", "Dimension": dimension}}})
        return ships["211000009"]["length_m"]
    assert length_from({"A": 300, "B": 66, "C": 20, "D": 31}) == 366        # bow + stern
    assert length_from({"A": 0, "B": 0}) is None                             # "not available"
    assert length_from({"A": 511, "B": 511}) is None                         # impossible: over 460 m
    assert length_from({"A": "x", "B": 10}) is None and length_from("broken") is None


# ---------------------------------------------------------------------------
# Listening loop, with a fake websocket instead of AISStream
# ---------------------------------------------------------------------------
STATIC = {"MessageType": "ShipStaticData", "MetaData": {"MMSI": 211000001},
          "Message": {"ShipStaticData": {"Name": "TEST SHIP", "Destination": "DEHAM"}}}
POSITION = {"MessageType": "PositionReport", "MetaData": {"MMSI": 211000001},
            "Message": {"PositionReport": {"Latitude": 54.1, "Longitude": 7.43, "Sog": 0.2,
                                           "Cog": 90, "NavigationalStatus": 1}}}


class FakeWebsocket:
    """Plays back messages, then drops the connection or stays silent until the run ends."""

    def __init__(self, messages, then="silence", fail_on_open=None):
        self.messages = [json.dumps(m) for m in messages]
        self.then, self.fail_on_open = then, fail_on_open

    async def __aenter__(self):
        if self.fail_on_open:
            raise self.fail_on_open
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, text):
        assert json.loads(text)["APIKey"] == "test-key"

    async def recv(self):
        if self.messages:
            return self.messages.pop(0)
        if self.then == "drop":
            raise OSError("connection lost")
        await asyncio.Event().wait()          # silence: wait_for times out when the run ends


class RecordingSink:
    def __init__(self):
        self.events = []

    def already_written(self, ships):
        self.events.append("loaded")

    def start_session(self, now):
        self.events.append("start")

    def flush(self, ships, messages, now):
        self.events.append(("flush", messages))

    def end_session(self, reason, now):
        self.events.append(("end", reason))


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Runs collector.listen against fake connections, saving the JSON file in a temporary folder."""
    monkeypatch.setattr(collector.config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(collector.config, "LIVE_DATA_FILE", tmp_path / "ships.json")

    def go(connections, seconds=0.6):
        sink, waits = RecordingSink(), []
        queue = list(connections)

        def connect(url, max_size, open_timeout):
            assert open_timeout == collector.config.AISSTREAM_OPEN_TIMEOUT_S      # not the library's 10 s
            return queue.pop(0) if queue else FakeWebsocket([])

        async def no_wait(seconds):
            waits.append(seconds)

        asyncio.run(collector.listen("test-key", seconds / 60, sink, connect=connect, sleep=no_wait))
        return sink.events, waits, json.loads((tmp_path / "ships.json").read_text())["ships"]
    return go


def test_each_connection_is_one_session_and_a_drop_reconnects_after_a_wait(run, capsys):
    events, waits, saved = run([FakeWebsocket([STATIC, POSITION], then="drop"), FakeWebsocket([POSITION])])
    assert events == ["loaded", "start", ("flush", 2), ("end", "connection lost"),
                      "start", ("flush", 1), ("end", "time up")]
    assert len(waits) == 1 and "Reconnecting in 5 seconds" in capsys.readouterr().out
    assert saved["211000001"]["destination"] == "DEHAM"         # the JSON file is still written


def test_failed_connections_wait_longer_each_time_and_log_no_session(run, capsys):
    events, waits, _ = run([FakeWebsocket([], fail_on_open=OSError("cannot connect"))] * 3 + [FakeWebsocket([])])
    out = capsys.readouterr().out
    assert [f"Reconnecting in {s} seconds" in out for s in (5, 10, 20)] == [True, True, True]
    assert len(waits) == 3 and all(w <= 0.6 for w in waits)     # never past the end of the run
    assert events == ["loaded", "start", ("flush", 0), ("end", "time up")]


def test_a_refused_handshake_reconnects_instead_of_crashing(run):
    refused = websockets.InvalidHandshake("server rejected WebSocket connection: HTTP 503")
    events, waits, _ = run([FakeWebsocket([], fail_on_open=refused), FakeWebsocket([])])
    assert len(waits) == 1 and events[-1] == ("end", "time up")


def test_a_handshake_that_times_out_reconnects_instead_of_crashing(run):
    events, waits, _ = run([FakeWebsocket([], fail_on_open=TimeoutError("timed out during opening handshake")),
                            FakeWebsocket([])])
    assert len(waits) == 1 and events[-1] == ("end", "time up")


def test_a_refused_api_key_stops_the_collector_and_says_why(run):
    with pytest.raises(SystemExit, match="refused"):
        run([FakeWebsocket([{"error": "Api Key Is Not Valid"}])])


def test_reconnect_waits_double_up_to_five_minutes():
    assert [collector.reconnect_wait(n) for n in (1, 2, 3, 6, 7, 20)] == [5, 10, 20, 160, 300, 300]


def test_ships_not_heard_from_for_three_days_are_forgotten():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    recent = (now - timedelta(hours=71)).isoformat()
    old = (now - timedelta(hours=73)).isoformat()
    ships = {"1": {"last_position_utc": recent}, "2": {"last_position_utc": old},
             "3": {"last_position_utc": old, "last_static_utc": recent}, "4": {},
             "5": {"last_position_utc": "garbage"}}
    collector.forget_old(ships, now)
    assert sorted(ships) == ["1", "3"]
