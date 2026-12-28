"""Turns "how many people are in each table's area" into table states and events.

Kept free of cameras and networking so the rules can be tested on their own.

It does not guess when a waiter has visited. On real recordings most guesses were wrong, because a
friend or passer-by looks the same to a camera, and each wrong guess would silence an alert. Staff tap
"Waiter arrived" instead.
"""
import time
import uuid
from statistics import median_low

SEAT_AFTER = 25      # people must stay this long before a table counts as seated
RESEAT_AFTER = 40    # longer at an uncleaned table, where staff may be clearing it
EMPTY_AFTER = 30     # nobody seen for this long means the party has left
FLICKER = 4          # ignore detection gaps shorter than this
CLEAN_MIN = 8        # somebody at an uncleaned table this long, then gone, has cleaned it
WINDOW = 60          # guest count is the median over this window
STILL = 5            # stay in one place this long to count as being at a table, not passing it
HOLD = 10            # a settled person the detector loses is still counted this long
PAUSE = 20           # how long a blocked view may hold up deciding that a table is empty
COVER = .7           # share of a table's width and height that somebody in front must hide
GAP = 10             # after a break in the video this long, start the short-term timers again


class Table:
    SAVED = ("state", "since", "guests", "attended", "alerted", "waited")

    def __init__(self, now):
        self.state, self.since, self.guests = "free", now, 0
        self.attended, self.alerted, self.waited = False, False, None
        self.reset_timers()
        self.last = now

    def reset_timers(self):
        self.window, self.present, self.absent, self.paused = [], None, None, 0

    def _set(self, state, since, guests=0):
        self.state, self.since, self.guests = state, since, guests
        self.attended, self.alerted, self.waited = False, False, None
        self.present, self.absent = None, None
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

    def update(self, now, count, wait_limit=300, clean_limit=180, blocked=False):
        """Feed one observation. count is None while the camera is offline.

        blocked means somebody in front hides the table, so seeing nobody proves nothing:
        the timers stand still until the view clears.
        """
        events = []
        if blocked and count == 0 and now - self.last <= GAP and self.paused < PAUSE:
            self.paused += now - self.last
            self.absent = self.absent and self.absent + now - self.last
            self.window = [(t + now - self.last, n) for t, n in self.window]
            self.last = now
        elif count is not None:
            if now - self.last > GAP:
                self.reset_timers()
            self.last = now
            if count or not blocked:
                self.paused = 0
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
            self.absent = self.absent or now
        # Somebody pausing beside an empty table must not keep it occupied, so judge the whole period.
        recent = [n for t, n in self.window if now - t < EMPTY_AFTER]
        if self.absent and now - self.absent >= EMPTY_AFTER and sum(map(bool, recent)) <= .2 * len(recent):
            return self._leave(self.absent)
        if count == 0:
            return []
        if sum(map(bool, recent)) > .5 * len(recent):
            self.absent = None
        seen = [n for _, n in self.window if n]
        guests = median_low(seen)
        self.guests = guests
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


def overlap(a, b):
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])
    return w * h / (area(a) + area(b) - w * h)


class Crowd:
    """Follows people from one look to the next, to tell those who stay from those walking past."""

    def __init__(self):
        self.people, self.last = [], 0  # each person: [box, since, last seen]

    def settled(self, now, boxes):
        if now - self.last > GAP:
            self.people = []
        self.last = now
        pairs = sorted(((overlap(p[0], b), i, j) for i, p in enumerate(self.people) for j, b in enumerate(boxes)), reverse=True)
        old, new = set(), set()
        for score, i, j in pairs:
            if score < .35:
                break
            if i not in old and j not in new:
                p = self.people[i]
                # Drift slowly with the person: someone walking soon leaves their own box behind.
                p[0], p[2] = tuple(a * .8 + b * .2 for a, b in zip(p[0], boxes[j])), now
                old.add(i)
                new.add(j)
        self.people = [p for p in self.people if now - p[2] <= (HOLD if p[2] - p[1] >= HOLD else 2)]
        self.people += [[b, now, now] for j, b in enumerate(boxes) if j not in new]
        return [p[0] for p in self.people if p[2] - p[1] >= STILL]


def limit(zone):
    """The lowest point where the feet of somebody at this table can be."""
    ys = [p[1] for p in zone["points"]]
    return max(ys) + .15 * (max(ys) - min(ys))


def blocked(boxes, zone):
    """Is somebody standing in front hiding a good part of this table?"""
    xs, ys = zip(*zone["points"])
    a, b, c, d = min(xs), min(ys), max(xs), max(ys)
    return any(y1 > limit(zone) and (min(c, x1) - max(a, x0)) > COVER * (c - a) and (min(d, y1) - max(b, y0)) > COVER * (d - b)
               for x0, y0, x1, y1 in boxes)


def assign(boxes, zones):
    """Count people per area. Boxes and areas use 0 to 1 picture coordinates; each person counts once."""
    counts = {z["id"]: 0 for z in zones}
    for x0, y0, x1, y1 in boxes:
        # A little below the middle: at table height for seated guests, whose legs are often hidden.
        x, y = (x0 + x1) / 2, y0 + (y1 - y0) * .62
        best = None
        for z in zones:
            top = min(p[1] for p in z["points"])
            behind = top + .25 * (max(p[1] for p in z["points"]) - top)
            # Someone whose feet are well below the area stands in front of the table, and someone
            # who ends near the top of it is further back, for example at the next table.
            if inside(x, y, z["points"]) and behind <= y1 <= limit(z):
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
        self.version, self.zones, self.tables, self.queue, self.crowd = -1, [], {}, None, Crowd()

    def set_zones(self, version, zones, now):
        self.version, self.zones = version, zones
        keep = {z["id"] for z in zones if z["kind"] == "table"}
        self.tables = {i: self.tables.get(i) or Table(now) for i in keep}

    def update(self, now, boxes, wait_limit, clean_limit):
        counts = assign(self.crowd.settled(now, boxes), self.zones) if boxes is not None else {}
        queues = [z["id"] for z in self.zones if z["kind"] == "queue"]
        self.queue = sum(counts[q] for q in queues) if queues and boxes is not None else None
        hidden = {z["id"] for z in self.zones if boxes and blocked(boxes, z)}
        return [self.event(i, e) for i, t in self.tables.items() for e in t.update(now, counts.get(i), wait_limit, clean_limit, i in hidden)]

    def focus(self):
        """The part of the picture that holds the tables, or None when that is most of it."""
        pts = [p for z in self.zones if z["kind"] == "table" for p in z["points"]]
        if not pts:
            return None
        xs, ys = zip(*pts)
        x0, y0, x1, y1 = max(0, min(xs) - .05), max(0, min(ys) - .15), min(1, max(xs) + .05), min(1, max(ys) + .08)
        return (x0, y0, x1, y1) if (x1 - x0) * (y1 - y0) < .6 else None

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
