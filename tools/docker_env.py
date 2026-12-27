"""Write .env with a random database password and invite code for docker compose."""
import secrets
from pathlib import Path

path = Path(__file__).resolve().parent.parent / ".env"
if path.exists():
    raise SystemExit(".env already exists; keeping it.")
path.write_text(f"DB_PASSWORD={secrets.token_hex(24)}\nINVITE_CODE={secrets.token_hex(8)}\nPORT=8080\n")
print("Wrote .env. Your invite code is in that file.")
