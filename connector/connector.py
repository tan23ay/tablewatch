"""TableWatch connector. Runs on a PC in the restaurant, on the same network as the cameras.

    python connector.py setup    pair with your account and add cameras
    python connector.py test     check each camera and save what the detector sees
    python connector.py run      start watching (keep this running during service)

Camera addresses and passwords stay in connector.json on this PC. Only table states and,
while the dashboard is open, still pictures with heads pixelated are sent out.
"""
import getpass
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlparse

# RTSP over TCP: slower to start than UDP but free of smeared frames on busy networks.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import requests  # noqa: E402

from tables import Camera, Table  # noqa: E402

HERE = Path(__file__).resolve().parent
CONFIG, STATE = HERE / "connector.json", HERE / "state.json"
MODEL = HERE / "models" / "yolox_s.onnx"
MODEL_URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx"
MODEL_SHA256 = "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"
SITE = "https://tablewatch-one.vercel.app"
IDLE, WATCHED, DETECT_EVERY = 15, 2.5, 1.0

BRANDS = {
    "1": ("Hikvision", "rtsp://{auth}{ip}:554/Streaming/Channels/{ch}02"),
    "2": ("Dahua or CP Plus", "rtsp://{auth}{ip}:554/cam/realmonitor?channel={ch}&subtype=1"),
    "3": ("TP-Link Tapo", "rtsp://{auth}{ip}:554/stream2"),
    "4": ("Another brand: paste its RTSP address", None),
    "5": ("This PC's webcam (for a trial)", None),
}


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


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
        sys.exit("The detector download was damaged. Please run this again.")
    part.replace(MODEL)


class Detector:
    SIZE = 640

    def __init__(self, threshold=.4):
        import onnxruntime as ort
        fetch_model()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        self.net = ort.InferenceSession(str(MODEL), opts, providers=["CPUExecutionProvider"])
        self.input, self.threshold = self.net.get_inputs()[0].name, threshold
        grids = []
        for stride in (8, 16, 32):
            n = self.SIZE // stride
            gy, gx = np.mgrid[:n, :n]
            grids.append(np.stack([gx.ravel(), gy.ravel(), np.full(n * n, stride)], 1))
        self.grid = np.concatenate(grids).astype(np.float32)

    def people(self, frame):
        """Boxes around people as (x0, y0, x1, y1), each from 0 to 1."""
        h, w = frame.shape[:2]
        r = min(self.SIZE / w, self.SIZE / h)
        img = np.full((self.SIZE, self.SIZE, 3), 114, np.uint8)
        small = cv2.resize(frame, (max(1, round(w * r)), max(1, round(h * r))))
        img[:small.shape[0], :small.shape[1]] = small
        out = self.net.run(None, {self.input: img.transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
        score = out[:, 4] * out[:, 5]  # class 0 is "person"
        keep = score > self.threshold
        out, grid, score = out[keep], self.grid[keep], score[keep]
        centre, size = (out[:, :2] + grid[:, :2]) * grid[:, 2:], np.exp(out[:, 2:4]) * grid[:, 2:]
        rects = np.concatenate([centre - size / 2, size], 1)
        picked = cv2.dnn.NMSBoxes(rects.tolist(), score.tolist(), self.threshold, .5)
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
        return cv2.VideoCapture(int(source))
    cap = cv2.VideoCapture()
    cap.open(str(source), cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000])
    return cap


def label(source):
    """A camera address that is safe to print: no username or password."""
    u = urlparse(str(source))
    return f"{u.scheme}://{u.hostname}" if u.hostname else str(source)


class Reader(threading.Thread):
    """Keeps only the newest frame of one stream and reconnects when it drops."""

    def __init__(self, name, source):
        super().__init__(daemon=True)
        self.label, self.source, self.is_file = name, source, Path(str(source)).is_file()
        self.lock, self.frame, self.at = threading.Lock(), None, 0

    def run(self):
        wait = 2
        while True:
            cap = open_stream(self.source)
            if cap.isOpened():
                log(f"{self.label}: connected")
                pause = 1 / (cap.get(cv2.CAP_PROP_FPS) or 25) if self.is_file else 0
                while True:
                    ok, frame = cap.read()
                    if not ok:
                        break
                    wait = 2
                    with self.lock:
                        self.frame, self.at = frame, time.time()
                    if pause:
                        time.sleep(pause)
            cap.release()
            if not self.is_file:
                log(f"{self.label}: no picture from {label(self.source)}, trying again in {wait}s")
                time.sleep(wait)
                wait = min(60, wait * 2)

    def latest(self):
        with self.lock:
            return (self.frame, self.at) if self.frame is not None and time.time() - self.at < 10 else (None, 0)


# ---------- cloud ----------
class Cloud:
    def __init__(self, site, key):
        self.site, self.http = site, requests.Session()
        self.http.headers["Authorization"] = f"Bearer {key}"

    def sync(self, cameras, events, acks):
        r = self.http.post(self.site + "/api/connector/sync", json={"cameras": cameras, "events": events, "acks": acks}, timeout=20)
        if r.status_code == 401:
            sys.exit("This connector was removed from the account. Run: python connector.py setup")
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
    def __init__(self, config, detector, cloud):
        self.config, self.detector, self.cloud = config, detector, cloud
        self.cams = {c["id"]: Camera(c["id"], c["name"]) for c in config["cameras"]}
        self.readers = {c["id"]: Reader(c["name"], c["source"]) for c in config["cameras"]}
        self.lock = threading.RLock()
        self.seen, self.boxes, self.online = {}, {}, {}
        self.events, self.acks, self.done = [], [], []
        self.wait, self.clean = 300, 180
        self.changed = threading.Event()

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
            if cid in self.cams:
                cam = self.cams[cid]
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
            for cid, reader in self.readers.items():
                frame, at = reader.latest()
                if frame is not None and at == self.seen.get(cid):
                    continue
                boxes = self.detector.people(frame) if frame is not None else None
                with self.lock:
                    if (boxes is not None) != self.online.get(cid):
                        self.changed.set()
                    self.online[cid] = boxes is not None
                    if boxes is not None:
                        self.seen[cid], self.boxes[cid] = at, (frame, boxes)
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
            report = [c.report(now, self.online.get(i, False)) for i, c in self.cams.items()]
        out = [{**{k: v for k, v in e.items() if k != "at"}, "age": max(0, now - e["at"])} for e in batch]
        reply = self.cloud.sync(report, out, acks)
        with self.lock:
            sent = {e["id"] for e in batch}
            self.events = [e for e in self.events if e["id"] not in sent]
            self.acks = [a for a in self.acks if a not in acks]
            self.wait, self.clean = reply["wait_seconds"], reply["clean_seconds"]
            for cid, z in reply["zones"].items():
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
        for r in self.readers.values():
            r.start()
        threading.Thread(target=self.detect_loop, daemon=True).start()
        fails, first = 0, True
        while True:
            self.changed.clear()
            pause = IDLE
            try:
                if self.sync_once():
                    pause = WATCHED
                    self.send_pictures()
                if first or fails:
                    log("Connected to", self.cloud.site)
                fails, first = 0, False
                self.save()
            except requests.RequestException as e:
                fails += 1
                pause = min(60, 3 * 2 ** min(fails, 5))
                code = getattr(e.response, "status_code", None)
                log(f"Can't reach the site ({code or type(e).__name__}). Still watching; trying again in {pause}s")
                self.save()
                time.sleep(pause)
                continue
            time.sleep(1)
            self.changed.wait(pause - 1)


# ---------- commands ----------
def ask(text, default=""):
    return input(f"{text}{f' [{default}]' if default else ''}: ").strip() or default


def add_camera(cameras):
    print("\nWhich camera or recorder is it?")
    for k, (name, _) in BRANDS.items():
        print(f"  {k}. {name}")
    choice = ask("Number", "1")
    name, pattern = BRANDS.get(choice, BRANDS["4"])
    if pattern:
        ip = ask("IP address of the camera or recorder, for example 192.168.1.64")
        user = ask("Username", "admin")
        password = getpass.getpass("Password (not shown): ")
        channel = ask("Channel number", "1") if "{ch}" in pattern else "1"
        source = pattern.format(auth=f"{quote(user, safe='')}:{quote(password, safe='')}@", ip=ip, ch=channel)
    elif choice == "5":
        source = "0"
    else:
        source = getpass.getpass("RTSP address (not shown): ").strip()
    print("Connecting to the camera...")
    cap = open_stream(source)
    ok = cap.isOpened() and cap.read()[0]
    cap.release()
    print("It works." if ok else "No picture. Check the address, the password, and that RTSP is switched on in the camera's settings.")
    if ok or ask("Save it anyway? (y/n)", "n").lower() == "y":
        title = ask("Name for this camera", f"Camera {len(cameras) + 1}")[:60]
        used = {c["id"] for c in cameras}
        cid = next(f"cam{i}" for i in range(1, 99) if f"cam{i}" not in used)
        cameras.append({"id": cid, "name": title, "source": source})


def write_config(config):
    CONFIG.write_text(json.dumps(config, indent=2))
    try:
        CONFIG.chmod(0o600)
    except OSError:
        pass


def setup():
    config = json.loads(CONFIG.read_text()) if CONFIG.exists() else {"cameras": [], "blur": True}
    if not config.get("key") or ask("Already paired. Pair again? (y/n)", "n").lower() == "y":
        site = ask("Site address", config.get("site", SITE)).rstrip("/")
        if urlparse(site).scheme != "https" and urlparse(site).hostname not in ("localhost", "127.0.0.1"):
            sys.exit("The site address must start with https://")
        code = ask("Pairing code from the site's Setup page")
        r = requests.post(site + "/api/connector/pair", json={"code": code, "name": ask("Name for this PC", "Restaurant PC")[:60]}, timeout=20)
        if not r.ok:
            sys.exit(r.json().get("detail", "Pairing failed.") if "json" in r.headers.get("content-type", "") else "Pairing failed.")
        config.update(site=site, key=r.json()["key"])
        print("Paired with", r.json()["restaurant"])
        write_config(config)
    while not config["cameras"] or ask("\nAdd another camera? (y/n)", "n").lower() == "y":
        before = len(config["cameras"])
        add_camera(config["cameras"])
        write_config(config)
        if len(config["cameras"]) == before and ask("Try again? (y/n)", "y").lower() != "y":
            break
    print("\nSaved. Start watching with: python connector.py run")


def load_config():
    if not CONFIG.exists():
        sys.exit("Not set up yet. Run: python connector.py setup")
    config = json.loads(CONFIG.read_text())
    if not config.get("cameras") or not config.get("key"):
        sys.exit("Setup isn't finished. Run: python connector.py setup")
    return config


def test():
    config, detector = load_config(), Detector()
    for c in config["cameras"]:
        cap = open_stream(c["source"])
        ok, frame = cap.read() if cap.isOpened() else (False, None)
        cap.release()
        if not ok:
            print(f"{c['name']}: no picture from {label(c['source'])}")
            continue
        started = time.time()
        boxes = detector.people(frame)
        took, (h, w) = time.time() - started, frame.shape[:2]
        for x0, y0, x1, y1 in boxes:
            cv2.rectangle(frame, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), (60, 220, 90), 2)
        out = HERE / f"test_{c['id']}.jpg"
        cv2.imwrite(str(out), frame)
        print(f"{c['name']}: {len(boxes)} people found in {took:.2f}s, picture saved to {out}")


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "run"
    if command == "setup":
        setup()
    elif command == "test":
        test()
    elif command == "run":
        config = load_config()
        log(f"Watching {len(config['cameras'])} camera(s). Press Ctrl+C to stop.")
        try:
            Runner(config, Detector(), Cloud(config["site"], config["key"])).run()
        except KeyboardInterrupt:
            log("Stopped")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
