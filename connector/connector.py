"""TableWatch for the restaurant's PC.

Opens a small page on this PC where you connect your account and choose cameras, then watches them.
Camera logins stay on this PC. Only table states and, while the dashboard is open, still pictures
with heads pixelated are sent out.
"""
import base64
import hashlib
import json
import logging
import logging.handlers
import os
import socket
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# RTSP over TCP: slower to start than UDP but free of smeared frames on busy networks.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import requests  # noqa: E402

import discover  # noqa: E402
from tables import Camera, Table, overlap  # noqa: E402

FROZEN = getattr(sys, "frozen", False)  # running as the packaged Windows app
FILES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
HOME = Path(os.environ.get("TABLEWATCH_HOME") or Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "TableWatch")
CONFIG, STATE = HOME / "connector.json", HOME / "state.json"
MODEL = FILES / "models" / "yolox_s.onnx"
MODEL_URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx"
MODEL_SHA256 = "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"
SITE = os.environ.get("TABLEWATCH_SITE", "https://tablewatch-one.vercel.app")
PORT = int(os.environ.get("TABLEWATCH_PORT", 8377))
IDLE, WATCHED, DETECT_EVERY = 15, 2.5, 1.0

log = logging.getLogger("tablewatch").info


# ---------- detection ----------
def fetch_model():
    if MODEL.exists():
        return
    MODEL.parent.mkdir(exist_ok=True)
    log("Downloading the people detector (34 MB, first run only)")
    part = MODEL.with_suffix(".part")
    with requests.get(MODEL_URL, stream=True, timeout=30) as r, open(part, "wb") as f:
        r.raise_for_status()
        for chunk in r.iter_content(1 << 20):
            f.write(chunk)
    if hashlib.sha256(part.read_bytes()).hexdigest() != MODEL_SHA256:
        part.unlink()
        raise SystemExit("The detector download was damaged. Please run this again.")
    part.replace(MODEL)


def distinct(boxes):
    """Drop boxes that mostly repeat an earlier, more certain one."""
    area = lambda b: max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    kept = []
    for b in boxes:
        if area(b) and not any(area((max(b[0], k[0]), max(b[1], k[1]), min(b[2], k[2]), min(b[3], k[3]))) > .5 * min(area(b), area(k)) for k in kept):
            kept.append(b)
    return kept


class Detector:
    SIZE = 640

    def __init__(self, threshold=.4):
        import onnxruntime as ort
        fetch_model()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        self.net = ort.InferenceSession(str(MODEL), opts, providers=["CPUExecutionProvider"])
        self.furniture = []
        self.input, self.threshold = self.net.get_inputs()[0].name, threshold
        grids = []
        for stride in (8, 16, 32):
            n = self.SIZE // stride
            gy, gx = np.mgrid[:n, :n]
            grids.append(np.stack([gx.ravel(), gy.ravel(), np.full(n * n, stride)], 1))
        self.grid = np.concatenate(grids).astype(np.float32)

    def people(self, frame, focus=None):
        """Boxes around people as (x0, y0, x1, y1), each from 0 to 1.

        focus is the part of the picture with the tables. Looking at it again, enlarged,
        finds guests who are small or half hidden in the full picture.
        """
        found, self.furniture = self._look(frame)
        if focus:
            h, w = frame.shape[:2]
            x0, y0, x1, y1 = (round(v * n) for v, n in zip(focus, (w, h, w, h)))
            for a, b, c, d in self._look(frame[y0:y1, x0:x1])[0]:
                cut = a < .01 or c > .99 or d > .99  # cut off by the edge of the enlarged part
                box = ((x0 + a * (x1 - x0)) / w, (y0 + b * (y1 - y0)) / h, (x0 + c * (x1 - x0)) / w, (y0 + d * (y1 - y0)) / h)
                if not cut and all(overlap(box, f) < .45 for f in found):
                    found.append(box)
        return found

    def _look(self, frame):
        h, w = frame.shape[:2]
        r = min(self.SIZE / w, self.SIZE / h)
        img = np.full((self.SIZE, self.SIZE, 3), 114, np.uint8)
        small = cv2.resize(frame, (max(1, round(w * r)), max(1, round(h * r))))
        img[:small.shape[0], :small.shape[1]] = small
        out = self.net.run(None, {self.input: img.transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
        # Class 0 is "person", class 60 is "dining table".
        return self._boxes(out, 0, self.threshold, r, w, h), distinct(self._boxes(out, 60, .2, r, w, h))

    def _boxes(self, out, kind, threshold, r, w, h):
        score = out[:, 4] * out[:, 5 + kind]
        keep = score > threshold
        out, grid, score = out[keep], self.grid[keep], score[keep]
        centre, size = (out[:, :2] + grid[:, :2]) * grid[:, 2:], np.exp(out[:, 2:4]) * grid[:, 2:]
        rects = np.concatenate([centre - size / 2, size], 1)
        picked = cv2.dnn.NMSBoxes(rects.tolist(), score.tolist(), threshold, .5)
        clip = lambda v: float(min(1, max(0, v)))
        return [(clip(x / r / w), clip(y / r / h), clip((x + bw) / r / w), clip((y + bh) / r / h))
                for x, y, bw, bh in (rects[i] for i in np.array(picked).ravel().astype(int))]


def hide_heads(frame, boxes):
    """Pixelate the head and shoulders of everyone found."""
    h, w = frame.shape[:2]
    for x0, y0, x1, y1 in boxes:
        a, b, c = int(max(0, x0 - .005) * w), int(max(0, y0 - .01) * h), int(min(1, x1 + .005) * w)
        d = int(min(1, y0 + max((y1 - y0) * .38, (x1 - x0) * w / h * .5)) * h)
        if c - a > 3 and d - b > 3:
            part = cv2.resize(frame[b:d, a:c], (max(2, (c - a) // 14), max(2, (d - b) // 14)), interpolation=cv2.INTER_AREA)
            frame[b:d, a:c] = cv2.resize(part, (c - a, d - b), interpolation=cv2.INTER_NEAREST)
    return frame


# ---------- cameras ----------
def open_stream(source):
    if str(source).isdigit():
        # DirectShow opens webcams much faster than the Windows default.
        cap = cv2.VideoCapture(int(source), cv2.CAP_DSHOW) if sys.platform == "win32" else cv2.VideoCapture(int(source))
        return cap if cap.isOpened() else cv2.VideoCapture(int(source))
    cap = cv2.VideoCapture()
    cap.open(str(source), cv2.CAP_ANY if Path(str(source)).is_file() else cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000])
    return cap


def grab(source):
    """One picture from a stream, or None."""
    cap = open_stream(source)
    ok, frame = cap.read() if cap.isOpened() else (False, None)
    for _ in range(12 if ok and str(source).isdigit() else 0):  # webcams start dark while they adjust
        ok, frame = cap.read()
    cap.release()
    return frame if ok else None


class Reader(threading.Thread):
    """Keeps only the newest frame of one stream and reconnects when it drops."""

    def __init__(self, name, source):
        super().__init__(daemon=True)
        self.label, self.source, self.is_file = name, source, Path(str(source)).is_file()
        self.lock, self.frame, self.at, self.stopped = threading.Lock(), None, 0, False

    def run(self):
        wait = 2
        while not self.stopped:
            cap = open_stream(self.source)
            if cap.isOpened():
                log(f"{self.label}: connected")
                pause = 1 / (cap.get(cv2.CAP_PROP_FPS) or 25) if self.is_file else 0
                while not self.stopped:
                    ok, frame = cap.read()
                    if not ok:
                        break
                    wait = 2
                    with self.lock:
                        self.frame, self.at = frame, time.time()
                    if pause:
                        time.sleep(pause)
            cap.release()
            if not self.is_file and not self.stopped:
                log(f"{self.label}: no picture from {discover.safe_label(self.source)}, trying again in {wait}s")
                time.sleep(wait)
                wait = min(60, wait * 2)

    def latest(self):
        with self.lock:
            return (self.frame, self.at) if self.frame is not None and time.time() - self.at < 10 else (None, 0)


# ---------- cloud ----------
class Unlinked(Exception):
    """The owner removed this PC from the account."""


class Cloud:
    def __init__(self, site, key):
        self.site, self.http = site, requests.Session()
        self.http.headers["Authorization"] = f"Bearer {key}"

    def sync(self, cameras, events, acks):
        r = self.http.post(self.site + "/api/connector/sync", json={"cameras": cameras, "events": events, "acks": acks}, timeout=20)
        if r.status_code == 401:
            raise Unlinked
        r.raise_for_status()
        return r.json()

    def picture(self, cam_id, jpeg):
        self.http.put(f"{self.site}/api/connector/frame/{cam_id}", data=jpeg, headers={"Content-Type": "image/jpeg"}, timeout=20).raise_for_status()


def encode(frame, boxes, blur, width=960):
    h, w = frame.shape[:2]
    if w > width:
        frame = cv2.resize(frame, (width, round(h * width / w)), interpolation=cv2.INTER_AREA)
    else:
        frame = frame.copy()
    if blur:
        frame = hide_heads(frame, boxes)
    for quality in (65, 45, 30):
        jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()
        if len(jpeg) < 390_000:
            break
    return jpeg


class Runner:
    """Watches the cameras and keeps the website up to date."""

    def __init__(self, config, detector):
        self.config, self.detector, self.cloud = config, detector, None
        self.cams, self.readers = {}, {}
        self.lock = threading.RLock()
        self.seen, self.boxes, self.online, self.tables_seen = {}, {}, {}, {}
        self.events, self.acks, self.done = [], [], []
        self.wait, self.clean = 300, 180
        self.changed = threading.Event()
        self.reachable = None
        self.connect()

    def connect(self):
        self.cloud = Cloud(SITE, self.config["key"]) if self.config.get("key") else None
        self.changed.set()

    def add(self, camera):
        with self.lock:
            cid = camera["id"]
            self.cams.setdefault(cid, Camera(cid, camera["name"]))
            self.readers[cid] = Reader(camera["name"], camera["source"])
            self.readers[cid].start()
            self.changed.set()

    def remove(self, cid):
        with self.lock:
            self.readers.pop(cid).stopped = True
            for d in (self.cams, self.seen, self.boxes, self.online, self.tables_seen):
                d.pop(cid, None)
            self.events = [e for e in self.events if e["camera"] != cid]
            self.changed.set()

    # Remember tables across a restart, so a reboot does not reset every timer.
    def restore(self):
        try:
            saved = json.loads(STATE.read_text())
        except (OSError, ValueError):
            return
        now = time.time()
        if now - saved["at"] > 600:
            return
        for cid, s in saved["cameras"].items():
            known = next((c for c in self.config["cameras"] if c["id"] == cid), None)
            if known:
                cam = self.cams[cid] = Camera(cid, known["name"])
                cam.version, cam.zones = s["version"], s["zones"]
                cam.tables = {i: Table.load(t, now) for i, t in s["tables"].items()}
        self.events = saved["events"]

    def save(self):
        with self.lock:
            data = {"at": time.time(), "events": self.events, "cameras": {
                i: {"version": c.version, "zones": c.zones, "tables": {k: t.dump() for k, t in c.tables.items()}} for i, c in self.cams.items()}}
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(STATE)

    def record(self, events):
        if events:
            self.events = (self.events + events)[-1000:]
            self.changed.set()

    def detect_loop(self):
        while True:
            started = time.time()
            for cid, reader in list(self.readers.items()):
                frame, at = reader.latest()
                if frame is not None and at == self.seen.get(cid):
                    continue
                boxes = self.detector.people(frame, self.cams[cid].focus()) if frame is not None and cid in self.cams else None
                furniture = self.detector.furniture
                with self.lock:
                    if cid not in self.cams:
                        continue
                    if (boxes is not None) != self.online.get(cid):
                        self.changed.set()
                    self.online[cid] = boxes is not None
                    if boxes is not None:
                        self.seen[cid], self.boxes[cid] = at, (frame, boxes)
                        # Guests hide furniture, so keep the fullest view of the last few minutes.
                        best = self.tables_seen.get(cid)
                        if not best or len(furniture) >= len(best[1]) or at - best[0] > 300:
                            self.tables_seen[cid] = at, furniture
                    else:
                        self.boxes.pop(cid, None)
                    cam = self.cams[cid]
                    before = [(t.state, t.guests) for t in cam.tables.values()], cam.queue
                    self.record(cam.update(time.time(), boxes, self.wait, self.clean))
                    if before != ([(t.state, t.guests) for t in cam.tables.values()], cam.queue):
                        self.changed.set()
            time.sleep(max(.05, DETECT_EVERY - (time.time() - started)))

    def sync_once(self):
        now = time.time()
        with self.lock:
            batch, acks = self.events[:100], list(self.acks)
            report = [{**c.report(now, self.online.get(i, False)), "found": self.tables_seen.get(i, (0, []))[1][:40]} for i, c in self.cams.items()]
        out = [{**{k: v for k, v in e.items() if k != "at"}, "age": max(0, now - e["at"])} for e in batch]
        reply = self.cloud.sync(report, out, acks)
        with self.lock:
            sent = {e["id"] for e in batch}
            self.events = [e for e in self.events if e["id"] not in sent]
            self.acks = [a for a in self.acks if a not in acks]
            self.wait, self.clean = reply["wait_seconds"], reply["clean_seconds"]
            for cid, z in reply["zones"].items():
                if cid not in self.cams:
                    continue
                self.cams[cid].set_zones(z["version"], z["zones"], time.time())
                log(f"{self.cams[cid].name}: {len(z['zones'])} areas loaded")
                self.changed.set()
            for c in reply["commands"]:
                if c["id"] not in self.done and c["camera"] in self.cams:
                    self.record(self.cams[c["camera"]].command(c["zone"], c["action"], time.time()))
                    self.changed.set()
                self.done = (self.done + [c["id"]])[-200:]
                self.acks.append(c["id"])
        return reply["watch"]

    def send_pictures(self):
        with self.lock:
            shots = list(self.boxes.items())
        for cid, (frame, boxes) in shots:
            self.cloud.picture(cid, encode(frame, boxes, self.config.get("blur", True)))

    def run(self):
        self.restore()
        for c in self.config["cameras"]:
            self.add(c)
        threading.Thread(target=self.detect_loop, daemon=True).start()
        fails = 0
        while True:
            self.changed.clear()
            pause = IDLE
            if self.cloud:
                try:
                    if self.sync_once():
                        pause = WATCHED
                        self.send_pictures()
                    if not self.reachable:
                        log("Connected to the website")
                    fails, self.reachable = 0, True
                except Unlinked:
                    log("This PC was removed from the account")
                    self.config.pop("key", None)
                    write_config(self.config)
                    self.cloud, self.reachable = None, None
                except requests.RequestException as e:
                    fails, self.reachable = fails + 1, False
                    pause = min(60, 3 * 2 ** min(fails, 5))
                    log(f"Website not reachable ({getattr(e.response, 'status_code', None) or type(e).__name__}); trying again in {pause}s")
                    self.save()
                    time.sleep(pause)
                    continue
                self.save()
            time.sleep(1)
            self.changed.wait(pause - 1)


# ---------- settings on this PC ----------
def load_config():
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return {"cameras": [], "blur": True}


def write_config(config):
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, indent=2))
    tmp.replace(CONFIG)
    try:
        CONFIG.chmod(0o600)
    except OSError:
        pass


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart(on=None):
    """Read, or change, whether the app starts with Windows. None means it is not available."""
    if not FROZEN or sys.platform != "win32":
        return None
    import shutil
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            # Keep a copy in a fixed place, so tidying the Downloads folder does not break it.
            target = HOME / "TableWatch.exe"
            if Path(sys.executable).resolve() != target.resolve():
                shutil.copy2(sys.executable, target)
            winreg.SetValueEx(key, "TableWatch", 0, winreg.REG_SZ, f'"{target}" --background')
        elif on is False:
            try:
                winreg.DeleteValue(key, "TableWatch")
            except FileNotFoundError:
                pass
        try:
            winreg.QueryValueEx(key, "TableWatch")
            return True
        except FileNotFoundError:
            return False


# ---------- the page on this PC ----------
class Problem(Exception):
    pass


class Panel:
    """What the page on this PC can do. Reachable from this PC only."""

    def __init__(self, runner, config):
        self.runner, self.config = runner, config
        self.link, self.tried, self.lock = None, {}, threading.Lock()

    def state(self):
        r = self.runner
        with r.lock:
            cams = [{"id": c["id"], "name": c["name"], "address": discover.safe_label(c["source"]), "online": r.online.get(c["id"]),
                     "people": len(r.boxes[c["id"]][1]) if c["id"] in r.boxes else 0} for c in self.config["cameras"]]
        return {"linked": bool(self.config.get("key")), "restaurant": self.config.get("restaurant"), "waiting": bool(self.link),
                "reachable": r.reachable, "cameras": cams, "autostart": autostart(), "site": SITE}

    def do_link(self, _):
        try:
            r = requests.post(SITE + "/api/connector/link", json={"name": socket.gethostname()[:60] or "Restaurant PC"}, timeout=20)
            r.raise_for_status()
        except requests.RequestException:
            raise Problem("The website can't be reached. Check this PC's internet connection.")
        self.link = link = r.json()
        threading.Thread(target=self._claim, args=(link,), daemon=True).start()
        return {"url": f"{SITE}/app.html#/connect/{link['code']}"}

    def _claim(self, link):
        end = time.time() + 880
        while self.link is link and time.time() < end:
            time.sleep(2)
            try:
                r = requests.post(SITE + "/api/connector/link/claim", json=link, timeout=20)
            except requests.RequestException:
                continue
            if r.status_code == 404:
                break
            if r.ok and r.json().get("key"):
                self.config.update(key=r.json()["key"], restaurant=r.json()["restaurant"])
                write_config(self.config)
                self.runner.connect()
                break
        if self.link is link:
            self.link = None

    def do_scan(self, _):
        used = {discover.safe_label(c["source"]) for c in self.config["cameras"]}
        return {"found": [{**f, "added": f["ip"] in used} for f in discover.scan()]}

    def do_open(self, body):
        """Log in to one camera or recorder, or try a pasted address, and return pictures to choose from."""
        if body.get("webcam"):
            options = [("This computer's camera", "0"), ("Second camera", "1")]  # laptops often add an infrared one
        elif body.get("url"):
            if not str(body["url"]).startswith(("rtsp://", "rtsps://", "http://", "https://")):
                raise Problem("The address should start with rtsp://")
            options = [("Camera", str(body["url"]).strip())]
        else:
            try:
                found = discover.streams(str(body.get("ip", "")).strip(), str(body.get("user", "")).strip(), str(body.get("password", "")))
            except discover.WrongPassword:
                raise Problem("The username or password was refused. Use the login of the camera or recorder. Check it carefully: many lock for a while after several wrong tries.")
            except (ConnectionError, OSError, ValueError):
                raise Problem("Nothing answered at that address. Check that the camera is on and on this network.")
            if not found:
                raise Problem("The camera answered but offered no video we recognise. Switch on RTSP in its settings, or paste its RTSP address below.")
            options = [(f"Camera {ch}", url) for ch, url in found]
        with ThreadPoolExecutor(4) as pool:
            frames = list(pool.map(grab, [o[1] for o in options]))
        out = []
        for (name, source), frame in zip(options, frames):
            if frame is None or (body.get("webcam") and frame.std() < 2):  # nothing but one flat colour
                continue
            h, w = frame.shape[:2]
            jpeg = cv2.imencode(".jpg", cv2.resize(frame, (360, round(360 * h / w))), [cv2.IMWRITE_JPEG_QUALITY, 70])[1]
            token = hashlib.sha256(source.encode()).hexdigest()[:16]
            self.tried[token] = source
            out.append({"token": token, "name": name, "picture": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()})
        if not out:
            raise Problem("Connected, but no picture arrived. Check the camera and try again.")
        return {"options": out}

    def do_add(self, body):
        with self.lock:
            have = {c["source"] for c in self.config["cameras"]}
            for pick in body.get("cameras", [])[:16]:
                source = self.tried.get(pick.get("token"))
                if not source or source in have:
                    continue
                if len(self.config["cameras"]) >= 16:
                    raise Problem("One PC can watch up to 16 cameras.")
                used = {c["id"] for c in self.config["cameras"]}
                camera = {"id": next(f"cam{i}" for i in range(1, 99) if f"cam{i}" not in used),
                          "name": str(pick.get("name") or "Camera").strip()[:60] or "Camera", "source": source}
                self.config["cameras"].append(camera)
                self.runner.add(camera)
            write_config(self.config)
        return {}

    def do_remove(self, body):
        with self.lock:
            keep = [c for c in self.config["cameras"] if c["id"] != body.get("id")]
            if len(keep) < len(self.config["cameras"]):
                self.config["cameras"][:] = keep
                self.runner.remove(body["id"])
                write_config(self.config)
        return {}

    def do_autostart(self, body):
        autostart(bool(body.get("on")))
        return {}

    def do_quit(self, _):
        self.runner.save()
        threading.Timer(.5, os._exit, (0,)).start()
        return {}


def serve(panel):
    hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, data, kind="application/json"):
            body = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        # Other websites open on this PC must not be able to read or press anything here.
        def allowed(self):
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (not origin or origin.removeprefix("http://") in hosts)

        def do_GET(self):
            if not self.allowed():
                return self.reply(403, {})
            if self.path == "/":
                return self.reply(200, (FILES / "panel.html").read_bytes(), "text/html; charset=utf-8")
            return self.reply(200, panel.state()) if self.path == "/state" else self.reply(404, {})

        def do_POST(self):
            action = getattr(panel, "do_" + self.path[1:], None)
            if not self.allowed() or self.headers.get("Content-Type") != "application/json" or not action:
                return self.reply(403, {})
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 100_000)) or b"{}")
                self.reply(200, action(body))
            except Problem as e:
                self.reply(400, {"error": str(e)})
            except Exception:
                logging.getLogger("tablewatch").exception("panel")
                self.reply(500, {"error": "Something went wrong. Please try again."})

    class Server(ThreadingHTTPServer):
        allow_reuse_address = False  # so a second copy notices the first
        daemon_threads = True

    return Server(("127.0.0.1", PORT), Handler)


def start_logging():
    HOME.mkdir(parents=True, exist_ok=True)
    out = [logging.handlers.RotatingFileHandler(HOME / "log.txt", maxBytes=500_000, backupCount=1, encoding="utf-8")]
    if sys.stdout:
        out.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s", handlers=out)
    logging.getLogger("tablewatch").setLevel(logging.INFO)


def main():
    if "--check" in sys.argv:  # used by the build to prove the packaged app works
        people = Detector().people(np.zeros((360, 640, 3), np.uint8))
        assert people == [] and (FILES / "panel.html").exists()
        return
    start_logging()
    page = f"http://127.0.0.1:{PORT}/"
    config = load_config()
    panel = Panel(None, config)
    try:
        server = serve(panel)
    except OSError:  # already running
        webbrowser.open(page)
        return
    panel.runner = Runner(config, Detector())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"TableWatch is running: {page}")
    if "--background" not in sys.argv:
        webbrowser.open(page)
    try:
        panel.runner.run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
