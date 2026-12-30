"""Blocking > Overview's batch actions (js/pages/blocking/batch.js) in Chrome against the real Python Api on a temporary
database (see harness.py): picking rows with their boxes, Ctrl / Shift + click and Select all, the bar in the list's
heading, and its Disable, Enable, Move to group and Remove, with 1 challenge for a locked batch.
Defines: test functions and their helpers only."""
import antibypass as ab

LIVE = "#bo-list > .vl-row:not([hidden])"


def open_page(shell, page):
    shell(route="blocking")
    page.wait_for_selector(".bo-row", timeout=8000)


def row(page, name):
    return page.locator(f'{LIVE}:has(.name b:text-is("{name}"))').first


def pick(page, name, key="Control"):
    row(page, name).locator(".name").click(modifiers=[key])


def picked_names(page):
    return sorted(page.eval_on_selector_all(f"{LIVE}.sel", "els => els.map(e => e.querySelector('.name b').textContent)"))


def bar(page):
    return page.locator(".bo-head .bo-batch")


def box(page, name):
    return row(page, name).locator(".bo-pick")


def saved(harness, name):
    return next((i for i in harness.db.list_items() if i["display_name"] == name), None)


def settle(page):
    page.evaluate("() => new Promise((r) => setTimeout(r, 300))")


def autosave(harness, on):
    harness.db.set_setting("ui.autosave", "1" if on else "0")


def test_ctrl_click_picks_rows_and_escape_drops_them(shell, page, harness):
    open_page(shell, page)
    assert bar(page).is_hidden()
    pick(page, "X")
    pick(page, "Steam")
    assert picked_names(page) == ["Steam", "X"]
    assert bar(page).locator('[data-b="count"]').inner_text() == "2 selected"
    pick(page, "X")                                                            # a second Ctrl + click unpicks
    assert picked_names(page) == ["Steam"]
    page.keyboard.press("Escape")
    assert picked_names(page) == [] and bar(page).is_hidden()


def test_shift_click_picks_the_range_and_a_plain_click_drops_the_picks(shell, page, harness):
    open_page(shell, page)
    order = page.eval_on_selector_all(LIVE, "els => els.sort((a, b) => a._i - b._i).map(e => e.querySelector('.name b').textContent)")
    first, last = order.index("X"), order.index("Steam")
    pick(page, "X")
    pick(page, "Steam", key="Shift")
    between = sorted(n for n in order[min(first, last):max(first, last) + 1])
    assert picked_names(page) == between
    row(page, "Discord").locator(".name").click()
    assert picked_names(page) == []


def test_a_rows_box_picks_it_and_shift_on_a_box_picks_the_range(shell, page, harness):
    open_page(shell, page)
    order = page.eval_on_selector_all(LIVE, "els => els.sort((a, b) => a._i - b._i).map(e => e.querySelector('.name b').textContent)")
    box(page, "X").click()
    assert picked_names(page) == ["X"] and box(page, "X").get_attribute("aria-checked") == "true"
    assert page.get_attribute('[data-k="all"]', "aria-checked") == "mixed"
    box(page, "Steam").click(modifiers=["Shift"])
    first, last = order.index("X"), order.index("Steam")
    assert picked_names(page) == sorted(order[min(first, last):max(first, last) + 1])
    box(page, "X").click()                                                     # a second click unpicks
    assert "X" not in picked_names(page)


def test_the_bar_takes_the_place_of_the_column_names_and_moves_no_row(shell, page, harness):
    open_page(shell, page)
    top = page.evaluate("document.getElementById('bo-list').getBoundingClientRect().top")
    assert page.locator(".bo-head .cap").first.is_visible() and bar(page).is_hidden()
    box(page, "X").click()
    assert bar(page).is_visible() and page.locator(".bo-head .cap").first.is_hidden()
    assert page.evaluate("document.getElementById('bo-list').getBoundingClientRect().top") == top
    page.keyboard.press("Escape")
    assert bar(page).is_hidden() and page.locator(".bo-head .cap").first.is_visible()


def test_select_all_picks_every_row_in_view_and_again_drops_them(shell, page, harness):
    open_page(shell, page)
    page.click('[data-k="all"]')
    count = int(bar(page).locator('[data-b="count"]').inner_text().split()[0])
    assert count == 4                                                          # the 3 loose items and the group Fun (closed)
    assert page.is_checked('[data-k="all"]')
    assert page.get_attribute('[data-k="all"]', "aria-keyshortcuts") == "Control+A"
    assert bar(page).locator('[data-b="clear"]').get_attribute("aria-keyshortcuts") == "Escape"
    page.click('[data-k="all"]')
    assert bar(page).is_hidden() and not page.is_checked('[data-k="all"]')


def test_disable_then_enable_from_the_bar(shell, page, harness):
    autosave(harness, True)
    open_page(shell, page)
    pick(page, "X")
    pick(page, "Steam")
    bar(page).locator('[data-b="disable"]').click()
    page.wait_for_function("document.querySelector('[data-k=\"notice\"]')?.textContent.includes('2 disabled')")
    assert saved(harness, "X")["disabled"] and saved(harness, "Steam")["disabled"]
    assert bar(page).is_hidden()
    pick(page, "X")
    pick(page, "Steam")
    bar(page).locator('[data-b="enable"]').click()
    page.wait_for_function("document.querySelector('[data-k=\"notice\"]')?.textContent.includes('2 enabled')")
    assert not saved(harness, "X")["disabled"] and not saved(harness, "Steam")["disabled"]


def test_remove_from_the_bar_needs_confirm(shell, page, harness):
    autosave(harness, True)
    open_page(shell, page)
    pick(page, "X")
    pick(page, "Discord")
    bar(page).locator('[data-b="remove"]').click()
    page.locator("#menu").get_by_role("menuitem", name="Confirm", exact=True).click()
    page.wait_for_function("document.querySelector('[data-k=\"notice\"]')?.textContent.includes('2 removed')")
    assert saved(harness, "X") is None and saved(harness, "Discord") is None and saved(harness, "Steam") is not None


def test_move_to_group_puts_the_items_into_it_and_is_off_with_a_group_picked(shell, page, harness):
    autosave(harness, True)
    open_page(shell, page)
    pick(page, "Fun")
    assert bar(page).locator('[data-b="move"]').is_disabled()
    pick(page, "Fun")
    pick(page, "X")
    pick(page, "Steam")
    bar(page).locator('[data-b="move"]').click()
    page.locator("#menu").get_by_role("menuitem", name="Fun", exact=True).click()
    page.wait_for_function("document.querySelector('[data-k=\"notice\"]')?.textContent.includes('2 moved to Fun')")
    fun = next(g for g in harness.db.list_groups() if g["name"] == "Fun")
    assert {saved(harness, "X")["id"], saved(harness, "Steam")["id"]} <= set(fun["members"])


def test_a_locked_batch_asks_1_challenge_naming_every_change_and_cancel_keeps_everything(shell, page, harness):
    autosave(harness, True)
    ab.save(harness.db, {**ab.settings(harness.db), "phrase": True, "length": 30})
    open_page(shell, page)
    pick(page, "X")
    pick(page, "Steam")
    bar(page).locator('[data-b="remove"]').click()
    page.locator("#menu").get_by_role("menuitem", name="Confirm", exact=True).click()
    page.wait_for_selector("#dlg[open] .ch-changes", timeout=5000)
    changes = page.inner_text("#dlg .ch-changes")
    assert "X" in changes and "Steam" in changes
    page.keyboard.press("Escape")
    page.wait_for_function("!document.getElementById('dlg').open")
    settle(page)
    assert saved(harness, "X") is not None and saved(harness, "Steam") is not None
