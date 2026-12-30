"""Tests for the approvals inbox's writes made by the service (webapi/inbox_service.py) for the tray app's worker
(approval_worker.py RelayWorker), the tray app's read-only approvals file, and the file the service makes and
upgrades.
Reason: only the service writes config.db.approvals. The tray app polls the relay and sends the results.
Defines: the desktops fixture (a supervisor whose writes go to its service, and a requester), Relay, Pipe."""
import json
import sqlite3
from datetime import datetime, timedelta

import pytest

import approval_store
import supervisor_requests
import webapi
from approval_reports import RelayError, SCHEMA as REPORT_SCHEMA
from blocker.write_pipe import ServiceUnavailable
from webapi import service_methods
from webapi.core import ApiError

NOW = datetime(2026, 12, 24, 15)


class Relay:
    """The relay. Every poll returns every message, as with the legacy relay, and with `consume` each message is
    returned once. Error reports are accepted."""

    def __init__(self, consume=False):
        self.packets, self.consume, self.reports = [], consume, []
        self.can_report = True

    def poll(self, topics):
        found = [packet for packet in self.packets if packet[0] in topics]
        if self.consume:
            self.packets = [packet for packet in self.packets if packet not in found]
        return found

    def publish(self, topic, message):
        self.packets.append((topic, message))

    def send_report(self, report):
        self.reports.append(report)


class Pipe:
    """The tray app's write pipe client with the service's Handler at the other end, JSON both ways. With `down` set,
    calls fail as they do with an unreachable service. `names` lists the calls the service received."""

    def __init__(self, handler):
        self.handler, self.down, self.names = handler, False, []

    def call(self, name, args):
        if self.down:
            raise ServiceUnavailable("The change was not saved. Lockdown's service pipe was not found.")
        self.names.append(name)
        reply, events = self.handler(name, json.loads(json.dumps(args)))
        return json.loads(json.dumps(reply)), [tuple(e) for e in json.loads(json.dumps(events))]


@pytest.fixture
def desktops(tmp_path):
    now = [NOW]
    clock = lambda db=None: now[0]
    relay = Relay()
    service = service_methods.make_service_context(tmp_path / "supervisor.db", clock)
    pipe = Pipe(service_methods.Handler(service))
    tray = webapi.make_context(tmp_path / "supervisor.db", clock=clock)
    tray.writes, tray.notices, tray.events = pipe, [], []
    tray.approval_notice = lambda *notice: tray.notices.append(notice)
    tray.publish = lambda event, payload=None, key=None: tray.events.append((event, payload))
    # (made in the service, as supervisor_pairing_create makes it, with the in-memory relay)
    invitation = supervisor_requests.Inbox(service, relay).create_pair("Requester PC")["invitation"]
    inbox = supervisor_requests.Inbox(tray, relay)
    requester = webapi.make_context(tmp_path / "requester.db", clock=clock)
    outgoing = supervisor_requests.Inbox(requester, relay)
    outgoing.prepare_pair("Supervisor PC", invitation)()

    def take_online(ticket, queue):
        return queue({"changes": ["Add 15 minutes to YouTube"], "operation": {"scope": "local"},
                      "expires_at": (now[0] + timedelta(minutes=30)).isoformat(), "expiry_reason": "The day ends.",
                      "host": "youtube.com"})
    requester.guard.take_online = take_online
    return {"now": now, "relay": relay, "service": service, "pipe": pipe, "tray": tray, "inbox": inbox,
            "outgoing": outgoing}


def send_request(d):
    request_id = d["outgoing"].send("ticket", "Please")["id"]
    d["outgoing"].tick()                                    # (published to the relay)
    return request_id


def rows(d):
    db = sqlite3.connect(d["inbox"].path)
    db.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in db.execute("SELECT * FROM requests WHERE direction='incoming'")]
    finally:
        db.close()


def test_the_tray_app_reads_the_approvals_file_and_cannot_write_it(desktops):
    d = desktops
    assert d["inbox"].get()["incoming"] == []
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        with d["inbox"]._db(write=True) as db:
            db.execute("DELETE FROM pairs")
    assert d["inbox"].get()["reports"]["latest"] is None


def test_a_request_found_by_the_tray_app_is_checked_and_stored_by_the_service(desktops):
    d = desktops
    request_id = send_request(d)
    d["inbox"].tick()
    assert "approvals_maintain" in d["pipe"].names and "approval_incoming" in d["pipe"].names
    (row,) = d["inbox"].get()["incoming"]
    assert (row["id"], row["peer"], row["status"], row["unread"]) == (request_id, "Requester PC", "pending", True)
    assert d["tray"].notices == [("Requester PC: Add 15 minutes to YouTube", True, request_id)]
    d["inbox"].tick()                                       # (the legacy relay returns it again: stored once)
    assert len(rows(d)) == 1 and len(d["tray"].notices) == 1


def test_a_decision_on_the_request_card_is_made_by_the_service(desktops):
    """agent.py _decide_request: Approve on the card is the page's supervisor_request_decide, sent through the pipe."""
    import agent
    d = desktops
    request_id = send_request(d)
    d["inbox"].tick()
    agent._decide_request(d["tray"], request_id, "approve")
    assert "supervisor_request_decide" in d["pipe"].names
    assert [(row["id"], row["status"]) for row in rows(d)] == [(request_id, "approved")]
    with pytest.raises(ApiError, match="no longer pending"):
        agent._decide_request(d["tray"], request_id, "decline")
    d["pipe"].down = True
    with pytest.raises(ApiError, match="pipe was not found"):
        agent._decide_request(d["tray"], request_id, "decline")


def test_the_service_stores_only_a_valid_request_of_that_pairing(desktops):
    d = desktops
    send_request(d)
    db = sqlite3.connect(d["inbox"].path)
    pair_id = db.execute("SELECT id FROM pairs WHERE role='supervisor'").fetchone()[0]
    db.close()
    (message,) = [message for _topic, message in d["relay"].packets]
    for args in ([pair_id, "forged"], ["0" * 32, message], [42, message], [pair_id, {"not": "text"}]):
        reply, _events = d["pipe"].call("approval_incoming", args)
        assert reply == {"ok": True, "data": None}, args
    assert rows(d) == []
    reply, _events = d["pipe"].call("approval_incoming", [pair_id, message])
    assert reply["ok"] and reply["data"]["inserted"] is True and len(rows(d)) == 1


def test_a_request_found_while_the_service_is_down_is_stored_on_the_next_poll(desktops):
    d = desktops
    d["relay"].consume = True                               # (each message is returned once)
    request_id = send_request(d)
    d["pipe"].down = True
    d["inbox"].tick()                                       # (expiry is skipped and the request is held in memory)
    assert d["relay"].packets == [] and rows(d) == [] and d["tray"].notices == []
    d["pipe"].down = False
    d["inbox"].tick()
    assert [row["id"] for row in rows(d)] == [request_id] and len(d["tray"].notices) == 1


def test_expiry_and_the_7_day_cleanup_are_made_by_the_service(desktops):
    d = desktops
    request_id = send_request(d)
    d["inbox"].tick()
    d["now"][0] += timedelta(hours=1)                       # (past its 30 minutes)
    d["inbox"].tick()
    assert d["inbox"].get()["incoming"][0]["status"] == "expired"
    d["now"][0] += timedelta(days=8)
    d["inbox"].tick()
    assert rows(d) == [] and request_id not in json.dumps(d["inbox"].get())


def test_a_published_decision_is_cleared_by_the_service(desktops):
    d = desktops
    request_id = send_request(d)
    d["inbox"].tick()
    supervisor_requests.for_context(d["service"]).decide(request_id, "approve")   # (supervisor_request_decide)
    assert rows(d)[0]["delivery"] == "decision" and rows(d)[0]["packet"]
    d["inbox"].tick()                                       # (published, then cleared by approval_delivered)
    assert "approval_delivered" in d["pipe"].names
    assert (rows(d)[0]["delivery"], rows(d)[0]["packet"], rows(d)[0]["status"]) == (None, None, "approved")


def test_error_reports_are_recorded_picked_and_marked_sent_by_the_service(desktops):
    d = desktops
    supervisor_requests.Inbox(d["service"], d["relay"]).set_report_uploads(True)   # (supervisor_requests_auto_...)
    d["inbox"]._record_relay_error(RelayError("poll", "response", 502))
    latest = d["inbox"].get()["reports"]["latest"]
    assert (latest["operation"], latest["status"], latest["delivery"]) == ("poll", 502, "queued")
    assert d["inbox"]._flush(d["relay"].send_report, None) is True
    assert [report["operation"] for report in d["relay"].reports] == ["poll"]
    assert d["inbox"].get()["reports"]["latest"]["delivery"] == "sent"
    assert d["inbox"]._flush(d["relay"].send_report, None) is False
    assert {"approval_report", "approval_report_next", "approval_report_sent"} <= set(d["pipe"].names)


def test_the_service_refuses_what_is_not_an_inbox_write(desktops):
    d = desktops
    refused = {
        "approval_delivered": [["sideways", "a", "b"], ["incoming", 1, "b"]],
        "approval_report": [["Poll!", "response", None, True], ["poll", "response", 99, True],
                            ["poll", "response", None, "yes"], ["poll", None, None, True]],
        "approval_report_next": [["yes", False], [True, None]],
        "approval_report_sent": [["../config.db"], [7]],
    }
    for name, calls in refused.items():
        for args in calls:
            reply, events = d["pipe"].call(name, args)
            assert reply["ok"] is False and events == [], (name, args)


def test_the_tray_app_asks_the_service_to_make_a_missing_file(tmp_path):
    service = service_methods.make_service_context(tmp_path / "config.db")
    pipe = Pipe(service_methods.Handler(service))
    tray = webapi.make_context(tmp_path / "config.db")
    tray.writes = pipe
    inbox = supervisor_requests.Inbox(tray, Relay())
    assert pipe.names == ["approvals_open"] and inbox.get()["incoming"] == []
    assert supervisor_requests.Inbox(tray, Relay()) and pipe.names == ["approvals_open"]   # (current now: no call)


def test_a_tray_app_started_while_the_service_is_down_gets_the_file_on_a_later_poll(tmp_path):
    pipe = Pipe(service_methods.Handler(service_methods.make_service_context(tmp_path / "config.db")))
    pipe.down = True
    tray = webapi.make_context(tmp_path / "config.db")
    tray.writes = pipe
    inbox = supervisor_requests.Inbox(tray, Relay())       # (made all the same: agent.py starts its worker)
    assert not inbox.path.exists()
    with pytest.raises(sqlite3.OperationalError):
        inbox.tick()                                       # (Inbox._run runs a failed poll again later)
    pipe.down = False
    inbox.tick()
    assert pipe.names == ["approvals_maintain"] and inbox.path.exists() and inbox.get()["incoming"] == []


def test_the_service_opens_an_older_approvals_file_in_wal_mode_and_keeps_its_rows(tmp_path):
    path = approval_store.approvals_path(tmp_path / "config.db")
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE pairs (id TEXT NOT NULL, role TEXT NOT NULL, name TEXT NOT NULL, profile TEXT NOT NULL,
                            PRIMARY KEY (id, role));
        CREATE TABLE preferences (name TEXT PRIMARY KEY, enabled INTEGER NOT NULL);
        CREATE TABLE requests (
            id TEXT NOT NULL, direction TEXT NOT NULL, pair_id TEXT NOT NULL, peer TEXT NOT NULL,
            changes TEXT NOT NULL, comment TEXT NOT NULL, received_at TEXT NOT NULL,
            expires_at TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
            host TEXT, operation TEXT, delivery TEXT, sent_at TEXT NOT NULL, expiry_reason TEXT,
            packet TEXT, decided_at TEXT, decision_received_at TEXT,
            PRIMARY KEY (direction, pair_id, id));""" + REPORT_SCHEMA)
    old.execute("""INSERT INTO requests VALUES ('a' || hex(randomblob(15)), 'incoming', 'p', 'Requester PC', '["Old"]',
                   '', '2026-12-24T10:00:00', '2026-12-24T10:30:00', 'declined', '', NULL, NULL, NULL,
                   '2026-12-24T09:00:00+00:00', NULL, NULL, NULL, NULL)""")
    old.commit()
    assert old.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    old.close()
    kept = approval_store.open_store(tmp_path / "config.db")
    try:
        assert kept.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert {"unread", "app", "decision_note"} <= {row[1] for row in kept.execute("PRAGMA table_info(requests)")}
        tray = webapi.make_context(tmp_path / "config.db", clock=lambda db=None: NOW)
        tray.writes = Pipe(service_methods.Handler(service_methods.make_service_context(tmp_path / "config.db")))
        inbox = supervisor_requests.Inbox(tray, Relay())
        assert [row["changes"] for row in inbox.get()["incoming"]] == [["Old"]] and tray.writes.names == []
    finally:
        kept.close()


def test_a_challenge_from_the_tray_apps_own_guard_is_not_sent_for_approval_and_writes_nothing(tmp_path):
    """All guard requests with an online action run in the service, and a request for approval is queued there. The
    tray app's own guard (tray menu actions) has no online action: send refuses its ticket before anything is queued,
    and the tray app's read-only file is unchanged."""
    import antibypass as ab
    from webapi.core import ApiError
    from webapi.guard import GuardService
    tray = webapi.make_context(tmp_path / "config.db", clock=lambda db=None: NOW)
    ab.save(tray.db, {**ab.settings(tray.db), "phrase": True, "length": 30})        # (a challenge is needed)
    tray.guard = GuardService(lambda: tray.db, lambda db=None: NOW)
    tray.writes = Pipe(service_methods.Handler(service_methods.make_service_context(tmp_path / "config.db")))
    inbox = supervisor_requests.Inbox(tray, Relay())
    reply = tray.guard.request(["Quit Lockdown from the tray"], lambda: None)
    assert reply["data"]["needs_challenge"]
    with pytest.raises(ApiError, match="cannot be sent for approval"):
        inbox.send(reply["data"]["ticket"], "Please")
    assert inbox.get()["outgoing"] == []
    assert [name for name in tray.writes.names if name != "approvals_open"] == []
