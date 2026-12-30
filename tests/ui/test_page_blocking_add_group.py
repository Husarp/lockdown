"""Blocking > Add: the Group field (js/pages/blocking/add_group.js) in Chrome against the real Python Api on a
temporary database (see harness.py).
Reason: the Add tab can add a new app or site to a group directly.
Defines: test functions only."""
from test_page_blocking_add import NOTICE, env, go, items, on_overview, open_add, pick_suggestion, submit, tick  # noqa: F401

GROUP = '[data-k="ad-group"]'


def choose_group(page, name):
    """Open the Group menu and pick `name`. The button is scrolled into view first with a pause after the scroll: a
    late scroll event would close the open menu (see test_page_blocking_groups.open_add_menu)."""
    page.locator(GROUP).scroll_into_view_if_needed()
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 100))))")
    page.click(GROUP)
    page.wait_for_selector(f"#menu button:has-text('{name}')", state="visible", timeout=5000)
    page.click(f"#menu button:has-text('{name}')")


def fun(harness):
    return next(g for g in harness.db.list_groups() if g["name"] == "Fun")


def test_the_group_menu_lists_no_group_and_every_group(shell, page, env):
    open_add(shell, page)
    assert page.inner_text(GROUP) == "No group"
    page.locator(GROUP).scroll_into_view_if_needed()
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 100))))")
    page.click(GROUP)
    page.wait_for_selector("#menu button:has-text('No group')", state="visible", timeout=5000)
    names = page.eval_on_selector_all("#menu button[role=menuitem]", "els => els.map(e => e.textContent)")
    assert names[0] == "No group" and names[1:] == sorted((g["name"] for g in env.db.list_groups()), key=str.lower)


def test_a_picked_site_goes_into_the_group_with_no_blocker_of_its_own(shell, page, env):
    open_add(shell, page)
    pick_suggestion(page, "face", "Facebook")
    choose_group(page, "Fun")
    assert page.inner_text(GROUP) == "Fun"
    submit(page)
    on_overview(page)
    assert page.inner_text(NOTICE) == "✓ Facebook added to Fun"
    facebook = items(env)["Facebook"]
    assert facebook["rules"] == [] and facebook["id"] in fun(env)["members"]
    page.click('[data-tab="add"]')                                     # a fresh form: no group picked
    assert page.inner_text(GROUP) == "No group"


def test_its_own_blocker_and_the_group_together(shell, page, env):
    open_add(shell, page)
    pick_suggestion(page, "insta", "Instagram")
    tick(page, "permanent")
    choose_group(page, "Fun")
    submit(page)
    on_overview(page)
    assert page.inner_text(NOTICE) == "✓ Instagram added to Fun"
    instagram = items(env)["Instagram"]
    assert [r["rule_type"] for r in instagram["rules"]] == ["permanent"] and instagram["id"] in fun(env)["members"]


def test_the_group_field_is_hidden_while_editing_and_back_on_a_fresh_form(shell, page, env):
    open_add(shell, page)
    go(page, "{ tab: 'add', edit: %d }" % items(env)["Reddit"]["id"])
    page.wait_for_selector('[data-k="ad-title"]:has-text("Edit")')
    assert not page.is_visible(GROUP)
    page.click('[data-k="ad-cancel"]')
    on_overview(page)
    page.click('[data-tab="add"]')
    page.wait_for_selector(GROUP, state="visible")
    assert page.inner_text(GROUP) == "No group"
