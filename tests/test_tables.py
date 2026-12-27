import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "connector"))
from tables import Camera, Table, assign  # noqa: E402


def play(t, now, seconds, count):
    """Show `count` people for `seconds`; returns the new time and event types."""
    out = []
    for _ in range(seconds):
        now += 1
        out += t.update(now, count)
    return now, [e["type"] for e in out]


def seated(count=2):
    t = Table(0)
    now, ev = play(t, 0, 90, count)
    assert ev == ["seated"] and t.guests == count and t.since == 1
    return t, now


def test_passer_by_does_not_seat():
    t = Table(0)
    now, ev = play(t, 0, 15, 1)
    now, ev2 = play(t, now, 30, 0)
    assert ev + ev2 == [] and t.state == "free"


def test_waiter_visit_clears_the_wait():
    t, now = seated()
    now, ev = play(t, now, 12, 3)
    now, ev2 = play(t, now, 10, 2)
    assert ev + ev2 == ["attended"] and t.attended and t.guests == 2
    now, ev = play(t, now, 400, 2)
    assert ev == []


def test_late_guest_is_not_a_waiter():
    t, now = seated()
    now, ev = play(t, now, 200, 3)
    assert ev == [] and t.guests == 3 and not t.attended


def test_alert_once_when_nobody_comes():
    t, now = seated()
    now, ev = play(t, now, 600, 2)
    assert ev == ["waiting"] and t.alerted
    assert [e["type"] for e in t.command("attended", now)] == ["attended"] and not t.alerted


def test_leaving_cleaning_and_free():
    t, now = seated()
    now, ev = play(t, now, 40, 0)
    assert ev == [] and t.state == "seated"  # hidden for a moment, not gone
    now, ev = play(t, now, 10, 0)
    assert ev == ["left"] and t.state == "dirty"
    now, ev = play(t, now, 200, 0)
    assert ev == ["dirty"]
    now, ev = play(t, now, 20, 1)
    now, ev2 = play(t, now, 6, 0)
    assert ev + ev2 == ["cleaned"] and t.state == "free"


def test_camera_dropout_keeps_the_party():
    t, now = seated()
    now, ev = play(t, now, 120, None)
    assert ev == [] and t.state == "seated"
    now, ev = play(t, now, 30, 0)
    assert ev == [] and t.state == "seated"  # absence is timed from when the video came back


def test_restart_round_trip():
    t, now = seated()
    again = Table.load(t.dump(), now)
    assert (again.state, again.guests, again.since) == ("seated", 2, 1)


def test_each_person_counts_once():
    sq = lambda x: [[x, .2], [x + .4, .2], [x + .4, .9], [x, .9]]
    zones = [{"id": "a", "points": sq(.1)}, {"id": "b", "points": sq(.4)}]
    assert assign([(.4, .3, .5, .7), (.7, .3, .8, .7), (.0, .0, .05, .05)], zones) == {"a": 1, "b": 1}


def test_left_event_carries_the_visit():
    c = Camera("cam1", "Main")
    c.set_zones(1, [{"id": "t1", "kind": "table", "points": [[0, 0], [1, 0], [1, 1], [0, 1]]},
                    {"id": "q", "kind": "queue", "points": [[2, 2], [3, 2], [3, 3]]}], 1e9)
    ev = []
    for i in range(200):
        ev += c.update(1e9 + i, [(.4, .4, .6, .6)] if i < 100 else [], 300, 180)
    assert [e["type"] for e in ev] == ["seated", "left"]
    assert ev[1]["stay"] == 100 and ev[1]["guests"] == 1 and len(ev[1]["day"]) == 10 and c.queue == 0
