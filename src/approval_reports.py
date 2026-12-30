"""Short-lived, structured diagnostics for the supervisor relay.
Reason: the owner can send relay errors and application faults to the approval server as error reports, by hand or
automatically, for up to 7 days (MAX_AGE).
Defines: MAX_AGE, MERGE_WINDOW, RETRY_DELAY, MAX_REPORTS, APP_CODES, SCHEMA, RelayError, Reports."""
import uuid
from time import time

from version import VERSION

MAX_AGE = 7 * 24 * 60 * 60
MERGE_WINDOW = 30 * 60
RETRY_DELAY = 120
MAX_REPORTS = 32
APP_CODES = frozenset({
    "window_start", "ui_boot", "ui_asset", "ui_runtime", "worker_status", "worker_blocks",
    "worker_watcher", "worker_minimize", "worker_display", "worker_reminders", "worker_updates",
    "worker_network", "worker_other",
})
_FIELDS = ("id", "operation", "category", "status", "first_seen", "count", "app_version")
SCHEMA = """
CREATE TABLE IF NOT EXISTS relay_reports (
    id TEXT PRIMARY KEY, operation TEXT NOT NULL, category TEXT NOT NULL, status INTEGER,
    first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, count INTEGER NOT NULL,
    app_version TEXT NOT NULL, queued INTEGER NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0,
    retry_at INTEGER NOT NULL DEFAULT 0
);
"""


class RelayError(OSError):
    def __init__(self, operation, category, status=None):
        self.operation, self.category, self.status = operation, category, status
        if status is not None:
            message = f"The approval server returned HTTP {status}."
        elif category == "response":
            message = "The approval server sent an unexpected response."
        else:
            message = "Lockdown could not reach the approval server."
        super().__init__(message)


class Reports:
    def __init__(self, connect):
        self._db = connect

    @staticmethod
    def _auto(db):
        row = db.execute("SELECT enabled FROM preferences WHERE name='relay_reports_auto'").fetchone()
        return row is not None and bool(row["enabled"])

    def settings(self, automatic):
        from webapi.core import ApiError

        if type(automatic) is not bool:
            raise ApiError("Choose whether to send error reports automatically.")
        with self._db(write=True) as db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES ('relay_reports_auto', ?)", (automatic,))
            if not automatic:
                db.execute("UPDATE relay_reports SET queued=0 WHERE queued=2 AND sent=0")

    def state(self, db, can_send):
        row = db.execute("""SELECT * FROM relay_reports WHERE first_seen>? AND category<>'application'
                            ORDER BY rowid DESC LIMIT 1""", (int(time()) - MAX_AGE,)).fetchone()
        latest = None
        if row is not None:
            latest = {key: row[key] for key in _FIELDS}
            latest["message"] = str(RelayError(row["operation"], row["category"], row["status"]))
            latest["delivery"] = "sent" if row["sent"] else "queued" if row["queued"] else "available"
        return {"can_send": can_send, "automatic": self._auto(db), "latest": latest}

    def record(self, operation, category, status, can_send):
        now = int(time())
        with self._db(write=True) as db:
            automatic = self._auto(db)
            if category == "application" and (operation not in APP_CODES or not automatic):
                return False
            db.execute("DELETE FROM relay_reports WHERE first_seen<=?", (now - MAX_AGE,))
            row = db.execute("""SELECT * FROM relay_reports WHERE (category='application')=?
                                ORDER BY rowid DESC LIMIT 1""", (category == "application",)).fetchone()
            if (row and row["last_seen"] >= now - MERGE_WINDOW
                    and (row["operation"], row["category"], row["status"])
                    == (operation, category, status)):
                db.execute("UPDATE relay_reports SET last_seen=?, count=min(count+1, 1000) WHERE id=?", (now, row["id"]))
                return False
            queued = 2 if can_send and automatic else 0
            db.execute("""INSERT INTO relay_reports
                          (id, operation, category, status, first_seen, last_seen, count, app_version, queued)
                          VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                       (uuid.uuid4().hex, operation, category, status, now, now, VERSION, queued))
            db.execute("""DELETE FROM relay_reports WHERE rowid IN
                          (SELECT rowid FROM relay_reports ORDER BY rowid DESC LIMIT -1 OFFSET ?)""", (MAX_REPORTS,))
        return True

    def queue(self, report_id):
        from webapi.core import ApiError

        if not isinstance(report_id, str) or len(report_id) != 32:
            raise ApiError("Unknown error report.")
        with self._db(write=True) as db:
            changed = db.execute("""UPDATE relay_reports SET queued=1
                                    WHERE id=? AND first_seen>? AND sent=0""",
                                 (report_id, int(time()) - MAX_AGE)).rowcount
        if not changed:
            raise ApiError("This report has already been sent or expired.")

    def next_due(self, pairs, application):
        """The next queued report with a sender (pairs: the relay of a pairing, application: the app's own reports),
        or None. The report is held back for RETRY_DELAY after a failed send."""
        now = int(time())
        with self._db(write=True) as db:
            db.execute("DELETE FROM relay_reports WHERE first_seen<=?", (now - MAX_AGE,))
            row = db.execute("""SELECT * FROM relay_reports WHERE queued>0 AND sent=0 AND retry_at<=?
                                AND ((category='application' AND ?) OR (category<>'application' AND ?))
                                ORDER BY rowid LIMIT 1""", (now, bool(application), bool(pairs))).fetchone()
            if row is None:
                return None
            db.execute("UPDATE relay_reports SET retry_at=? WHERE id=?", (now + RETRY_DELAY, row["id"]))
        return {key: row[key] for key in _FIELDS}

    def mark_sent(self, report_id):
        with self._db(write=True) as db:
            db.execute("UPDATE relay_reports SET queued=0, sent=1 WHERE id=?", (report_id,))

    def flush(self, send_report, send_application=None):
        fields = self.next_due(bool(send_report), bool(send_application))
        if fields is None:
            return False
        (send_application if fields["category"] == "application" else send_report)(fields)
        self.mark_sent(fields["id"])
        return True
