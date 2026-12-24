"""Desktop online approval inbox and persistent outbox.

Install one controller per web API Context with for_context(ctx). Start it after the
resident wires up publication and popups, and stop it during resident shutdown.
The private SQLite file is adjacent to the app database and outside JSON backups.

A request that changes a rule or a setting waits until it is answered. Only one for today or
for something temporary (its action has an "until") expires, when that ends. Older versions
refuse a v1 packet whose expires_at is more than two hours ahead, so a later deadline is
written into it by _wire_expiry.

Encrypted v1 request fields: id, changes, comment, host (optional), sent_at and
expires_at (UTC ISO). Encrypted v1 decision fields: id, decision (approved or
declined) and decided_at (UTC ISO).
Only the requesting desktop stores the operation and checks if it can still run.
"""
import json
import logging
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from approval_reports import RelayError, Reports, SCHEMA as REPORT_SCHEMA
from resident.icons import clean_exe, clean_host
from supervisor_actions import NO_DEADLINE, ApprovalExpired
from webapi.core import ApiError

POLL_SECONDS = 12
MAX_BACKOFF = 120
OUTAGE_TRIES = 3          # this many failed tries in a row are an outage worth saying
HISTORY_DAYS = 7
MAX_ROWS = 1000
MAX_PAIRS = 12
MAX_CHANGES = 100
MAX_COMMENT = 240
WIRE_WINDOW = timedelta(hours=2)        # the longest expires_at that versions up to 0.100.1 accept
MAX_REQUEST_AGE = timedelta(days=HISTORY_DAYS)
OLD_REQUEST = timedelta(hours=3)        # from here on it is marked as old and can be sent again (js/age.js: OLD_HOURS)
FUTURE_TOLERANCE = timedelta(minutes=5)
WAITING = "Waiting for a supervisor decision."
REPLACED = "It was sent again."
EXPIRED = "What it was for has ended."
LATE = "Approval arrived after the change expired."
INTERRUPTED = "Application was interrupted. Check the current setting before requesting it again."
_INBOX_LOCK = threading.Lock()
_LOG = logging.getLogger(__name__)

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


def _relay_module():
    import supervisor_relay
    return supervisor_relay


def _actions_module():
    import supervisor_actions
    return supervisor_actions


def _text(value, label, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ApiError(f"{label} must be text of {'1 to' if required else 'up to'} {limit} characters.")
    return value.strip()


def _changes(value):
    if (not isinstance(value, list) or not 1 <= len(value) <= MAX_CHANGES
            or any(not isinstance(change, str) or not 1 <= len(change) <= 500 for change in value)):
        raise ValueError("Invalid change descriptions.")
    return value


def _app_icon(value):
    if isinstance(value, str) and value.lower().endswith(".exe"):
        return clean_exe(value)
    return None


def _parse_utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta():
        raise ValueError("Missing UTC timestamp.")
    return stamp


def _as_utc(stamp):
    return stamp.astimezone(timezone.utc)


def _local_iso(stamp):
    return stamp.astimezone().replace(tzinfo=None).isoformat()


def _wire_expiry(sent_at, deadline):
    """expires_at for the packet. A deadline too far ahead for WIRE_WINDOW is told by how many microseconds expires_at
    falls short of the whole window: one per minute until the deadline. No deadline: exactly the whole window."""
    if deadline is None:
        return sent_at + WIRE_WINDOW
    if deadline - sent_at <= WIRE_WINDOW - timedelta(seconds=1):
        return deadline
    minutes = -((sent_at - deadline) // timedelta(minutes=1))
    return sent_at + WIRE_WINDOW - timedelta(microseconds=min(minutes, 999_999))


def _wire_deadline(sent_at, expires_at):
    """The deadline _wire_expiry wrote (to the minute when it is far ahead), or None."""
    short = WIRE_WINDOW - (expires_at - sent_at)
    if not short:
        return None
    if short >= timedelta(seconds=1):
        return expires_at
    return (sent_at + timedelta(minutes=short.microseconds)).replace(second=0, microsecond=0)


def _valid_id(value):
    return isinstance(value, str) and len(value) == 32 and uuid.UUID(hex=value).hex == value


def for_context(ctx):
    """Use one worker and store per resident context."""
    with _INBOX_LOCK:
        if not hasattr(ctx, "_supervisor_inbox"):
            ctx._supervisor_inbox = Inbox(ctx)
        return ctx._supervisor_inbox


def record_app_fault(ctx, code):
    """Best-effort and consent-gated. The caller supplies an allowlisted code, never the error text."""
    try:
        for_context(ctx)._reports.record(code, "application", None, True)
    except (OSError, sqlite3.Error):
        _LOG.debug("Could not save an application diagnostic.")


class Inbox:
    def __init__(self, ctx, transport=None):
        self.ctx = ctx
        db_path = ctx.db.path
        self.path = db_path.with_name(db_path.name + ".approvals")
        self._transport = transport
        self._cloud = None
        self._stop = threading.Event()
        self._worker_lock = threading.Lock()
        self._thread = None
        self._outage = None      # the failed tries since the last good one (not stored: the reports keep the history)
        with self._db() as db:
            db.executescript(_SCHEMA)
            db.executescript(REPORT_SCHEMA)
        with self._db(write=True) as db:
            columns = {row["name"] for row in db.execute("PRAGMA table_info(requests)")}
            if "unread" not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN unread INTEGER NOT NULL DEFAULT 0")
            if "app" not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN app TEXT")
            if "decision_note" not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN decision_note TEXT NOT NULL DEFAULT ''")
        self._reports = Reports(self._db)

    @contextmanager
    def _db(self, write=False):
        db = sqlite3.connect(self.path, timeout=1.5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def start(self):
        with self._worker_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            if self._transport is None:
                module = _relay_module()
                self._transport = module.Relay()
                self._cloud = module.CloudflareRelay()
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="lockdown-approvals", daemon=True)
            self._thread.start()

    def stop(self):
        with self._worker_lock:
            self._stop.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(2)

    def _run(self):
        delay = POLL_SECONDS
        while not self._stop.is_set():
            try:
                self.tick()
                delay = POLL_SECONDS
                self._connected()
            except RelayError as exc:
                delay = min(delay * 2, MAX_BACKOFF)
                self._record_relay_error(exc)
            except Exception:
                # The durable outbox retains anything whose publication failed.
                # Exception text can contain relay URLs or request material.
                _LOG.debug("Online approvals will retry.")
                delay = min(delay * 2, MAX_BACKOFF)
            if not self._stop.is_set():
                try:
                    with self._db() as db:
                        send_report = self._report_target(db)
                    send_application = self._cloud.report_application if self._cloud else None
                    if (send_report or send_application) and self._reports.flush(send_report, send_application):
                        self._changed()
                except (OSError, sqlite3.Error):
                    _LOG.debug("Relay error reports will retry.")
            self._stop.wait(delay)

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

    def _record_relay_error(self, error):
        try:
            added = self._reports.record(error.operation, error.category, error.status, self._can_report())
            with self._db() as db:
                waiting = db.execute("SELECT 1 FROM requests WHERE delivery IS NOT NULL LIMIT 1").fetchone() is not None
        except sqlite3.Error:
            _LOG.debug("Could not save an approval relay error.")
            added = waiting = False
        outage = self._outage or {"since": self.ctx.now().isoformat(), "tries": 0, "said": set(), "shown": False}
        outage["tries"] += 1
        outage["message"], outage["refused"] = str(error), error.status is not None
        # One missed poll (waking from sleep, a Wi-Fi dropout) is nothing to tell. A refusal by the server is, and so is
        # anything that holds up a request or a decision.
        lasting = waiting or outage["tries"] >= OUTAGE_TRIES
        outage["shown"] = outage["shown"] or lasting or outage["refused"]
        say = (lasting or (added and outage["refused"])) and error.status not in outage["said"]
        if say:
            outage["said"].add(error.status)
        self._outage = outage
        if outage["shown"]:
            self._changed()
        publish = getattr(self.ctx, "publish", None)
        if say and publish is not None:
            publish("supervisor_relay_error", {"message": str(error)})

    def _connected(self):
        """A whole poll went through: the page stops showing the error. Its record stays for the error reports."""
        outage, self._outage = self._outage, None
        if outage and outage["shown"]:
            self._changed()

    def set_report_uploads(self, automatic):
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
        alerts = getattr(self.ctx, "approval_alerts", None)
        if direction == "incoming" and alerts is not None:
            alerts.close(request_id)

    def paired_name(self):
        with self._db() as db:
            row = db.execute("SELECT name FROM pairs WHERE role='requester'").fetchone()
            return row["name"] if row else ""

    def create_pair(self, name):
        name = _text(name, "Requester name", 80, required=True)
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
    def _replace(db, row):
        db.execute("""UPDATE requests SET status='replaced', reason=?, delivery=NULL, packet=NULL, unread=0
                      WHERE direction=? AND pair_id=? AND id=?""",
                   (REPLACED, row["direction"], row["pair_id"], row["id"]))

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
                    json.dumps(request["operation"]), sent_at, request.get("expiry_reason"), packet, app))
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
                raise ApiError("This supervisor pairing is no longer available.")
            profile = json.loads(pair["profile"])
            payload = {"v": 1, "id": request_id, "decision": decision, "decided_at": _as_utc(now).isoformat()}
            if note:
                if "relay_access" not in profile:
                    raise ApiError("Create a Cloudflare pairing to send reply notes.")
                payload["note"] = note
            packet = _relay_module().seal(profile, "decision", payload)
            db.execute("""UPDATE requests SET status=?, reason='', delivery='decision', packet=?, decided_at=?,
                          unread=0, decision_note=?
                          WHERE direction='incoming' AND id=? AND pair_id=?""",
                       (decision, packet, now.isoformat(), note, request_id, row["pair_id"]))
        self._changed()

    def _maintain(self):
        now = self.ctx.now()
        with self._db(write=True) as db:
            expired = db.execute("""UPDATE requests SET status='expired', reason=coalesce(expiry_reason, ?),
                                    delivery=NULL, packet=NULL WHERE status='pending' AND expires_at<=?""",
                                 (EXPIRED, now.isoformat())).rowcount
            removed = db.execute("""DELETE FROM requests
                                    WHERE status<>'pending' AND sent_at<?""",
                                 (_as_utc(now - timedelta(days=HISTORY_DAYS)).isoformat(),)).rowcount
        if expired or removed:
            self._changed()
        else:
            self._sync_alerts()      # (after a restart: the requests still waiting are shown again)

    def tick(self):
        """One resident poll and bounded outbox batch. The transport must bound its own I/O."""
        self._maintain()
        with self._db() as db:
            profiles = {(row["id"], row["role"]): (row["name"], json.loads(row["profile"]))
                        for row in db.execute("SELECT * FROM pairs")}
            pending = db.execute("SELECT * FROM requests WHERE delivery IS NOT NULL ORDER BY sent_at LIMIT 12").fetchall()
        if not profiles:
            return
        transport = _relay_module()
        if self._transport is None:
            self._transport = transport.Relay()
        topics, cloud_pairs = {}, {}
        for (pair_id, role), (name, profile) in profiles.items():
            kind = "request" if role == "supervisor" else "decision"
            entry = (kind, pair_id, name, profile)
            if "relay_access" in profile:
                cloud_pairs[pair_id] = entry
            else:
                topics[transport.topic(profile, kind)] = entry
        failure = None
        unreachable = set()
        for entries, fetch in ((cloud_pairs, self._poll_cloudflare), (topics, self._poll_legacy)):
            if not entries:
                continue
            try:
                messages, unavailable = fetch(entries)
                unreachable.update(unavailable)
                if unavailable:
                    failure = failure or RelayError("poll", "response")
                for channel, message in messages:
                    if self._stop.is_set():
                        return
                    if channel in entries:
                        self._receive(entries[channel], message)
            except RelayError as error:
                failure = failure or error
                unreachable.update(entry[1] for entry in entries.values())
        for row in pending:
            if self._stop.is_set():
                return
            role = "requester" if row["direction"] == "outgoing" else "supervisor"
            profile = profiles.get((row["pair_id"], role))
            if profile and row["pair_id"] not in unreachable:
                try:
                    self._deliver(row, profile[1], transport)
                except RelayError as error:
                    failure = failure or error
                    unreachable.add(row["pair_id"])
        if failure is not None:
            raise failure

    def _poll_cloudflare(self, entries):
        if not self._cloud:
            self._cloud = _relay_module().CloudflareRelay()
        return self._cloud.poll_pairs([entry[3] for entry in entries.values()])

    def _poll_legacy(self, entries):
        return self._transport.poll(list(entries)), []

    def _deliver(self, row, profile, transport):
        kind = row["delivery"]
        if "relay_access" in profile:
            self._cloud.publish_pair(profile, row["packet"])
        else:
            self._transport.publish(transport.topic(profile, kind), row["packet"])
        with self._db(write=True) as db:
            db.execute("UPDATE requests SET delivery=NULL, packet=NULL WHERE direction=? AND pair_id=? AND id=?",
                       (row["direction"], row["pair_id"], row["id"]))

    def _receive(self, topic_data, message):
        kind, pair_id, peer, profile = topic_data
        try:
            packet = _relay_module().open_message(profile, kind, message)
            if not isinstance(packet, dict) or type(packet.get("v")) is not int or packet["v"] != 1:
                return
            request_id = packet.get("id")
            if not _valid_id(request_id):
                return
            if kind == "request":
                if packet.keys() - {"host", "app"} != {"v", "id", "changes", "comment", "sent_at", "expires_at"}:
                    return
                changes = _changes(packet["changes"])
                comment = _text(packet["comment"], "Comment", MAX_COMMENT)
                sent_at = _parse_utc(packet["sent_at"])
                expires_at = _parse_utc(packet["expires_at"])
                host = packet.get("host")
                if host is not None and (not isinstance(host, str) or clean_host(host) != host):
                    return
                app = _app_icon(packet.get("app"))
                now = _as_utc(self.ctx.now())
                if (not now - MAX_REQUEST_AGE <= sent_at <= now + FUTURE_TOLERANCE
                        or not sent_at < expires_at <= sent_at + WIRE_WINDOW):
                    return
            else:
                allowed = {"note"} if "relay_access" in profile else set()
                if (packet.keys() - allowed != {"v", "id", "decision", "decided_at"}
                        or packet["decision"] not in ("approved", "declined")):
                    return
                note = _text(packet.get("note", ""), "Reply note", MAX_COMMENT)
                decided_at = _parse_utc(packet["decided_at"])
                now = _as_utc(self.ctx.now())
                if not now - timedelta(days=HISTORY_DAYS) <= decided_at <= now + FUTURE_TOLERANCE:
                    return
        except (ApiError, ValueError, TypeError, OverflowError):
            return
        if kind == "request":
            self._incoming(pair_id, peer, request_id, changes, comment, sent_at,
                           _wire_deadline(sent_at, expires_at), host, app)
        else:
            self._decision(pair_id, request_id, packet["decision"], decided_at, note)

    def _incoming(self, pair_id, peer, request_id, changes, comment, sent_at, deadline, host, app=None):
        now = self.ctx.now()
        expired = deadline is not None and deadline <= _as_utc(now)
        status, reason = ("expired", EXPIRED) if expired else ("pending", "")
        expires_at = _local_iso(deadline) if deadline else NO_DEADLINE.isoformat()
        with self._db(write=True) as db:
            if db.execute("SELECT count(*) FROM requests").fetchone()[0] >= MAX_ROWS:
                return
            inserted = db.execute("""INSERT OR IGNORE INTO requests (id, direction, pair_id, peer, changes,
                 comment, received_at, expires_at, status, reason, host, sent_at, unread, app) VALUES
                 (?, 'incoming', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                                  (request_id, pair_id, peer, json.dumps(changes), comment,
                                   now.isoformat(), expires_at, status, reason, host, sent_at.isoformat(), app)).rowcount
            if inserted:      # the same change asked for again takes the place of the older request
                for row in db.execute("""SELECT * FROM requests WHERE direction='incoming' AND pair_id=? AND changes=?
                                         AND status='pending' AND sent_at<?""",
                                      (pair_id, json.dumps(changes), sent_at.isoformat())).fetchall():
                    self._replace(db, row)
        if inserted:
            self._changed()
            if not expired:
                self._notice(self._request_text(peer, changes), True, request_id)

    def _decision(self, pair_id, request_id, decision, decided_at, note=""):
        with self._db(write=True) as db:
            row = db.execute("""SELECT requests.* FROM requests JOIN pairs ON pairs.id=requests.pair_id
                                WHERE requests.direction='outgoing' AND requests.pair_id=? AND requests.id=?
                                AND pairs.role='requester'""", (pair_id, request_id)).fetchone()
            if row is None or row["status"] not in ("pending", "expired"):
                return
            now = self.ctx.now()
            status, reason = decision, ""
            if decision == "approved":
                if row["status"] == "expired" or datetime.fromisoformat(row["expires_at"]) <= now:
                    status, reason = "late", row["expiry_reason"] or LATE
                else:
                    status = "applying"
            db.execute("""UPDATE requests SET decided_at=?, decision_received_at=?, decision_note=?
                          WHERE direction='outgoing' AND pair_id=? AND id=?""",
                       (_local_iso(decided_at), now.isoformat(), note, pair_id, request_id))
            self._finish(db, row, status, reason)
        # The committed claim survives a crash after the protected action starts.
        if status == "applying":
            try:
                if datetime.fromisoformat(row["expires_at"]) <= self.ctx.now():
                    status, reason = "late", row["expiry_reason"] or LATE
                else:
                    _actions_module().apply(self.ctx, json.loads(row["operation"]))
                    status = "approved"
            except ApprovalExpired as exc:
                status, reason = "late", str(exc)
            except ApiError as exc:
                if datetime.fromisoformat(row["expires_at"]) <= self.ctx.now():
                    status, reason = "late", row["expiry_reason"] or LATE
                else:
                    status, reason = "failed", str(exc)
            except Exception:
                status, reason = "failed", "The approved change could not be applied."
            with self._db(write=True) as db:
                self._finish(db, row, status, reason)
        self._changed()
        target = f" for {row['host']}" if row["host"] else ""
        message = {
            "approved": f"{row['peer']} approved your change{target}.",
            "declined": f"{row['peer']} declined your request{target}.",
            "late": f"{row['peer']} approved your request{target} after it expired.",
            "failed": f"Your approved change{target} could not be applied.",
        }
        self._notice(message[status], False, request_id, status=status, note=note)

    @staticmethod
    def _finish(db, row, status, reason):
        db.execute("""UPDATE requests SET status=?, reason=?, delivery=NULL, packet=NULL, unread=1
                      WHERE direction='outgoing' AND pair_id=? AND id=?""",
                   (status, reason, row["pair_id"], row["id"]))
