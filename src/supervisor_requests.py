"""Desktop online approval inbox and persistent outbox.

Install one controller per web API Context with for_context(ctx). Start it after the
resident wires up publication and popups, and stop it during resident shutdown.
The private SQLite file is adjacent to the app database and outside JSON backups.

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

from resident.icons import clean_host
from supervisor_actions import ApprovalExpired
from webapi.core import ApiError

POLL_SECONDS = 12
MAX_BACKOFF = 120
HISTORY_DAYS = 7
MAX_ROWS = 1000
MAX_PAIRS = 12
MAX_CHANGES = 100
MAX_COMMENT = 240
APPROVAL_WINDOW = timedelta(hours=2)
MAX_REQUEST_AGE = timedelta(days=1)
FUTURE_TOLERANCE = timedelta(minutes=5)
WAITING = "Waiting for a supervisor decision."
EXPIRED = "The change expired before it could be applied."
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
    packet TEXT, decided_at TEXT, decision_received_at TEXT, unread INTEGER NOT NULL DEFAULT 0,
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


def _parse_utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta():
        raise ValueError("Missing UTC timestamp.")
    return stamp


def _as_utc(stamp):
    return stamp.astimezone(timezone.utc)


def _local_iso(stamp):
    return stamp.astimezone().replace(tzinfo=None).isoformat()


def _valid_id(value):
    return isinstance(value, str) and len(value) == 32 and uuid.UUID(hex=value).hex == value


def for_context(ctx):
    """Use one worker and store per resident context."""
    with _INBOX_LOCK:
        if not hasattr(ctx, "_supervisor_inbox"):
            ctx._supervisor_inbox = Inbox(ctx)
        return ctx._supervisor_inbox


class Inbox:
    def __init__(self, ctx, transport=None):
        self.ctx = ctx
        db_path = ctx.db.path
        self.path = db_path.with_name(db_path.name + ".approvals")
        self._transport = transport
        self._stop = threading.Event()
        self._worker_lock = threading.Lock()
        self._thread = None
        with self._db() as db:
            db.executescript(_SCHEMA)
        with self._db(write=True) as db:
            if not any(row["name"] == "unread" for row in db.execute("PRAGMA table_info(requests)")):
                db.execute("ALTER TABLE requests ADD COLUMN unread INTEGER NOT NULL DEFAULT 0")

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
            except Exception:
                # The durable outbox retains anything whose publication failed.
                # Exception text can contain relay URLs or request material.
                _LOG.debug("Online approvals will retry.")
                delay = min(delay * 2, MAX_BACKOFF)
            self._stop.wait(delay)

    def _changed(self):
        publish = getattr(self.ctx, "publish", None)
        if publish is not None:
            publish("supervisor_requests_changed", {})

    def _notice(self, message, incoming, request_id):
        notice = getattr(self.ctx, "approval_notice", None)
        if notice is not None:
            with self._db() as db:
                enabled = self._popup(db, "requests" if incoming else "results")
            if enabled:
                notice(message, incoming, request_id)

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
            for row in db.execute("SELECT * FROM requests ORDER BY received_at DESC, rowid DESC"):
                data = {k: row[k] for k in ("id", "peer", "comment", "received_at", "expires_at", "status", "reason")}
                data["changes"] = json.loads(row["changes"])
                data["unread"] = bool(row["unread"])
                data.update({k: row[k] for k in ("host", "decided_at", "decision_received_at") if row[k]})
                if row["status"] == "applying":
                    data.update(status="failed", reason=INTERRUPTED)
                result[row["direction"]].append(data)
            result["popup_requests"] = self._popup(db, "requests")
            result["popup_results"] = self._popup(db, "results")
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

    def paired_name(self):
        with self._db() as db:
            row = db.execute("SELECT name FROM pairs WHERE role='requester'").fetchone()
            return row["name"] if row else ""

    def create_pair(self, name):
        name = _text(name, "Requester name", 80, required=True)
        with self._db(write=True) as db:
            names = [row["name"].casefold() for row in db.execute("SELECT name FROM pairs WHERE role='supervisor'")]
            if name.casefold() in names:
                raise ApiError("That requester name is already in use.")
            if len(names) >= MAX_PAIRS:
                raise ApiError("This desktop has reached the requester limit.")
            profile, invitation = _relay_module().generate_pair()
            db.execute("INSERT INTO pairs VALUES (?, 'supervisor', ?, ?)",
                       (profile["id"], name, json.dumps(profile)))
        self._changed()
        return {"invitation": invitation}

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
            if row["status"] not in ("expired", "late", "declined", "failed") or row["operation"] is None:
                raise ApiError("This request cannot be sent again.")
            request = _actions_module().renew(self.ctx, json.loads(row["operation"]))
            new_id = self._queue_request(db, request, comment)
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
        if expires.tzinfo is not None or not now < expires <= now + APPROVAL_WINDOW:
            raise ApiError("This change has expired. Start it again.")
        peer = db.execute("SELECT id, name, profile FROM pairs WHERE role='requester'").fetchone()
        request_id = uuid.uuid4().hex
        changes = _changes(request["changes"])
        sent_at = _as_utc(now).isoformat()
        payload = {"v": 1, "id": request_id, "changes": changes, "comment": comment,
                   "sent_at": sent_at, "expires_at": min(_as_utc(expires), _as_utc(now) + APPROVAL_WINDOW).isoformat()}
        host = request.get("host")
        if host and clean_host(host):
            payload["host"] = clean_host(host)
        try:
            packet = _relay_module().seal(json.loads(peer["profile"]), "request", payload)
        except ValueError:
            raise ApiError("This request is too large to send. Try a shorter comment or fewer changes.") from None
        db.execute("""INSERT INTO requests (id, direction, pair_id, peer, changes, comment, received_at,
                      expires_at, status, reason, host, operation, delivery, sent_at, expiry_reason, packet,
                      decided_at, decision_received_at) VALUES (
                      ?, 'outgoing', ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, 'request', ?, ?, ?, NULL, NULL)""",
                   (request_id, peer["id"], peer["name"], json.dumps(changes), comment,
                    now.isoformat(), expires.isoformat(), WAITING, host,
                    json.dumps(request["operation"]), sent_at, request.get("expiry_reason"), packet))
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

    def decide(self, request_id, decision):
        if decision in ("approve", "decline"):
            decision += "d"
        if decision not in ("approved", "declined"):
            raise ApiError("Choose Approve or Decline.")
        with self._db(write=True) as db:
            row = self._find(db, "incoming", request_id)
            now = self.ctx.now()
            if row["status"] != "pending" or datetime.fromisoformat(row["expires_at"]) <= now:
                raise ApiError("This request is no longer pending.")
            pair = db.execute("SELECT profile FROM pairs WHERE id=? AND role='supervisor'",
                              (row["pair_id"],)).fetchone()
            packet = _relay_module().seal(json.loads(pair["profile"]), "decision",
                                          {"v": 1, "id": request_id, "decision": decision,
                                           "decided_at": _as_utc(now).isoformat()})
            db.execute("""UPDATE requests SET status=?, reason='', delivery='decision', packet=?, decided_at=?, unread=0
                          WHERE direction='incoming' AND id=? AND pair_id=?""",
                       (decision, packet, now.isoformat(), request_id, row["pair_id"]))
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
        topics = {}
        for (pair_id, role), (name, profile) in profiles.items():
            kind = "request" if role == "supervisor" else "decision"
            topics[transport.topic(profile, kind)] = (kind, pair_id, name, profile)
        for channel, message in self._transport.poll(list(topics)):
            if self._stop.is_set():
                return
            if channel in topics:
                self._receive(topics[channel], message)
        for row in pending:
            if self._stop.is_set():
                return
            role = "requester" if row["direction"] == "outgoing" else "supervisor"
            profile = profiles.get((row["pair_id"], role))
            if profile:
                self._deliver(row, profile[1], transport)

    def _deliver(self, row, profile, transport):
        kind = row["delivery"]
        if kind == "request" and datetime.fromisoformat(row["expires_at"]) <= self.ctx.now():
            return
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
                if packet.keys() - {"host"} != {"v", "id", "changes", "comment", "sent_at", "expires_at"}:
                    return
                changes = _changes(packet["changes"])
                comment = _text(packet["comment"], "Comment", MAX_COMMENT)
                sent_at = _parse_utc(packet["sent_at"])
                expires_at = _parse_utc(packet["expires_at"])
                host = packet.get("host")
                if host is not None and (not isinstance(host, str) or clean_host(host) != host):
                    return
                now = _as_utc(self.ctx.now())
                if (not now - MAX_REQUEST_AGE <= sent_at <= now + FUTURE_TOLERANCE
                        or not sent_at < expires_at <= sent_at + APPROVAL_WINDOW):
                    return
            else:
                if packet.keys() != {"v", "id", "decision", "decided_at"} or packet["decision"] not in ("approved", "declined"):
                    return
                decided_at = _parse_utc(packet["decided_at"])
                now = _as_utc(self.ctx.now())
                if not now - timedelta(days=HISTORY_DAYS) <= decided_at <= now + FUTURE_TOLERANCE:
                    return
        except (ApiError, ValueError, TypeError, OverflowError):
            return
        if kind == "request":
            self._incoming(pair_id, peer, request_id, changes, comment, sent_at, expires_at, host)
        else:
            self._decision(pair_id, request_id, packet["decision"], decided_at)

    def _incoming(self, pair_id, peer, request_id, changes, comment, sent_at, expires, host):
        now = self.ctx.now()
        expired = expires <= _as_utc(now)
        status, reason = ("expired", EXPIRED) if expired else ("pending", "")
        with self._db(write=True) as db:
            if db.execute("SELECT count(*) FROM requests").fetchone()[0] >= MAX_ROWS:
                return
            inserted = db.execute("""INSERT OR IGNORE INTO requests (id, direction, pair_id, peer, changes,
                 comment, received_at, expires_at, status, reason, host, sent_at, unread) VALUES
                 (?, 'incoming', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
                                  (request_id, pair_id, peer, json.dumps(changes), comment,
                                   now.isoformat(), _local_iso(expires), status, reason, host, sent_at.isoformat())).rowcount
        if inserted:
            self._changed()
            if not expired:
                self._notice(f"{peer}: {changes[0][:180]}", True, request_id)

    def _decision(self, pair_id, request_id, decision, decided_at):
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
            db.execute("""UPDATE requests SET decided_at=?, decision_received_at=?
                          WHERE direction='outgoing' AND pair_id=? AND id=?""",
                       (_local_iso(decided_at), now.isoformat(), pair_id, request_id))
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
        self._notice(message[status], False, request_id)

    @staticmethod
    def _finish(db, row, status, reason):
        db.execute("""UPDATE requests SET status=?, reason=?, delivery=NULL, packet=NULL, unread=1
                      WHERE direction='outgoing' AND pair_id=? AND id=?""",
                   (status, reason, row["pair_id"], row["id"]))
