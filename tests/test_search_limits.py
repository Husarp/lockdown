"""Settings > Search (search_limits.py, webapi/settings.py set_search_limits): search lists show all matches by
default, a cap shortens the list and reports the number of matches left out, and saving a cap checks the value and
needs no challenge."""
import json

import pytest

import search_limits
from test_rebuild_add_edit import call, data, env, lock  # noqa: F401

NONE_SET = dict.fromkeys(search_limits.FIELDS, 0)


def caps(env):
    return data(call(env, "settings_get"))["search_limits"]


def test_every_cap_reads_as_0_until_set_and_a_damaged_value_reads_as_0():
    assert search_limits.parse(None) == search_limits.parse("") == NONE_SET
    assert search_limits.parse("not json") == search_limits.parse("[8]") == NONE_SET
    saved = {"suggest": 8, "list": -1, "member_items": "9", "member_sites": 100_001, "apps": True, "other": 5}
    assert search_limits.parse(json.dumps(saved)) == {**NONE_SET, "suggest": 8}


def test_cut_keeps_every_row_for_0_and_counts_what_a_cap_left_out():
    assert search_limits.cut([1, 2, 3], 0) == ([1, 2, 3], 0)
    assert search_limits.cut([1, 2, 3], 2) == ([1, 2], 1)
    assert search_limits.cut([1, 2], 5) == ([1, 2], 0)


def test_the_settings_page_gets_the_caps_and_the_card_rows_from_python(env):
    got = data(call(env, "settings_get"))
    assert got["search_limits"] == NONE_SET
    assert got["search_fields"] == search_limits.card()
    assert [r["field"] for r in got["search_fields"]] == list(search_limits.FIELDS)
    assert all(r["label"] == search_limits.LABELS[r["field"]] for r in got["search_fields"])


def test_a_cap_is_saved_with_no_challenge_and_a_field_left_out_keeps_its_cap(env):
    lock(env)
    assert data(call(env, "set_search_limits", {"suggest": 8}))["search_limits"] == {**NONE_SET, "suggest": 8}
    assert data(call(env, "set_search_limits", {"apps": 60}))["search_limits"] == {**NONE_SET, "suggest": 8, "apps": 60}
    assert json.loads(env.db.get_setting("search.limits")) == {**NONE_SET, "suggest": 8, "apps": 60}
    assert caps(env) == {**NONE_SET, "suggest": 8, "apps": 60}
    assert data(call(env, "set_search_limits", {"suggest": 0}))["search_limits"]["suggest"] == 0


@pytest.mark.parametrize("bad", [None, [], {}, {"other": 1}, {"suggest": -1}, {"suggest": 100_001}, {"suggest": "8"},
                                 {"suggest": 8.0}, {"suggest": True}, {"suggest": 8, "apps": -1}])
def test_a_bad_cap_is_refused_and_changes_nothing(env, bad):
    assert call(env, "set_search_limits", bad)["ok"] is False
    assert caps(env) == NONE_SET and env.db.get_setting("search.limits") is None


def test_a_refused_cap_names_its_list_and_the_numbers_it_takes(env):
    reply = call(env, "set_search_limits", {"apps": -1})
    assert "App browser must be a whole number from 0 to 100000." in json.dumps(reply)


def test_the_dropdown_and_the_pick_list_each_use_their_own_cap_and_say_how_many_it_left_out(env):
    every = data(call(env, "suggest_counted", "a", "all", "dropdown"))
    assert every["cap"] == 0 and every["more"] == 0 and len(every["rows"]) > 60
    assert data(call(env, "suggest_counted", "a", "all", "list")) == every
    data(call(env, "set_search_limits", {"suggest": 5, "list": 40}))
    drop = data(call(env, "suggest_counted", "a", "all", "dropdown"))
    assert drop == {"rows": every["rows"][:5], "more": len(every["rows"]) - 5, "cap": 5}
    pick = data(call(env, "suggest_counted", "a", "all", "list"))
    assert pick == {"rows": every["rows"][:40], "more": len(every["rows"]) - 40, "cap": 40}
    assert data(call(env, "suggest", "a")) == drop["rows"]                    # (plain suggest: the dropdown's cap)
    sites = data(call(env, "suggest_counted", "a", "sites", "dropdown"))
    assert len(sites["rows"]) == 5 and all(r["kind"] == "site" for r in sites["rows"])
    for place in ("sidebar", None, 5):
        assert call(env, "suggest_counted", "a", "all", place)["ok"] is False


def test_the_app_browser_shows_every_app_until_its_cap_is_set(env):
    every = data(call(env, "apps_list", "all", ""))
    assert len(every["apps"]) == every["total"] == 4
    data(call(env, "set_search_limits", {"apps": 2}))
    cut = data(call(env, "apps_list", "all", ""))
    assert cut["apps"] == every["apps"][:2] and cut["total"] == 4
