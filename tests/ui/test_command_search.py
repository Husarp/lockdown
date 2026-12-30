"""The Ctrl+K search (js/command_search.js, js/search_index.js) in Chrome against the real Python Api on a temporary
database (see harness.py): pages, settings, items, groups, modes and actions by name, small typos, and the Enter
action of each.
Reason: each kind of row has a different path (router, editor entry points, the Modes page, the Api with its
challenge).
Defines: test functions and their helpers only."""
from datetime import timedelta

import pause

BOX = "#dlg[open] .cs input"


def open_search(page):
    page.keyboard.press("Control+k")
    page.wait_for_selector(BOX)


def find(page, text):
    """Type `text` and wait until the first row has its rank (the list repaints on the next frame)."""
    page.fill(BOX, text)
    page.wait_for_function("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")


def rows(page):
    return page.eval_on_selector_all("#dlg .cs-row", "els => els.map(e => [e.querySelector('b').textContent, e.querySelector('.chip').textContent])")


def shown_page(page):
    return page.eval_on_selector('.page-host:not([hidden])', "e => e.dataset.page")


def test_ctrl_k_opens_it_with_the_actions_and_pages_and_esc_closes_it_on_the_same_page(shell, page):
    shell(route="settings")
    open_search(page)
    titles = [t for t, _kind in rows(page)]
    assert titles[0] == "Add a block" and "Dashboard" in titles and "Settings" in titles
    assert page.locator(BOX).evaluate("e => e === document.activeElement")
    page.keyboard.press("Escape")
    page.wait_for_function("!document.getElementById('dlg').open")
    assert shown_page(page) == "settings"


def test_a_page_found_with_a_typo_opens_on_enter(shell, page):
    shell()
    open_search(page)
    find(page, "netwrk")
    assert rows(page)[0] == ["Network Log", "Page"]
    page.keyboard.press("Enter")
    page.wait_for_selector('.page-host[data-page="netlog"]:not([hidden])')


def test_arrow_keys_choose_the_row_enter_opens(shell, page):
    shell()
    open_search(page)
    find(page, "overview")
    assert [t for t, _k in rows(page)][:2] == ["Overview", "Overview"]
    page.keyboard.press("ArrowDown")
    assert page.get_attribute(BOX, "aria-activedescendant") == "cs-o-1"
    page.keyboard.press("Enter")
    page.wait_for_selector('.page-host[data-page="screentime"]:not([hidden])')


def test_an_item_opens_in_its_editor(shell, page):
    shell()
    open_search(page)
    find(page, "steam")
    page.wait_for_function("document.querySelector('#dlg .cs-row b')?.textContent === 'Steam'")
    assert rows(page)[0] == ["Steam", "Item"]
    page.keyboard.press("Enter")
    page.wait_for_selector('[data-k="ad-title"]:has-text("Edit Steam")', timeout=8000)


def test_a_group_opens_in_the_groups_tab_editor(shell, page):
    shell()
    open_search(page)
    find(page, "fun")
    page.wait_for_function("[...document.querySelectorAll('#dlg .cs-row')].some(r => r.querySelector('.chip').textContent === 'Group')")
    assert ["Fun", "Group"] in rows(page)
    page.click('#dlg .cs-row:has(.chip:text-is("Group"))')
    page.wait_for_selector('[data-k="g-editor"]:not([hidden]) [data-k="g-name"]', timeout=8000)
    assert page.input_value('[data-k="g-editor"] [data-k="g-name"]') == "Fun"


def test_a_setting_row_is_scrolled_to_ringed_and_focused(shell, page):
    shell()
    open_search(page)
    find(page, "reduce motion")
    assert rows(page)[0] == ["Reduce motion", "Setting"]
    page.keyboard.press("Enter")
    page.wait_for_selector('.page-host[data-page="settings"] .field.cs-flash', timeout=8000)
    assert page.inner_text('.field.cs-flash .field-l b') == "Reduce motion"
    assert page.evaluate("document.activeElement.matches('[data-k=\"motion\"]')")


def test_a_card_on_a_tab_opens_that_tab(shell, page):
    shell()
    open_search(page)
    find(page, "safe search")
    assert rows(page)[0] == ["Safe search", "Setting"]
    page.keyboard.press("Enter")
    page.wait_for_selector('[data-pane="protect"]:not([hidden]) [data-card="safe"].cs-flash', timeout=8000)


def test_a_mode_opens_its_start_panel(shell, page):
    shell()
    open_search(page)
    find(page, "focus")
    page.wait_for_function("[...document.querySelectorAll('#dlg .cs-row')].some(r => r.querySelector('.chip').textContent === 'Mode')")
    page.click('#dlg .cs-row:has(.chip:text-is("Mode"))')
    page.wait_for_selector('[data-k="start"]:not([hidden])', timeout=8000)
    assert page.inner_text('[data-k="start-title"]') == "Start Focus"


def test_pause_blocks_starts_a_pause_of_1_h_on_the_current_page(shell, page, harness):
    shell()
    open_search(page)
    find(page, "pause blocks")
    assert rows(page)[0] == ["Pause blocks for 1 h", "Action"]
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('#tb-paused').hidden === false", timeout=8000)
    assert pause.until(harness.db, harness.now) == harness.now + timedelta(hours=1)
    assert shown_page(page) == "dashboard"


def test_resume_shows_while_paused_and_resumes(shell, page, harness):
    pause.start(harness.db, harness.now, 30, silent=False)
    shell()
    open_search(page)
    find(page, "resume")
    assert rows(page)[0] == ["Resume blocks", "Action"]
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('#tb-paused').hidden")
    assert pause.state(harness.db, harness.now) is None


def test_a_theme_action_applies_live(shell, page):
    shell()
    open_search(page)
    find(page, "light theme")
    page.keyboard.press("Enter")
    page.wait_for_function("document.documentElement.dataset.theme === 'light'")


def test_the_top_line_button_opens_it_and_ctrl_k_closes_it(shell, page):
    shell()
    page.click("#tb-search")
    page.wait_for_selector(BOX)
    page.keyboard.press("Control+k")
    page.wait_for_function("!document.getElementById('dlg').open")


def test_ctrl_k_leaves_another_dialog_alone(shell, page):
    shell()
    page.keyboard.press("?")
    page.wait_for_selector('#dlg[open] .ks')
    page.keyboard.press("Control+k")
    page.wait_for_timeout(300)
    assert page.is_visible('#dlg[open] .ks') and not page.is_visible(BOX)


def test_no_match_says_so(shell, page):
    shell()
    open_search(page)
    find(page, "zzqqxx")
    page.wait_for_function("document.querySelector('#dlg [data-k=\"note\"]').textContent === 'No matches'")
    assert rows(page) == []
