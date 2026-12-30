"""Blocking > Groups: Enter in the member search (js/pages/blocking/member_enter.js) in Chrome against the real Python
Api on a temporary database (see harness.py).
Reason: Enter adds the typed website address or the top match and clears the box, and members can be added with the
keyboard alone.
Defines: test functions only."""
from test_page_blocking_groups import LIST, catalog, group, members, notice, open_fun, wait_for  # noqa: F401

ZZAPP = {"name": "Zzapp", "exe": "zzapp.exe", "path": r"C:\Zz\zzapp.exe", "running": False, "steam": False}
SEARCH = '[data-k="g-search"]'


def found(page, name):
    wait_for(page, f"[...document.querySelectorAll('{LIST} .name b')].some(b => b.textContent === '{name}')")


def box_is_empty_and_focused(page):
    return page.evaluate(f"(() => {{ const b = document.querySelector('{SEARCH}'); return b.value === '' && document.activeElement === b; }})()")


def test_enter_adds_the_top_match_then_the_typed_address_and_clears_the_box_each_time(shell, page, harness):
    harness.ctx.catalog.apps.append(ZZAPP)
    open_fun(shell, page)
    page.fill(SEARCH, "zzapp")
    found(page, "Zzapp")
    page.press(SEARCH, "Enter")                                               # the top match: the Zzapp app
    wait_for(page, "document.querySelector('[data-k=\"g-mcount\"]').textContent === '4 members'")
    assert box_is_empty_and_focused(page)
    wait_for(page, f"document.querySelectorAll('{LIST}').length === 4")
    assert members(page) == ["Reddit", "Twitch", "YouTube", "Zzapp"]
    page.keyboard.type("example.org")                                         # (still focused for more typing)
    found(page, "example.org")
    page.keyboard.press("Enter")                                              # a typed address is added as a website
    wait_for(page, "document.querySelector('[data-k=\"g-mcount\"]').textContent === '5 members'")
    assert box_is_empty_and_focused(page)
    page.click('.ge-top button:has-text("Done")')
    page.wait_for_selector('[data-k="g-editor"]', state="hidden", timeout=8000)
    assert notice(page) == "Group Fun saved"
    items = {i["target"]: i for i in harness.db.list_items()}
    assert items["zzapp.exe"]["item_type"] == "app" and items["zzapp.exe"]["app_path"] == ZZAPP["path"]
    assert items["example.org"]["item_type"] == "site"
    assert {items["zzapp.exe"]["id"], items["example.org"]["id"]} <= set(group(harness)["members"])


def test_enter_on_a_match_already_in_the_group_says_so_and_keeps_the_text(shell, page, harness):
    open_fun(shell, page)
    page.fill(SEARCH, "reddit")
    found(page, "Reddit")
    page.press(SEARCH, "Enter")
    wait_for(page, "document.getElementById('toast').textContent.includes('Reddit is already in this group')")
    assert page.inner_text('[data-k="g-mcount"]') == "3 members"
    assert page.input_value(SEARCH) == "reddit"


def test_enter_pressed_before_the_search_answers_searches_first(shell, page, harness):
    harness.ctx.catalog.apps.append(ZZAPP)
    open_fun(shell, page)
    page.fill(SEARCH, "zzapp")
    page.press(SEARCH, "Enter")                                               # (within the 120 ms the box waits before searching)
    wait_for(page, "document.querySelector('[data-k=\"g-mcount\"]').textContent === '4 members'")
    assert box_is_empty_and_focused(page)
    assert "Zzapp" in members(page)


def test_enter_with_nothing_matching_adds_nothing(shell, page, harness):
    open_fun(shell, page)
    page.fill(SEARCH, "zzzz nothing")
    page.wait_for_selector('[data-k="g-mnone"]:not([hidden])')
    page.press(SEARCH, "Enter")
    page.evaluate("() => new Promise((r) => setTimeout(r, 250))")
    assert page.inner_text('[data-k="g-mcount"]') == "3 members"
    assert page.input_value(SEARCH) == "zzzz nothing"
