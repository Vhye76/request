import logging
import os
import sqlite3
import threading
import time

log = logging.getLogger("store")

OPEN = "open"
DONE = "done"
STATUSES = (OPEN, DONE)
KINDS = ("movie", "tv")

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL CHECK (kind IN ('movie', 'tv')),
    tmdb_id       INTEGER NOT NULL,
    title         TEXT NOT NULL,
    year          INTEGER,
    overview      TEXT,
    poster_path   TEXT,
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    created_at    REAL NOT NULL,
    completed_at  REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS requests_open ON requests(kind, tmdb_id) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS requests_status ON requests(status);

CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value_json  TEXT NOT NULL,
    updated_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash  TEXT,
    totp_secret    TEXT,
    totp_pending   TEXT,
    last_totp_step INTEGER,
    mode           TEXT NOT NULL DEFAULT 'password',
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
"""


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, path):
        self.path = str(path)
        self._lock = threading.RLock()
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        #----- under WAL, NORMAL syncs the disk at a checkpoint and not at every commit.
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()

    #----- Requests
    def _open_row(self, kind, tmdb_id):
        return self._db.execute(
            "SELECT * FROM requests WHERE kind = ? AND tmdb_id = ? AND status = 'open'", (kind, tmdb_id)
        ).fetchone()

    def request_open(self, kind, tmdb_id, title, year, overview, poster_path):
        now = time.time()
        with self._lock:
            row = self._open_row(kind, tmdb_id)
            if row is not None:
                return dict(row), False
            try:
                cur = self._db.execute(
                    "INSERT INTO requests (kind, tmdb_id, title, year, overview, poster_path, status, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                    (kind, tmdb_id, title, year, overview, poster_path, now),
                )
            #----- the partial unique index refused a second open row for the title;  the existing one answers.
            except sqlite3.IntegrityError:
                self._db.rollback()
                return dict(self._open_row(kind, tmdb_id)), False
            self._db.commit()
            return dict(self._db.execute("SELECT * FROM requests WHERE id = ?", (cur.lastrowid,)).fetchone()), True

    def request_get(self, request_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
            return dict(row) if row else None

    def requests(self, status=None):
        with self._lock:
            if status == OPEN:
                cur = self._db.execute("SELECT * FROM requests WHERE status = 'open' ORDER BY created_at DESC")
            elif status == DONE:
                cur = self._db.execute("SELECT * FROM requests WHERE status = 'done' ORDER BY completed_at DESC")
            else:
                cur = self._db.execute(
                    "SELECT * FROM requests ORDER BY status = 'done', COALESCE(completed_at, created_at) DESC"
                )
            return [dict(r) for r in cur.fetchall()]

    def request_counts(self):
        with self._lock:
            out = {OPEN: 0, DONE: 0}
            for row in self._db.execute("SELECT status, COUNT(*) n FROM requests GROUP BY status"):
                out[row["status"]] = row["n"]
            return out

    def request_set_status(self, request_id, status):
        if status not in STATUSES:
            raise ValueError("status must be one of %s" % ", ".join(STATUSES))
        with self._lock:
            row = self._db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
            if row is None:
                return None
            if row["status"] == status:
                return dict(row)
            completed = time.time() if status == DONE else None
            #----- a reopen collides with the partial unique index when the title already has a newer open request.
            try:
                self._db.execute(
                    "UPDATE requests SET status = ?, completed_at = ? WHERE id = ?", (status, completed, request_id)
                )
            except sqlite3.IntegrityError:
                self._db.rollback()
                raise Conflict("this title already has an open request")
            self._db.commit()
            return dict(self._db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone())

    #----- Settings
    def settings_all(self):
        with self._lock:
            return [(r["key"], r["value_json"]) for r in self._db.execute("SELECT key, value_json FROM settings")]

    def settings_put(self, rows):
        with self._lock:
            self._db.executemany(
                "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
                rows,
            )
            self._db.commit()

    def settings_delete(self, keys):
        with self._lock:
            self._db.executemany("DELETE FROM settings WHERE key = ?", [(str(k),) for k in keys])
            self._db.commit()

    #----- Users
    def user_count(self):
        with self._lock:
            return self._db.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]

    def user_get(self, user_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def user_by_name(self, username):
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (str(username),)
            ).fetchone()
            return dict(row) if row else None

    def users(self):
        with self._lock:
            cur = self._db.execute("SELECT * FROM users ORDER BY username COLLATE NOCASE")
            return [dict(r) for r in cur.fetchall()]

    def user_create(self, username, password_hash, mode, totp_secret=None, only_if_empty=False):
        now = time.time()
        with self._lock:
            #----- the emptiness check and the insert share the lock, so the first account is created once.
            if only_if_empty and self._db.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]:
                return None
            try:
                cur = self._db.execute(
                    "INSERT INTO users (username, password_hash, totp_secret, mode, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (str(username), password_hash, totp_secret, mode, now, now),
                )
            except sqlite3.IntegrityError:
                self._db.rollback()
                return None
            self._db.commit()
            return cur.lastrowid

    def user_update(self, user_id, **fields):
        if not fields:
            return
        fields["updated_at"] = time.time()
        assignments = ", ".join("%s = ?" % k for k in fields)
        with self._lock:
            self._db.execute(
                "UPDATE users SET %s WHERE id = ?" % assignments, list(fields.values()) + [user_id]
            )
            self._db.commit()

    def user_delete(self, user_id):
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            self._db.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self._db.commit()

    #----- Sessions, stored by the hash of the token and never the token
    def session_create(self, token_hash, user_id, created_at, expires_at):
        with self._lock:
            self._db.execute(
                "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash, user_id, created_at, expires_at),
            )
            self._db.commit()

    def session_get(self, token_hash):
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM sessions WHERE token_hash = ?", (token_hash,)
            ).fetchone()
            return dict(row) if row else None

    def session_delete(self, token_hash):
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            self._db.commit()

    def sessions_delete_for_user(self, user_id):
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            self._db.commit()

    def sessions_purge_expired(self, now):
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            self._db.commit()
