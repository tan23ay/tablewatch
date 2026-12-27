"""Turns "how many people are in each table's area" into table states and events.

Kept free of cameras and networking so the rules can be tested on their own.
"""
import time
import uuid
from statistics import median_low

SEAT_AFTER = 25      # people must stay this long before a table counts as seated
RESEAT_AFTER = 60    # longer at an uncleaned table, where staff may be clearing it
EMPTY_AFTER = 45     # nobody seen for this long means the party has left
FLICKER = 4          # ignore detection gaps shorter than this
VISIT_MIN, VISIT_MAX = 3, 90  # an extra person standing by for this long is taken as a waiter's visit
CLEAN_MIN = 8        # somebody at an uncleaned table this long, then gone, has cleaned it
WINDOW = 60          # guest count is the median over this window
GAP = 10             # after a break in the video this long, start the short-term timers again


class Table:
    SAVED = ("state", "since", "guests", "attended", "alerted", "waited")

    def __init__(self, now):
        self.state, self.since, self.guests = "free", now, 0
        self.attended, self.alerted, self.waited = False, False, None
        self.reset_timers()
        self.last = now

    def reset_timers(self):
        self.window, self.present, self.absent, self.extra, self.settled = [], None, None, None, None

    def _set(self, state, since, guests=0):
        self.state, self.since, self.guests = state, since, guests
        self.attended, self.alerted, self.waited = False, False, None
        self.present, self.absent, self.extra, self.settled = None, None, None, None
        if state != "seated":
            self.window = []

    def _leave(self, at):
        event = {"type": "left", "at": at, "guests": self.guests, "seated": self.since, "waited": self.waited}
        self._set("dirty", at)
        return [event]

    def _attend(self, at):
        self.attended, self.waited = True, max(0, at - self.since)
        self.alerted = False
        return [{"type": "attended", "at": at, "guests": self.guests}]

    def update(self, now, count, wait_limit=300, clean_limit=180):
        """Feed one observation. count is None while the camera is offline."""
        events = []
        if count is not None:
            if now - self.last > GAP:
                self.reset_timers()
            self.last = now
            self.window = [(t, n) for t, n in self.window if now - t <= WINDOW] + [(now, count)]
            events += self._seated(now, count) if self.state == "seated" else self._empty(now, count)
        if self.state == "seated" and not self.attended and not self.alerted and now - self.since >= wait_limit:
            self.alerted = True
            events.append({"type": "waiting", "at": now, "guests": self.guests})
        if self.state == "dirty" and not self.alerted and now - self.since >= clean_limit:
            self.alerted = True
            events.append({"type": "dirty", "at": now, "guests": 0})
        return events

    def _empty(self, now, count):
        if count:
            self.absent = None
            self.present = self.present or now
            if now - self.present >= (RESEAT_AFTER if self.state == "dirty" else SEAT_AFTER):
                start = self.present
                recent = [n for t, n in self.window if n and now - t <= 15]
                self._set("seated", start, median_low(recent))
                return [{"type": "seated", "at": start, "guests": self.guests}]
        elif self.present:
            self.absent = self.absent or now
            if now - self.absent >= FLICKER:
                stayed = self.absent - self.present
                self.present = self.absent = None
                if self.state == "dirty" and stayed >= CLEAN_MIN:
                    self._set("free", now)
                    return [{"type": "cleaned", "at": now, "guests": 0}]
        return []

    def _seated(self, now, count):
        if count == 0:
            self.extra = None
            self.absent = self.absent or now
            return self._leave(self.absent) if now - self.absent >= EMPTY_AFTER else []
        self.absent = None
        seen = [n for _, n in self.window if n]
        guests = median_low(seen)
        if guests != self.guests:
            self.guests, self.extra, self.settled = guests, None, None
        # A waiter shows up as one person more than the party, who then goes away again.
        if count > self.guests:
            self.extra, self.settled = self.extra or now, None
        elif self.extra:
            self.settled = self.settled or now
            if now - self.settled >= 2:
                stood, self.extra = self.settled - self.extra, None
                if not self.attended and VISIT_MIN <= stood <= VISIT_MAX:
                    return self._attend(self.settled)
        return []

    def command(self, action, now):
        """Apply a button press from the owner's phone or laptop."""
        if action == "attended" and self.state == "seated" and not self.attended:
            return self._attend(now)
        if action == "left" and self.state == "seated":
            return self._leave(now)
        if action == "cleaned" and self.state == "dirty":
            self._set("free", now)
            return [{"type": "cleaned", "at": now, "guests": 0}]
        if action == "clear":
            self._set("free", now)
        return []

    def dump(self):
        return {k: getattr(self, k) for k in self.SAVED}

    @classmethod
    def load(cls, data, now):
        t = cls(now)
        for k in cls.SAVED:
            setattr(t, k, data[k])
        return t


def inside(x, y, points):
    hit, j = False, len(points) - 1
    for i, (xi, yi) in enumerate(points):
        xj, yj = points[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def assign(boxes, zones):
    """Count people per area. Boxes and areas use 0 to 1 picture coordinates; each person counts once."""
    counts = {z["id"]: 0 for z in zones}
    for x0, y0, x1, y1 in boxes:
        # A little below the middle: at table height for seated guests, whose legs are often hidden.
        x, y = (x0 + x1) / 2, y0 + (y1 - y0) * .62
        best = None
        for z in zones:
            if inside(x, y, z["points"]):
                cx = sum(p[0] for p in z["points"]) / len(z["points"])
                cy = sum(p[1] for p in z["points"]) / len(z["points"])
                d = (x - cx) ** 2 + (y - cy) ** 2
                if best is None or d < best[0]:
                    best = (d, z["id"])
        if best:
            counts[best[1]] += 1
    return counts


class Camera:
    """All the areas drawn on one camera picture."""

    def __init__(self, local_id, name):
        self.id, self.name = local_id, name
        self.version, self.zones, self.tables, self.queue = -1, [], {}, None

    def set_zones(self, version, zones, now):
        self.version, self.zones = version, zones
        keep = {z["id"] for z in zones if z["kind"] == "table"}
        self.tables = {i: self.tables.get(i) or Table(now) for i in keep}

    def update(self, now, boxes, wait_limit, clean_limit):
        counts = assign(boxes, self.zones) if boxes is not None else {}
        queues = [z["id"] for z in self.zones if z["kind"] == "queue"]
        self.queue = sum(counts[q] for q in queues) if queues and boxes is not None else None
        return [self.event(i, e) for i, t in self.tables.items() for e in t.update(now, counts.get(i), wait_limit, clean_limit)]

    def command(self, zone, action, now):
        t = self.tables.get(zone)
        return [self.event(zone, e) for e in t.command(action, now)] if t else []

    def event(self, zone, e):
        out = {"id": uuid.uuid4().hex, "camera": self.id, "zone": zone, **e}
        if e["type"] == "left":
            start = time.localtime(e["seated"])
            out.update(stay=e["at"] - e["seated"], day=time.strftime("%Y-%m-%d", start), weekday=start.tm_wday, hour=start.tm_hour)
            del out["seated"]
        return out

    def report(self, now, online):
        return {"id": self.id, "name": self.name, "online": online, "version": self.version, "queue": self.queue,
                "tables": [{"id": i, "state": t.state, "guests": t.guests, "age": max(0, now - t.since),
                            "attended": t.attended, "alert": t.alerted} for i, t in self.tables.items()]}
