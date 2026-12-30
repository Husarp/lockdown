"""Tests for supervisor decisions applied in the service (webapi/approval_service.py) and the inbox that passes them
on.
Reason: an approved action writes config.db, and the service must check the supervisor's decision for that write.
Defines: the desktops fixture (a requester whose writes go to its service, and a supervisor), Bus, Pipe."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import antibypass
import supervisor_relay
import supervisor_requests
import webapi
from blocker.write_pipe import ServiceUnavailable
from webapi import approval_service, core, draft as drafts, service_methods

NOW = datetime(2026, 12, 19, 23, 30)
PERMANENT = {"rule_type": "permanent"}


class Bus:
    """The relay: keeps every message (as the legacy relay's since=all does), or hands each out once (`consume`)."""

    def __init__(self, consume=False):
        self.events, self.consume = [], consume

    def publish(self, topic, message):
        self.events.append((topic, message))

    def poll(self, topics):
        found = [(topic, message) for topic, message in self.events if topic in topics]
        if self.consume:
            self.events = [event for event in self.events if event not in found]
        return found


class Pipe:
    """The tray app's write pipe client with the service's Handler at the other end: JSON in both directions. `down`
    makes the next calls fail like an unreachable service."""

    def __init__(self, handler):
        self.handler, self.down = handler, False

    def call(self, name, args):
        if self.down:
            raise ServiceUnavailable("The change was not saved. Lockdown's service pipe was not found.")
        reply, events = self.handler(name, json.loads(json.dumps(args)))
        return json.loads(json.dumps(reply)), [tuple(e) for e in json.loads(json.dumps(events))]


def data(reply):
    assert reply["ok"], reply
    return reply["data"]


@pytest.fixture
def desktops(tmp_path):
    now = [NOW]
    relay = Bus()
    clock = lambda db=None: now[0]
    service = service_methods.make_service_context(tmp_path / "requester.db", clock)
    pipe = Pipe(service_methods.Handler(service))
    tray = webapi.make_context(tmp_path / "requester.db", clock=clock)
    tray.writes, tray.events = pipe, []
    tray.publish = lambda event, payload=None, key=None: tray.events.append((event, payload))
    outgoing = supervisor_requests.Inbox(tray, relay)
    tray._supervisor_inbox = outgoing
    tray.guard.online_peer = outgoing.paired_name
    api = core.build_api(tray)
    supervisor = webapi.make_context(tmp_path / "supervisor.db", clock=clock)
    incoming = supervisor_requests.Inbox(supervisor, relay)
    supervisor._supervisor_inbox = incoming
    data(api.supervisor_pairing_save("Supervisor PC", incoming.create_pair("Requester PC")["invitation"]))
    antibypass.save(tray.db, {**antibypass.settings(tray.db), "phrase": True, "challenge_only": True})
    return {"now": now, "relay": relay, "service": service, "pipe": pipe, "tray": tray, "outgoing": outgoing,
            "api": api, "incoming": incoming}


def ask_to_remove(d, item_id):
    """Remove an item with Auto-save on: the service asks, and the request goes to the supervisor."""
    ticket = data(d["api"].draft_remove_item(item_id))["ticket"]
    assert data(d["api"].challenge_begin(ticket))["request"]
    request_id = data(d["api"].supervisor_request_send(ticket, "Finishing a tutorial."))["id"]
    d["outgoing"].tick()
    d["incoming"].tick()
    return request_id


def approve(d, request_id):
    d["incoming"].decide(request_id, "approve")
    d["incoming"].tick()
    d["outgoing"].tick()


def status(d):
    return d["outgoing"].get()["outgoing"][0]["status"]


def names(db):
    return sorted(i["display_name"] for i in db.list_items())


def test_an_approved_draft_is_applied_by_the_service_and_the_draft_follows(desktops):
    d = desktops
    rid = d["service"].db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    request_id = ask_to_remove(d, rid)
    assert request_id in json.loads(d["service"].db.get_setting(approval_service.SEALS_KEY, "{}"))
    draft = drafts.draft_of(d["tray"])
    assert names(d["service"].db) == ["Reddit"] and not draft.dirty     # (sent: the edit waits for the supervisor)
    approve(d, request_id)
    assert status(d) == "approved" and names(d["service"].db) == []
    assert not draft.dirty and rid not in draft.items                  # the tray app's draft was read again
    assert request_id not in json.loads(d["service"].db.get_setting(approval_service.SEALS_KEY, "{}"))


def test_a_decision_the_service_cannot_open_with_the_pairings_keys_is_refused(desktops):
    d = desktops
    rid = d["service"].db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    request_id = ask_to_remove(d, rid)
    with d["outgoing"]._db() as db:
        profile = json.loads(db.execute("SELECT profile FROM pairs WHERE role='requester'").fetchone()["profile"])
    pair_id = profile["id"]
    stranger, _invitation = supervisor_relay.generate_pair()             # the pairing's encryption, another signature
    forged = supervisor_relay.seal({**profile, "role": "supervisor", "signing_key": stranger["signing_key"]},
                                   "decision", {"v": 1, "id": request_id, "decision": "approved",
                                                "decided_at": NOW.astimezone(timezone.utc).isoformat()})
    for message in ("forged", forged):
        reply, events = d["pipe"].call("approval_decision", [pair_id, message])
        assert reply == {"ok": False, "error": "The supervisor's decision could not be verified."} and events == []
    assert d["pipe"].call("approval_decision", ["0" * 32, forged])[0] == \
        {"ok": False, "error": "This supervisor pairing was removed."}
    assert status(d) == "pending" and names(d["service"].db) == ["Reddit"]


def test_an_action_record_changed_after_it_was_sent_is_not_applied(desktops):
    d = desktops
    rid = d["service"].db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    keep = d["service"].db.add_item("Twitch", ["twitch.tv"], "site", "manual", [PERMANENT])
    request_id = ask_to_remove(d, rid)
    db = sqlite3.connect(d["outgoing"].path)      # (changed outside Lockdown, as an administrator still can)
    with db:
        record = json.loads(db.execute("SELECT operation FROM requests WHERE id=?", (request_id,)).fetchone()[0])
        del record["requested"]["items"][str(keep)]                    # now it would remove Twitch as well
        db.execute("UPDATE requests SET operation=? WHERE id=?", (json.dumps(record), request_id))
    db.close()
    approve(d, request_id)
    row = d["outgoing"].get()["outgoing"][0]
    assert (row["status"], row["reason"]) == \
        ("failed", "Lockdown has no record of a request with this change. Send the request again.")
    assert names(d["service"].db) == ["Reddit", "Twitch"]


def test_a_decision_the_service_did_not_take_is_given_again_on_the_next_poll(desktops):
    d = desktops
    d["relay"].consume = True                                          # (each message is handed out once)
    rid = d["service"].db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    request_id = ask_to_remove(d, rid)
    d["incoming"].decide(request_id, "approve")
    d["incoming"].tick()
    d["pipe"].down = True
    d["outgoing"].tick()
    assert status(d) == "pending" and names(d["service"].db) == ["Reddit"] and d["relay"].events == []
    d["pipe"].down = False
    d["outgoing"].tick()
    assert status(d) == "approved" and names(d["service"].db) == []


def test_a_request_sent_again_is_sealed_by_the_service(desktops):
    d = desktops
    rid = d["service"].db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    request_id = ask_to_remove(d, rid)
    d["now"][0] += timedelta(hours=3)                                  # (no answer for 3 hours: it can be sent again)
    resent = data(d["api"].supervisor_request_resend(request_id, "Again"))["id"]
    assert resent in json.loads(d["service"].db.get_setting(approval_service.SEALS_KEY))
    assert {row["id"]: row["status"] for row in d["outgoing"].get()["outgoing"]} == \
        {request_id: "replaced", resent: "pending"}
    assert "supervisor_request_resend" in service_methods.SERVICE_METHODS
    d["outgoing"].tick()
    d["incoming"].tick()
    approve(d, resent)
    assert status(d) == "approved" and names(d["service"].db) == []


def test_the_inbox_is_checked_and_written_by_the_service(desktops):
    d = desktops
    inbox = {"supervisor_pairing_create", "supervisor_pairing_save", "supervisor_request_decide",
             "supervisor_requests_set_popups", "supervisor_request_mark_read", "supervisor_request_report_send",
             "supervisor_requests_auto_reports_set"}
    assert inbox <= service_methods.SERVICE_METHODS
    handler, sent = d["pipe"].handler, []
    d["pipe"].handler = lambda name, args: (sent.append(name), handler(name, args))[1]
    assert d["api"].supervisor_requests_set_popups("yes", True)["ok"] is False
    assert d["api"].supervisor_request_mark_read("sideways", "x")["ok"] is False
    data(d["api"].supervisor_requests_set_popups(False, True))
    assert sent == ["supervisor_requests_set_popups", "supervisor_request_mark_read", "supervisor_requests_set_popups"]
    assert ("supervisor_requests_changed", {}) in d["tray"].events      # (the service's event, delivered here)
    with d["outgoing"]._db() as db:
        assert {row["name"]: bool(row["enabled"]) for row in db.execute("SELECT * FROM preferences")} == \
            {"requests": False, "results": True}


def test_the_seals_are_bounded(desktops):
    db = desktops["service"].db
    for number in range(approval_service.MAX_SEALS + 5):
        approval_service.seal(db, f"{number:032x}", "{}")
    seals = json.loads(db.get_setting(approval_service.SEALS_KEY))
    assert len(seals) == approval_service.MAX_SEALS and f"{4:032x}" not in seals and f"{5:032x}" in seals
