"""The poll of the online approvals inbox (RelayWorker): the methods of supervisor_requests.Inbox that run every
POLL_SECONDS, with the writes the service makes for them.
Reason: the tray app polls the relay, and the service makes all writes to config.db.approvals with the methods of this
class (webapi/inbox_service.py).
Defines: POLL_SECONDS, MAX_BACKOFF, OUTAGE_TRIES, MAX_UNSTORED, HISTORY_DAYS, MAX_REQUEST_AGE, FUTURE_TOLERANCE,
EXPIRED, LATE, REPLACED, RelayWorker, _relay_module()."""
import json
import logging
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta

from approval_fields import MAX_COMMENT, MAX_ROWS, WIRE_WINDOW, _app_icon, _as_utc, _changes, _text, _wire_deadline
from approval_reports import RelayError
from resident.icons import clean_host
from supervisor_actions import NO_DEADLINE
from webapi.core import ApiError

POLL_SECONDS = 12
MAX_BACKOFF = 120
OUTAGE_TRIES = 3          # this many failed tries in a row are an outage worth saying
MAX_UNSTORED = 100        # requests held for the next poll while the service can't store them
HISTORY_DAYS = 7
MAX_REQUEST_AGE = timedelta(days=HISTORY_DAYS)
FUTURE_TOLERANCE = timedelta(minutes=5)
EXPIRED = "The time for this change has passed."
LATE = "Approval arrived after the change expired."
REPLACED = "A newer request replaced this one."
_LOG = logging.getLogger(__name__)
_REPORT_WORD = re.compile(r"[a-z][a-z0-9_]{0,39}")     # an error report's operation and category
_REPORT_ID = re.compile(r"[0-9a-f]{32}")


def _relay_module():
    import supervisor_relay
    return supervisor_relay


def _parse_utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta():
        raise ValueError("Missing UTC timestamp.")
    return stamp


def _local_iso(stamp):
    return stamp.astimezone().replace(tzinfo=None).isoformat()


def _valid_id(value):
    return isinstance(value, str) and len(value) == 32 and uuid.UUID(hex=value).hex == value


class RelayWorker:
    """Mixed into supervisor_requests.Inbox. These methods use what Inbox defines: ctx, _db, _agent, _service,
    _changed, _sync_alerts, _notice, _request_text, _report_target, _can_report and the attributes its __init__ sets."""

    def start(self):
        with self._worker_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._make_transports()
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="lockdown-approvals", daemon=True)
            self._thread.start()

    def _make_transports(self):
        """The relays the worker uses (call with _worker_lock held)."""
        if self._transport is None:
            module = _relay_module()
            self._transport = module.Relay()
            self._cloud = module.CloudflareRelay()

    def _transports(self):
        """The relays for a pairing or a report setting made in the service, where no worker runs."""
        with self._worker_lock:
            self._make_transports()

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
                    if (send_report or send_application) and self._flush(send_report, send_application):
                        self._changed()
                except (OSError, sqlite3.Error, ApiError):
                    _LOG.debug("Relay error reports will retry.")
            self._stop.wait(delay)

    def _record_relay_error(self, error):
        try:
            added = self._record(error.operation, error.category, error.status, self._can_report())
            with self._db() as db:
                waiting = db.execute("SELECT 1 FROM requests WHERE delivery IS NOT NULL LIMIT 1").fetchone() is not None
        except (sqlite3.Error, ApiError):
            _LOG.debug("Could not save an approval relay error.")
            added = waiting = False
        outage = self._outage or {"since": self.ctx.now().isoformat(), "tries": 0, "said": set(), "shown": False}
        outage["tries"] += 1
        outage["message"], outage["refused"] = str(error), error.status is not None
        # 1 missed poll (waking from sleep, a Wi-Fi dropout) has no notice. A refusal by the server and a delayed
        # request or decision have one.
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

    def _record(self, operation, category, status, can_send):
        """A relay error or an application fault saved for the error reports -> a new report was added."""
        if self._agent():
            return self._service("approval_report", operation, category, status, can_send)
        return self.record_report(operation, category, status, can_send)

    def record_report(self, operation, category, status, can_send):
        """Reports.record after the checks the service makes on what the tray app sends (approval_report)."""
        if (not isinstance(operation, str) or not _REPORT_WORD.fullmatch(operation)
                or not isinstance(category, str) or not _REPORT_WORD.fullmatch(category)
                or not (status is None or (type(status) is int and 100 <= status <= 599))
                or type(can_send) is not bool):
            raise ApiError("Bad request: an error report expected.")
        return self._reports.record(operation, category, status, can_send)

    def _flush(self, send_report, send_application):
        """The next queued error report sent. In the tray app the service picks it and marks it sent. -> one was sent"""
        if not self._agent():
            return self._reports.flush(send_report, send_application)
        fields = self._service("approval_report_next", bool(send_report), bool(send_application))
        if fields is None:
            return False
        (send_application if fields["category"] == "application" else send_report)(fields)
        self._service("approval_report_sent", fields["id"])
        return True

    def next_report(self, pairs, application):
        """Reports.next_due for the tray app's worker (approval_report_next)."""
        if type(pairs) is not bool or type(application) is not bool:
            raise ApiError("Bad request: which error reports can be sent expected.")
        return self._reports.next_due(pairs, application)

    def report_sent(self, report_id):
        """Reports.mark_sent for the tray app's worker (approval_report_sent)."""
        if not isinstance(report_id, str) or not _REPORT_ID.fullmatch(report_id):
            raise ApiError("Unknown error report.")
        self._reports.mark_sent(report_id)

    def _maintain(self):
        try:
            changed = self._service("approvals_maintain") if self._agent() else self.maintain_rows()
        except ApiError:              # (the service did not answer: expiry and cleanup run on a later poll)
            _LOG.debug("Request expiry and cleanup will be done on a later poll.")
            return
        if changed:
            self._changed()
        else:
            self._sync_alerts()      # (after a restart: the requests still waiting are shown again)

    def maintain_rows(self):
        """Pending requests past their time expire, and finished ones older than HISTORY_DAYS are removed
        (approvals_maintain). -> anything changed"""
        now = self.ctx.now()
        with self._db(write=True) as db:
            expired = db.execute("""UPDATE requests SET status='expired', reason=coalesce(expiry_reason, ?),
                                    delivery=NULL, packet=NULL WHERE status='pending' AND expires_at<=?""",
                                 (EXPIRED, now.isoformat())).rowcount
            removed = db.execute("""DELETE FROM requests
                                    WHERE status<>'pending' AND sent_at<?""",
                                 (_as_utc(now - timedelta(days=HISTORY_DAYS)).isoformat(),)).rowcount
        return bool(expired or removed)

    def tick(self):
        """One resident poll and bounded outbox batch. The transport must bound its own I/O."""
        self._maintain()
        with self._db() as db:
            profiles = {(row["id"], row["role"]): (row["name"], json.loads(row["profile"]))
                        for row in db.execute("SELECT * FROM pairs")}
            pending = db.execute("SELECT * FROM requests WHERE delivery IS NOT NULL ORDER BY sent_at LIMIT 12").fetchall()
        for (pair_id, request_id), message in list(self._unsettled.items()):
            if (pair_id, "requester") in profiles:
                self._decision(pair_id, profiles[(pair_id, "requester")][1], message)
            else:
                del self._unsettled[(pair_id, request_id)]
        for pair_id, message in list(self._unstored):
            self._unstored.remove((pair_id, message))
            if (pair_id, "supervisor") in profiles:
                name, profile = profiles[(pair_id, "supervisor")]
                self._receive(("request", pair_id, name, profile), message)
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
        if self._agent():
            self._service("approval_delivered", row["direction"], row["pair_id"], row["id"])
        else:
            self.clear_delivery(row["direction"], row["pair_id"], row["id"])

    def clear_delivery(self, direction, pair_id, request_id):
        """A request or decision published to the relay: its packet is not kept (approval_delivered)."""
        if direction not in ("incoming", "outgoing") or not isinstance(pair_id, str) or not isinstance(request_id, str):
            raise ApiError("Unknown approval request.")
        with self._db(write=True) as db:
            db.execute("UPDATE requests SET delivery=NULL, packet=NULL WHERE direction=? AND pair_id=? AND id=?",
                       (direction, pair_id, request_id))

    def _receive(self, topic_data, message):
        kind, pair_id, _peer, profile = topic_data
        if kind == "decision":
            self._decision(pair_id, profile, message)
            return
        if self._agent():
            try:
                stored = self._service("approval_incoming", pair_id, message)
            except ApiError:          # (the service did not answer: a relay may return a message only once)
                if len(self._unstored) < MAX_UNSTORED and (pair_id, message) not in self._unstored:
                    self._unstored.append((pair_id, message))
                return
        else:
            stored = self.store_request(pair_id, message)
        if stored and stored["inserted"]:
            self._changed()
            if not stored["expired"]:
                self._notice(self._request_text(stored["peer"], stored["changes"]), True, stored["id"])

    def store_request(self, pair_id, message):
        """A request found on the relay for a requester this desktop supervises: opened with that pairing's keys from
        this file, checked, and stored as unread (approval_incoming). -> {inserted, expired, id, peer, changes}, or
        None for anything that is not a valid request of that pairing."""
        if not isinstance(pair_id, str):
            return None
        with self._db() as db:
            pair = db.execute("SELECT name, profile FROM pairs WHERE id=? AND role='supervisor'", (pair_id,)).fetchone()
        if pair is None:
            return None
        peer = pair["name"]
        try:
            packet = _relay_module().open_message(json.loads(pair["profile"]), "request", message)
            if not isinstance(packet, dict) or type(packet.get("v")) is not int or packet["v"] != 1:
                return None
            request_id = packet.get("id")
            if not _valid_id(request_id):
                return None
            if packet.keys() - {"host", "app"} != {"v", "id", "changes", "comment", "sent_at", "expires_at"}:
                return None
            changes = _changes(packet["changes"])
            comment = _text(packet["comment"], "Comment", MAX_COMMENT)
            sent_at = _parse_utc(packet["sent_at"])
            expires = _parse_utc(packet["expires_at"])
            host = packet.get("host")
            if host is not None and (not isinstance(host, str) or clean_host(host) != host):
                return None
            app = _app_icon(packet.get("app"))
            utc_now = _as_utc(self.ctx.now())
            if (not utc_now - MAX_REQUEST_AGE <= sent_at <= utc_now + FUTURE_TOLERANCE
                    or not sent_at < expires <= sent_at + WIRE_WINDOW):
                return None
        except (ApiError, ValueError, TypeError, OverflowError):
            return None
        now = self.ctx.now()
        deadline = _wire_deadline(sent_at, expires)
        expired = deadline is not None and deadline <= _as_utc(now)
        status, reason = ("expired", EXPIRED) if expired else ("pending", "")
        expires_at = _local_iso(deadline) if deadline else NO_DEADLINE.isoformat()
        with self._db(write=True) as db:
            if db.execute("SELECT count(*) FROM requests").fetchone()[0] >= MAX_ROWS:
                return None
            inserted = db.execute("""INSERT OR IGNORE INTO requests (id, direction, pair_id, peer, changes,
                 comment, received_at, expires_at, status, reason, host, sent_at, unread, app) VALUES
                 (?, 'incoming', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                                  (request_id, pair_id, peer, json.dumps(changes), comment,
                                   now.isoformat(), expires_at, status, reason, host, sent_at.isoformat(), app)).rowcount
            if inserted:      # a repeated request for the same change replaces the older one
                for row in db.execute("""SELECT * FROM requests WHERE direction='incoming' AND pair_id=? AND changes=?
                                         AND status='pending' AND sent_at<?""",
                                      (pair_id, json.dumps(changes), sent_at.isoformat())).fetchall():
                    self._replace(db, row)
        return {"inserted": bool(inserted), "expired": expired, "id": request_id, "peer": peer, "changes": changes}

    @staticmethod
    def _replace(db, row):
        """A request sent again: the older one stays in the history as replaced, and only the new one can be approved."""
        db.execute("""UPDATE requests SET status='replaced', reason=?, delivery=NULL, packet=NULL, unread=0
                      WHERE direction=? AND pair_id=? AND id=?""",
                   (REPLACED, row["direction"], row["pair_id"], row["id"]))

    def _decision(self, pair_id, profile, message):
        """A decision for a request from this PC. The service opens, checks and applies the decision
        (webapi/approval_service.py decide), and this method shows the result. A decision the service didn't take is
        sent again on the next poll."""
        from webapi import approval_service, service_methods
        try:
            request_id = approval_service.read_decision(profile, message, self.ctx.now())["id"]
        except ValueError:
            return
        reply = service_methods.service_call(self.ctx, "approval_decision", [pair_id, message])
        if not reply.get("ok"):
            self._unsettled[(pair_id, request_id)] = message
            _LOG.debug("The service did not take a supervisor's decision. The next poll sends the decision again.")
            return
        self._unsettled.pop((pair_id, request_id), None)
        result = reply.get("data")
        if not result:
            return
        self._changed()
        target = f" for {result['host']}" if result["host"] else ""
        text = {
            "approved": f"{result['peer']} approved your change{target}.",
            "declined": f"{result['peer']} declined your request{target}.",
            "late": f"{result['peer']} approved your request{target} too late. The request had expired.",
            "failed": f"Your approved change{target} could not be applied.",
        }
        self._notice(text[result["status"]], False, result["id"], status=result["status"], note=result["note"])
