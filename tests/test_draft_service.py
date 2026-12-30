"""Tests for the draft's save in the service (webapi/draft_service.py) and the tray app's draft that sends the
changes.
Reason: only the service writes config.db, and a loosening change must be judged there against the current config.db.
Defines: the service and tray fixtures, Pipe (a write pipe client with the service's Handler at the other end)."""
import json
import random
import time
from datetime import datetime

import pytest

import antibypass as ab
import applog
import webapi
from webapi import core, draft as drafts, guard, service_methods, service_ops
from webapi.guard import GuardService

NOW = datetime(2026, 10, 11, 15, 42, 17)
PERMANENT = {"rule_type": "permanent"}
LIMIT = {"rule_type": "time_limit", "daily_limit_min": 60}


class Clock:
    """Trusted time and the monotonic clock, both set by the test."""

    def __init__(self):
        self.now, self.mono = NOW, 1000.0

    def __call__(self, db=None):
        return self.now

    def tick(self):
        return self.mono


@pytest.fixture
def service(tmp_path):
    """The service's Context on a temporary config.db, its guard on the test's clock."""
    clock = Clock()
    ctx = service_methods.make_service_context(tmp_path / "config.db", clock)
    ctx.guard = GuardService(lambda: ctx.db, clock, monotonic=clock.tick, rng=random.Random(7))
    ctx.clock = clock
    ctx.handler = service_methods.Handler(ctx)
    return ctx


class Pipe:
    """The tray app's write pipe client with the service's Handler at the other end: JSON both ways."""

    def __init__(self, handler):
        self.handler = handler

    def call(self, name, args):
        reply, events = self.handler(name, json.loads(json.dumps(args)))
        return json.loads(json.dumps(reply)), [tuple(e) for e in json.loads(json.dumps(events))]


@pytest.fixture
def tray(service, tmp_path):
    """The tray app's Context on the same config.db, its writes sent to the service."""
    ctx = webapi.make_context(tmp_path / "config.db", clock=service.clock)
    ctx.writes = Pipe(service.handler)
    ctx.pushed = []
    ctx.publish = lambda event, payload=None, key=None: ctx.pushed.append((event, payload, key))
    ctx.api = core.build_api(ctx)
    return ctx


def call(service, name, *args):
    return Pipe(service.handler).call(name, list(args))


def lock(db):
    ab.save(db, {**ab.settings(db), "phrase": True, "length": 30})


def change(seq="s1", items=None, removed_items=(), groups=None, removed_groups=(), settings=None):
    return {"seq": seq, "items": items or {}, "removed_items": list(removed_items), "groups": groups or {},
            "removed_groups": list(removed_groups), "settings": settings or {}}


def item(name, target, rules, kind="site", **extra):
    return {"display_name": name, "target": target, "item_type": kind, "source": "manual", "notify": None,
            "block_type": None, "app_path": None, "disabled": 0, "rules": rules, **extra}


def names(db):
    return sorted(i["display_name"] for i in db.list_items())


def pass_challenge(begin, submit, clock, ticket):
    shown = begin(ticket)["data"]
    clock.mono += len(shown["phrase"]) * guard.MIN_MS_PER_CHAR / 1000 + 1
    return submit(ticket, shown["phrase"])


def in_service(service):
    return (lambda ticket: call(service, "challenge_begin", ticket)[0],
            lambda ticket, typed: call(service, "challenge_submit", ticket, typed)[0])


# ---------------------------------------------------------------- the service's side

def test_the_operations_are_not_page_methods():
    assert not set(service_ops.OPERATIONS) & {name for name, _kind in core.api_methods()}


def test_a_change_that_only_adds_blocking_is_written_at_once_even_while_locked(service):
    lock(service.db)
    reply, events = call(service, "draft_apply", change(items={"-1": item("Reddit", "reddit.com", [PERMANENT])}))
    assert reply == {"ok": True, "data": {"saved": True}}
    assert events == [("draft_outcome", {"seq": "s1", "saved": True}, None)]
    assert names(service.db) == ["Reddit"]
    assert any("Reddit" in row["text"] for row in applog.query(service.db.conn))        # (the service wrote the App log)


def test_a_loosening_change_waits_for_the_services_challenge(service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    lock(service.db)
    reply, events = call(service, "draft_apply", change(removed_items=[rid]))
    ticket = reply["data"]["ticket"]
    assert reply["data"]["needs_challenge"] and "Remove Reddit" in reply["data"]["changes"]
    assert service.guard.knows(ticket) and events == [] and names(service.db) == ["Reddit"]
    passed = pass_challenge(*in_service(service), service.clock, ticket)
    assert passed["data"]["passed"] is True and names(service.db) == []


def test_a_challenge_ended_without_passing_writes_nothing_and_says_so(service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    lock(service.db)
    reply, _events = call(service, "draft_apply", change(removed_items=[rid]))
    cancelled, events = call(service, "challenge_cancel", reply["data"]["ticket"])
    assert cancelled["ok"] and events == [("draft_outcome", {"seq": "s1", "saved": False}, None)]
    assert names(service.db) == ["Reddit"]
    call(service, "draft_apply", change("s2", removed_items=[rid]))
    newer, events = call(service, "draft_apply", change("s3", removed_items=[rid]))     # replaces the open one
    assert newer["data"]["needs_challenge"] and events == [("draft_outcome", {"seq": "s2", "saved": False}, None)]


def test_the_change_goes_on_top_of_config_db_as_it_is_now(service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    tid = service.db.add_item("Twitch", ["twitch.tv"], "site", "manual", [LIMIT])
    # (the tray app read config.db before Twitch was added: Twitch is still on the list)
    reply, _events = call(service, "draft_apply", change(items={str(rid): item("Reddit all", "reddit.com", [PERMANENT])}))
    assert reply["data"] == {"saved": True} and names(service.db) == ["Reddit all", "Twitch"]
    service.db.remove_item(tid)
    reply, _events = call(service, "draft_apply", change("s2", items={str(tid): item("Twitch", "twitch.tv", [LIMIT])}))
    assert reply["ok"] and names(service.db) == ["Reddit all"]          # removed from config.db: not added again


def test_what_loosens_is_judged_against_config_db(service):
    tid = service.db.add_item("Twitch", ["twitch.tv"], "site", "manual", [LIMIT])
    lock(service.db)
    higher = item("Twitch", "twitch.tv", [{**LIMIT, "daily_limit_min": 90}])
    reply, _events = call(service, "draft_apply", change(items={str(tid): higher}))
    assert reply["data"]["needs_challenge"] and reply["data"]["changes"] == ["Loosen Twitch"]
    assert service.db.list_items()[0]["rules"][0]["daily_limit_min"] == 60
    renamed = item("Twitch TV", "twitch.tv", [LIMIT], kind="app", source="imported")
    reply, _events = call(service, "draft_apply", change("s2", items={str(tid): renamed}))
    saved = service.db.list_items()[0]
    assert reply["data"] == {"saved": True} and saved["display_name"] == "Twitch TV"
    assert (saved["item_type"], saved["source"]) == ("site", "manual")      # no edit changes those


def test_a_malformed_change_is_refused_and_writes_nothing(service):
    service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    good = item("New", "new.test", [PERMANENT])
    for bad in ("x", change(seq=""), change(seq="s" * 65), {**change(), "items": []}, change(items={"one": good}),
                change(items={"-1": {**good, "target": " "}}), change(items={"-1": {**good, "item_type": "file"}}),
                change(items={"-1": {**good, "rules": [{"daily_limit_min": 5}]}}),
                change(items={"-1": {**good, "rules": [{"rule_type": "permanent", "schedule": [1]}]}}),
                change(items={"-1": {**good, "disabled": "yes"}}), change(settings={"ui.autosave": "0"}),
                change(settings={"notify.cooldown_min": "0"}),
                change(groups={"-1": {"name": "G", "rules": [], "members": {"x": {}}}})):
        reply, events = call(service, "draft_apply", bad)
        assert reply["ok"] is False and events == [], bad
    assert names(service.db) == ["Reddit"]


def test_block_now_only_lengthens_a_block_and_the_app_log_notes_it(service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [LIMIT])
    assert call(service, "draft_block_now", rid, "2026-10-12 18:00:00", False)[0] == \
        {"ok": True, "data": "2026-10-12 18:00:00"}
    assert call(service, "draft_block_now", rid, "2026-10-11 16:00:00", False)[0]["data"] == "2026-10-12 18:00:00"
    texts = [row["text"] for row in applog.query(service.db.conn)]
    assert texts.count("Reddit: Block saved until Mon 12 Oct 18:00.") == 2
    assert call(service, "draft_block_now", 999, "2026-10-12 18:00:00", False)[0] == \
        {"ok": False, "error": "Save this item or group before using Block now."}
    for bad in ((str(rid), "2026-10-12 18:00:00", False), (rid, "tomorrow", False), (rid, "2026-10-12 18:00:00", 1)):
        assert call(service, "draft_block_now", *bad)[0]["ok"] is False


def test_auto_save_takes_on_or_off_only(service):
    assert call(service, "draft_autosave", False)[0] == {"ok": True, "data": None}
    assert service.db.get_setting("ui.autosave") == "0"
    assert call(service, "draft_autosave", "1")[0]["ok"] is False and service.db.get_setting("ui.autosave") == "0"


# ---------------------------------------------------------------- the tray app's draft

def test_the_tray_apps_draft_saves_through_the_service(tray, service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    d = drafts.draft_of(tray)
    assert tray.api.draft_set_notify(rid, "off")["ok"]                  # (Auto-save on: saved without a wait)
    assert not d.dirty and service.db.list_items()[0]["notify"] == "off"
    assert any(event == "draft" and payload["what"] == "saved" for event, payload, _key in tray.pushed)
    assert tray.api.draft_set_autosave(False)["ok"] and service.db.get_setting("ui.autosave") == "0"


def test_a_loosening_edit_waits_in_the_service_and_the_draft_follows_its_outcome(tray, service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    lock(service.db)
    d = drafts.draft_of(tray)
    ticket = tray.api.draft_remove_item(rid)["data"]["ticket"]
    assert service.guard.knows(ticket) and not tray.guard.knows(ticket)
    assert d.dirty and d.waiting == ticket and names(service.db) == ["Reddit"]
    assert tray.api.challenge_cancel(ticket)["ok"]                      # (Auto-save on: the edit is thrown away)
    assert not d.dirty and rid in d.items and names(service.db) == ["Reddit"]
    ticket = tray.api.draft_remove_item(rid)["data"]["ticket"]
    passed = pass_challenge(tray.api.challenge_begin, tray.api.challenge_submit, service.clock, ticket)
    assert passed["data"]["passed"] is True
    assert names(service.db) == [] and not d.dirty and rid not in d.items


def test_edits_made_while_the_challenge_is_up_are_saved_once_it_passes(tray, service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    tid = service.db.add_item("Twitch", ["twitch.tv"], "site", "manual", [LIMIT])
    service.db.set_setting("ui.autosave", "0")
    lock(service.db)
    d = drafts.draft_of(tray)
    assert tray.api.draft_remove_item(rid)["ok"]
    ticket = tray.api.draft_save()["data"]["ticket"]
    assert tray.api.draft_remove_item(tid)["ok"]                        # (Auto-save off: only the draft changes)
    passed = pass_challenge(tray.api.challenge_begin, tray.api.challenge_submit, service.clock, ticket)
    assert passed["data"]["passed"] is True and names(service.db) == [] and not d.dirty


def test_discarding_ends_the_challenge_the_service_holds(tray, service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    service.db.set_setting("ui.autosave", "0")
    lock(service.db)
    d = drafts.draft_of(tray)
    assert tray.api.draft_remove_item(rid)["ok"]
    ticket = tray.api.draft_save()["data"]["ticket"]
    assert tray.api.draft_discard()["ok"] and not d.dirty
    assert tray.api.challenge_begin(ticket) == {"ok": False, "error": "This challenge was canceled. Start the change again."}
    assert names(service.db) == ["Reddit"]


def test_block_now_from_the_tray_app_is_written_by_the_service(tray, service):
    rid = service.db.add_item("Reddit", ["reddit.com"], "site", "manual", [LIMIT])
    service.db.set_setting("service_heartbeat", str(time.time()))
    reply = tray.api.blocking_block_now(rid, "hour", None, False)
    assert reply["ok"], reply
    rules = service.db.list_items()[0]["rules"]
    assert [r["temp_until"] for r in rules if r["rule_type"] == "temporary"] == ["2026-10-11 16:42:17"]
    assert "Reddit: Block saved until Sun 11 Oct 16:42." in [row["text"] for row in applog.query(service.db.conn)]
