"""The real guard, signed messages and guarded edits on two desktops."""
import ast
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import antibypass
import challenge_secrets
import keywords
import modes
import pause
import reminders
from rules import RESET_KEY, extra_time
import supervisor_requests
import webapi
from blocker import protection
from blocker.site_block import MINIMIZE_INTERVAL_KEY, minimize_interval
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


@pytest.mark.parametrize("fresh", [True, False])
def test_online_start_respects_original_active_mode_and_absolute_end(desktops, fresh):
    now, _, requester, outgoing, api, incoming = desktops
    modes.start(requester.db, "work", NOW, NOW + timedelta(hours=1), locked=True)
    ticket = data(api.mode_start("study", "23:55", True))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    assert "23:55" in row["changes"][-1]
    now[0] += timedelta(minutes=10)
    if not fresh:
        modes.start(requester.db, "work", now[0], now[0] + timedelta(hours=1), locked=True)
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    current = modes.active(requester.db, now[0])
    assert current["mode"]["id"] == ("study" if fresh else "work")
    if fresh:
        assert current["until"] == NOW.replace(minute=55)
    assert outgoing.get()["outgoing"][0]["status"] == ("approved" if fresh else "failed")


@pytest.mark.parametrize("change", ["unchanged", "changed", "restored"])
def test_online_daily_reset_uses_the_reviewed_schedule(desktops, change):
    _, _, requester, outgoing, api, incoming = desktops
    requester.db.set_setting(RESET_KEY, '{"time":"04:00"}')
    ticket = data(api.reset_change_apply("02:00", True))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    assert "02:00" in row["changes"][0]
    if change != "unchanged":
        requester.db.set_setting(RESET_KEY, '{"time":"05:00"}')
    if change == "restored":
        requester.db.set_setting(RESET_KEY, '{"time":"04:00"}')
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert requester.db.limit_clock().time.hour == {"unchanged": 2, "changed": 5, "restored": 4}[change]
    assert outgoing.get()["outgoing"][0]["status"] == {
        "unchanged": "approved", "changed": "late", "restored": "failed",
    }[change]


@pytest.mark.parametrize("fresh", [True, False])
def test_online_category_creation_with_assignment_is_exact(desktops, fresh):
    _, _, requester, outgoing, api, incoming = desktops
    ticket = data(api.category_add_and_assign("site", "example.org", "Projects", "#123456"))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    assert "Projects" in row["changes"][0] and "example.org" in row["changes"][0]
    if not fresh:
        requester.db.set_category("site", "example.org", "games")
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert requester.db.categories()[("site", "example.org")] == ("projects" if fresh else "games")
    assert outgoing.get()["outgoing"][0]["status"] == ("approved" if fresh else "failed")


@pytest.mark.parametrize("fresh", [True, False])
def test_online_protection_edit_preserves_service_metadata(desktops, fresh):
    _, _, requester, outgoing, api, incoming = desktops
    ticket = data(api.protection_allow("example.org", False, False))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    cfg = protection.settings(requester.db)
    cfg["info"] = {"sample": {"updated": "new timestamp"}}
    if not fresh:
        cfg["allowed"] = ["elsewhere.org"]
    protection.save_settings(requester.db, cfg)
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    updated = protection.settings(requester.db)
    assert updated["info"] == cfg["info"]
    assert updated["allowed"] == (["example.org"] if fresh else ["elsewhere.org"])
    assert outgoing.get()["outgoing"][0]["status"] == ("approved" if fresh else "failed")


@pytest.mark.parametrize("fresh", [True, False])
def test_online_word_protection_approval_requires_the_original_settings(desktops, fresh):
    _, _, requester, outgoing, api, incoming = desktops
    cfg = {**keywords.settings(requester.db), "enabled": True, "safesearch": False}
    keywords.save(requester.db, cfg)
    ticket = data(api.words_update({"enabled": False}))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    if not fresh:
        keywords.save(requester.db, {**cfg, "safesearch": True})
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert keywords.settings(requester.db)["enabled"] == (not fresh)
    assert outgoing.get()["outgoing"][0]["status"] == ("approved" if fresh else "failed")


@pytest.mark.parametrize("late", [False, True])
def test_add_time_approval_after_restart_is_exactly_once_and_cannot_cross_the_reset(desktops, late):
    now, relay, requester, outgoing, api, incoming = desktops
    site = requester.db.add_site("YouTube", ["youtube.com"], rules=[LIMIT])
    owner = f"item:{site}"
    ticket = data(api.blocking_add_time(site, 15))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    assert row["host"] == "youtube.com" and "expires_at" not in row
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


def test_online_approval_can_turn_off_a_protected_challenge(desktops):
    _, _, requester, outgoing, api, incoming = desktops
    ticket = data(api.antibypass_save({"phrase": False}))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    assert row["changes"] == ["Turn off the Anti-Bypass challenge"]
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert not antibypass.settings(requester.db)["phrase"]
    assert antibypass.unlocked_until(antibypass.settings(requester.db), NOW) is None


@pytest.mark.parametrize("legacy", [False, True])
def test_stale_or_legacy_online_decision_keeps_the_challenge_protected(desktops, legacy):
    _, _, requester, outgoing, api, incoming = desktops
    ticket = data(api.antibypass_save({"phrase": False}))["ticket"]
    if legacy:  # Older records did not grant explicit approval for protected edits.
        del requester.guard._open.online["authorize_exact_change"]
    row = send(requester, api, ticket, outgoing, incoming)
    if not legacy:
        antibypass.save(requester.db, {**antibypass.settings(requester.db), "wait_min": 2})
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert antibypass.challenge_only(antibypass.settings(requester.db))
    result = outgoing.get()["outgoing"][0]
    assert result["status"] == "failed"
    assert ("current challenge" if legacy else "changed") in result["reason"]


@pytest.mark.parametrize("minutes", [None, 30])
def test_online_pause_matches_the_approved_window_and_option(desktops, minutes):
    now, _, requester, outgoing, api, incoming = desktops
    ticket = data(api.pause_start(minutes, True))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    assert row["changes"][-1] == "Silence all notifications"
    assert pause.state(requester.db, NOW) is None
    now[0] += timedelta(minutes=10)
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    end = NOW.replace(hour=0, minute=0) + timedelta(days=1) if minutes is None else now[0] + timedelta(minutes=30)
    assert pause.state(requester.db, now[0]) == {"started": now[0], "until": end, "silent": True}
    assert antibypass.unlocked_until(antibypass.settings(requester.db), now[0]) is None


def test_old_pause_request_does_not_restart_a_pause_after_resume(desktops):
    _, _, requester, outgoing, api, incoming = desktops
    ticket = data(api.pause_start(30))["ticket"]
    row = send(requester, api, ticket, outgoing, incoming)
    pause.start(requester.db, NOW, 30, False)
    pause.resume(requester.db, NOW + timedelta(minutes=1))
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert not pause.state(requester.db, NOW)
    result = outgoing.get()["outgoing"][0]
    assert result["status"] == "failed" and "pause" in result["reason"]


def test_rest_of_day_approval_does_not_cross_reset(desktops):
    now, _, requester, outgoing, api, incoming = desktops
    row = send(requester, api, data(api.pause_start(None))["ticket"], outgoing, incoming)
    incoming.decide(row["id"], "approve")
    incoming.tick()
    now[0] += timedelta(minutes=31)
    outgoing.tick()
    assert not pause.state(requester.db, now[0])
    assert outgoing.get()["outgoing"][0]["status"] == "late"


@pytest.mark.parametrize("minutes", [None, 30])
def test_a_pause_request_expires_with_its_day_and_can_be_sent_again(desktops, minutes):
    now, _, requester, outgoing, api, incoming = desktops
    row = send(requester, api, data(api.pause_start(minutes))["ticket"], outgoing, incoming)
    now[0] += timedelta(minutes=31)
    incoming.tick()
    outgoing.tick()
    assert incoming.get()["incoming"][0]["status"] == outgoing.get()["outgoing"][0]["status"] == "expired"
    again = outgoing.resend(row["id"], "")["id"]
    outgoing.tick()
    incoming.tick()
    incoming.decide(again, "approve")
    incoming.tick()
    outgoing.tick()
    assert outgoing.get()["outgoing"][0]["status"] == "approved" and pause.state(requester.db, now[0])


def test_pause_accepts_a_supervisor_code_with_challenge_protection_on(desktops, monkeypatch):
    _, _, requester, _, api, _ = desktops
    challenge_secrets.set_totp(requester.db, challenge_secrets.new_totp_secret(), -1, NOW, "supervisor")
    monkeypatch.setattr(requester.guard.secrets, "check_supervisor", lambda code: code == "123456")
    ticket = data(api.pause_start(30, True))["ticket"]
    assert data(api.challenge_begin(ticket))["supervisor"]
    assert data(api.challenge_submit(ticket, {"supervisor": "123456"}))["passed"]
    assert pause.silent_until(requester.db, NOW) == NOW + timedelta(minutes=30)
    assert antibypass.unlocked_until(antibypass.settings(requester.db), NOW) is None


@pytest.mark.parametrize("fresh", [True, False])
def test_online_stop_only_applies_to_the_reviewed_locked_mode(desktops, fresh):
    now, _, requester, outgoing, api, incoming = desktops
    first, second = modes.load(requester.db)[:2]
    modes.start(requester.db, first["id"], NOW, NOW + timedelta(hours=1), locked=True)
    row = send(requester, api, data(api.mode_stop())["ticket"], outgoing, incoming)
    assert first["name"] in row["changes"][0]
    if not fresh:
        now[0] += timedelta(minutes=1)
        modes.start(requester.db, second["id"], now[0], now[0] + timedelta(hours=1), locked=True)
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    result = outgoing.get()["outgoing"][0]
    state = modes.active(requester.db, now[0])
    if fresh:
        assert result["status"] == "approved" and state is None
    else:
        assert result["status"] == "failed" and state["mode"]["id"] == second["id"]


@pytest.mark.parametrize("operation", ["modify", "disable", "delete"])
@pytest.mark.parametrize("fresh", [True, False])
def test_online_reminder_approval_tracks_only_the_reviewed_reminder(desktops, operation, fresh):
    _, _, requester, outgoing, api, incoming = desktops
    keeper = {**reminders.DEFAULT_CUSTOM, "id": "untouched", "text": "Untouched"}
    original = {**reminders.DEFAULT_CUSTOM, "id": "important", "text": "Review notes", "guarded": True}
    reminders.save(requester.db, reminders.CUSTOM_KEY, [keeper, original])
    if operation == "modify":
        custom = data(api.reminders_get())["custom"][1]
        result = api.reminder_save_custom({**custom, "every": "2 h"})
    elif operation == "disable":
        result = api.reminder_set_on("important", False)
    else:
        result = api.reminder_delete("important")
    row = send(requester, api, data(result)["ticket"], outgoing, incoming)
    updated = {**keeper, "text": "Edited unrelated reminder"}
    reviewed = original if fresh else {**original, "text": "Changed pending reminder"}
    reminders.save(requester.db, reminders.CUSTOM_KEY, [updated, reviewed])
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    rows = reminders.custom_list(requester.db)
    assert rows[0] == updated
    if not fresh:
        assert outgoing.get()["outgoing"][0]["status"] == "failed" and rows[1] == reviewed
    else:
        assert outgoing.get()["outgoing"][0]["status"] == "approved"
        if operation == "modify":
            assert rows[1]["every_sec"] == 2 * 3600
        elif operation == "disable":
            assert not rows[1]["on"]
        else:
            assert len(rows) == 1


def test_online_break_edit_checks_old_schedule_and_applies_the_approved_interval(desktops):
    _, _, requester, outgoing, api, incoming = desktops
    reminders.save(requester.db, reminders.BREAK_KEY, {**reminders.DEFAULT_BREAK, "guarded": True})
    old = data(api.reminders_get())["break"]
    row = send(requester, api, data(api.reminder_save_break({**old, "every": "1 h"}))["ticket"], outgoing, incoming)
    assert "Break interval" in row["changes"][-1]
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert reminders.load(requester.db, reminders.BREAK_KEY, reminders.DEFAULT_BREAK)["every_sec"] == 3600


@pytest.mark.parametrize("delete", [False, True])
@pytest.mark.parametrize("fresh", [True, False])
def test_online_mode_edit_revalidates_exact_mode_and_target(desktops, delete, fresh):
    _, _, requester, outgoing, api, incoming = desktops
    items = modes.load(requester.db)
    site = requester.db.add_site("Study", ["example.org"], rules=[LIMIT])
    original = {**items[0], "id": "chosen", "builtin": False, "name": "Chosen", "items": [site]}
    modes.save(requester.db, [*items, original])
    modes.start(requester.db, "chosen", NOW, NOW + timedelta(hours=1), locked=True)
    if delete:
        change = api.mode_delete("chosen")
    else:
        editor = next(mode for mode in data(api.modes_get())["modes"] if mode["id"] == "chosen")
        change = api.mode_save({**editor, "items": []})
    row = send(requester, api, data(change)["ticket"], outgoing, incoming)
    if not fresh:
        modes.save(requester.db, [*items, {**original, "name": "Changed"}])
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    chosen = next((mode for mode in modes.load(requester.db) if mode["id"] == "chosen"), None)
    if not fresh:
        assert outgoing.get()["outgoing"][0]["status"] == "failed" and chosen["name"] == "Changed"
    else:
        assert outgoing.get()["outgoing"][0]["status"] == "approved"
        if delete:
            assert chosen is None and not requester.db.get_setting(modes.ACTIVE_KEY)
        else:
            assert chosen["items"] == []


@pytest.mark.parametrize("locked_again", [False, True])
def test_a_mode_edit_does_not_expire_when_the_lock_it_was_asked_under_ends(desktops, locked_again):
    now, _, requester, outgoing, api, incoming = desktops
    items = modes.load(requester.db)
    site = requester.db.add_site("Study", ["example.org"], rules=[LIMIT])
    modes.save(requester.db, [*items, {**items[0], "id": "chosen", "builtin": False, "name": "Chosen", "items": [site]}])
    modes.start(requester.db, "chosen", NOW, NOW + timedelta(hours=1), locked=True)
    editor = next(mode for mode in data(api.modes_get())["modes"] if mode["id"] == "chosen")
    row = send(requester, api, data(api.mode_save({**editor, "items": []}))["ticket"], outgoing, incoming)
    now[0] += timedelta(days=2)
    if locked_again:          # (the approval was not given for this lock)
        modes.start(requester.db, "chosen", now[0], now[0] + timedelta(hours=1), locked=True)
    else:
        modes.stop(requester.db, now[0], force=True)
    incoming.tick()
    outgoing.tick()
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    chosen = next(mode for mode in modes.load(requester.db) if mode["id"] == "chosen")
    assert outgoing.get()["outgoing"][0]["status"] == ("failed" if locked_again else "approved")
    assert chosen["items"] == ([site] if locked_again else [])


def test_only_requests_for_something_temporary_have_an_end():
    """Every kind of request has to be in one of the lists: a new one needs a decision here."""
    temporary = {"add_time", "pause", "reset_day", "mode_start", "mode_stop"}
    lasting = {"challenge", "switch_off", "draft", "categories", "site_protection", "words", "reminder", "mode_edit",
               "minimize_interval", "emergency"}
    found = {}
    for path in (Path(webapi.__file__).parent).glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "operation":
                found[node.args[0].value] = any(word.arg == "until" for word in node.keywords)
    assert {kind for kind, ends in found.items() if ends} == temporary
    assert {kind for kind, ends in found.items() if not ends} == lasting


@pytest.mark.parametrize("fresh", [True, False])
def test_online_switch_off_cannot_replay_after_enforcement_was_reenabled(desktops, fresh):
    _, _, requester, outgoing, api, incoming = desktops
    row = send(requester, api, data(api.lockdown_switch_off())["ticket"], outgoing, incoming)
    if not fresh:
        antibypass.switch_off(requester.db, NOW)
        antibypass.switch_on(requester.db)
    assert not antibypass.is_off(requester.db)
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert outgoing.get()["outgoing"][0]["status"] == ("approved" if fresh else "failed")
    assert antibypass.is_off(requester.db) == fresh
    assert antibypass.unlocked_until(antibypass.settings(requester.db), NOW) is None


@pytest.mark.parametrize("fresh", [True, False])
def test_online_minimize_interval_requires_its_original_revision(desktops, fresh):
    _, _, requester, outgoing, api, incoming = desktops
    before = minimize_interval(requester.db)
    row = send(requester, api, data(api.set_site_minimize_interval(7))["ticket"], outgoing, incoming)
    assert "7 seconds" in row["changes"][0]
    if not fresh:
        requester.db.set_setting(MINIMIZE_INTERVAL_KEY, "9")
        requester.db.set_setting(MINIMIZE_INTERVAL_KEY, str(before))
    incoming.decide(row["id"], "approve")
    incoming.tick()
    outgoing.tick()
    assert outgoing.get()["outgoing"][0]["status"] == ("approved" if fresh else "failed")
    assert minimize_interval(requester.db) == (7 if fresh else before)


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
