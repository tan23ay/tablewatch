"""Replays what the detector saw in a 43-second, six-table sample clip (positions only, no footage).

The expected result is what the clip's author shows: two guests at table 3, four at table 4, the rest free.
Source: https://www.youtube.com/watch?v=KqL5ymW3foI
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "connector"))
from tables import Camera  # noqa: E402


def test_sample_clip():
    data = json.loads((ROOT / "data" / "six_tables.json").read_text())
    looks = data["looks"]
    # The clip ends before the second party has sat for 25 seconds, so its last scene is repeated.
    last = [boxes for t, boxes in looks if t >= 36]
    looks = looks + [[looks[-1][0] + (i + 1) / 2, last[i % len(last)]] for i in range(660)]
    cam, start, events = Camera("c", "Sample"), 1000, []
    cam.set_zones(1, data["zones"], start)
    for t, boxes in looks:
        events += [(e["type"], e["zone"], e["guests"], e["at"] - start) for e in cam.update(start + t, boxes, 300, 180)]

    assert [e[:3] for e in events] == [
        ("seated", "Table 3", 2), ("seated", "Table 4", 4),
        ("waiting", "Table 3", 2), ("waiting", "Table 4", 4)]
    assert 13 <= events[0][3] <= 19 and 34 <= events[1][3] <= 41
    assert {i: t.guests for i, t in cam.tables.items() if t.state != "free"} == {"Table 3": 2, "Table 4": 4}
