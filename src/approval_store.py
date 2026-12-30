"""The SQLite file of the online approvals inbox, config.db.approvals, beside config.db.
Reason: the service makes and upgrades the file (open_store, _migrate). The tray app finds and checks the file
(approvals_path, _current) before reading.
Defines: approvals_path(db_path), open_store(db_path), _migrate(db), _current(db)."""
import sqlite3

from approval_reports import SCHEMA as REPORT_SCHEMA

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pairs (
    id TEXT NOT NULL, role TEXT NOT NULL, name TEXT NOT NULL, profile TEXT NOT NULL,
    PRIMARY KEY (id, role)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_requester_pair ON pairs (role) WHERE role = 'requester';
CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, enabled INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS requests (
    id TEXT NOT NULL, direction TEXT NOT NULL, pair_id TEXT NOT NULL, peer TEXT NOT NULL,
    changes TEXT NOT NULL, comment TEXT NOT NULL, received_at TEXT NOT NULL,
    expires_at TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
    host TEXT, operation TEXT, delivery TEXT, sent_at TEXT NOT NULL, expiry_reason TEXT,
    packet TEXT, decided_at TEXT, decision_received_at TEXT, unread INTEGER NOT NULL DEFAULT 0, app TEXT,
    decision_note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (direction, pair_id, id)
);
CREATE INDEX IF NOT EXISTS requests_delivery ON requests (delivery, sent_at);
"""


def approvals_path(db_path):
    """config.db.approvals: the inbox's own SQLite file beside config.db."""
    return db_path.with_name(db_path.name + ".approvals")


def _migrate(db):
    """The inbox's tables made and brought up to date, in WAL mode (the service's connection is open while it runs:
    open_store)."""
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(_SCHEMA)
    db.executescript(REPORT_SCHEMA)
    columns = {row[1] for row in db.execute("PRAGMA table_info(requests)")}
    if "unread" not in columns:
        db.execute("ALTER TABLE requests ADD COLUMN unread INTEGER NOT NULL DEFAULT 0")
    if "app" not in columns:
        db.execute("ALTER TABLE requests ADD COLUMN app TEXT")
    if "decision_note" not in columns:
        db.execute("ALTER TABLE requests ADD COLUMN decision_note TEXT NOT NULL DEFAULT ''")


def _current(db):
    """Has the file every table and column this version reads?"""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"pairs", "preferences", "requests", "relay_reports"} <= tables:
        return False
    return {"unread", "app", "decision_note"} <= {row[1] for row in db.execute("PRAGMA table_info(requests)")}


def open_store(db_path):
    """The approvals file made and brought up to date, as the connection that is open while the service runs
    (service.py). SQLite deletes the WAL files when the last connection closes, and files it made again would take
    the data folder's permissions (blocker/data_acl.py locks them while this connection is open)."""
    db = sqlite3.connect(approvals_path(db_path), timeout=10, check_same_thread=False)
    _migrate(db)
    db.commit()
    return db
