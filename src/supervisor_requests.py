"""Desktop online approval inbox and persistent outbox.
Install one controller per web API Context with for_context(ctx). Start it after the resident wires up publication
and popups, and stop it during resident shutdown. The relay poll is in approval_worker.py (RelayWorker).
The private SQLite file (approval_store.py) is adjacent to the app database and outside JSON backups.
Encrypted v1 request fields: id, changes, comment, host (optional), sent_at and expires_at (UTC ISO). Encrypted v1
decision fields: id, decision (approved or declined) and decided_at (UTC ISO). A temporary request
expires at its end time, and other requests wait for an answer (approval_fields._wire_expiry).
Only the requesting desktop stores the operation and checks if it can still run.
Defines: MAX_PAIRS, OLD_REQUEST, WAITING, INTERRUPTED, for_context(ctx), record_app_fault(ctx, code), Inbox."""
import json
import logging
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta

from approval_fields import MAX_COMMENT, MAX_ROWS, _app_icon, _as_utc, _changes, _text, _wire_expiry
from approval_reports import RelayError, Reports
from approval_store import _current, _migrate, approvals_path
from approval_worker import RelayWorker, _parse_utc, _relay_module
from resident.icons import clean_host
from webapi.core import ApiError

MAX_PAIRS = 12
OLD_REQUEST = timedelta(hours=3)        # from here on it is marked as old and can be sent again (js/age.js: OLD_HOURS)
WAITING = "Waiting for a supervisor decision."
INTERRUPTED = "Application was interrupted. Check the current setting before requesting it again."
# (reentrant: while the tray app's Inbox is made under it, approvals_open makes the service's Inbox, on this same
# thread when the service runs in this process, as in tests/conftest.py)
_INBOX_LOCK = threading.RLock()
_LOG = logging.getLogger(__name__)


def _actions_module():
    import supervisor_actions
    return supervisor_actions


def for_context(ctx):
    """Use one worker and store per resident context."""
    with _INBOX_LOCK:
        if not hasattr(ctx, "_supervisor_inbox"):
            ctx._supervisor_inbox = Inbox(ctx)
        return ctx._supervisor_inbox


def record_app_fault(ctx, code):
    """Best-effort and consent-gated. The caller supplies an allowlisted code, never the error text."""
    try:
        for_context(ctx)._record(code, "application", None, True)
    except (OSError, sqlite3.Error, ApiError):
        _LOG.debug("Could not save an application diagnostic.")


class Inbox(RelayWorker):
    def __init__(self, ctx, transport=None):
        self.ctx = ctx
        self.path = approvals_path(ctx.db.path)
        self._transport = transport
        self._cloud = None
        self._stop = threading.Event()
        self._worker_lock = threading.Lock()
        self._thread = None
        self._outage = None      # the failed tries since the last good one (not stored: the reports keep the history)
        self._unsettled = {}     # (pair id, request id) -> a decision the service didn't take yet, given again next poll
        self._unstored = []      # (pair id, message): requests the service could not store yet, given again next poll
        if self._agent():              # (the tray app: the service makes and migrates the file it reads)
            if not self._is_current():
                try:
                    self._service("approvals_open")
                except ApiError as error:    # (the service is not up: it makes the file on a later approvals_maintain)
                    _LOG.info("Online approvals file not opened by the service yet: %s", error)
        else:
            with self._db() as db:
                _migrate(db)
        self._reports = Reports(self._db)

    def _agent(self):
        """Is this the tray app, whose writes to the approvals file the service makes (webapi/inbox_service.py)?"""
        return getattr(self.ctx, "writes", None) is not None

    def _service(self, name, *args):
        """One write of the tray app's worker, made by the service (webapi/service_ops.py) -> its answer's data."""
        from webapi import service_methods
        reply = service_methods.service_call(self.ctx, name, list(args))
        if not reply.get("ok"):
            raise ApiError(reply.get("error") or "Not allowed.")
        return reply.get("data")

    def _is_current(self):
        """Can the tray app read the file as it is? (False while it is missing or behind this version)"""
        try:
            with self._db() as db:
                return _current(db)
        except sqlite3.Error:
            return False

    @contextmanager
    def _db(self, write=False):
        if self._agent():       # (read-only: only SYSTEM and Administrators may write the file, blocker/data_acl.py)
            db = sqlite3.connect(self.path.absolute().as_uri() + "?mode=ro", uri=True, timeout=1.5)
        else:
            db = sqlite3.connect(self.path, timeout=1.5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def refresh_alerts(self):
        """The notifications brought up to date after a change the service made (service_methods._deliver)."""
        self._sync_alerts()

    def _report_target(self, db):
        if getattr(self._transport, "can_report", False) is True:
            return self._transport.send_report
        if self._cloud:
            row = db.execute("""SELECT profile FROM pairs WHERE json_extract(profile, '$.relay_access') IS NOT NULL
                                ORDER BY role LIMIT 1""").fetchone()
            if row:
                profile = json.loads(row["profile"])
                return lambda report: self._cloud.report_pair(profile, report)
        return None

    def _can_report(self):
        with self._db() as db:
            return self._report_target(db) is not None

    def set_report_uploads(self, automatic):
        self._transports()
        if not self._cloud and not self._can_report():
            raise ApiError("Error reporting is unavailable on this relay.")
        self._reports.settings(automatic)
        self._changed()

    def send_report(self, report_id):
        if not self._can_report():
            raise ApiError("Error reporting is unavailable on this relay.")
        self._reports.queue(report_id)
        self._changed()

    def _changed(self):
        self._sync_alerts()
        publish = getattr(self.ctx, "publish", None)
        if publish is not None:
            publish("supervisor_requests_changed", {})

    def _waiting(self, db):
        """The incoming requests that need a decision, oldest first."""
        return db.execute("""SELECT * FROM requests WHERE direction='incoming' AND status='pending'
                             ORDER BY received_at, rowid""").fetchall()

    def waiting(self):
        """What the bar at the top of the window shows."""
        with self._db() as db:
            return [self._waiting_data(row) for row in self._waiting(db)]

    @staticmethod
    def _waiting_data(row):
        return {**{key: row[key] for key in ("id", "peer", "comment")}, "changes": json.loads(row["changes"]),
                "asked_at": row["sent_at"]}

    def _sync_alerts(self):
        """The pop-ups of the waiting requests: those that are gone are taken down, new ones shown."""
        alerts = getattr(self.ctx, "approval_alerts", None)
        if alerts is None:
            return
        try:
            with self._db() as db:
                rows = self._waiting(db) if self._popup(db, "requests") else []
                can_reply = self._cloud_supervising(db)
        except sqlite3.Error:
            _LOG.debug("The request notifications will be brought up to date later.")
            return
        alerts.sync([{**self._waiting_data(row), "can_reply": row["pair_id"] in can_reply} for row in rows])

    @staticmethod
    def _cloud_supervising(db):
        """The pairs whose requests can be answered with a note."""
        return {row["id"] for row in db.execute("""SELECT id FROM pairs WHERE role='supervisor'
                AND json_extract(profile, '$.relay_access') IS NOT NULL""")}

    @staticmethod
    def _request_text(peer, changes):
        return f"{peer}: {changes[0][:180]}"

    def _notice(self, message, incoming, request_id, **details):
        notice = getattr(self.ctx, "approval_notice", None)
        if notice is not None:
            with self._db() as db:
                enabled = self._popup(db, "requests" if incoming else "results")
            if enabled:
                notice(message, incoming, request_id, **details)

    @staticmethod
    def _popup(db, name):
        row = db.execute("SELECT enabled FROM preferences WHERE name=?", (name,)).fetchone()
        return row is None or bool(row["enabled"])

    def set_popups(self, requests, results):
        if not isinstance(requests, bool) or not isinstance(results, bool):
            raise ApiError("Choose whether to show request and result pop-ups.")
        with self._db(write=True) as db:
            db.executemany("INSERT OR REPLACE INTO preferences VALUES (?,?)",
                           (("requests", requests), ("results", results)))
        self._changed()

    def get(self):
        result = {"incoming": [], "outgoing": [], "paired": ""}
        with self._db() as db:
            paired = db.execute("SELECT name FROM pairs WHERE role='requester'").fetchone()
            if paired is not None:
                result["paired"] = paired["name"]
            cloud_supervising = self._cloud_supervising(db)
            for row in db.execute("SELECT * FROM requests ORDER BY received_at DESC, rowid DESC"):
                data = {k: row[k] for k in ("id", "peer", "comment", "received_at", "status", "reason")}
                data["asked_at"] = row["sent_at"]
                data["changes"] = json.loads(row["changes"])
                data["unread"] = bool(row["unread"])
                data.update({k: row[k] for k in ("host", "app", "decided_at", "decision_received_at", "decision_note") if row[k]})
                if row["direction"] == "incoming" and row["pair_id"] in cloud_supervising:
                    data["can_reply"] = True
                if row["status"] == "applying":
                    data.update(status="failed", reason=INTERRUPTED)
                result[row["direction"]].append(data)
            result["popup_requests"] = self._popup(db, "requests")
            result["popup_results"] = self._popup(db, "results")
            result["reports"] = self._reports.state(db, self._report_target(db) is not None)
            result["reports"]["can_collect_app"] = self._cloud is not None
        outage = self._outage
        result["outage"] = ({key: outage[key] for key in ("message", "since", "refused")}
                            if outage and outage["shown"] else None)
        return result

    def has_unread(self):
        with self._db() as db:
            return db.execute("SELECT 1 FROM requests WHERE unread=1 LIMIT 1").fetchone() is not None

    def mark_read(self, direction, request_id):
        if direction not in ("incoming", "outgoing") or not isinstance(request_id, str):
            raise ApiError("Unknown approval request.")
        with self._db(write=True) as db:
            row = self._find(db, direction, request_id)
            changed = db.execute("""UPDATE requests SET unread=0 WHERE direction=? AND pair_id=? AND id=?
                                    AND unread=1""", (direction, row["pair_id"], request_id)).rowcount
        if changed:
            self._changed()
        if direction == "incoming":
            alerts = getattr(self.ctx, "approval_alerts", None)
            publish = getattr(self.ctx, "publish", None)
            if alerts is not None:
                alerts.close(request_id)
            elif publish is not None:      # (run in the service: the tray app takes its notification down)
                publish("supervisor_request_opened", {"id": request_id})

    def paired_name(self):
        with self._db() as db:
            row = db.execute("SELECT name FROM pairs WHERE role='requester'").fetchone()
            return row["name"] if row else ""

    def create_pair(self, name):
        name = _text(name, "Requester name", 80, required=True)
        self._transports()
        use_cloudflare = self._cloud is not None and getattr(self._transport, "can_report", False) is not True
        with self._db() as db:
            self._check_supervisor_name(db, name, use_cloudflare)
        module = _relay_module()
        try:
            if use_cloudflare:
                profile, invitation = module.new_cloudflare_pair(self._cloud)
            else:
                profile, invitation = module.generate_pair()
        except RelayError as exc:
            raise ApiError(str(exc)) from None
        profile = module.protect_profile(profile)      # (the signing key: only this Windows account reads it)
        with self._db(write=True) as db:
            self._check_supervisor_name(db, name, use_cloudflare)
            db.execute("INSERT INTO pairs VALUES (?, 'supervisor', ?, ?)",
                       (profile["id"], name, json.dumps(profile)))
        self._changed()
        return {"invitation": invitation}

    @staticmethod
    def _check_supervisor_name(db, name, use_cloudflare):
        pairs = db.execute("""SELECT name, json_extract(profile, '$.relay_access') IS NOT NULL AS cloudflare
                              FROM pairs WHERE role='supervisor'""").fetchall()
        if any(row["name"].casefold() == name.casefold() and bool(row["cloudflare"]) == use_cloudflare for row in pairs):
            raise ApiError("That requester name is already in use.")
        if len(pairs) >= MAX_PAIRS:
            raise ApiError("This desktop has reached the requester limit.")

    def prepare_pair(self, name, invitation):
        name = _text(name, "Supervisor name", 80, required=True)
        invitation = _text(invitation, "Invitation", 4096, required=True)
        try:
            profile = _relay_module().load_pair(invitation)
        except ValueError:
            raise ApiError("This invitation could not be read.") from None
        with self._db() as db:
            if db.execute("SELECT 1 FROM pairs WHERE id=? AND role='supervisor'", (profile["id"],)).fetchone():
                raise ApiError("Use this invitation on your requester's desktop.")
        return lambda: self._save_pair(name, profile)

    def _save_pair(self, name, profile):
        with self._db(write=True) as db:
            if db.execute("SELECT 1 FROM pairs WHERE id=? AND role='supervisor'", (profile["id"],)).fetchone():
                raise ApiError("Use this invitation on your requester's desktop.")
            db.execute("DELETE FROM pairs WHERE role='requester' AND id<>?", (profile["id"],))
            db.execute("INSERT OR REPLACE INTO pairs VALUES (?, 'requester', ?, ?)",
                       (profile["id"], name, json.dumps(profile)))
            db.execute("""UPDATE requests SET status='failed', reason='The supervisor pairing changed.',
                          delivery=NULL, packet=NULL
                          WHERE direction='outgoing' AND status='pending' AND pair_id<>?""", (profile["id"],))
        self._changed()

    def send(self, ticket, comment):
        comment = _text(comment, "Comment", MAX_COMMENT)
        def queue(request):
            with self._db(write=True) as db:
                self._check_can_send(db)
                return self._queue_request(db, request, comment)
        request_id = self.ctx.guard.take_online(ticket, queue)
        self._changed()
        return {"id": request_id}

    def resend(self, request_id, comment):
        comment = _text(comment, "Comment", MAX_COMMENT)
        with self._db(write=True) as db:
            self._check_can_send(db)
            row = self._find(db, "outgoing", request_id)
            waiting = row["status"] == "pending"
            if (row["status"] not in ("pending", "expired", "late", "declined", "failed") or row["operation"] is None
                    or waiting and _as_utc(self.ctx.now()) - _parse_utc(row["sent_at"]) < OLD_REQUEST):
                raise ApiError("This request cannot be sent again.")
            request = _actions_module().renew(self.ctx, json.loads(row["operation"]))
            new_id = self._queue_request(db, request, comment)
            if waiting:       # (only the new one can still be approved)
                self._replace(db, row)
        self._changed()
        return {"id": new_id}

    @staticmethod
    def _check_can_send(db):
        if db.execute("SELECT 1 FROM pairs WHERE role='requester'").fetchone() is None:
            raise ApiError("Pair with a supervisor first.")
        if db.execute("SELECT count(*) FROM requests").fetchone()[0] >= MAX_ROWS:
            raise ApiError("The approval inbox is full.")

    def _queue_request(self, db, request, comment):
        now = self.ctx.now()
        expires = datetime.fromisoformat(request["expires_at"])
        if expires.tzinfo is not None or not now < expires:
            raise ApiError("This change has expired. Start it again.")
        peer = db.execute("SELECT id, name, profile FROM pairs WHERE role='requester'").fetchone()
        request_id = uuid.uuid4().hex
        changes = _changes(request["changes"])
        record = json.dumps(request["operation"])
        from webapi import approval_service
        approval_service.seal(self.ctx.db, request_id, record)       # (an approval applies only this record)
        sent = _as_utc(now)
        sent_at = sent.isoformat()
        deadline = _as_utc(expires) if request.get("expiry_reason") else None
        payload = {"v": 1, "id": request_id, "changes": changes, "comment": comment,
                   "sent_at": sent_at, "expires_at": _wire_expiry(sent, deadline).isoformat()}
        host = request.get("host")
        if host and clean_host(host):
            payload["host"] = clean_host(host)
        profile = json.loads(peer["profile"])
        app = _app_icon(request.get("app"))
        if app and "relay_access" in profile:
            payload["app"] = app
        try:
            packet = _relay_module().seal(profile, "request", payload)
        except ValueError:
            raise ApiError("This request is too large to send. Try a shorter comment or fewer changes.") from None
        db.execute("""INSERT INTO requests (id, direction, pair_id, peer, changes, comment, received_at,
                      expires_at, status, reason, host, operation, delivery, sent_at, expiry_reason, packet,
                      decided_at, decision_received_at, app) VALUES (
                      ?, 'outgoing', ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, 'request', ?, ?, ?, NULL, NULL, ?)""",
                   (request_id, peer["id"], peer["name"], json.dumps(changes), comment,
                    now.isoformat(), expires.isoformat(), WAITING, host,
                    record, sent_at, request.get("expiry_reason"), packet, app))
        return request_id

    @staticmethod
    def _find(db, direction, request_id):
        if not isinstance(request_id, str):
            raise ApiError("Unknown approval request.")
        rows = db.execute("SELECT * FROM requests WHERE direction=? AND id=? LIMIT 2",
                          (direction, request_id)).fetchall()
        if len(rows) != 1:
            raise ApiError("Unknown approval request.")
        return rows[0]

    def decide(self, request_id, decision, note=""):
        if decision in ("approve", "decline"):
            decision += "d"
        if decision not in ("approved", "declined"):
            raise ApiError("Choose Approve or Decline.")
        note = _text(note, "Reply note", MAX_COMMENT)
        with self._db(write=True) as db:
            row = self._find(db, "incoming", request_id)
            now = self.ctx.now()
            if row["status"] != "pending" or datetime.fromisoformat(row["expires_at"]) <= now:
                raise ApiError("This request is no longer pending.")
            pair = db.execute("SELECT profile FROM pairs WHERE id=? AND role='supervisor'",
                              (row["pair_id"],)).fetchone()
            if pair is None:
                raise ApiError("This supervisor pairing was removed.")
            profile = json.loads(pair["profile"])
            payload = {"v": 1, "id": request_id, "decision": decision, "decided_at": _as_utc(now).isoformat()}
            if note:
                if "relay_access" not in profile:
                    raise ApiError("Create a Cloudflare pairing to send reply notes.")
                payload["note"] = note
            packet = _relay_module().seal(profile, "decision", payload)
            stored = _relay_module().protect_profile(profile)
            if stored is not profile:              # (a pairing made before its signing key was protected)
                db.execute("UPDATE pairs SET profile=? WHERE id=? AND role='supervisor'",
                           (json.dumps(stored), row["pair_id"]))
            db.execute("""UPDATE requests SET status=?, reason='', delivery='decision', packet=?, decided_at=?,
                          unread=0, decision_note=?
                          WHERE direction='incoming' AND id=? AND pair_id=?""",
                       (decision, packet, now.isoformat(), note, request_id, row["pair_id"]))
        self._changed()

    @staticmethod
    def _finish(db, row, status, reason):
        db.execute("""UPDATE requests SET status=?, reason=?, delivery=NULL, packet=NULL, unread=1
                      WHERE direction='outgoing' AND pair_id=? AND id=?""",
                   (status, reason, row["pair_id"], row["id"]))
