"""Blocking > Add: a new item for a group (webapi/blocking_edit.py, the spec's `group_id`) over the bridge.
Reason: adding an app or a site to the list and to a group is 1 step.
Defines: test functions only."""
from test_rebuild_add_edit import PERMANENT, autosave, call, data, env, items, limit, lock, new, rules_of  # noqa: F401


def fun(ctx):
    """A group "Fun" that blocks its members; its id."""
    return ctx.db.add_group("Fun", [{"rule_type": "permanent"}], {})


def members_of(ctx, group_id):
    return next(g for g in ctx.db.list_groups() if g["id"] == group_id)["members"]


def test_a_new_site_goes_into_the_group_with_no_blocker_of_its_own(env):
    gid = fun(env)
    got = new(env, {"kind": "site", "target": "example.org", "rules": [], "group_id": gid})
    assert (got["result"], got["notice"]) == ("added", "Example added to Fun")
    example = items(env)["Example"]
    assert example["rules"] == [] and example["id"] in members_of(env, gid)


def test_a_new_app_with_its_own_blocker_goes_into_the_group_too(env):
    gid = fun(env)
    got = new(env, {"kind": "app", "target": "discord.exe", "app_path": "C:\\Apps\\Discord\\discord.exe", "picked": True,
                    "rules": [PERMANENT], "group_id": gid})
    assert (got["result"], got["notice"]) == ("added", "Discord added to Fun")
    assert "permanent" in rules_of(env, "Discord") and items(env)["Discord"]["id"] in members_of(env, gid)


def test_an_item_on_the_list_is_put_in_the_group_then_said_to_be_in_it(env):
    gid = fun(env)
    reddit = env.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    got = new(env, {"kind": "site", "target": "reddit.com", "rules": [], "group_id": gid})
    assert (got["result"], got["notice"]) == ("grouped", "Reddit added to Fun")
    assert reddit in members_of(env, gid) and "permanent" in rules_of(env, "Reddit")
    again = new(env, {"kind": "site", "target": "reddit.com", "rules": [], "group_id": gid})
    assert (again["result"], again["notice"]) == ("grouped", "Reddit is already in Fun")


def test_blockers_merged_into_an_item_on_the_list_and_it_goes_into_the_group(env):
    gid = fun(env)
    reddit = env.db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    got = new(env, {"kind": "site", "target": "reddit.com", "rules": [limit()], "group_id": gid})
    assert got["result"] == "merged" and got["notice"].endswith(". Group: Fun")
    assert {"permanent", "time_limit"} <= set(rules_of(env, "Reddit")) and reddit in members_of(env, gid)


def test_no_blocker_and_no_group_is_still_a_mistake(env):
    got = new(env, {"kind": "site", "target": "example.org", "rules": []})
    assert got["result"] == "invalid" and got["errors"][0]["message"] == "Tick at least one blocker."
    assert "Example" not in items(env)


def test_a_group_that_is_gone_or_a_bad_id_is_a_mistake(env):
    for bad, message in ((9999, "That group was removed. Choose another group."), ("1", "The group id is not a whole number."),
                         (1.5, "The group id is not a whole number."), (True, "The group id is not a whole number.")):
        got = new(env, {"kind": "site", "target": "example.org", "rules": [PERMANENT], "group_id": bad})
        assert got["result"] == "invalid"
        assert got["errors"] == [{"rule_type": None, "field": "group", "message": message}]
    assert "Example" not in items(env)


def test_putting_a_new_item_in_a_group_needs_no_challenge_while_locked(env):
    gid = fun(env)
    lock(env)
    got = new(env, {"kind": "site", "target": "example.org", "rules": [], "group_id": gid})
    assert "needs_challenge" not in got and got["notice"] == "Example added to Fun"
    assert items(env)["Example"]["id"] in members_of(env, gid)


def test_without_auto_save_the_item_and_its_group_place_wait_for_save(env):
    gid = fun(env)
    autosave(env, False)
    got = new(env, {"kind": "site", "target": "example.org", "rules": [], "group_id": gid})
    assert got["notice"] == "Example added to Fun" and "Example" not in items(env)
    data(call(env, "draft_save"))
    assert items(env)["Example"]["id"] in members_of(env, gid)
