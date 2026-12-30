"""Categories of the built-in site list (site_categories.py): typing a category name finds the category and every site in
it, one category item blocks all its sites (by its own rules, a group's or a mode's) the way a site is blocked, and the time
spent on its sites counts toward it."""
from datetime import datetime

import pytest

import block_method
import modes
import site_categories as sc
from db import Database
from importer import popular
from monitor.usage import items_in_use, used_categories
from test_rebuild_add_edit import NOW, PERMANENT, call, data, env, items, new  # noqa: F401

NEWS = "list:news"


def news_hosts():
    return {d for s in popular.load_sites() if s.get("category") == "News" for d in s["domains"]}


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "config.db")
    yield d
    d.close()


def test_every_category_of_the_list_has_a_key_with_no_spaces_and_its_sites():
    cats = sc.all_categories()
    assert len(cats) == len({s["category"] for s in popular.load_sites() if s.get("category")})
    assert sum(c["count"] for c in cats) == sum(1 for s in popular.load_sites() if s.get("category"))
    assert all(sc.is_list(c["key"]) and " " not in c["key"] for c in cats)
    assert sc.key_of("Video & streaming") == "list:video-streaming"
    assert sc.find(NEWS) == {"kind": "category", "key": NEWS, "name": "News", "count": len(sc.members(NEWS))}
    assert sc.find("list:nope") is None and sc.find(None) is None and sc.count_text("list:nope") == "0 sites"


def test_a_category_row_needs_two_letters_and_every_word_typed():
    assert [c["key"] for c in sc.matching("news")] == [NEWS]
    assert [c["key"] for c in sc.matching("NEW")] == [NEWS]
    assert [c["key"] for c in sc.matching("work prod")] == ["list:work-productivity"]
    assert [c["key"] for c in sc.matching("strea")] == ["list:video-streaming"]
    assert sc.matching("n") == [] and sc.matching("") == [] and sc.matching("zzqq") == []


def test_its_members_are_made_up_site_items_with_the_categorys_way():
    members = sc.members(NEWS, "dns,back")
    assert members and all(m["id"] is None and m["item_type"] == "site" and m["block_type"] == "dns,back" for m in members)
    assert {h for m in members for h in m["target"].split()} == news_hosts()
    assert sc.members("list:nope") == []


def test_a_host_or_a_subdomain_of_one_has_its_category():
    host = sorted(news_hosts())[0]
    assert sc.key_of_host(host) == NEWS and sc.key_of_host("a.b." + host) == NEWS
    assert sc.key_of_host("example.invalid") is None and sc.key_of_host(None) is None


def test_a_list_category_is_blocked_the_way_a_site_is_and_a_screen_time_one_like_an_app():
    assert block_method.kind({"item_type": "category", "target": NEWS}) == "site"
    assert block_method.kind({"item_type": "category", "target": "distracting"}) == "app"


def test_a_category_item_blocks_every_site_in_it(db):
    db.add_item("News", [NEWS], "category", "category", [{"rule_type": "permanent"}], block_type="dns")
    assert news_hosts() <= set(db.blocked_hostnames(NOW))


def test_a_group_holding_a_category_blocks_its_sites_the_groups_way(db):
    cat = db.add_item("News", [NEWS], "category", "category", [], block_type="dns")
    db.add_group("Calm", [{"rule_type": "permanent"}], {cat: {}}, {"app_block": "close", "site_block": "dns,back",
                                                                   "member_blocks": {}})
    blocked = db.active_blocks(NOW)
    host = sorted(news_hosts())[0]
    assert news_hosts() <= set(blocked) and "back" in blocked[host]["item"]["block_type"]


def test_a_mode_that_reaches_a_category_through_a_group_blocks_its_sites(db):
    cat = db.add_item("News", [NEWS], "category", "category", [], block_type="dns")
    gid = db.add_group("Calm", [], {cat: {}}, {"app_block": "close", "site_block": "dns", "member_blocks": {}})
    mode = {"categories": [], "items": [], "groups": [gid], "extra": []}
    targets = modes.targets(mode, db.list_items(), db.list_groups(), db.categories())
    assert news_hosts() <= {h for t in targets if t["item_type"] == "site" for h in t["target"].split()}
    extra = {"categories": [], "items": [], "groups": [], "extra": [{"kind": "category", "name": "News", "targets": [NEWS],
                                                                   "block_type": "dns"}]}
    assert news_hosts() <= {h for t in modes.targets(extra, [], [], {}) for h in t["target"].split()}


def test_time_on_a_site_of_the_category_counts_toward_the_category(db):
    host = sorted(news_hosts())[0]
    assert NEWS in used_categories(None, f"https://{host}/world", False, [], {})
    db.add_item("News", [NEWS], "category", "category", [{"rule_type": "permanent"}], block_type="dns")
    used = items_in_use(None, f"https://{host}/world", False, db.list_items(), {})
    assert [i["target"] for i in used] == [NEWS]
    assert items_in_use(None, "https://example.invalid/", False, db.list_items(), {}) == []


def test_typing_a_category_name_shows_the_category_first_then_every_site_in_it(env):
    got = data(call(env, "suggest_counted", "news", "all", "dropdown"))
    assert got["rows"][0] == {"kind": "category", "key": NEWS, "name": "News", "count": len(sc.members(NEWS))}
    shown = {h for r in got["rows"] if r["kind"] == "site" for h in r["hosts"]}
    assert news_hosts() <= shown
    sites_only = data(call(env, "suggest_counted", "news", "sites", "dropdown"))
    assert all(r["kind"] == "site" for r in sites_only["rows"])


def test_a_picked_category_is_added_with_site_ways_and_blocks_its_sites(env):
    got = new(env, {"kind": "category", "target": NEWS, "name": "", "ways": ["dns", "back"], "rules": [PERMANENT]})
    item = items(env)["News"]
    assert got["result"] == "added" and (item["item_type"], item["target"]) == ("category", NEWS)
    assert set(item["block_type"].split(",")) == {"dns", "back"}
    view = data(call(env, "item_get", item["id"]))
    assert view["kind"] == "category" and set(view["ways"]) == {"dns", "back"}
    assert news_hosts() <= set(env.db.blocked_hostnames(NOW))


def test_a_mode_can_also_block_a_category_of_the_site_list_with_site_ways(env):
    extra = data(call(env, "mode_extra_check", {"kind": "category", "text": NEWS, "ways": ["dns", "back"]}))
    assert (extra["kind"], extra["name"], extra["targets"]) == ("category", "News", [NEWS])
    assert set(extra["block_type"].split(",")) == {"dns", "back"}
    both = call(env, "mode_extra_check", {"kind": "category", "text": NEWS, "ways": ["close", "back"]})
    assert "do the same thing" in str(both)


def test_a_category_the_list_does_not_have_is_refused(env):
    reply = call(env, "draft_submit_item", {"mode": "new", "kind": "category", "target": "list:nope", "name": "",
                                            "rules": [PERMANENT]})
    assert "doesn't exist" in str(reply)
