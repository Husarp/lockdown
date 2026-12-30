"""The top bar's mode menu (src/ui/js/mode_menu.js) in Chrome against the real Python Api (see harness.py): every mode
with Start, Start and Stop from the menu, the challenge for a locked mode, no Stop for a mode on by its schedule, New mode
and Manage modes opening the Modes page, the keyboard, and a click on the button closing an open menu."""
from datetime import timedelta

import modes
from harness import NOW

MENU = "#menu:not([hidden])"


def items(page):
    """[[name, the word at the end, disabled], ...] of the open menu."""
    return page.eval_on_selector_all("#menu button[role=menuitem]",
                                     "els => els.map(e => [e.querySelector('span').textContent, (e.querySelector('.mk') || {}).textContent || '', e.disabled])")


def wait_for(page, js, timeout=5000):
    page.wait_for_function(js, timeout=timeout)


def open_menu(page):
    page.click("#tb-mode")
    page.wait_for_selector(MENU, timeout=5000)


def top_name_is(page, name):
    wait_for(page, f"document.querySelector('#tb-mode .n').textContent === {name!r}")


def active(harness):
    return modes.active(harness.db, NOW)


def dialog_closed(page, timeout=8000):
    wait_for(page, "(() => { const d = document.getElementById('dlg'); return !d.open && d.childElementCount === 0; })()", timeout)


def test_the_mode_item_is_a_menu_button_with_every_mode(shell, page, harness):
    shell()
    button = page.locator("#tb-mode")
    assert button.evaluate("e => e.tagName") == "BUTTON" and button.get_attribute("aria-haspopup") == "menu"
    assert button.get_attribute("aria-expanded") == "false" and page.inner_text("#tb-mode .n") == "No mode"
    open_menu(page)
    assert button.get_attribute("aria-expanded") == "true"
    assert items(page) == [["Work", "Start", False], ["Study", "Start", False], ["Focus", "Start", False], ["Do Not Disturb", "Start", False],
                           ["Relax", "Start", False], ["New mode", "", False], ["Manage modes", "", False]]
    assert page.locator("#menu .sep").count() == 1
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Start Work"          # (the focus is on the first mode)
    page.keyboard.press("Escape")
    wait_for(page, "document.getElementById('menu').hidden")
    assert button.get_attribute("aria-expanded") == "false"
    assert page.evaluate("document.activeElement.id") == "tb-mode"                                    # Esc gives the focus back


def test_start_runs_the_mode_until_it_is_stopped_and_stop_ends_it(shell, page, harness):
    shell()
    open_menu(page)
    page.click('#menu button[aria-label="Start Study"]')
    top_name_is(page, "Study")
    st = active(harness)
    assert (st["mode"]["id"], st["until"], st["locked"]) == ("study", None, False)
    assert page.inner_text("#tb-mode .u") == "until you stop" and "Study mode on" in page.inner_text("#toast")
    open_menu(page)
    assert ["Study", "Stop", False] in items(page)
    page.click('#menu button[aria-label="Stop Study"]')
    top_name_is(page, "No mode")
    assert active(harness) is None


def test_stopping_a_locked_mode_asks_the_challenge_and_cancel_keeps_it(shell, page, harness):
    modes.start(harness.db, "work", NOW, NOW + timedelta(hours=1), locked=True)
    shell()
    top_name_is(page, "Work")
    open_menu(page)
    assert ["Work", "Stop (locked until 16:42)", False] in items(page)
    page.click('#menu button[aria-label="Stop Work (locked until 16:42)"]')
    page.wait_for_selector("#dlg[open] .ch-phrase", timeout=5000)
    page.keyboard.press("Escape")
    dialog_closed(page)
    assert active(harness)["locked"] is True and page.inner_text("#tb-mode .n") == "Work"


def test_a_mode_on_by_its_schedule_has_no_stop_in_the_menu(shell, page, harness):
    from rules import make_schedule
    ms = modes.load(harness.db)
    ms[1]["schedule"] = make_schedule("block", [(list(range(7)), "00:00", "23:59")])
    modes.save(harness.db, ms)
    shell()
    top_name_is(page, "Study")
    open_menu(page)
    assert ["Study", "On by its schedule", True] in items(page)


def test_new_mode_opens_the_editor_and_manage_modes_opens_the_page(shell, page, harness):
    shell()
    open_menu(page)
    page.click("#menu button:has-text('New mode')")
    page.wait_for_selector('.md-editor:not([hidden]) [data-k="name"]', timeout=8000)
    assert page.get_attribute('#nav [data-nav="modes"]', "aria-current") == "page"
    assert page.inner_text('.md-editor [data-k="title"]') == "New mode"
    page.click('#nav [data-nav="dashboard"]')
    open_menu(page)
    page.click("#menu button:has-text('Manage modes')")
    wait_for(page, "document.querySelector('#nav [data-nav=\"modes\"]').getAttribute('aria-current') === 'page'")
    assert page.is_hidden(".md-editor")


def test_the_menu_works_from_the_keyboard(shell, page, harness):
    shell()
    page.focus("#tb-mode")
    page.keyboard.press("Enter")
    page.wait_for_selector(MENU, timeout=5000)
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Start Work"
    page.keyboard.press("End")
    assert page.evaluate("document.activeElement.textContent") == "Manage modes"
    page.keyboard.press("ArrowUp")
    assert page.evaluate("document.activeElement.textContent") == "New mode"
    page.keyboard.press("Enter")
    page.wait_for_selector('.md-editor:not([hidden]) [data-k="name"]', timeout=8000)


def test_a_click_on_the_button_of_an_open_menu_closes_it(shell, page, harness):
    shell()
    open_menu(page)
    page.click("#tb-mode")
    page.wait_for_timeout(600)
    assert page.is_hidden("#menu") and page.get_attribute("#tb-mode", "aria-expanded") == "false"


def test_icons_and_text_in_the_bar_have_1_center_line(shell, page, harness):
    """Icons are placed on whole pixels. An icon on a half pixel is drawn 1 px below the capital letters beside it."""
    shell()
    rows = page.evaluate("""() => [...document.querySelectorAll('#topbar .ic, #topbar button, #tb-prot')].map(e => {
        const b = e.getBoundingClientRect(); return [e.id || e.closest('[id]').id, b.y + b.height / 2, b.y, b.height]; }).filter(r => r[3])""")
    assert len(rows) >= 5 and {round(middle, 1) for _, middle, _, _ in rows} == {22.0}, rows
    assert all(float(y).is_integer() for name, _, y, _ in rows if name != "tb-prot"), rows
