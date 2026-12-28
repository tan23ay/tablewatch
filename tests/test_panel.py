"""The page on the restaurant's PC. Needs the connector's own libraries."""
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("cv2")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "connector"))
import connector  # noqa: E402


def test_webcam_choice_skips_missing_and_blank_cameras(monkeypatch):
    view = np.random.default_rng(1).integers(0, 255, (48, 64, 3), np.uint8)
    panel = connector.Panel(None, {"cameras": []})
    monkeypatch.setattr(connector, "grab", lambda s: view if s == "1" else np.zeros_like(view))
    found = panel.do_open({"webcam": True})["options"]
    assert [f["name"] for f in found] == ["Second camera"] and panel.tried[found[0]["token"]] == "1"
    monkeypatch.setattr(connector, "grab", lambda s: None)
    with pytest.raises(connector.Problem):
        panel.do_open({"webcam": True})
