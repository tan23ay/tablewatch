"""Set a new password for a customer: DATABASE_URL=... python tools/reset_password.py owner@example.com"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from server import db  # noqa: E402
from server.app import hash_password  # noqa: E402

email = sys.argv[1].strip().lower()
password = getpass.getpass("New password (10+ characters): ")
if len(password) < 10:
    sys.exit("Too short.")
with db.tx() as c:
    row = c.one("SELECT id FROM accounts WHERE email = ?", email)
    if not row:
        sys.exit("No account with that email.")
    c.run("UPDATE accounts SET password = ? WHERE id = ?", hash_password(password), row["id"])
    c.run("DELETE FROM sessions WHERE account_id = ?", row["id"])
print("Password changed. All devices were signed out.")
