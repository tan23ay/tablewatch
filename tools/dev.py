"""Run the whole site on this computer: python tools/dev.py (invite code: dev-invite)"""
import os
import sys
from pathlib import Path

import uvicorn

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
os.environ.setdefault("INVITE_CODE", "dev-invite")
os.environ.setdefault("SQLITE_PATH", str(root / "dev.db"))
uvicorn.run("server.app:app", host="127.0.0.1", port=int(os.environ.get("PORT", 8766)))
