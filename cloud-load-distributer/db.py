"""SQLite database layer: admins, servers, request logs, health logs.

The database file always lives next to this file (not in the folder you
happen to start Python from), so you never end up with two different lb.db
files. Override the location with the LB_DB_PATH environment variable.
"""
import hashlib
import hmac
import os
import re
import sqlite3
import threading
from datetime import datetime, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("LB_DB_PATH", os.path.join(BASE_DIR, "lb.db"))

DEFAULT_USER = "admin"
DEFAULT_PASSWORD = "admin123"

_lock = threading.Lock()
_LEGACY_SHA256 = re.compile(r"^[0-9a-f]{64}$")


# ---------- passwords ----------
def hash_pw(password: str) -> str:
    """Salted PBKDF2 hash (safe to store)."""
    return generate_password_hash(password, method="pbkdf2:sha256")


def verify_pw(stored: str, password: str) -> bool:
    """Check a password. Also accepts the old unsalted SHA-256 hashes."""
    if _LEGACY_SHA256.match(stored or ""):
        digest = hashlib.sha256(password.encode()).hexdigest()
        return hmac.compare_digest(stored, digest)
    try:
        return check_password_hash(stored, password)
    except (ValueError, TypeError):
        return False


def needs_rehash(stored: str) -> bool:
    return bool(_LEGACY_SHA256.match(stored or ""))


# ---------- connection helpers ----------
def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _run(sql, args=(), fetch=False):
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(sql, args)
            result = cur.fetchall() if fetch else cur.lastrowid
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def query(sql, args=(), one=False):
    rows = _run(sql, args, fetch=True)
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    return _run(sql, args)


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def seconds_ago(seconds):
    return (datetime.now() - timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")


# ---------- setup ----------
def init_db():
    with _lock:
        conn = get_conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS admins(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS servers(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    url TEXT UNIQUE NOT NULL,
                    status TEXT DEFAULT 'unknown',
                    response_ms REAL DEFAULT 0,
                    active_conn INTEGER DEFAULT 0,
                    total_requests INTEGER DEFAULT 0,
                    last_checked TEXT
                );
                CREATE TABLE IF NOT EXISTS request_logs(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT, client_ip TEXT, server_url TEXT,
                    status_code INTEGER, latency_ms REAL
                );
                CREATE TABLE IF NOT EXISTS health_logs(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT, server_url TEXT, status TEXT, response_ms REAL
                );
                CREATE INDEX IF NOT EXISTS idx_request_ts ON request_logs(ts);
                CREATE INDEX IF NOT EXISTS idx_health_ts ON health_logs(ts);
                """
            )
            # A server can't have connections open after a restart.
            conn.execute("UPDATE servers SET active_conn=0")
            if not conn.execute("SELECT 1 FROM admins").fetchone():
                conn.execute(
                    "INSERT INTO admins(username,password_hash) VALUES(?,?)",
                    (DEFAULT_USER, hash_pw(DEFAULT_PASSWORD)),
                )
            conn.commit()
        finally:
            conn.close()


def reset_admin(password=DEFAULT_PASSWORD, username=DEFAULT_USER):
    """Create or reset an admin account. Used by `python app.py --reset-admin`."""
    existing = query("SELECT id FROM admins WHERE username=?", (username,), one=True)
    if existing:
        execute("UPDATE admins SET password_hash=? WHERE username=?", (hash_pw(password), username))
    else:
        execute("INSERT INTO admins(username,password_hash) VALUES(?,?)", (username, hash_pw(password)))


def prune_logs(keep_requests=50000, keep_health=3000):
    """Keep the log tables from growing forever."""
    execute(
        "DELETE FROM request_logs WHERE id <= (SELECT COALESCE(MAX(id),0) FROM request_logs) - ?",
        (keep_requests,),
    )
    execute(
        "DELETE FROM health_logs WHERE id <= (SELECT COALESCE(MAX(id),0) FROM health_logs) - ?",
        (keep_health,),
    )
