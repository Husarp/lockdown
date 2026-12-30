"""Desktop approval persistence and authentication using a cached in-memory relay."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

import supervisor_relay
import supervisor_requests
import webapi
from webapi.core import ApiError

NOW = datetime(2026, 12, 19, 13)
LIMIT_RESET = "The original daily limit reset."


class FakeRelay:
    def __init__(self):
        self.packets = []
        self.offline = False

    def poll(self, topics):
        if self.offline:
            raise OSError("offline")
        return [packet for packet in self.packets if packet[0] in topics]

    def publish(self, topic, message):
        self.packets.append((topic, message))


class Desktop:
    def __init__(self, path, relay):
        self.time = NOW
        self.notices = []
        self.events = []
        self.applied = []
        self.ctx = webapi.make_context(path, clock=lambda db: self.time)
        self.ctx.approval_notice = lambda *notice, **_details: self.notices.append(notice)
        self.ctx.publish = lambda event, data: self.events.append((event, data))
        self.relay = relay
        self.inbox = supervisor_requests.Inbox(self.ctx, relay)

    def restart(self):
        self.inbox = supervisor_requests.Inbox(self.ctx, self.relay)

    def request(self, operation=None, minutes=30):
        operation = operation or {"scope": "local"}
        return {"changes": ["Add 15 minutes to YouTube"], "operation": operation,
                "expires_at": (self.time + timedelta(minutes=minutes)).isoformat(),
                "expiry_reason": LIMIT_RESET, "host": "youtube.com"}


@pytest.fixture
def desktops(tmp_path, monkeypatch):
    relay = FakeRelay()
    requester = Desktop(tmp_path / "requester.db", relay)
    supervisor = Desktop(tmp_path / "supervisor.db", relay)
    invitation = supervisor.inbox.create_pair("Adam")["invitation"]
    requester.inbox.prepare_pair("Tess", invitation)()
    used_tickets = []

    def take_online(ticket, queue):
        if ticket != "guard ticket" or used_tickets:
            raise ApiError("This challenge is no longer active.")
        result = queue(requester.request())
        used_tickets.append(ticket)
        return result

    requester.ctx.guard.take_online = take_online
    monkeypatch.setattr(supervisor_requests, "_actions_module", lambda: SimpleNamespace(
        apply=lambda ctx, operation: requester.applied.append(operation),
        renew=lambda ctx, operation: requester.request(operation)))
    return relay, requester, supervisor, invitation


def deliver_request(requester, supervisor):
    request_id = requester.inbox.send("guard ticket", "Please")["id"]
    requester.inbox.tick()
    supervisor.inbox.tick()
    return request_id


def test_fresh_cloudflare_invitation_can_keep_an_existing_requester_name(desktops):
    _, requester, supervisor, old_invitation = desktops
    ident = deliver_request(requester, supervisor)
    supervisor.inbox._cloud = SimpleNamespace(enroll=lambda *_: None)
    invitation = supervisor.inbox.create_pair("Adam")["invitation"]
    assert invitation.startswith("lockdown-approval-v2.") and invitation != old_invitation
    assert supervisor.inbox.get()["incoming"][0]["id"] == ident
    with pytest.raises(ApiError, match="already in use"):
        supervisor.inbox.create_pair("adam")


def test_decision_note_is_optional_and_round_trips_for_cloudflare_pairs(desktops):
    _, requester, supervisor, _ = desktops
    ident = deliver_request(requester, supervisor)
    with pytest.raises(ApiError, match="Cloudflare"):
        supervisor.inbox.decide(ident, "decline", "Later.")
    assert supervisor.inbox.get()["incoming"][0]["status"] == "pending"

    def scoped(desk, role):
        with desk.inbox._db(write=True) as db:
            row = db.execute("SELECT id, profile FROM pairs WHERE role=?", (role,)).fetchone()
            profile = json.loads(row["profile"])
            profile["relay_access"] = role
            db.execute("UPDATE pairs SET profile=? WHERE id=? AND role=?", (json.dumps(profile), row["id"], role))
        return profile

    scoped(supervisor, "supervisor")
    profile = scoped(requester, "requester")
    assert supervisor.inbox.get()["incoming"][0]["can_reply"]
    supervisor.inbox.decide(ident, "decline", "  Try again tomorrow.  ")
    with supervisor.inbox._db() as db:
        packet = db.execute("SELECT packet FROM requests WHERE id=?", (ident,)).fetchone()["packet"]
    requester.inbox._receive(("decision", profile["id"], "Tess", profile), packet)
    requester.restart()
    result = requester.inbox.get()["outgoing"][0]
    assert result["status"] == "declined" and result["decision_note"] == "Try again tomorrow."
    assert result["comment"] == "Please" and result["unread"]


def test_invalid_config_fails_at_worker_start(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCKDOWN_APPROVAL_RELAY_URL", "https://worker.example")
    monkeypatch.delenv("LOCKDOWN_APPROVAL_RELAY_TOKEN", raising=False)
    inbox = supervisor_requests.Inbox(webapi.make_context(tmp_path / "requester.db"))

    with pytest.raises(ValueError, match="LOCKDOWN_APPROVAL_RELAY_TOKEN"):
        inbox.start()

    assert inbox._thread is None


def test_reconnect_restart_and_replay(desktops):
    relay, requester, supervisor, _ = desktops
    relay.offline = True
    request_id = requester.inbox.send("guard ticket", "Please")["id"]
    with pytest.raises(OSError, match="offline"):
        requester.inbox.tick()
    requester.restart()
    assert requester.inbox.get()["outgoing"][0]["status"] == "pending"
    relay.offline = False
    requester.inbox.tick()
    supervisor.restart()
    supervisor.inbox.tick()
    supervisor.inbox.tick()
    assert supervisor.inbox.get()["incoming"] == [{
        "id": request_id, "changes": ["Add 15 minutes to YouTube"], "peer": "Adam", "comment": "Please",
        "received_at": NOW.isoformat(), "asked_at": supervisor_requests._as_utc(NOW).isoformat(),
        "status": "pending", "reason": "", "host": "youtube.com", "unread": True,
    }]
    assert supervisor.notices == [("Adam: Add 15 minutes to YouTube", True, request_id)]
    assert supervisor.inbox.has_unread()
    assert not requester.inbox.has_unread()
    supervisor.inbox.mark_read("incoming", request_id)
    supervisor.restart()
    supervisor.inbox.tick()
    assert not supervisor.inbox.has_unread()
    supervisor.inbox.decide(request_id, "approved")
    supervisor.restart()
    supervisor.inbox.tick()
    requester.inbox.tick()
    requester.restart()
    requester.inbox.tick()
    assert requester.applied == [{"scope": "local"}]
    result = requester.inbox.get()["outgoing"][0]
    assert result["status"] == "approved"
    assert result["decided_at"] == result["decision_received_at"] == NOW.isoformat()
    assert requester.notices == [("Tess approved your change for youtube.com.", False, request_id)]
    assert result["unread"] and requester.inbox.has_unread()
    requester.inbox.mark_read("outgoing", request_id)
    assert not requester.inbox.has_unread()


def test_late_approval_and_resend(desktops):
    _, requester, supervisor, _ = desktops
    request_id = deliver_request(requester, supervisor)
    supervisor.inbox.decide(request_id, "approve")
    supervisor.inbox.tick()
    requester.time += timedelta(minutes=35)
    requester.inbox.tick()
    result = requester.inbox.get()["outgoing"][0]
    assert result["status"] == "late"
    assert result["reason"] == LIMIT_RESET
    assert requester.applied == []
    resent = requester.inbox.resend(request_id, "Again")["id"]
    assert resent != request_id
    assert [(row["id"], row["status"]) for row in requester.inbox.get()["outgoing"]] == [
        (resent, "pending"), (request_id, "late"),
    ]


@pytest.mark.parametrize("offline", [False, True])
def test_a_request_waits_for_days_and_can_still_be_approved(desktops, offline):
    _, requester, supervisor, _ = desktops
    requester.request = lambda operation=None: {"changes": ["Allow YouTube"], "operation": operation or {"scope": "local"},
                                                "expires_at": "9999-12-31T00:00:00", "expiry_reason": None}
    request_id = requester.inbox.send("guard ticket", "")["id"]
    requester.inbox.tick()
    if not offline:                       # (offline: the supervisor's PC was off when it was sent)
        supervisor.inbox.tick()
    requester.time = supervisor.time = NOW + timedelta(days=5)
    requester.inbox.tick()
    supervisor.inbox.tick()
    assert [row["id"] for row in supervisor.inbox.waiting()] == [request_id]
    supervisor.inbox.decide(request_id, "approve")
    supervisor.inbox.tick()
    requester.inbox.tick()
    assert requester.inbox.get()["outgoing"][0]["status"] == "approved" and len(requester.applied) == 1


GENERAL = {"changes": ["Allow YouTube"], "operation": {}, "expires_at": "9999-12-31T00:00:00", "expiry_reason": None}


@pytest.mark.parametrize("minutes", [30, 120, 11 * 60, 3 * 24 * 60])
def test_a_request_for_today_expires_on_both_desktops_when_its_time_ends(desktops, minutes):
    from approval_worker import EXPIRED         # (imported after supervisor_requests: approval_worker.py imports webapi)
    _, requester, supervisor, _ = desktops
    end = NOW + timedelta(minutes=minutes)
    requester.request = lambda operation=None: {**GENERAL, "expires_at": end.isoformat(), "expiry_reason": LIMIT_RESET}
    request_id = deliver_request(requester, supervisor)
    requester.time = supervisor.time = end - timedelta(minutes=1)
    requester.inbox.tick()
    supervisor.inbox.tick()
    assert [row["id"] for row in supervisor.inbox.waiting()] == [request_id]
    assert requester.inbox.get()["outgoing"][0]["status"] == "pending"
    requester.time = supervisor.time = end
    with pytest.raises(ApiError, match="no longer pending"):
        supervisor.inbox.decide(request_id, "approve")
    requester.inbox.tick()
    supervisor.inbox.tick()
    assert supervisor.inbox.waiting() == []
    shown, asked = supervisor.inbox.get()["incoming"][0], requester.inbox.get()["outgoing"][0]
    assert (shown["status"], shown["reason"]) == ("expired", EXPIRED)
    assert (asked["status"], asked["reason"]) == ("expired", LIMIT_RESET)


def test_a_request_that_arrives_after_its_time_does_not_pop_up(desktops):
    _, requester, supervisor, _ = desktops
    requester.inbox.send("guard ticket", "")
    requester.inbox.tick()
    supervisor.time += timedelta(hours=1)
    supervisor.inbox.tick()
    assert supervisor.inbox.get()["incoming"][0]["status"] == "expired" and supervisor.notices == []


def test_only_an_old_waiting_request_can_be_sent_again_and_only_the_new_one_counts(desktops):
    _, requester, supervisor, _ = desktops
    requester.request = lambda operation=None: GENERAL
    request_id = deliver_request(requester, supervisor)
    requester.time = supervisor.time = NOW + timedelta(hours=2, minutes=59)
    with pytest.raises(ApiError, match="cannot be sent again"):
        requester.inbox.resend(request_id, "")
    supervisor.inbox.decide(request_id, "approve")          # (its answer is still on the way)
    requester.time = supervisor.time = NOW + timedelta(hours=3)
    again = requester.inbox.resend(request_id, "Still?")["id"]
    supervisor.inbox.tick()
    requester.inbox.tick()
    supervisor.inbox.tick()
    assert {row["id"]: row["status"] for row in requester.inbox.get()["outgoing"]} == {request_id: "replaced", again: "pending"}
    assert requester.applied == [] and [row["id"] for row in supervisor.inbox.waiting()] == [again]


@pytest.mark.parametrize("today", [False, True])
def test_the_packet_still_suits_versions_that_expect_an_expiry(desktops, today):
    relay, requester, _, _ = desktops
    end = requester.time + timedelta(hours=11)
    requester.request = lambda operation=None: {**GENERAL, "expires_at": end.isoformat() if today else GENERAL["expires_at"],
                                                "expiry_reason": LIMIT_RESET if today else None}
    requester.inbox.send("guard ticket", "")
    with requester.inbox._db() as db:
        packet = db.execute("SELECT packet FROM requests").fetchone()["packet"]
    profile = json.loads(_supervisor_profile(desktops[2]))
    sent = supervisor_relay.open_message(profile, "request", packet)
    window = datetime.fromisoformat(sent["expires_at"]) - datetime.fromisoformat(sent["sent_at"])
    assert timedelta(hours=2, seconds=-1) < window <= timedelta(hours=2)


def _supervisor_profile(desk):
    with desk.inbox._db() as db:
        return db.execute("SELECT profile FROM pairs WHERE role='supervisor'").fetchone()["profile"]


def test_decline_popups_and_history_retention(desktops):
    _, requester, supervisor, _ = desktops
    supervisor.inbox.set_popups(False, True)
    requester.inbox.set_popups(True, False)
    request_id = deliver_request(requester, supervisor)
    supervisor.inbox.decide(request_id, "decline")
    supervisor.inbox.tick()
    requester.inbox.tick()
    assert requester.inbox.get()["outgoing"][0]["status"] == "declined"
    assert requester.inbox.has_unread()
    assert not requester.notices and not supervisor.notices and not requester.applied
    supervisor.time += timedelta(days=8)
    supervisor.inbox.tick()
    assert supervisor.inbox.get()["incoming"] == []


def test_existing_approval_history_upgrades_in_place(desktops):
    _, requester, supervisor, _ = desktops
    request_id = deliver_request(requester, supervisor)
    with supervisor.inbox._db(write=True) as db:
        db.execute("ALTER TABLE requests DROP COLUMN unread")
    supervisor.restart()
    row, = supervisor.inbox.get()["incoming"]
    assert row["id"] == request_id
    assert not row["unread"]


def test_untrusted_or_unrelated_decisions_are_ignored(desktops):
    relay, requester, supervisor, invitation = desktops
    request_id = deliver_request(requester, supervisor)
    profile = supervisor_relay.load_pair(invitation)
    topic = supervisor_relay.topic(profile, "decision")
    relay.publish(topic, "forged")
    wrong_supervisor, _ = supervisor_relay.generate_pair()
    unrelated = supervisor_relay.seal(wrong_supervisor, "decision",
                                      {"v": 1, "id": request_id, "decision": "approved",
                                       "decided_at": NOW.astimezone(timezone.utc).isoformat()})
    relay.publish(topic, unrelated)
    requester.inbox.tick()
    assert requester.inbox.get()["outgoing"][0]["status"] == "pending"
    assert not requester.applied


def test_process_interruption_during_apply_is_never_replayed(desktops, monkeypatch):
    _, requester, supervisor, _ = desktops
    request_id = deliver_request(requester, supervisor)
    supervisor.inbox.decide(request_id, "approved")
    supervisor.inbox.tick()

    def interrupted(ctx, operation):
        requester.applied.append(operation)
        raise SystemExit

    monkeypatch.setattr(supervisor_requests, "_actions_module", lambda: SimpleNamespace(apply=interrupted))
    with pytest.raises(SystemExit):
        requester.inbox.tick()
    requester.restart()
    requester.inbox.tick()
    assert requester.applied == [{"scope": "local"}]
    assert requester.inbox.get()["outgoing"][0]["status"] == "failed"
    with pytest.raises(ApiError, match="cannot be sent again"):
        requester.inbox.resend(request_id, "Again")
