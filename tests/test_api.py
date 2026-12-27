import json
import os
import sys
import uuid
from pathlib import Path

import pytest

os.environ["INVITE_CODE"] = "test-invite"
if not os.environ.get("DATABASE_URL"):
    import tempfile
    os.environ["SQLITE_PATH"] = str(Path(tempfile.mkdtemp()) / "t.db")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastapi.testclient import TestClient  # noqa: E402
from server import app as api, db, push  # noqa: E402

JPEG = b"\xff\xd8\xff" + b"0" * 100
SQUARE = [[0, 0], [1, 0], [1, 1], [0, 1]]


def fresh():
    with db.tx() as c:
        c.run("DELETE FROM attempts")
    return TestClient(api.app)


def owner(name="Cafe"):
    c, email = fresh(), f"{uuid.uuid4().hex}@example.com"
    r = c.post("/api/signup", json={"restaurant": name, "email": email, "password": "long enough pw", "invite": "test-invite"})
    assert r.status_code == 200, r.text
    return c, email


def paired(c):
    pc = fresh()
    link = pc.post("/api/connector/link", json={"name": "Front desk PC"}).json()
    claim = lambda secret=link["secret"]: pc.post("/api/connector/link/claim", json={"code": link["code"], "secret": secret})
    assert claim().json() == {"waiting": True}
    assert pc.post("/api/link/" + link["code"]).status_code == 401  # only a signed-in owner can approve
    assert c.get("/api/link/" + link["code"]).json() == {"name": "Front desk PC"}
    assert c.post("/api/link/" + link["code"]).status_code == 200
    assert c.post("/api/link/" + link["code"]).status_code == 404
    assert claim("wrong").status_code == 404
    r = claim()
    assert r.status_code == 200, r.text
    assert claim().status_code == 404
    return {"Authorization": "Bearer " + r.json()["key"]}


def sync(h, tables=(), events=(), acks=(), version=-1, status=200):
    r = TestClient(api.app).post("/api/connector/sync", headers=h, json={"cameras": [{"id": "cam1", "name": "Main", "online": True, "version": version, "tables": list(tables)}],
                                                                       "events": list(events), "acks": list(acks)})
    assert r.status_code == status, r.text
    return r.json()


def test_accounts():
    c, email = owner()
    assert c.get("/api/me").json()["restaurant"] == "Cafe"
    bad = fresh()
    assert bad.post("/api/signup", json={"restaurant": "x", "email": "a@b.co", "password": "long enough pw", "invite": "nope"}).status_code == 403
    assert bad.post("/api/login", json={"email": email, "password": "wrong"}).status_code == 401
    assert bad.post("/api/login", json={"email": email.upper(), "password": "long enough pw"}).status_code == 200
    c.post("/api/logout")
    assert c.get("/api/live").status_code == 401


def test_login_is_rate_limited():
    c = fresh()
    codes = [c.post("/api/login", json={"email": "z@z.co", "password": "x"}).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429] * 2


def test_cross_site_writes_are_refused():
    c, _ = owner()
    assert c.post("/api/push/test", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/push/test", headers={"Origin": "http://testserver"}).status_code == 200


def test_live_flow(monkeypatch):
    sent = []
    monkeypatch.setattr(push, "send", lambda acc, msgs, contact: sent.extend(msgs) or 1)
    c, _ = owner()
    h = paired(c)
    assert sync(h)["watch"] is False
    cam = c.get("/api/live").json()["cameras"][0]
    zone = {"id": "t1", "name": "Table 1", "kind": "table", "seats": 4, "points": SQUARE}
    assert c.put(f"/api/cameras/{cam['id']}/zones", json={"zones": [zone]}).status_code == 200
    r = sync(h, version=0)
    assert r["watch"] is True and r["zones"]["cam1"]["version"] == 1 and r["zones"]["cam1"]["zones"][0]["name"] == "Table 1"
    ev = lambda **k: {"id": uuid.uuid4().hex, "camera": "cam1", "zone": "t1", "guests": 3, "age": 1, **k}
    waiting = ev(type="waiting")
    t = {"id": "t1", "state": "seated", "guests": 3, "age": 320, "alert": True}
    assert sync(h, [t], [waiting], version=1)["zones"] == {}
    sync(h, [t], [waiting], version=1)  # a retry must not alert twice
    assert [m["title"] for m in sent] == ["Table 1 needs a waiter"]
    live = c.get("/api/live").json()
    s = live["cameras"][0]["state"]["tables"]["t1"]
    assert s["guests"] == 3 and 319 < live["now"] - s["since"] < 325
    c.post(f"/api/cameras/{cam['id']}/tables/t1/action", json={"action": "attended"})
    cmd = sync(h, version=1)["commands"]
    assert [x["action"] for x in cmd] == ["attended"]
    assert sync(h, version=1, acks=[cmd[0]["id"]])["commands"] == []
    sync(h, version=1, events=[ev(type="left", stay=1800, waited=240, day="2026-12-26", weekday=5, hour=20)])
    w = c.get("/api/week").json()
    assert (w["parties"], w["guests"], round(w["stay"]), w["hours"][0]["guests"]) == (1, 3, 1800, 3)


def test_pictures_and_isolation():
    c, _ = owner()
    h = paired(c)
    sync(h)
    http = TestClient(api.app)
    assert http.put("/api/connector/frame/cam1", content=b"not a jpeg", headers=h).status_code == 400
    assert http.put("/api/connector/frame/cam1", content=JPEG + b"0" * 500000, headers=h).status_code == 413
    assert http.put("/api/connector/frame/cam1", content=JPEG, headers=h).status_code == 200
    data = c.get("/api/live").json()
    cid, con = data["cameras"][0]["id"], data["connectors"][0]["id"]
    assert c.get(f"/api/cameras/{cid}/frame").content == JPEG
    other, _ = owner("Other")
    assert other.get(f"/api/cameras/{cid}/frame").status_code == 404
    assert other.put(f"/api/cameras/{cid}/zones", json={"zones": []}).status_code == 404
    assert other.post(f"/api/cameras/{cid}/tables/t1/action", json={"action": "left"}).status_code == 404
    other.delete(f"/api/connectors/{con}")
    assert other.get("/api/live").json()["cameras"] == [] and len(c.get("/api/live").json()["cameras"]) == 1
    assert fresh().get(f"/api/cameras/{cid}/frame").status_code == 401
    c.delete(f"/api/connectors/{con}")
    sync(h, status=401)


def test_waitlist_settings_and_push():
    c, _ = owner()
    c.post("/api/waitlist", json={"name": "Sen", "size": 4})
    w = c.get("/api/live").json()["waitlist"]
    assert w[0]["name"] == "Sen"
    c.delete("/api/waitlist/" + w[0]["id"])
    assert c.get("/api/live").json()["waitlist"] == []
    assert c.put("/api/settings", json={"wait_minutes": 0, "clean_minutes": 3}).status_code == 422
    assert c.put("/api/settings", json={"wait_minutes": 7, "clean_minutes": 2}).status_code == 200
    assert c.get("/api/me").json()["wait_minutes"] == 7
    assert len(c.get("/api/push/key").json()["key"]) == 87 and c.get("/api/push/key").json() == c.get("/api/push/key").json()
    keys = {"p256dh": "x", "auth": "y"}
    for bad in ("http://fcm.googleapis.com/x", "https://169.254.169.254/", "https://evil.com/fcm.googleapis.com", "https://fcm.googleapis.com.evil.com/", "https://a@fcm.googleapis.com/"):
        assert c.post("/api/push/subscribe", json={"endpoint": bad, "keys": keys}).status_code == 422, bad
    assert c.post("/api/push/subscribe", json={"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": keys}).status_code == 200
