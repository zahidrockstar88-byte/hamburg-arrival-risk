"""Wording guards: the page must not claim more than the data shows (claims audit)."""

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from risk import assess_ship, late_rule_sentence  # noqa: E402

NOW = datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc)

WORDING_FILES = [ROOT / "app.py", ROOT / "README.md", ROOT / "HOW_IT_WORKS.md",
                 *sorted((ROOT / ".github" / "workflows").glob("*.yml"))]
BANNED = ["live ship data", "much lower", "looks better than industry", "always shows recent ships",
          "refresh every 3 hours", "higher than industry reliability"]


def test_late_rule_sentence_uses_the_limit():
    assert "12 h" in late_rule_sentence(12) and "12.0" not in late_rule_sentence(12)
    assert "6.5 h" in late_rule_sentence(6.5)
    assert "Likely late" in late_rule_sentence(config.LATE_THRESHOLD_HOURS)


def test_arrived_reason_says_not_moving_and_uses_config_numbers():
    ship = {"mmsi": "1", "name": "TEST", "lat": 53.55, "lon": 9.85, "sog": 0.0, "nav_status": 5,
            "last_position_utc": NOW.isoformat(), "destination": "DEHAM"}
    row = assess_ship(ship, NOW)
    text = " ".join(str(v) for v in row.values())
    assert "not moving" in text
    assert f"{config.ARRIVED_WITHIN_NM} nm" in text


def test_overclaiming_phrases_are_gone():
    for path in WORDING_FILES:
        text = path.read_text(encoding="utf-8")
        for phrase in BANNED:
            assert phrase not in text, f"{phrase!r} still in {path.name}"
