"""Camera login, against a small stand-in for a recorder that speaks RTSP with digest logins."""
import hashlib
import re
import socketserver
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "connector"))
import discover  # noqa: E402


class Recorder(socketserver.BaseRequestHandler):
    realm, works, password, refused = "", (), "p@ss:w/rd", 0

    def handle(self):
        text = self.request.recv(8192).decode()
        url = text.split()[1]
        auth = re.search(r'Authorization: Digest .*response="(\w+)"', text)
        md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
        good = md5(f"{md5(f'admin:{self.realm}:{self.password}')}:abc:{md5(f'DESCRIBE:{url}')}")
        if not auth or auth.group(1) != good:
            type(self).refused += bool(auth)
            out = f'RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\nWWW-Authenticate: Digest realm="{self.realm}", nonce="abc"\r\n\r\n'
        else:
            path = re.sub(r"^rtsp://[^/]+", "", url)
            out = f"RTSP/1.0 {'200 OK' if path in self.works else '404 Not Found'}\r\nCSeq: 1\r\n\r\n"
        self.request.sendall(out.encode())


@pytest.fixture
def recorder():
    made = []

    def start(realm, works):
        kind = type("R", (Recorder,), {"realm": realm, "works": works, "refused": 0})
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), kind)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        made.append(server)
        return f"127.0.0.1:{server.server_address[1]}", kind
    yield start
    for s in made:
        s.shutdown()
        s.server_close()


def test_dahua_recorder_lists_its_channels(recorder):
    path = "/cam/realmonitor?channel={}&subtype=1"
    address, _ = recorder("Login to 4F0123", [path.format(c) for c in (1, 2, 4)])
    found = discover.streams(address, "admin", "p@ss:w/rd")
    assert [c for c, _ in found] == [1, 2, 4]
    assert found[0][1] == f"rtsp://admin:p%40ss%3Aw%2Frd@{address}{path.format(1)}"


def test_hikvision_and_single_cameras(recorder):
    address, _ = recorder("IP Camera(C1234)", ["/Streaming/Channels/102"])
    assert [c for c, _ in discover.streams(address, "admin", "p@ss:w/rd")] == [1]
    address, _ = recorder("TP-LINK IP-Camera", ["/stream2"])
    assert discover.streams(address, "admin", "p@ss:w/rd")[0][1].endswith("/stream2")


def test_wrong_password_stops_before_a_lockout(recorder):
    address, kind = recorder("IP Camera(C1234)", ["/Streaming/Channels/102"])
    with pytest.raises(discover.WrongPassword):
        discover.streams(address, "admin", "nope")
    assert kind.refused == 2


def test_unknown_camera_and_nothing_there(recorder):
    address, _ = recorder("Mystery", ["/other"])
    assert discover.streams(address, "admin", "p@ss:w/rd") == []
    with pytest.raises(ConnectionError):
        discover.streams("127.0.0.1:1", "admin", "x")
    assert discover.safe_label("rtsp://admin:secret@10.0.0.5:554/x") == "10.0.0.5"
