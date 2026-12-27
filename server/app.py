"""TableWatch cloud API: owner accounts, camera connectors, live table state and alerts."""
import hashlib
import hmac
import json
import os
import random
import secrets
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import db, push

app = FastAPI(title="TableWatch", docs_url=None, redoc_url=None, openapi_url=None)
COOKIE, SESSION_DAYS = "tw_session", 30
MAX_FRAME = 400_000
new_id = lambda: secrets.token_hex(8)
sha = lambda s: hashlib.sha256(s.encode()).hexdigest()


# ---------- passwords and sessions ----------
def hash_password(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def check_password(pw, stored):
    return hmac.compare_digest(hash_password(pw, bytes.fromhex(stored.split(":")[0])), stored)


DUMMY = hash_password("no such account")


def is_https(request):
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


def client_ip(request):
    return (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()


@app.middleware("http")
async def guard(request: Request, call_next):
    # Browsers send Origin on cross-site writes; refuse any that is not this site.
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlparse(origin).netloc != request.headers.get("host"):
        return Response('{"detail":"Wrong origin"}', 403, media_type="application/json")
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def limit(request, who, most, minutes=15):
    """Count one attempt, and refuse when there have been too many."""
    now, blocked = time.time(), False
    with db.tx() as c:
        c.run("DELETE FROM attempts WHERE at < ?", now - 3600)
        for key, cap in ((who, most), ("ip:" + client_ip(request), most * 3)):
            n = c.one("SELECT COUNT(*) AS n FROM attempts WHERE who = ? AND at > ?", key, now - minutes * 60)["n"]
            blocked = blocked or n >= cap
            if not blocked:
                c.run("INSERT INTO attempts (who, at) VALUES (?, ?)", key, now)
    if blocked:
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")


def owner(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        with db.tx() as c:
            row = c.one("SELECT a.* FROM sessions s JOIN accounts a ON a.id = s.account_id WHERE s.token = ? AND s.expires > ?",
                        sha(token), time.time())
        if row:
            return row
    raise HTTPException(401, "Sign in first.")


def connector(request: Request):
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        with db.tx() as c:
            row = c.one("SELECT n.*, a.wait_minutes, a.clean_minutes, a.watch_until FROM connectors n "
                        "JOIN accounts a ON a.id = n.account_id WHERE n.key = ?", sha(auth[7:]))
        if row:
            return row
    raise HTTPException(401, "This PC is not connected to an account.")


def start_session(request, response, account_id):
    token = secrets.token_urlsafe(32)
    with db.tx() as c:
        c.run("DELETE FROM sessions WHERE expires < ?", time.time())
        c.run("INSERT INTO sessions (token, account_id, expires) VALUES (?, ?, ?)", sha(token), account_id, time.time() + SESSION_DAYS * 86400)
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=is_https(request))


class Signup(BaseModel):
    restaurant: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=200)
    invite: str = Field(max_length=200)


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


@app.post("/api/signup")
def signup(body: Signup, request: Request, response: Response):
    limit(request, "signup:" + client_ip(request), 10)
    code = os.environ.get("INVITE_CODE", "")
    if not code or not hmac.compare_digest(body.invite.strip().encode(), code.encode()):
        raise HTTPException(403, "That invite code isn't valid.")
    acc = new_id()
    with db.tx() as c:
        done = c.run("INSERT INTO accounts (id, restaurant, email, password, created) VALUES (?, ?, ?, ?, ?) ON CONFLICT (email) DO NOTHING",
                     acc, body.restaurant.strip(), body.email.strip().lower(), hash_password(body.password), time.time()).rowcount
    if not done:
        raise HTTPException(409, "That email already has an account. Sign in instead.")
    start_session(request, response, acc)
    return {"ok": True}


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    email = body.email.strip().lower()
    limit(request, "login:" + email, 10)
    with db.tx() as c:
        row = c.one("SELECT id, password FROM accounts WHERE email = ?", email)
    if not check_password(body.password, row["password"] if row else DUMMY) or not row:
        raise HTTPException(401, "Email or password is wrong.")
    start_session(request, response, row["id"])
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    with db.tx() as c:
        c.run("DELETE FROM sessions WHERE token = ?", sha(request.cookies.get(COOKIE, "")))
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(acc=Depends(owner)):
    return {k: acc[k] for k in ("restaurant", "email", "wait_minutes", "clean_minutes")}


class Settings(BaseModel):
    wait_minutes: int = Field(ge=1, le=60)
    clean_minutes: int = Field(ge=1, le=60)


@app.put("/api/settings")
def save_settings(body: Settings, acc=Depends(owner)):
    with db.tx() as c:
        c.run("UPDATE accounts SET wait_minutes = ?, clean_minutes = ? WHERE id = ?", body.wait_minutes, body.clean_minutes, acc["id"])
    return {"ok": True}


# ---------- connecting a restaurant PC ----------
# The app on the PC asks for a link, opens the site in a browser, and the signed-in owner
# presses Connect. The app then collects its own key, so nobody types a code or a key.
class LinkStart(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class LinkClaim(BaseModel):
    code: str = Field(max_length=20)
    secret: str = Field(max_length=100)


@app.post("/api/connector/link")
def link_start(body: LinkStart, request: Request):
    limit(request, "link:" + client_ip(request), 20)
    code, secret = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(10)), secrets.token_urlsafe(32)
    with db.tx() as c:
        c.run("DELETE FROM links WHERE expires < ?", time.time())
        c.run("INSERT INTO links (code, secret, name, expires) VALUES (?, ?, ?, ?)", code, sha(secret), body.name, time.time() + 900)
    return {"code": code, "secret": secret}


@app.get("/api/link/{code}")
def link_show(code: str, acc=Depends(owner)):
    with db.tx() as c:
        row = c.one("SELECT name FROM links WHERE code = ? AND expires > ? AND account_id IS NULL", code, time.time())
    if not row:
        raise HTTPException(404, "This request has expired. Press Connect again in the TableWatch app.")
    return row


@app.post("/api/link/{code}")
def link_approve(code: str, acc=Depends(owner)):
    with db.tx() as c:
        if not c.run("UPDATE links SET account_id = ? WHERE code = ? AND expires > ? AND account_id IS NULL", acc["id"], code, time.time()).rowcount:
            raise HTTPException(404, "This request has expired. Press Connect again in the TableWatch app.")
    return {"ok": True}


@app.post("/api/connector/link/claim")
def link_claim(body: LinkClaim):
    with db.tx() as c:
        row = c.one("SELECT name, account_id FROM links WHERE code = ? AND secret = ? AND expires > ?", body.code, sha(body.secret), time.time())
        if not row:
            raise HTTPException(404, "This request has expired.")
        if not row["account_id"]:
            return {"waiting": True}
        if c.run("DELETE FROM links WHERE code = ?", body.code).rowcount != 1:
            raise HTTPException(404, "This request has expired.")
        key = secrets.token_urlsafe(32)
        c.run("INSERT INTO connectors (id, account_id, name, key) VALUES (?, ?, ?, ?)", new_id(), row["account_id"], row["name"], sha(key))
        name = c.one("SELECT restaurant FROM accounts WHERE id = ?", row["account_id"])["restaurant"]
    return {"key": key, "restaurant": name}


@app.delete("/api/connectors/{cid}")
def remove_connector(cid: str, acc=Depends(owner)):
    with db.tx() as c:
        if c.run("DELETE FROM connectors WHERE id = ? AND account_id = ?", cid, acc["id"]).rowcount:
            c.run("DELETE FROM cameras WHERE connector_id = ?", cid)
            c.run("DELETE FROM commands WHERE connector_id = ?", cid)
    return {"ok": True}


# ---------- connector sync ----------
class TableState(BaseModel):
    id: str = Field(max_length=20)
    state: Literal["free", "seated", "dirty"] = "free"
    guests: int = Field(0, ge=0, le=99)
    age: float = Field(0, ge=0)
    attended: bool = False
    alert: bool = False


class CameraState(BaseModel):
    id: str = Field(max_length=40)
    name: str = Field(min_length=1, max_length=60)
    online: bool = False
    version: int = -1
    queue: int | None = Field(None, ge=0, le=999)
    tables: list[TableState] = Field([], max_length=60)
    found: list[tuple[float, float, float, float]] = Field([], max_length=40)  # furniture seen, for marking tables quickly


class Event(BaseModel):
    id: str = Field(min_length=8, max_length=40)
    camera: str = Field(max_length=40)
    zone: str = Field(max_length=20)
    type: Literal["seated", "attended", "waiting", "left", "dirty", "cleaned"]
    guests: int = Field(0, ge=0, le=99)
    age: float = Field(0, ge=0)
    stay: float | None = Field(None, ge=0)
    waited: float | None = Field(None, ge=0)
    day: str = Field("", max_length=10)
    weekday: int = Field(0, ge=0, le=6)
    hour: int = Field(0, ge=0, le=23)


class Sync(BaseModel):
    cameras: list[CameraState] = Field(max_length=16)
    events: list[Event] = Field([], max_length=100)
    acks: list[str] = Field([], max_length=100)


@app.post("/api/connector/sync")
def sync(body: Sync, con=Depends(connector)):
    now, acc, alerts = time.time(), con["account_id"], []
    with db.tx() as c:
        c.run("UPDATE connectors SET last_seen = ? WHERE id = ?", now, con["id"])
        for a in body.acks:
            c.run("DELETE FROM commands WHERE id = ? AND connector_id = ?", a, con["id"])
        for cam in body.cameras:
            state = {"online": cam.online, "queue": cam.queue, "found": cam.found, "tables": {
                t.id: {"state": t.state, "guests": t.guests, "since": now - t.age, "attended": t.attended, "alert": t.alert} for t in cam.tables}}
            c.run("INSERT INTO cameras (id, account_id, connector_id, local_id, name, state, state_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                  "ON CONFLICT (connector_id, local_id) DO UPDATE SET name = excluded.name, state = excluded.state, state_at = excluded.state_at",
                  new_id(), acc, con["id"], cam.id, cam.name, json.dumps(state), now)
        # Cameras removed in the app disappear here too.
        for r in c.all("SELECT id, local_id FROM cameras WHERE connector_id = ?", con["id"]):
            if r["local_id"] not in {cam.id for cam in body.cameras}:
                c.run("DELETE FROM cameras WHERE id = ?", r["id"])
        cams = {r["local_id"]: r for r in c.all("SELECT id, local_id, name, zones, version FROM cameras WHERE connector_id = ?", con["id"])}
        names = {l: {z["id"]: z["name"] for z in json.loads(r["zones"])} for l, r in cams.items()}
        for e in body.events:
            cam = cams.get(e.camera)
            if not cam:
                continue
            at = now - e.age
            fresh = c.run("INSERT INTO events (id, account_id, camera_id, zone, type, guests, at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
                          e.id, acc, cam["id"], e.zone, e.type, e.guests, at).rowcount
            if not fresh:
                continue
            table = names[e.camera].get(e.zone, "A table")
            if e.type == "left" and e.stay is not None:
                c.run("INSERT INTO visits (id, account_id, camera_id, zone, guests, seated_at, left_at, waited, local_day, weekday, hour) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", e.id, acc, cam["id"], e.zone, e.guests, at - e.stay, at, e.waited, e.day, e.weekday, e.hour)
            elif e.age < 300 and e.type == "waiting":
                alerts.append({"title": f"{table} needs a waiter", "tag": f"{cam['id']}-{e.zone}",
                               "body": f"{e.guests} guest{'' if e.guests == 1 else 's'} waiting {con['wait_minutes']} min. {cam['name']}"})
            elif e.age < 300 and e.type == "dirty":
                alerts.append({"title": f"{table} needs cleaning", "tag": f"{cam['id']}-{e.zone}",
                               "body": f"Empty for {con['clean_minutes']} min. {cam['name']}"})
        c.run("DELETE FROM commands WHERE created < ?", now - 120)
        commands = c.all("SELECT id, local_id AS camera, zone_id AS zone, action FROM commands WHERE connector_id = ? ORDER BY created", con["id"])
        if random.random() < .002:
            c.run("DELETE FROM events WHERE at < ?", now - 90 * 86400)
            c.run("DELETE FROM visits WHERE left_at < ?", now - 400 * 86400)
    if alerts:
        push.send(acc, alerts, os.environ.get("PUSH_CONTACT", "https://github.com/tan23ay/tablewatch"))
    have = {cam.id: cam.version for cam in body.cameras}
    return {"watch": con["watch_until"] > now, "commands": commands,
            "wait_seconds": con["wait_minutes"] * 60, "clean_seconds": con["clean_minutes"] * 60,
            "zones": {l: {"version": r["version"], "zones": json.loads(r["zones"])} for l, r in cams.items() if l in have and have[l] != r["version"]}}


@app.put("/api/connector/frame/{local_id}")
async def put_frame(local_id: str, request: Request, con=Depends(connector)):
    if int(request.headers.get("content-length") or 0) > MAX_FRAME:
        raise HTTPException(413, "Frame too large.")
    data = await request.body()
    if len(data) > MAX_FRAME or data[:3] != b"\xff\xd8\xff":
        raise HTTPException(400, "Send a JPEG under 400 KB.")
    with db.tx() as c:
        c.run("UPDATE cameras SET frame = ?, frame_at = ? WHERE connector_id = ? AND local_id = ?", data, time.time(), con["id"], local_id)
    return {"ok": True}


# ---------- owner's live view ----------
@app.get("/api/live")
def live(acc=Depends(owner)):
    now = time.time()
    with db.tx() as c:
        # Connectors send pictures only while somebody has the dashboard open.
        if acc["watch_until"] < now + 15:
            c.run("UPDATE accounts SET watch_until = ? WHERE id = ?", now + 30, acc["id"])
        cons = c.all("SELECT id, name, last_seen FROM connectors WHERE account_id = ? ORDER BY name", acc["id"])
        cams = c.all("SELECT id, connector_id, name, zones, version, state, state_at, frame_at FROM cameras WHERE account_id = ? ORDER BY name, id", acc["id"])
        wait = c.all("SELECT id, name, size, at FROM waitlist WHERE account_id = ? ORDER BY at", acc["id"])
        stay = c.one("SELECT AVG(left_at - seated_at) AS s, COUNT(*) AS n FROM visits WHERE account_id = ? AND seated_at > ?", acc["id"], now - 28 * 86400)
    return {"now": now, "connectors": cons, "waitlist": wait, "stay": float(stay["s"]) if stay["n"] >= 5 else None,
            "wait_minutes": acc["wait_minutes"], "clean_minutes": acc["clean_minutes"],
            "cameras": [{**r, "zones": json.loads(r["zones"]), "state": json.loads(r["state"]), "live": now - r["state_at"] < 45} for r in cams]}


@app.get("/api/cameras/{cid}/frame")
def get_frame(cid: str, acc=Depends(owner)):
    with db.tx() as c:
        row = c.one("SELECT frame FROM cameras WHERE id = ? AND account_id = ?", cid, acc["id"])
    if not row or not row["frame"]:
        raise HTTPException(404, "No picture yet.")
    return Response(bytes(row["frame"]), media_type="image/jpeg")


class Zone(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9]{1,20}$")
    name: str = Field(min_length=1, max_length=30)
    kind: Literal["table", "queue"] = "table"
    seats: int = Field(4, ge=1, le=30)
    points: list[tuple[float, float]] = Field(min_length=3, max_length=20)


class Zones(BaseModel):
    zones: list[Zone] = Field(max_length=60)


@app.put("/api/cameras/{cid}/zones")
def save_zones(cid: str, body: Zones, acc=Depends(owner)):
    if len({z.id for z in body.zones}) != len(body.zones):
        raise HTTPException(422, "Two areas share an id.")
    if not all(0 <= v <= 1 for z in body.zones for p in z.points for v in p):
        raise HTTPException(422, "An area lies outside the picture.")
    with db.tx() as c:
        if not c.run("UPDATE cameras SET zones = ?, version = version + 1 WHERE id = ? AND account_id = ?",
                     json.dumps([z.model_dump() for z in body.zones]), cid, acc["id"]).rowcount:
            raise HTTPException(404, "No such camera.")
    return {"ok": True}


class Action(BaseModel):
    action: Literal["attended", "cleaned", "left", "clear"]


@app.post("/api/cameras/{cid}/tables/{zone}/action")
def table_action(cid: str, zone: str, body: Action, acc=Depends(owner)):
    with db.tx() as c:
        cam = c.one("SELECT connector_id, local_id, zones FROM cameras WHERE id = ? AND account_id = ?", cid, acc["id"])
        if not cam or zone not in {z["id"] for z in json.loads(cam["zones"])}:
            raise HTTPException(404, "No such table.")
        c.run("INSERT INTO commands (id, connector_id, local_id, zone_id, action, created) VALUES (?, ?, ?, ?, ?, ?)",
              new_id(), cam["connector_id"], cam["local_id"], zone, body.action, time.time())
    return {"ok": True}


class Party(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    size: int = Field(ge=1, le=30)


@app.post("/api/waitlist")
def add_party(body: Party, acc=Depends(owner)):
    with db.tx() as c:
        if c.one("SELECT COUNT(*) AS n FROM waitlist WHERE account_id = ?", acc["id"])["n"] >= 100:
            raise HTTPException(409, "The waitlist is full.")
        c.run("INSERT INTO waitlist (id, account_id, name, size, at) VALUES (?, ?, ?, ?, ?)", new_id(), acc["id"], body.name, body.size, time.time())
    return {"ok": True}


@app.delete("/api/waitlist/{pid}")
def remove_party(pid: str, acc=Depends(owner)):
    with db.tx() as c:
        c.run("DELETE FROM waitlist WHERE id = ? AND account_id = ?", pid, acc["id"])
    return {"ok": True}


@app.get("/api/week")
def week(acc=Depends(owner)):
    since = time.time() - 7 * 86400
    with db.tx() as c:
        rows = c.all("SELECT local_day, weekday, hour, SUM(guests) AS guests FROM visits WHERE account_id = ? AND seated_at > ? "
                     "GROUP BY local_day, weekday, hour ORDER BY local_day, hour", acc["id"], since)
        t = c.one("SELECT COUNT(*) AS n, SUM(guests) AS g, AVG(left_at - seated_at) AS stay, AVG(waited) AS waited FROM visits WHERE account_id = ? AND seated_at > ?", acc["id"], since)
    num = lambda v: None if v is None else float(v)
    return {"hours": [{**r, "guests": int(r["guests"])} for r in rows],
            "parties": t["n"], "guests": int(t["g"] or 0), "stay": num(t["stay"]), "waited": num(t["waited"])}


# ---------- phone and laptop alerts ----------
class Sub(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: dict[str, str] = Field(max_length=4)


@app.get("/api/push/key")
def push_key(acc=Depends(owner)):
    with db.tx() as c:
        return {"key": push.keys(c)["public"]}


@app.post("/api/push/subscribe")
def push_subscribe(body: Sub, acc=Depends(owner)):
    if not push.allowed(body.endpoint) or not {"p256dh", "auth"} <= set(body.keys):
        raise HTTPException(422, "This browser's push address isn't supported.")
    with db.tx() as c:
        c.run("INSERT INTO push_subs (endpoint, account_id, data) VALUES (?, ?, ?) ON CONFLICT (endpoint) DO UPDATE SET account_id = excluded.account_id, data = excluded.data",
              body.endpoint, acc["id"], json.dumps(body.model_dump()))
    return {"ok": True}


class Unsub(BaseModel):
    endpoint: str = Field(max_length=1000)


@app.post("/api/push/unsubscribe")
def push_unsubscribe(body: Unsub, acc=Depends(owner)):
    with db.tx() as c:
        c.run("DELETE FROM push_subs WHERE endpoint = ? AND account_id = ?", body.endpoint, acc["id"])
    return {"ok": True}


@app.post("/api/push/test")
def push_test(request: Request, acc=Depends(owner)):
    limit(request, "push:" + acc["id"], 10)
    return {"sent": push.send(acc["id"], [{"title": "Alerts are on", "body": "You'll hear from " + acc["restaurant"] + " here.", "tag": "test"}],
                              os.environ.get("PUSH_CONTACT", "https://github.com/tan23ay/tablewatch"))}


@app.get("/api/health")
def health():
    with db.tx() as c:
        c.one("SELECT 1 AS ok")
    return {"ok": True, "signups": bool(os.environ.get("INVITE_CODE"))}


# On Vercel the public folder is served by the CDN; locally this process serves it.
if not os.environ.get("VERCEL"):
    from fastapi.staticfiles import StaticFiles
    app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "public", html=True))
