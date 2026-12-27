"""Storage. Postgres when DATABASE_URL is set, otherwise a local SQLite file for development."""
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or ""
SQLITE_PATH = os.environ.get("SQLITE_PATH", "tablewatch.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY, restaurant TEXT NOT NULL, email TEXT NOT NULL UNIQUE, password TEXT NOT NULL,
  wait_minutes INTEGER NOT NULL DEFAULT 5, clean_minutes INTEGER NOT NULL DEFAULT 3,
  watch_until DOUBLE PRECISION NOT NULL DEFAULT 0, created DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, account_id TEXT NOT NULL, expires DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS attempts (who TEXT NOT NULL, at DOUBLE PRECISION NOT NULL);
CREATE INDEX IF NOT EXISTS attempts_who ON attempts (who, at);
CREATE TABLE IF NOT EXISTS links (code TEXT PRIMARY KEY, secret TEXT NOT NULL, name TEXT NOT NULL, account_id TEXT, expires DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS connectors (
  id TEXT PRIMARY KEY, account_id TEXT NOT NULL, name TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
  last_seen DOUBLE PRECISION NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS cameras (
  id TEXT PRIMARY KEY, account_id TEXT NOT NULL, connector_id TEXT NOT NULL, local_id TEXT NOT NULL,
  name TEXT NOT NULL, zones TEXT NOT NULL DEFAULT '[]', version INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT '{}', state_at DOUBLE PRECISION NOT NULL DEFAULT 0,
  frame BLOB, frame_at DOUBLE PRECISION NOT NULL DEFAULT 0, UNIQUE (connector_id, local_id));
CREATE INDEX IF NOT EXISTS cameras_account ON cameras (account_id);
CREATE TABLE IF NOT EXISTS commands (
  id TEXT PRIMARY KEY, connector_id TEXT NOT NULL, local_id TEXT NOT NULL, zone_id TEXT NOT NULL,
  action TEXT NOT NULL, created DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, account_id TEXT NOT NULL, camera_id TEXT NOT NULL, zone TEXT NOT NULL,
  type TEXT NOT NULL, guests INTEGER NOT NULL DEFAULT 0, at DOUBLE PRECISION NOT NULL);
CREATE INDEX IF NOT EXISTS events_account ON events (account_id, at);
CREATE TABLE IF NOT EXISTS visits (
  id TEXT PRIMARY KEY, account_id TEXT NOT NULL, camera_id TEXT NOT NULL, zone TEXT NOT NULL,
  guests INTEGER NOT NULL, seated_at DOUBLE PRECISION NOT NULL, left_at DOUBLE PRECISION NOT NULL,
  waited DOUBLE PRECISION, local_day TEXT NOT NULL, weekday INTEGER NOT NULL, hour INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS visits_account ON visits (account_id, seated_at);
CREATE TABLE IF NOT EXISTS waitlist (
  id TEXT PRIMARY KEY, account_id TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL, at DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS push_subs (endpoint TEXT PRIMARY KEY, account_id TEXT NOT NULL, data TEXT NOT NULL);
"""

_pool, _lock, _ready = [], threading.Lock(), False


class Conn:
    """The same small query interface over both databases. SQL uses ? placeholders."""

    def __init__(self, raw, pg):
        self.raw, self.pg, self.used = raw, pg, time.time()

    def run(self, sql, *args):
        return self.raw.execute(sql.replace("?", "%s") if self.pg else sql, args)

    def all(self, sql, *args):
        cur = self.run(sql, *args)
        names = [c[0] for c in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    def one(self, sql, *args):
        rows = self.all(sql, *args)
        return rows[0] if rows else None


def _open():
    if URL:
        import psycopg
        # Pooled Postgres hosts do not support server-side prepared statements.
        return Conn(psycopg.connect(URL, prepare_threshold=None, connect_timeout=8), True)
    raw = sqlite3.connect(SQLITE_PATH, check_same_thread=False, timeout=10)
    raw.execute("PRAGMA journal_mode=WAL")
    return Conn(raw, False)


def _take():
    with _lock:
        c = _pool.pop() if _pool else None
    if c and time.time() - c.used > 20:
        try:
            c.run("SELECT 1")
            c.raw.rollback()
        except Exception:
            c = None
    return c or _open()


def _migrate(c):
    global _ready
    if c.pg:
        c.run("SELECT pg_advisory_xact_lock(7203114)")
    for stmt in SCHEMA.split(";"):
        if stmt.strip():
            c.run(stmt.replace("BLOB", "BYTEA") if c.pg else stmt)
    c.raw.commit()
    _ready = True


@contextmanager
def tx():
    """One transaction: commits on success, rolls back on any error."""
    c = _take()
    try:
        if not _ready:
            _migrate(c)
        yield c
        c.raw.commit()
    except BaseException:
        try:
            c.raw.rollback()
        except Exception:
            c = None
        raise
    finally:
        if c:
            c.used = time.time()
            with _lock:
                if len(_pool) < 5:
                    _pool.append(c)
                    c = None
            if c:
                c.raw.close()
