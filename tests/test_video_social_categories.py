"""Video and Social: 2 built-in kinds of Distracting. Blocks on Distracting also block both (modes, a blocker on the
category, a category limit), the starter list fills them only where no block changes, and your own choices are not
changed."""
from db import Database
from importer import distracting
import modes
from quota_accounting import category_contributors
from webapi import categories
from webapi.modes import loosenings


def _db(tmp_path) -> Database:
    return Database(tmp_path / "t.db")


def site(id_, target, **over):
    return {"id": id_, "display_name": target, "target": target, "item_type": "site", "block_type": None,
            "app_path": None, "notify": None, "disabled": False, "rules": [], **over}


# ---------------------------------------------------------------- the coverage of Distracting

def test_distracting_covers_video_and_social_and_nothing_else_widens():
    assert modes.category_keys({"distracting"}) == {"distracting", "video", "social"}
    assert modes.category_keys({"video"}) == {"video"}
    assert modes.category_keys({"neutral"}) == {"neutral", "unassigned"}
    assert modes.category_keys({"games"}) == {"games"}


def test_a_kind_of_distracting_wins_over_the_rest_on_a_site_item():
    saved = {("site", "youtube.com"): "video", ("site", "music.youtube.com"): "neutral"}
    assert modes.item_category(site(1, "youtube.com music.youtube.com"), saved) == "video"
    assert modes.item_category(site(1, "music.youtube.com youtube.com"), saved) == "video"     # (not the first match)
    assert modes.item_category(site(1, "youtube.com"), {("site", "youtube.com"): "social",
                                                        ("site", "x.com"): "distracting"}) == "social"
    assert modes.item_category(site(1, "youtube.com x.com"), {("site", "youtube.com"): "video",
                                                              ("site", "x.com"): "distracting"}) == "distracting"


def test_a_mode_that_blocks_distracting_blocks_video_and_social_sites():
    items = [site(1, "reddit.com"), site(2, "example.org")]
    saved = {("site", "reddit.com"): "social", ("site", "twitch.tv"): "video", ("site", "example.org"): "productive"}
    mode = {"categories": ["distracting"], "items": [], "groups": [], "extra": []}
    blocked = {t["target"] for t in modes.targets(mode, items, [], saved)}
    assert blocked == {"reddit.com", "twitch.tv"}
    only_video = {t["target"] for t in modes.targets({**mode, "categories": ["video"]}, items, [], saved)}
    assert only_video == {"twitch.tv"}


def test_a_distracting_category_limit_counts_video_and_social_time():
    limit = {"id": 9, "item_type": "category", "target": "distracting", "rules": []}
    got = list(category_contributors([limit], {("video", 3), ("social", 4), ("productive", 5)}))
    assert sorted(c.source for c in got) == [3, 4]


def test_moving_a_site_from_distracting_to_video_keeps_every_block():
    items = [site(1, "netflix.com")]
    mode_list = [{"categories": ["distracting"], "extra": []}]
    before = {("site", "netflix.com"): "distracting"}
    assert modes.keeps_protection(items, mode_list, before, {("site", "netflix.com"): "video"})
    assert not modes.keeps_protection([], [{"categories": ["neutral"], "extra": []}],
                                      {("site", "a.com"): "neutral"}, {("site", "a.com"): "video"})


def test_trading_video_for_distracting_in_a_held_mode_is_not_a_loosening():
    old, new = {"categories": ["video"]}, {"categories": ["distracting"]}
    assert loosenings(old, new, True) == []
    assert loosenings(new, old, True) == ["make it block less (remove or weaken a category, site, app or group block)"]


# ---------------------------------------------------------------- the starter list

def test_a_new_install_files_the_lists_video_and_social_sites_and_leaves_the_rest(tmp_path):
    db = _db(tmp_path)
    distracting.seed(db)
    saved = db.categories()
    assert saved[("site", "twitch.tv")] == "video" and saved[("site", "netflix.com")] == "video"
    assert saved[("site", "tiktok.com")] == "social" and saved[("site", "9gag.com")] == "social"
    assert saved[("site", "store.steampowered.com")] == "distracting"           # (a store, not video)
    assert ("site", "youtube.com") not in saved and ("site", "reddit.com") not in saved   # nothing blocks them: no mode starts to
    assert distracting.seed(db) == 0


def test_a_site_on_your_blocklist_gets_its_kind_unless_you_chose_one(tmp_path):
    db = _db(tmp_path)
    db.add_item("YouTube", ["youtube.com", "googlevideo.com"], "site")
    db.add_item("Reddit", ["reddit.com"], "site")
    db.add_item("Old", ["vimeo.com"], "site")
    db.write("UPDATE blocked_items SET disabled = 1 WHERE display_name = 'Old'")
    db.set_category("site", "reddit.com", "productive")                         # your own choice
    distracting.seed(db)
    saved = db.categories()
    assert saved[("site", "youtube.com")] == "video" and saved[("site", "m.youtube.com")] == "video"   # (under youtube.com)
    assert saved[("site", "googlevideo.com")] == "video"
    assert saved[("site", "reddit.com")] == "productive"
    assert ("site", "vimeo.com") not in saved                                    # (a blocker that is off blocks nothing)
    assert ("site", "facebook.com") not in saved


def test_an_upgrade_moves_only_what_the_list_made_distracting_and_only_once(tmp_path):
    db = _db(tmp_path)
    db.set_setting(distracting.VERSION_KEY, "2")                                 # as an older version left it
    db.set_category("site", "twitch.tv", "distracting")                          # the list put it there
    db.set_category("site", "youtube.com", "distracting")                        # you did: the list never had YouTube
    db.set_category("app", "cs2.exe", "distracting")                             # a game you moved back after version 2
    distracting.seed(db)
    saved = db.categories()
    assert saved[("site", "twitch.tv")] == "video"
    assert saved[("site", "youtube.com")] == "distracting"
    assert saved[("app", "cs2.exe")] == "distracting"
    db.set_category("site", "twitch.tv", "distracting")                          # you put it back after the upgrade
    distracting.seed(db)
    assert db.categories()[("site", "twitch.tv")] == "distracting"


def test_the_starter_list_never_brings_an_item_into_distracting(tmp_path):
    db = _db(tmp_path)
    db.add_item("YouTube Music", ["music.youtube.com", "youtube.com"], "site")
    db.set_category("site", "music.youtube.com", "neutral")                     # its main hostname: your choice
    distracting.seed(db)
    assert ("site", "youtube.com") not in db.categories()                       # (Video would have priority on the item)
    assert modes.item_category(db.list_items()[0], db.categories()) == "neutral"


def test_the_starter_list_never_takes_a_site_out_of_what_a_mode_blocks(tmp_path):
    db = _db(tmp_path)
    db.add_item("YouTube", ["youtube.com"], "site")
    db.set_setting(modes.LIST_KEY, '[{"id": "calm", "name": "Calm", "categories": ["unassigned"], "items": [], "groups": [], '
                                   '"extra": [], "mute": false, "pomodoro": null, "schedule": null}]')
    before = {t["target"] for m in modes.load(db) for t in modes.targets(m, db.list_items(), [], db.categories())}
    distracting.seed(db)
    after = {t["target"] for m in modes.load(db) for t in modes.targets(m, db.list_items(), [], db.categories())}
    assert before <= after


# ---------------------------------------------------------------- the list, its colors

def test_the_built_ins_list_video_and_social_inside_distracting(tmp_path):
    db = _db(tmp_path)
    cats = categories.load(db)
    assert [c["key"] for c in cats] == ["productive", "neutral", "games", "video", "social", "distracting", "unassigned"]
    assert {c["key"]: c.get("within") for c in cats if c.get("within")} == {"video": "distracting", "social": "distracting"}
    by = {c["key"]: c for c in cats}
    assert (by["video"]["color_light"], by["video"]["color"]) == ("#6D28D9", "#7453FE")
    assert (by["social"]["color_light"], by["social"]["color"]) == ("#E248EE", "#E833AD")
    assert categories.css_color(by["video"]) == "var(--cat-video)" and categories.css_color(by["social"]) == "var(--cat-social)"


def test_a_video_category_of_your_own_from_before_becomes_the_built_in_one_and_keeps_its_color(tmp_path):
    import json
    db = _db(tmp_path)
    db.set_setting(categories.KEY, json.dumps({"custom": [{"key": "video", "name": "Videos", "color": "#123456"}]}))
    cats = categories.load(db)
    assert [c["name"] for c in cats].count("Video") == 1 and "Videos" not in [c["name"] for c in cats]
    video = next(c for c in cats if c["key"] == "video")
    assert video["color"] == video["color_light"] == "#123456"
    assert categories.css_color(video) == "#123456"
