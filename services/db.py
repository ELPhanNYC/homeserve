import os
import sqlite3
from contextlib import contextmanager

# One small SQLite file for everything HomeServe has to remember.
_DEFAULT_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "homeserve.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    last_used REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY,
    address TEXT NOT NULL,
    time REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS uploads (
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    username TEXT NOT NULL,
    PRIMARY KEY (mtime_ns, size)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS photo_dates (
    name TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    taken TEXT,
    PRIMARY KEY (name, mtime_ns, size)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS board_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    notes TEXT NOT NULL,
    status TEXT NOT NULL,
    position INTEGER NOT NULL,
    completed REAL
);
"""
# the last table above: a database without it is new, or from an older version
_NEWEST_TABLE = "board_cards"


@contextmanager
def connect():
    """A connection holding one transaction, committed if nothing is raised.
    Only one can write at a time, so never do slow work inside it."""
    path = os.getenv("AUTH_DB", "").strip() or _DEFAULT_DB
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), mode=0o700, exist_ok=True)
        # created by hand so that no other user can read it, even briefly
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    con = sqlite3.connect(path, timeout=10)
    try:
        con.execute("PRAGMA foreign_keys = ON")
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (_NEWEST_TABLE,)).fetchone():
            con.executescript(_SCHEMA)
        with con:
            yield con
    finally:
        con.close()
