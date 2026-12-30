"""The keyboard shortcuts of the whole window and their list (js/shortcuts.js) in Chrome against the real Python Api
on a temporary database (see harness.py).
Reason: a shortcut must act on the real page and do nothing in a text box, under a dialog and with AltGr.
Defines: test functions and their helpers only."""
import pytest


def shown_page(page):
    return page.eval_on_selector(".page-host:not([hidden])", "e => e.dataset.page")


def settle(page):
    page.evaluate("() => new Promise((r) => setTimeout(r, 300))")


def test_ctrl_n_opens_blocking_add(shell, page):
    shell()
    page.keyboard.press("Control+n")
    page.wait_for_selector('[data-pane="add"]:not([hidden]) [data-k="ad-title"]', timeout=8000)
    assert shown_page(page) == "blocking"


@pytest.mark.parametrize("n, page_id", [(1, "dashboard"), (2, "blocking"), (4, "screentime"), (9, "requests")])
def test_ctrl_and_a_digit_open_that_sidebar_page(shell, page, n, page_id):
    shell(route="about")
    page.keyboard.press(f"Control+{n}")
    page.wait_for_selector(f'.page-host[data-page="{page_id}"]:not([hidden])', timeout=8000)


def test_ctrl_f_goes_to_the_search_box_of_the_page(shell, page):
    shell(route="blocking")
    page.wait_for_selector(".bo-row", timeout=8000)
    page.keyboard.press("Control+f")
    assert page.evaluate("document.activeElement.matches('[data-k=\"search\"]') && !!document.activeElement.closest('[data-pane=\"overview\"]')")


def test_ctrl_f_on_a_page_with_no_search_box_opens_the_search(shell, page):
    shell()
    page.keyboard.press("Control+f")
    page.wait_for_selector("#dlg[open] .cs input")


def test_question_mark_lists_every_shortcut_and_the_ones_of_the_page(shell, page):
    shell()
    page.evaluate("""() => {
        const b = document.createElement('button');
        b.setAttribute('aria-keyshortcuts', 'Control+Shift+P');
        b.setAttribute('aria-label', 'Print the page');
        document.querySelector('.page-host:not([hidden])').append(b);
    }""")
    page.keyboard.press("?")
    page.wait_for_selector("#dlg[open] .ks")
    text = page.inner_text("#dlg .ks")
    assert "Search pages, settings, items, groups, modes and actions" in text and "Open Requests" in text
    assert "on this page" in text.lower() and "Print the page" in text                 # (.cap draws headings in capitals)
    assert page.inner_text('#dlg .ks dt:has(+ dd:text-is("Print the page"))') == "Ctrl + Shift + P"


def test_question_mark_types_into_a_text_box(shell, page):
    shell(route="blocking")
    page.wait_for_selector(".bo-row", timeout=8000)
    page.click('[data-pane="overview"] [data-k="search"]')
    page.keyboard.type("?")
    assert page.input_value('[data-pane="overview"] [data-k="search"]') == "?"
    assert not page.evaluate("document.getElementById('dlg').open")


def test_ctrl_alt_is_not_a_shortcut(shell, page):
    shell()
    page.keyboard.press("Control+Alt+n")
    settle(page)
    assert shown_page(page) == "dashboard"


def test_the_page_stays_while_a_dialog_is_open(shell, page):
    shell()
    page.keyboard.press("?")
    page.wait_for_selector("#dlg[open] .ks")
    page.keyboard.press("Control+2")
    settle(page)
    assert shown_page(page) == "dashboard" and page.is_visible("#dlg[open] .ks")
