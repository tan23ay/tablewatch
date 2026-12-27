"""Finds cameras and recorders on the local network and works out their stream addresses."""
import base64
import hashlib
import re
import socket
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, unquote, urlparse

# Low-resolution streams: enough to see people, and light on the PC and the network.
PATTERNS = {
    "Hikvision": "/Streaming/Channels/{ch}02",
    "Dahua or CP Plus": "/cam/realmonitor?channel={ch}&subtype=1",
    "TP-Link": "/stream2",
    "Uniview": "/media/video2",
    "Axis": "/axis-media/media.amp",
    "Reolink": "/h264Preview_{ch:02d}_sub",
    "Other": "/live/ch{ch:02d}_1",
    "Generic": "/11",
}


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # picks the outgoing interface; sends nothing
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def _port_open(ip, port=554, timeout=.6):
    try:
        with socket.create_connection((ip, port), timeout):
            return True
    except OSError:
        return False


def _announced(ip, wait=2.5):
    """Ask ONVIF cameras to announce themselves. Returns {address: name}."""
    message = ('<?xml version="1.0" encoding="UTF-8"?><e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
               'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
               'xmlns:dn="http://www.onvif.org/ver10/network/wsdl"><e:Header><w:MessageID>uuid:%s</w:MessageID>'
               '<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
               '<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>'
               '<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>' % uuid.uuid4()).encode()
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
        s.settimeout(.4)
        s.sendto(message, ("239.255.255.250", 3702))
        end = time.time() + wait
        while time.time() < end:
            try:
                data, (sender, _) = s.recvfrom(65535)
            except socket.timeout:
                continue
            m = re.search(rb"onvif://www\.onvif\.org/name/([^\s<]+)", data)
            found[sender] = unquote(m.group(1).decode(errors="replace"))[:40] if m else ""
    except OSError:
        pass
    finally:
        s.close()
    return found


def scan():
    """Cameras and recorders on this network, as [{ip, name}]."""
    ip = local_ip()
    if not ip:
        return []
    base = ip.rsplit(".", 1)[0]
    hosts = [f"{base}.{i}" for i in range(1, 255) if f"{base}.{i}" != ip]
    with ThreadPoolExecutor(65) as pool:
        named = pool.submit(_announced, ip)
        is_open = list(pool.map(_port_open, hosts))
        named = named.result()
    found = {h for h, o in zip(hosts, is_open) if o} | set(named)
    return [{"ip": h, "name": named.get(h) or ""} for h in sorted(found, key=lambda h: [int(x) for x in h.split(".")])]


class WrongPassword(Exception):
    pass


def _request(ip, port, url, auth=None):
    """One RTSP DESCRIBE. Returns (status, challenge)."""
    lines = [f"DESCRIBE {url} RTSP/1.0", "CSeq: 1", "Accept: application/sdp", "User-Agent: TableWatch"] + ([f"Authorization: {auth}"] if auth else [])
    with socket.create_connection((ip, port), 4) as s:
        s.settimeout(5)
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 20000:
            part = s.recv(4096)
            if not part:
                break
            data += part
    head = data.decode(errors="replace")
    m = re.match(r"RTSP/1\.\d (\d+)", head)
    challenges = re.findall(r"(?im)^WWW-Authenticate:\s*(.+?)\s*$", head)
    return int(m.group(1)) if m else 0, next((c for c in challenges if c.lower().startswith("digest")), challenges[0] if challenges else "")


def _answer(challenge, url, user, password):
    if not challenge.lower().startswith("digest"):
        return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
    get = lambda k: (re.search(k + r'="?([^",]+)', challenge) or [None, ""])[1]
    algorithm = hashlib.sha256 if "SHA-256" in challenge.upper() else hashlib.md5
    h = lambda s: algorithm(s.encode()).hexdigest()
    a1, a2 = h(f"{user}:{get('realm')}:{password}"), h(f"DESCRIBE:{url}")
    out = f'Digest username="{user}", realm="{get("realm")}", nonce="{get("nonce")}", uri="{url}"'
    if "auth" in get("qop"):
        out += f', qop=auth, nc=00000001, cnonce="7a1b2c3d", response="{h(f"{a1}:{get("nonce")}:00000001:7a1b2c3d:auth:{a2}")}"'
    else:
        out += f', response="{h(f"{a1}:{get("nonce")}:{a2}")}"'
    if algorithm is hashlib.sha256:
        out += ", algorithm=SHA-256"
    return out


def describe(ip, port, path, user, password):
    """Status of one stream address: 200 works, 401 means the login was refused."""
    url = f"rtsp://{ip}:{port}{path}"
    try:
        status, challenge = _request(ip, port, url)
        if status == 401 and challenge:
            status, _ = _request(ip, port, url, _answer(challenge, url, user, password))
        return status, challenge
    except OSError:
        return 0, ""


def streams(address, user, password, limit=16):
    """Work out the brand from the camera's answers and list its working streams as [(channel, url)]."""
    ip, _, port = address.partition(":")
    port = int(port or 554)
    if not _port_open(ip, port, 3):
        raise ConnectionError
    _, challenge = _request_quietly(ip, port)
    order = list(PATTERNS)
    hint = challenge.lower()
    if "login to" in hint:
        order.sort(key=lambda b: b != "Dahua or CP Plus")
    elif "tp-link" in hint:
        order.sort(key=lambda b: b != "TP-Link")
    refused = 0
    for brand in order:
        path = PATTERNS[brand]
        status, _ = describe(ip, port, path.format(ch=1), user, password)
        if status == 401:
            # Many recorders lock the account after a few wrong logins, so stop early.
            refused += 1
            if refused >= 2:
                raise WrongPassword
        if status != 200:
            continue
        login = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user else ""
        make = lambda ch: f"rtsp://{login}{ip}:{port}{path.format(ch=ch)}"
        out, missed = [(1, make(1))], 0
        for ch in range(2, limit + 1) if "{ch" in path else ():
            if describe(ip, port, path.format(ch=ch), user, password)[0] == 200:
                out.append((ch, make(ch)))
                missed = 0
            else:
                missed += 1
                if missed == 2:
                    break
        return out
    if refused:
        raise WrongPassword
    return []


def _request_quietly(ip, port):
    try:
        return _request(ip, port, f"rtsp://{ip}:{port}/")
    except OSError:
        return 0, ""


def safe_label(source):
    """An address that is fine to show: no username or password."""
    u = urlparse(str(source))
    return u.hostname if u.hostname else "This computer's camera"
