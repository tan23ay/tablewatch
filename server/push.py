"""Web push notifications to owners' phones and laptops."""
import base64
import json
from urllib.parse import urlparse

from . import db

# Browsers only ever hand out endpoints on these hosts. Refusing others stops
# a subscription from being used to make this server call arbitrary addresses.
HOSTS = ("fcm.googleapis.com", ".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")


def allowed(endpoint):
    try:
        u = urlparse(endpoint)
        port = u.port
    except ValueError:
        return False
    host = u.hostname or ""
    return u.scheme == "https" and port in (None, 443) and "@" not in u.netloc and any(
        host == h or (h[0] == "." and host.endswith(h)) for h in HOSTS)


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def keys(c):
    """The signing key pair, made once and kept in the database."""
    row = c.one("SELECT value FROM settings WHERE name = 'vapid'")
    if not row:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        k = ec.generate_private_key(ec.SECP256R1())
        pair = {"private": _b64(k.private_numbers().private_value.to_bytes(32, "big")),
                "public": _b64(k.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))}
        c.run("INSERT INTO settings (name, value) VALUES ('vapid', ?) ON CONFLICT (name) DO NOTHING", json.dumps(pair))
        row = c.one("SELECT value FROM settings WHERE name = 'vapid'")
    return json.loads(row["value"])


def send(account_id, messages, contact):
    """Send each message to every device on the account. Returns how many deliveries were accepted."""
    from pywebpush import WebPushException, webpush
    with db.tx() as c:
        subs = c.all("SELECT endpoint, data FROM push_subs WHERE account_id = ?", account_id)
        pair = keys(c) if subs else None
    sent, dead = 0, []
    for s in subs:
        for m in messages:
            try:
                webpush(json.loads(s["data"]), json.dumps(m), vapid_private_key=pair["private"],
                        vapid_claims={"sub": contact}, ttl=600, timeout=5, headers={"Urgency": "high"})
                sent += 1
            except WebPushException as e:
                if e.response is not None and e.response.status_code in (404, 410):
                    dead.append(s["endpoint"])
                    break
                print("push failed:", getattr(e.response, "status_code", "no response"))
            except Exception as e:
                print("push failed:", type(e).__name__)
    if dead:
        with db.tx() as c:
            for e in dead:
                c.run("DELETE FROM push_subs WHERE endpoint = ?", e)
    return sent
