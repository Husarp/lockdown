"""Blocking > Groups: Copy rules from in the group editor (js/pages/blocking/groups.js, group_copy.js copiedRules) in
Chrome against the real Python Api on a temporary database (see harness.py).

Checked here: the button lists only the other groups and is hidden without any, a picked group fills the editor's
blockers and ways with the same name and members, nothing is saved before Done, a started temporary block is left out,
and Esc closes the menu and restores the focus."""
from datetime import timedelta

from test_page_blocking_groups import catalog, group, members, open_fun, open_groups, reload_draft, wait_for  # noqa: F401


def menu_texts(page):
    """The heading and the entries of the open menu, top to bottom."""
    return page.eval_on_selector_all("#menu .lbl, #menu button[role=menuitem]", "els => els.map(e => e.textContent)")


def ticked_ways(page):
    return sorted(page.eval_on_selector_all(".ge-wcols input[data-way]:checked", "els => els.map(e => e.dataset.way)"))


def open_work(shell, page, harness, extra_rules=()):
    """Fun closes apps with their background processes and has a time limit; Work, a second group, is permanent."""
    fun = group(harness)
    harness.db.update_group(fun["id"], fun["name"], fun["rules"] + list(extra_rules), fun["members"], False,
                            {"app_block": "close,background", "site_block": "dns", "member_blocks": {}})
    harness.db.add_group("Work", [{"rule_type": "permanent"}])
    reload_draft(harness)
    open_groups(shell, page)
    page.click('.gp-card[data-id]:has(.gp-name:text-is("Work"))')
    page.wait_for_selector('[data-k="g-editor"]:not([hidden]) [data-k="g-name"]')
    assert page.input_value('[data-k="g-name"]') == "Work"


def copy_from(page, name):
    page.click('[data-k="g-copy"]')
    page.wait_for_selector("#menu:not([hidden])")
    page.locator("#menu").get_by_role("menuitem", name=name, exact=True).click()
    wait_for(page, "document.querySelector('.ge .rail-row[data-t=time_limit]').classList.contains('on')")


def test_copy_rules_from_fills_the_blockers_and_ways_and_keeps_the_name_and_members(shell, page, harness):
    open_work(shell, page, harness)
    before = ticked_ways(page)
    assert page.locator(".ge .rail-row.on").count() == 1 and page.locator('.ge .rail-row.on[data-t="permanent"]').count() == 1
    btn = page.locator('[data-k="g-copy"]')
    assert btn.is_visible() and btn.inner_text() == "Copy rules from" and btn.get_attribute("aria-expanded") == "false"
    btn.click()
    page.wait_for_selector("#menu:not([hidden])")
    assert menu_texts(page) == ["Copy rules from", "Fun"] and btn.get_attribute("aria-expanded") == "true"
    page.locator("#menu").get_by_role("menuitem", name="Fun", exact=True).click()
    wait_for(page, "document.querySelector('.ge .rail-row[data-t=time_limit]').classList.contains('on')")
    assert page.locator(".ge .rail-row.on").count() == 1 and "1h30" in page.inner_text('.ge .rail-row[data-t="time_limit"] .sum')
    assert ticked_ways(page) == ["background", "close", "dns"] != before
    assert page.input_value('[data-k="g-name"]') == "Work" and members(page) == []
    assert page.inner_text("#toast span") == "Rules copied from Fun."
    assert btn.get_attribute("aria-expanded") == "false"
    assert [r["rule_type"] for r in group(harness, "Work")["rules"]] == ["permanent"]           # nothing is saved before Done
    page.click('.ge-top button:has-text("Done")')
    page.wait_for_selector('[data-k="g-editor"]', state="hidden", timeout=8000)
    work = group(harness, "Work")
    assert [(r["rule_type"], r["daily_limit_min"]) for r in work["rules"]] == [("time_limit", 90)]
    assert (work["app_block"], work["site_block"], work["members"]) == ("close,background", "dns", {})


def test_copy_rules_from_leaves_out_a_running_temporary_block(shell, page, harness):
    until = (harness.now + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    open_work(shell, page, harness, [{"rule_type": "temporary", "temp_until": until}])
    copy_from(page, "Fun")
    assert page.locator(".ge .rail-row.on").count() == 1 and page.locator('.ge .rail-row.on[data-t="temporary"]').count() == 0
    assert page.inner_text("#toast span") == "Rules copied from Fun. Temporary blocks that already started aren't copied."


def test_copy_rules_from_is_hidden_without_another_group_and_a_new_group_lists_them_all(shell, page, harness):
    open_fun(shell, page)
    assert page.is_hidden('[data-k="g-copy"]')
    page.click('.ge-top button:has-text("Cancel")')
    page.click('[data-k="g-new"]')
    page.wait_for_selector('[data-k="g-editor"]:not([hidden]) [data-k="g-name"]')
    page.click('[data-k="g-copy"]')
    page.wait_for_selector("#menu:not([hidden])")
    assert menu_texts(page) == ["Copy rules from", "Fun"]
    page.keyboard.press("Escape")
    page.wait_for_selector("#menu", state="hidden")
    assert page.get_attribute('[data-k="g-copy"]', "aria-expanded") == "false"
    assert page.evaluate("document.activeElement.dataset.k") == "g-copy"
