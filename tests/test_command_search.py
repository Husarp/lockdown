"""Tests for webapi/command_search.py (search_index): the items, groups and modes the Ctrl+K search finds by name.
Reason: the search shows the result of this read, unsaved draft edits included.
Defines: test functions and their fixture only."""
from datetime import datetime

import pytest

import modes
import webapi
from webapi import core
from webapi import draft as drafts

NOW = datetime(2026, 10, 11, 15, 42, 17)
PERMANENT = [{"rule_type": "permanent"}]


@pytest.fixture
def env(tmp_path):
    ctx = webapi.make_context(tmp_path / "t.db", clock=lambda db=None: NOW)
    ctx.api = core.build_api(ctx)
    ctx.publish = lambda event, payload=None, key=None: None
    db = ctx.db
    db.set_setting("ui.autosave", "1")
    ctx.ids = {
        "Reddit": db.add_item("Reddit", ["reddit.com", "old.reddit.com", "redd.it"], "site", "manual", PERMANENT),
        "discord": db.add_item("discord", ["discord.exe"], "app", "manual", PERMANENT),
        "Member": db.add_item("Member", ["member.example"], "site", "manual", []),
    }
    ctx.ids["Fun"] = db.add_group("Fun", PERMANENT, {ctx.ids["Member"]: {}})
    return ctx


def index(ctx):
    reply = ctx.api.search_index()
    assert reply["ok"], reply
    return reply["data"]


def test_items_by_name_with_type_sub_line_and_icon(env):
    got = index(env)
    assert [i["name"] for i in got["items"]] == ["discord", "Member", "Reddit"]
    reddit = next(i for i in got["items"] if i["name"] == "Reddit")
    assert reddit == {"id": env.ids["Reddit"], "name": "Reddit", "type": "site", "sub": "reddit.com · old.reddit.com",
                      "icon": {"k": "site", "n": "reddit.com"}, "disabled": False}
    discord = next(i for i in got["items"] if i["name"] == "discord")
    assert discord["sub"] == "discord.exe" and discord["icon"] == {"k": "app", "n": "discord.exe"}


def test_groups_carry_their_member_count(env):
    got = index(env)["groups"]
    assert [{k: v for k, v in g.items() if k != "look"} for g in got] == [{"id": env.ids["Fun"], "name": "Fun", "count": 1, "disabled": False}]
    assert set(got[0]["look"]) == {"icon", "color"} and all(isinstance(v, str) and v for v in got[0]["look"].values())


def test_modes_are_every_mode_by_id_and_name(env):
    assert index(env)["modes"] == [{"id": m["id"], "name": m["name"]} for m in modes.load(env.db)]
    assert index(env)["modes"]


def test_a_paused_item_and_group_say_so(env):
    assert env.api.draft_set_disabled(env.ids["Reddit"], True)["ok"]
    assert env.api.draft_set_group_disabled(env.ids["Fun"], True)["ok"]
    got = index(env)
    assert next(i for i in got["items"] if i["name"] == "Reddit")["disabled"] is True
    assert got["groups"][0]["disabled"] is True


def test_an_unsaved_new_item_is_found_too(env):
    env.db.set_setting("ui.autosave", "0")
    d = drafts.draft_of(env)
    with drafts.lock:
        d.reload()
        d.add_item("Unsaved", ["unsaved.example"], "manual")
    names = [i["name"] for i in index(env)["items"]]
    assert "Unsaved" in names
    assert "Unsaved" not in [i["display_name"] for i in env.db.list_items()]


def test_a_category_item_is_labeled_category(env):
    cat = env.db.add_item("Gambling", ["gambling"], "category", "manual", PERMANENT)
    got = next(i for i in index(env)["items"] if i["id"] == cat)
    assert got["sub"] == "Category" and got["type"] == "category"
