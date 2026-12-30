"""The App browser's multi-pick (js/appbrowser.js with onPickMany) from Blocking > Groups > Add member, in Chrome
against the real Python Api on a temporary database (see harness.py).
Reason: several apps are added to a group in 1 visit to the App browser with 1 confirm.
Defines: test functions only."""
from test_page_blocking_groups import (LIST, NOTEPAD, SPOTIFY, catalog, dialog_closed, group, members,  # noqa: F401
                                       open_add_menu, open_fun, wait_for)

ADD = "#dlg .dlg-f [data-primary]"


def open_browser(page):
    open_add_menu(page)
    page.click('#menu button:has-text("App or program file")')
    page.wait_for_selector("#dlg[open] .ab-row", timeout=5000)


def row(page, name):
    return page.locator(f'#dlg .ab-row:has(.name b:text-is("{name}"))').first


def add_button(page):
    return page.inner_text(ADD), page.is_disabled(ADD)


def test_ticking_two_apps_adds_both_with_one_confirm(shell, page, harness):
    open_fun(shell, page)
    open_browser(page)
    assert add_button(page) == ("Add apps", True)
    row(page, "Notepad").locator(".ab-check input").click()                  # the tick box: Notepad is collected
    assert add_button(page) == ("Add 1 app", False)
    assert row(page, "Notepad").get_attribute("aria-selected") == "true"
    row(page, "Spotify").locator(".name b").click()                         # with ticks there, a click on a row ticks it too
    assert add_button(page) == ("Add 2 apps", False)
    page.fill("#dlg input.input", "note")                                   # the ticks are the same after a search
    wait_for(page, "document.querySelectorAll('#dlg .ab-row:not([hidden])').length === 1")
    page.fill("#dlg input.input", "")
    wait_for(page, "document.querySelectorAll('#dlg .ab-row:not([hidden])').length === 2")
    assert row(page, "Spotify").locator(".ab-check input").is_checked()
    page.click(ADD)
    dialog_closed(page)
    wait_for(page, f"document.querySelectorAll('{LIST}').length === 5")
    assert members(page) == ["Notepad", "Reddit", "Spotify", "Twitch", "YouTube"]
    page.click('.ge-top button:has-text("Done")')
    page.wait_for_selector('[data-k="g-editor"]', state="hidden", timeout=8000)
    items = {i["target"]: i for i in harness.db.list_items()}
    assert items["notepad.exe"]["app_path"] == NOTEPAD["path"] and items["spotify.exe"]["app_path"] == SPOTIFY["path"]
    assert {items["notepad.exe"]["id"], items["spotify.exe"]["id"]} <= set(group(harness)["members"])


def test_space_ticks_a_second_tick_takes_it_back_and_cancel_adds_nothing(shell, page, harness):
    open_fun(shell, page)
    open_browser(page)
    row(page, "Notepad").focus()
    page.keyboard.press(" ")
    assert add_button(page) == ("Add 1 app", False)
    row(page, "Notepad").locator(".ab-check input").click()
    assert add_button(page) == ("Add apps", True)
    assert row(page, "Notepad").get_attribute("aria-selected") == "false"
    page.click('#dlg .dlg-f button:has-text("Cancel")')
    dialog_closed(page)
    assert page.inner_text('[data-k="g-mcount"]') == "3 members"


def test_a_click_with_nothing_ticked_picks_that_one_app_as_before(shell, page, harness):
    open_fun(shell, page)
    open_browser(page)
    row(page, "Notepad").click()
    dialog_closed(page)
    wait_for(page, f"document.querySelectorAll('{LIST}').length === 4")
    assert members(page) == ["Notepad", "Reddit", "Twitch", "YouTube"]
