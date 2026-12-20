"""The real guard, signed messages and guarded edits on two desktops."""
from datetime import datetime, timedelta

import pytest

import antibypass
import challenge_secrets
from rules import RESET_KEY, extra_time
import supervisor_requests
import webapi
from webapi import core
from webapi.core import ApiError

NOW = datetime(2026, 12, 19, 23, 30)
LIMIT = {"rule_type": "time_limit", "daily_limit_min": 30}


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, topic, message):
        self.events.append((topic, message))

    def poll(self, topics):
        return [(topic, message) for topic, message in self.events if topic in topics]


def open_desktop(path, clock, relay):
    ctx = webapi.make_context(path, clock=lambda db: clock[0])
    inbox = supervisor_requests.Inbox(ctx, relay)
    ctx._supervisor_inbox = inbox
    ctx.guard.online_peer = inbox.paired_name
    return ctx, inbox, core.build_api(ctx)


def data(reply):
    assert reply["ok"], reply
    return reply["data"]


@pytest.fixture
def desktops(tmp_path):
    now = [NOW]
    relay = Bus()
    requester, outgoing, api = open_desktop(tmp_path / "requester.db", now, relay)
    _, incoming, _ = open_desktop(tmp_path / "supervisor.db", now, relay)
    key = incoming.create_pair("Requester PC")["invitation"]
    data(api.supervisor_pairing_save("Supervisor PC", key))
    requester.db.set_setting(RESET_KEY, '{"time":"00:00"}')
    antibypass.save(requester.db, {**antibypass.settings(requester.db), "phrase": True, "challenge_only": True})
    return now, relay, requester, outgoing, api, incoming


def send(ctx, api, ticket, outgoing, incoming):
    info = data(api.challenge_begin(ticket))
    assert info["request"] and info["request_peer"] == "Supervisor PC"
    request = data(api.supervisor_request_send(ticket, "Finishing a tutorial."))["id"]
    assert not ctx.guard.begin(ticket)["ok"]
    outgoing.tick()
    incoming.tick()
    row = incoming.get()["incoming"][0]
    assert row["id"] == request and row["changes"] == info["request_changes"]
    assert row["comment"] == "Finishing a tutorial."
    return row


@pytest.mark.parametrize("late", [False, True])
def test_add_time_approval_after_restart_is_exactly_once_and_cannot_cross_the_reset(desktops, late):
    now, relay, requester, outgoing, api, incoming = desktops
    site = requester.db.add_site("YouTube", ["youtube.com"], rules=[LIMIT])
    owner = f"item:{site}"
    ticket = data(api.blocking_add_time(site, 15))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    assert row["host"] == "youtube.com" and row["expires_at"] == "2026-12-20T00:00:00"
    incoming.decide(row["id"], "approve")
    incoming.tick()
    if late:
        now[0] += timedelta(minutes=31)
    restarted, inbox, _ = open_desktop(requester._path, now, relay)
    inbox.tick()
    inbox.tick()
    assert inbox.get()["outgoing"][0]["status"] == ("late" if late else "approved")
    assert extra_time(owner, now[0], restarted.db.usage_lookup(now[0])) == (0 if late else 900)
    assert not antibypass.unlocked_until(antibypass.settings(restarted.db), now[0])
    if late:
        new_id = inbox.resend(row["id"], "New limit day.")["id"]
        assert new_id != row["id"] and inbox.get()["outgoing"][0]["status"] == "pending"


def test_online_approval_can_turn_off_the_challenge_when_it_is_unprotected(desktops):
    _, _, requester, outgoing, api, incoming = desktops
    antibypass.save(requester.db, {**antibypass.settings(requester.db), "challenge_only": False})
    ticket = data(api.antibypass_save({"phrase": False}))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    assert row["changes"] == ["Turn off the Anti-Bypass challenge"]
    assert antibypass.settings(requester.db)["phrase"]
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert not antibypass.settings(requester.db)["phrase"]


def test_existing_online_decision_cannot_turn_off_a_protected_challenge(desktops, monkeypatch):
    _, _, requester, outgoing, api, incoming = desktops
    ticket = data(api.antibypass_save({"phrase": False}))["ticket"]
    assert not data(api.challenge_begin(ticket)).get("request")
    assert not api.supervisor_request_send(ticket, "")["ok"]

    # A previous release allowed a request to be sent with protection already on.
    with monkeypatch.context() as legacy:
        legacy.setattr(antibypass, "challenge_only", lambda cfg: False)
        ticket = data(api.antibypass_save({"phrase": False}))["ticket"]
        row = send(requester, api, ticket, outgoing, incoming)
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert antibypass.challenge_only(antibypass.settings(requester.db))
    result = outgoing.get()["outgoing"][0]
    assert result["status"] == "failed" and "current challenge" in result["reason"]


def test_online_pairing_accepts_an_existing_supervisor_code_with_protection_on(tmp_path, monkeypatch):
    now, relay = [NOW], Bus()
    requester, outgoing, api = open_desktop(tmp_path / "requester.db", now, relay)
    _, incoming, _ = open_desktop(tmp_path / "supervisor.db", now, relay)
    invitation = incoming.create_pair("Requester PC")["invitation"]
    antibypass.save(requester.db, {**antibypass.settings(requester.db), "phrase": True, "challenge_only": True})
    challenge_secrets.set_totp(requester.db, challenge_secrets.new_totp_secret(), -1, NOW, "supervisor")
    monkeypatch.setattr(requester.guard.secrets, "check_supervisor", lambda code: code == "123456")

    ticket = data(api.supervisor_pairing_save("Supervisor PC", invitation))["ticket"]
    assert data(api.challenge_begin(ticket))["supervisor"]
    assert data(api.challenge_submit(ticket, {"supervisor": "123456"}))["passed"]
    assert outgoing.paired_name() == "Supervisor PC"
    assert antibypass.challenge_only(antibypass.settings(requester.db))


def test_online_site_edit_is_saved_after_restart_and_does_not_open_an_edit_window(desktops):
    now, relay, requester, outgoing, api, incoming = desktops
    site = requester.db.add_site("YouTube", ["youtube.com"], rules=[LIMIT])
    row = send(requester, api, data(api.draft_set_disabled(site, True))["ticket"], outgoing, incoming)
    assert any("disabled" in change for change in row["changes"]) and row["host"] == "youtube.com"
    incoming.decide(row["id"], "approve")
    incoming.tick()
    restarted, inbox, _ = open_desktop(requester._path, now, relay)
    inbox.tick()
    assert restarted.db.list_items()[0]["disabled"]
    assert not antibypass.unlocked_until(antibypass.settings(restarted.db), now[0])


def test_queue_error_keeps_the_challenge_available(desktops):
    _, _, requester, _, api, _ = desktops
    site = requester.db.add_site("YouTube", ["youtube.com"], rules=[LIMIT])
    ticket = data(api.blocking_add_time(site, 15))["ticket"]
    data(api.challenge_begin(ticket))

    def broken_queue(_):
        raise ApiError("Cannot write the outbox.")

    with pytest.raises(ApiError, match="outbox"):
        requester.guard.take_online(ticket, broken_queue)
    assert data(api.challenge_begin(ticket))["request"]


def test_manual_limit_reset_marks_earlier_approval_too_late(desktops):
    now, _, requester, outgoing, api, incoming = desktops
    site = requester.db.add_site("YouTube", ["youtube.com"], rules=[LIMIT])
    row = send(requester, api, data(api.blocking_add_time(site, 15))["ticket"], outgoing, incoming)
    incoming.decide(row["id"], "approve")
    incoming.tick()
    requester.db.set_setting(RESET_KEY, '{"time":"23:00"}')
    outgoing.tick()
    result = outgoing.get()["outgoing"][0]
    assert result["status"] == "late" and "limit reset" in result["reason"]
    assert extra_time(f"item:{site}", now[0], requester.db.usage_lookup(now[0])) == 0


def test_unpaired_challenge_offers_request_setup_without_granting_time(tmp_path):
    now = [NOW]
    ctx, _, api = open_desktop(tmp_path / "unpaired.db", now, Bus())
    antibypass.save(ctx.db, {**antibypass.settings(ctx.db), "phrase": True})
    site = ctx.db.add_site("YouTube", ["youtube.com"], rules=[LIMIT])
    ticket = data(api.blocking_add_time(site, 15))["ticket"]
    info = data(api.challenge_begin(ticket))
    assert info["request"] and info["request_peer"] == "" and info["request_host"] == "youtube.com"
    reply = api.supervisor_request_send(ticket, "")
    assert not reply["ok"] and "supervisor" in reply["error"]
    assert extra_time(f"item:{site}", now[0], ctx.db.usage_lookup(now[0])) == 0
    assert data(api.challenge_begin(ticket))["request"]


def test_unlock_to_edit_points_to_a_specific_edit_for_online_approval(tmp_path):
    ctx, _, api = open_desktop(tmp_path / "unpaired.db", [NOW], Bus())
    antibypass.save(ctx.db, {**antibypass.settings(ctx.db), "phrase": True})
    ticket = data(api.antibypass_unlock_to_edit())["ticket"]
    info = data(api.challenge_begin(ticket))
    assert not info.get("request") and "specific edit" in info["request_unavailable"]
