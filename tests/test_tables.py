import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "connector"))
from tables import Camera, Crowd, Table, assign, blocked  # noqa: E402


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


def test_somebody_stopping_by_does_not_silence_the_alert():
    t, now = seated()
    now, ev = play(t, now, 12, 3)
    now, ev2 = play(t, now, 300, 2)
    assert ev + ev2 == ["waiting"] and t.guests == 2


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
    now, ev = play(t, now, 25, 0)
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
    assert abs(ev[1]["stay"] - 100) <= 10 and ev[1]["guests"] == 1 and len(ev[1]["day"]) == 10 and c.queue == 0


TABLE = {"id": "t1", "name": "Table 1", "kind": "table", "seats": 4, "points": [[.4, .4], [.6, .4], [.6, .6], [.4, .6]]}


def test_only_people_who_stay_are_counted():
    c = Crowd()
    for i in range(20):
        found = c.settled(i, [(.45, .4, .5, .6), (.05 * i, .3, .05 * i + .08, .6)])
    assert found == [(.45, .4, .5, .6)] or [tuple(round(v, 6) for v in f) for f in found] == [(.45, .4, .5, .6)]
    # A settled guest the detector loses is kept for a moment, then dropped.
    assert len(c.settled(24, [])) == 1 and c.settled(33, []) == []


def test_people_queuing_in_front_are_not_guests():
    front = (.42, .3, .58, .95)
    assert assign([front], [TABLE]) == {"t1": 0} and blocked([front], TABLE)
    guest = (.45, .35, .55, .6)
    assert assign([guest], [TABLE]) == {"t1": 1} and not blocked([guest], TABLE)


def test_people_sitting_behind_are_not_guests():
    assert assign([(.42, .2, .5, .44)], [{**TABLE, "points": [[.4, .3], [.6, .3], [.6, .9], [.4, .9]]}]) == {"t1": 0}


def test_blocked_view_delays_but_does_not_stop_leaving():
    t, now = seated()
    ev = []
    for i in range(1, 46):
        ev += t.update(now + i, 0, blocked=True)
    assert ev == [] and t.state == "seated"
    for i in range(46, 60):
        ev += t.update(now + i, 0, blocked=True)
    assert [e["type"] for e in ev] == ["left"]


def test_passers_by_do_not_keep_an_empty_table_seated():
    t, now = seated()
    ev = []
    for i in range(1, 60):
        ev += t.update(now + i, 1 if i % 12 == 0 else 0)
    assert "left" in [e["type"] for e in ev]


def test_focus_is_the_area_around_the_tables():
    c = Camera("c", "c")
    assert c.focus() is None
    c.set_zones(1, [TABLE], 0)
    x0, y0, x1, y1 = c.focus()
    assert x0 < .4 and y0 < .4 and x1 > .6 and y1 > .6
