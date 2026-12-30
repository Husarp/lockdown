"""Blocking > Groups: Add websites, a pasted or typed list of addresses as new members
(js/pages/blocking/site_paste.js, site_entries.js) in Chrome against the real Python Api on a temporary database (see
harness.py).

Checked here: List of websites on Add member opens the dialog, the entries are sorted into recognized, already in the
group and not recognized, Add puts the recognized sites in the Members list in 1 step for Done, pasting 2 or more
addresses in the Members search opens the dialog, too many new members for 1 save disable Add, and the page's limit is
Python's."""
import re
from pathlib import Path

from webapi import groups as group_api
from test_page_blocking_groups import catalog, dialog_closed, group, members, open_add_menu, open_fun, settle  # noqa: F401

DLG = "#dlg[open]"
PASTE = """(text) => { const box = document.querySelector('[data-k="g-search"]'); box.focus();
  const dt = new DataTransfer(); dt.setData('text/plain', text);
  return box.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true })); }"""


def read_parts(page):
    return page.eval_on_selector_all(f"{DLG} .sp-read p", "els => els.map(e => e.textContent)")


def add_button(page):
    return page.locator(f"{DLG} .dlg-f [data-primary]")


def open_paste(page):
    open_add_menu(page)
    page.click('#menu button:has-text("List of websites")')
    page.wait_for_selector(f"{DLG} .sp-box")


def test_list_of_websites_reads_the_box_and_adds_every_recognized_site_in_one_step(shell, page, harness):
    open_fun(shell, page)
    before = members(page)
    open_paste(page)
    assert page.inner_text(f"{DLG} .dlg-h h2") == "Add websites"
    assert page.evaluate("document.activeElement.classList.contains('sp-box')")
    assert add_button(page).is_disabled() and add_button(page).inner_text() == "Add websites"
    page.fill(f"{DLG} .sp-box", "https://www.Example.com/a, news.ycombinator.com\nreddit.com hello example.com")
    assert read_parts(page) == ["Recognized · 2", "example.com, news.ycombinator.com", "Already in this group · 1", "reddit.com",
                                "Not recognized · 1", "hello"]
    assert add_button(page).is_enabled() and add_button(page).inner_text() == "Add 2 websites"
    add_button(page).click()
    dialog_closed(page)
    assert set(members(page)) == set(before) | {"example.com", "news.ycombinator.com"}
    assert page.inner_text("#toast span") == "2 websites added"
    assert len(group(harness)["members"]) == len(before)                                       # nothing is saved before Done
    page.click('.ge-top button:has-text("Done")')
    page.wait_for_selector('[data-k="g-editor"]', state="hidden", timeout=8000)
    assert len(group(harness)["members"]) == len(before) + 2


def test_pasting_two_or_more_addresses_into_the_members_box_opens_the_dialog_with_them(shell, page, harness):
    open_fun(shell, page)
    assert page.evaluate(PASTE, "example.com") is True                                         # 1 address: a normal paste
    settle(page)
    assert page.locator(DLG).count() == 0
    assert page.evaluate(PASTE, "example.com\nexample.org") is False                           # 2: Add websites takes it
    page.wait_for_selector(f"{DLG} .sp-box")
    assert page.input_value(f"{DLG} .sp-box") == "example.com\nexample.org"
    assert read_parts(page) == ["Recognized · 2", "example.com, example.org"]
    assert page.input_value('[data-k="g-search"]') == ""


def test_more_new_members_than_one_save_takes_keeps_add_off(shell, page, harness):
    open_fun(shell, page)
    open_paste(page)
    page.fill(f"{DLG} .sp-box", "\n".join(f"site{i}.com" for i in range(101)))
    assert read_parts(page)[0] == "Recognized · 101"
    assert page.inner_text(f"{DLG} .sp-read .rule-err") == "1 save adds at most 100 new members. Remove 1 here, then add that one after Done."
    assert add_button(page).is_disabled() and add_button(page).inner_text() == "Add 101 websites"
    page.fill(f"{DLG} .sp-box", "\n".join(f"site{i}.com" for i in range(100)))
    assert page.locator(f"{DLG} .sp-read .rule-err").count() == 0 and add_button(page).is_enabled()


def test_the_pages_limit_is_pythons():
    text = (Path(__file__).resolve().parents[2] / "src/ui/js/pages/blocking/site_entries.js").read_text(encoding="utf-8")
    assert int(re.search(r"export const MAX_NEW = (\d+);", text).group(1)) == group_api.MAX_PENDING
