"""Blocking > Groups: a group card's menu (js/pages/blocking/group_menu.js, group_copy.js) in Chrome against the real
Python Api on a temporary database (see harness.py).

Checked here: the More button, a right-click, the Menu key and Shift+F10 open the menu, Edit opens the editor,
Duplicate and Duplicate rules only fill a new, unsaved group for Done, Block now, and Remove group with its
confirmation and the challenge while locked."""
from test_page_blocking_groups import (LIST, cancel_challenge, catalog, chip_of, dialog_closed, group, item_id,  # noqa: F401
                                       lock, member_row, members, notice, open_fun, open_groups, reload_draft, settle,
                                       type_challenge, wait_for)


# ================================================================ a card's menu: Edit, Duplicate, Block now, Remove group

CARD_MENU = ["Edit", "Duplicate", "Duplicate rules only", "Block now", "Remove group"]


def menu_items(page):
    """The entries of the open menu, top to bottom."""
    return page.eval_on_selector_all("#menu button[role=menuitem]", "els => els.map(e => e.textContent)")


def choose(page, label):
    page.locator("#menu").get_by_role("menuitem", name=label, exact=True).click()


def card_more(page, name="Fun"):
    return page.locator(f'.gp-card[data-id]:has(.gp-name:text-is("{name}")) [data-act="more"]')


def plain(g):
    """A group as saved, without row ids."""
    return {**{k: v for k, v in g.items() if k != "id"}, "rules": [{k: v for k, v in r.items() if k not in ("id", "group_id")} for r in g["rules"]]}


def test_a_cards_more_button_and_a_right_click_open_its_menu(shell, page, harness):
    open_groups(shell, page)
    more = card_more(page)
    assert (more.get_attribute("aria-label"), more.get_attribute("aria-haspopup"), more.get_attribute("aria-expanded")) == \
        ("More options", "menu", "false")
    assert more.locator("svg.ic").count() == 1 and more.inner_text() == ""            # (an icon, no text glyph)
    more.click()
    page.wait_for_selector("#menu:not([hidden])")
    assert menu_items(page) == CARD_MENU and more.get_attribute("aria-expanded") == "true"
    assert page.is_hidden('[data-k="g-editor"]')                                       # (the button opens only the menu)
    page.keyboard.press("Escape")
    page.wait_for_selector("#menu", state="hidden")
    assert more.get_attribute("aria-expanded") == "false" and page.evaluate("document.activeElement.dataset.act") == "more"
    # a right-click on the card opens the same menu at the pointer
    page.click(".gp-card[data-id] h3", button="right", position={"x": 4, "y": 4})
    page.wait_for_selector("#menu:not([hidden])")
    assert menu_items(page) == CARD_MENU and more.get_attribute("aria-expanded") == "true"
    spot, box = page.locator(".gp-card[data-id] h3").bounding_box(), page.locator("#menu").bounding_box()
    assert abs(box["x"] - (spot["x"] + 4)) <= 2 and abs(box["y"] - (spot["y"] + 4)) <= 2
    choose(page, "Edit")
    page.wait_for_selector('[data-k="g-editor"]:not([hidden]) [data-k="g-name"]')
    assert page.inner_text('[data-k="g-title"]') == "Edit group" and page.input_value('[data-k="g-name"]') == "Fun"
    assert more.get_attribute("aria-expanded") == "false"


def test_the_menu_key_and_shift_f10_open_a_focused_cards_menu_and_cancel_discards_a_copy(shell, page, harness):
    open_groups(shell, page)
    page.focus(".gp-card[data-id]")
    page.keyboard.press("Shift+F10")
    page.wait_for_selector("#menu:not([hidden])")
    assert menu_items(page) == CARD_MENU
    assert page.evaluate("document.activeElement.textContent") == "Edit"               # the first entry has the focus
    page.keyboard.press("Escape")
    page.wait_for_selector("#menu", state="hidden")
    assert page.evaluate("document.activeElement.classList.contains('gp-card')")       # the focus is back on the card
    page.keyboard.press("ContextMenu")
    page.wait_for_selector("#menu:not([hidden])")
    page.keyboard.press("ArrowDown")
    assert page.evaluate("document.activeElement.textContent") == "Duplicate"
    page.keyboard.press("Enter")
    page.wait_for_selector('[data-k="g-editor"]:not([hidden]) [data-k="g-name"]')
    assert page.input_value('[data-k="g-name"]') == "Fun copy"
    page.click('.ge-top button:has-text("Cancel")')
    assert page.is_hidden('[data-k="g-editor"]') and len(harness.db.list_groups()) == 1
    assert page.locator(".gp-card[data-id]").count() == 1


def test_duplicate_fills_a_new_unsaved_group_and_done_adds_a_second_group(shell, page, harness):
    g = group(harness)
    reddit = item_id(harness, "Reddit")
    harness.db.update_group(g["id"], g["name"], g["rules"],
                            {**g["members"], reddit: {"time_limit": {"rule_type": "time_limit", "daily_limit_min": 30}}}, False,
                            {"app_block": "close,background", "site_block": "dns", "member_blocks": {reddit: "close"}},
                            {"icon": "plane", "color": "violet"})
    reload_draft(harness)
    before = group(harness)
    open_groups(shell, page)
    card_more(page).click()
    choose(page, "Duplicate")
    page.wait_for_selector('[data-k="g-editor"]:not([hidden]) [data-k="g-name"]')
    wait_for(page, f"document.querySelectorAll('{LIST}').length === 3")
    assert page.inner_text('[data-k="g-title"]') == "New group" and page.input_value('[data-k="g-name"]') == "Fun copy"
    assert page.evaluate("(() => { const n = document.activeElement; return [n.dataset.k, n.value.slice(n.selectionStart, n.selectionEnd)]; })()") == \
        ["g-name", "Fun copy"]                                                         # (typing a new name replaces it)
    for label in ("Remove group", "Disable", "Block now"):
        assert page.is_hidden(f'.ge-top button:has-text("{label}")'), label
    assert page.get_attribute(".gp-card[data-id]", "aria-current") == "false"
    assert page.locator(".ge .rail-row.on").count() == 1 and "1h30" in page.inner_text('.ge .rail-row[data-t="time_limit"] .sum')
    ticked = page.eval_on_selector_all(".ge-wcols input[data-way]:checked", "els => els.map(e => e.dataset.way)")
    assert sorted(ticked) == ["background", "close", "dns"]
    assert chip_of(page, '[data-k="g-look"]') == ["plane", "violet"]
    assert members(page) == ["Reddit", "Twitch", "YouTube"]
    assert member_row(page, "Reddit").locator('[data-act="way"]').inner_text() == "Its own way: Close the tab"
    assert member_row(page, "Reddit").locator('[data-act="extras"]').inner_text() == "Extra limits · 1"
    assert len(harness.db.list_groups()) == 1                                          # nothing is saved before Done
    page.click('.ge-top button:has-text("Done")')
    page.wait_for_selector('.gp-card[data-id]:has-text("Fun copy")', timeout=8000)
    assert notice(page) == "Group Fun copy added"
    copy = group(harness, "Fun copy")
    assert copy["id"] != before["id"] and [r["daily_limit_min"] for r in copy["rules"]] == [90]
    assert sorted(copy["members"]) == sorted(before["members"])
    assert copy["members"][reddit]["time_limit"]["daily_limit_min"] == 30
    assert (copy["app_block"], copy["site_block"], copy["member_blocks"]) == ("close,background", "dns", {reddit: "close"})
    assert (copy["icon"], copy["color"]) == ("plane", "violet")
    assert plain(group(harness)) == plain(before)                                     # the original is unchanged
    assert page.locator(".gp-card[data-id]").count() == 2


def test_duplicate_rules_only_has_no_members_numbers_past_a_taken_name_and_leaves_out_a_running_block(shell, page, harness):
    from datetime import timedelta
    g = group(harness)
    until = (harness.now + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    harness.db.update_group(g["id"], g["name"], g["rules"] + [{"rule_type": "temporary", "temp_until": until}], g["members"])
    harness.db.add_group("Fun copy", [{"rule_type": "permanent"}])
    reload_draft(harness)
    before = group(harness)
    open_groups(shell, page)
    page.click('.gp-card[data-id]:has(.gp-name:text-is("Fun"))', button="right")
    choose(page, "Duplicate rules only")
    page.wait_for_selector('[data-k="g-editor"]:not([hidden]) [data-k="g-name"]')
    assert page.input_value('[data-k="g-name"]') == "Fun copy 2"
    assert members(page) == [] and page.inner_text('[data-k="g-mcount"]') == "0 members"
    assert "No members yet" in page.inner_text('[data-k="g-mnone"]')
    # a running temporary block isn't copied: its "Keep" applies only in the group it was saved in
    assert page.locator(".ge .rail-row.on").count() == 1 and page.locator('.ge .rail-row.on[data-t="time_limit"]').count() == 1
    assert page.inner_text("#toast span") == "Temporary blocks that already started aren't copied."
    page.click('.ge-top button:has-text("Done")')
    page.wait_for_selector('.gp-card[data-id]:has-text("Fun copy 2")', timeout=8000)
    copy = group(harness, "Fun copy 2")
    assert copy["members"] == {} and [r["rule_type"] for r in copy["rules"]] == ["time_limit"]
    assert plain(group(harness)) == plain(before)


def test_block_now_on_a_cards_menu_blocks_the_group_and_its_open_editor_shows_it(shell, page, harness):
    open_fun(shell, page)
    card_more(page).click()
    choose(page, "Block now")
    page.wait_for_selector("#dlg[open]")
    assert page.inner_text("#dlg .dlg-h h2") == "Block now · Fun"
    page.click('#dlg .dlg-f button:has-text("Block now")')
    dialog_closed(page)
    assert {r["rule_type"] for r in group(harness)["rules"]} == {"time_limit", "temporary"}
    assert page.locator('.ge .rail-row.on[data-t="temporary"]').count() == 1


def test_remove_on_a_cards_menu_asks_to_confirm_and_for_the_challenge_while_locked(shell, page, harness):
    lock(harness)
    open_fun(shell, page)
    card_more(page).click()
    choose(page, "Remove group")
    assert menu_items(page) == ["Confirm remove"] and card_more(page).get_attribute("aria-expanded") == "true"
    assert len(harness.db.list_groups()) == 1
    choose(page, "Confirm remove")
    page.wait_for_selector("dialog[open] .ch-phrase", timeout=5000)
    assert "Remove group Fun" in page.inner_text("dialog[open] .ch-changes")
    cancel_challenge(page)
    settle(page)
    assert len(harness.db.list_groups()) == 1 and page.is_visible('[data-k="g-editor"]')
    card_more(page).click()
    choose(page, "Remove group")
    choose(page, "Confirm remove")
    type_challenge(page)
    page.wait_for_selector('[data-k="g-none"]:not([hidden])', timeout=8000)
    assert notice(page) == "Group Fun removed" and harness.db.list_groups() == []
    assert page.is_hidden('[data-k="g-editor"]')                                       # (the open editor of that group closed)
