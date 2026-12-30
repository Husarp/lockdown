"""Tests for webapi/blocking_batch.py (draft_batch) and gui/draft.py's Draft.batch().
Reason: a batch is 1 draft edit with 1 challenge for all loosening changes while Anti-Bypass is locked.
Defines: test functions and their fixtures only."""
import random
from datetime import datetime

import pytest

import antibypass as ab
import webapi
from gui.draft import Draft
from webapi import core
from webapi.guard import GuardService

NOW = datetime(2026, 10, 11, 15, 42, 17)
PERMANENT = [{"rule_type": "permanent"}]


class Clock:
    def __init__(self):
        self.now, self.mono = NOW, 1000.0

    def __call__(self, db=None):
        return self.now

    def tick(self):
        return self.mono


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    ctx = webapi.make_context(tmp_path / "t.db", clock=clock)
    ctx.guard = GuardService(lambda: ctx.db, clock, monotonic=clock.tick, rng=random.Random(7))
    ctx.api = core.build_api(ctx)
    ctx.publish = lambda event, payload=None, key=None: None
    ctx.db.set_setting("ui.autosave", "1")
    db = ctx.db
    ctx.ids = {name: db.add_item(name, [f"{name.lower()}.example"], "site", "manual", PERMANENT)
               for name in ("Alpha", "Beta", "Gamma")}
    ctx.ids["Member"] = db.add_item("Member", ["member.example"], "site", "manual", [])
    ctx.ids["Old"] = db.add_group("Old", PERMANENT, {ctx.ids["Member"]: {}})
    ctx.ids["Target"] = db.add_group("Target", PERMANENT, {})
    return ctx


def call(ctx, *args):
    return ctx.api.draft_batch(*args)


def data(reply):
    assert reply["ok"], reply
    return reply["data"]


def item(ctx, item_id):
    return next((i for i in ctx.db.list_items() if i["id"] == item_id), None)


def group(ctx, group_id):
    return next((g for g in ctx.db.list_groups() if g["id"] == group_id), None)


def lock(ctx):
    ab.save(ctx.db, {**ab.settings(ctx.db), "phrase": True, "length": 30})


def targets(ctx, *names, kind="item"):
    return [{"t": kind, "id": ctx.ids[n]} for n in names]


def test_disable_and_enable_apply_to_every_item_and_group(env):
    picked = targets(env, "Alpha", "Beta") + targets(env, "Old", kind="group")
    got = data(call(env, "disable", picked))
    assert got["result"] == {"action": "disable", "count": 3, "group": None}
    assert item(env, env.ids["Alpha"])["disabled"] and item(env, env.ids["Beta"])["disabled"]
    assert group(env, env.ids["Old"])["disabled"] and not item(env, env.ids["Gamma"])["disabled"]
    data(call(env, "enable", picked))
    assert not item(env, env.ids["Alpha"])["disabled"] and not group(env, env.ids["Old"])["disabled"]


def test_remove_takes_items_and_groups_off_the_list(env):
    data(call(env, "remove", targets(env, "Alpha", "Gamma") + targets(env, "Target", kind="group")))
    assert item(env, env.ids["Alpha"]) is None and item(env, env.ids["Gamma"]) is None
    assert group(env, env.ids["Target"]) is None and item(env, env.ids["Beta"]) is not None


def test_removing_a_group_and_its_only_member_together_is_fine(env):
    picked = targets(env, "Old", kind="group") + targets(env, "Member")
    assert data(call(env, "remove", picked))["result"]["count"] == 2
    assert group(env, env.ids["Old"]) is None and item(env, env.ids["Member"]) is None


def test_move_puts_items_into_the_group_and_out_of_their_other_groups(env):
    got = data(call(env, "move", targets(env, "Alpha", "Member"), env.ids["Target"]))
    assert got["result"] == {"action": "move", "count": 2, "group": "Target"}
    assert set(group(env, env.ids["Target"])["members"]) == {env.ids["Alpha"], env.ids["Member"]}
    assert env.ids["Member"] not in group(env, env.ids["Old"])["members"]
    assert item(env, env.ids["Member"]) is not None             # (never dropped as an orphan on the way)


@pytest.mark.parametrize("args, text", [
    (("move", [{"t": "group", "id": 1}], 1), "Only items can go into a group."),
    (("move", [{"t": "item", "id": 1}]), "Pick a group."),
    (("shred", [{"t": "item", "id": 1}]), "Bad request: unknown action."),
    (("disable", []), "Pick at least 1 item or group."),
    (("disable", [{"t": "item", "id": True}]), "Bad request: an item or a group expected."),
    (("disable", [{"t": "app", "id": 1}]), "Bad request: an item or a group expected."),
])
def test_bad_requests_are_refused(env, args, text):
    reply = call(env, *args)
    assert reply["ok"] is False and text in str(reply)


def test_a_gone_target_refuses_the_whole_batch(env):
    reply = call(env, "disable", targets(env, "Alpha") + [{"t": "item", "id": 99999}])
    assert reply["ok"] is False and "1 of these was already removed." in str(reply)
    assert not item(env, env.ids["Alpha"])["disabled"]


def test_locked_the_batch_waits_for_1_challenge_that_names_every_change(env):
    lock(env)
    got = data(call(env, "remove", targets(env, "Alpha", "Beta")))
    assert got["needs_challenge"] and got["ticket"]
    changes = " ".join(got["changes"])
    assert "Alpha" in changes and "Beta" in changes
    assert item(env, env.ids["Alpha"]) is not None and item(env, env.ids["Beta"]) is not None


def test_locked_tightening_needs_no_challenge(env):
    data(call(env, "disable", targets(env, "Alpha")))
    lock(env)
    got = data(call(env, "enable", targets(env, "Alpha")))
    assert "needs_challenge" not in got and not item(env, env.ids["Alpha"])["disabled"]


def test_with_auto_save_off_the_batch_waits_for_save(env):
    env.db.set_setting("ui.autosave", "0")
    got = data(call(env, "remove", targets(env, "Alpha", "Beta")))
    assert got["dirty"] and item(env, env.ids["Alpha"]) is not None
    assert "Alpha" in got["change_summary"] and "Beta" in got["change_summary"]


def test_draft_batch_runs_the_guard_once_after_the_last_edit(tmp_path):
    db = webapi.make_context(tmp_path / "d.db", clock=Clock()).db
    ids = [db.add_item(n, [f"{n}.example"], "site", "manual", PERMANENT) for n in ("a", "b", "c")]
    db.set_setting("ui.autosave", "1")
    d, calls = Draft(db), []
    d.guard = lambda changes, proceed, cancel: calls.append(list(changes))
    with d.batch():
        for item_id in ids:
            d.remove_item(item_id)
        assert calls == []
    assert len(calls) == 1 and len(calls[0]) == 3
