"""The top bar's pause button (src/ui/js/pause_button.js) in Chrome against the real Python Api (see harness.py): the
pause icon pauses on the current page for the length saved on the Anti-Bypass page, the challenge opens there while
Anti-Bypass is locked, a canceled challenge changes nothing, and a narrow window has the icon without the text."""
from datetime import timedelta

import antibypass as ab
import pause
from harness import NOW

ICON, PAUSED = "#tb-pause-now", "document.querySelector('#tb-paused').hidden === false"
CLOSED = "(() => { const d = document.getElementById('dlg'); return !d.open && d.childElementCount === 0; })()"


def state(harness):
    return pause.state(harness.db, NOW + timedelta(seconds=1))


def current_page(page):
    return page.evaluate("document.querySelector('#nav [aria-current=\"page\"]').dataset.nav")


def focused(page):
    return page.evaluate("document.activeElement.id")


def test_the_icon_pauses_for_1_h_by_default_and_resume_ends_the_pause(shell, page, harness):
    shell(route="about")
    assert page.get_attribute(ICON, "aria-label") == page.get_attribute(ICON, "title") == "Pause blocks for 1 h"
    assert page.inner_text("#tb-pause") == "Pause blocks"
    page.click(ICON)
    page.wait_for_function(PAUSED, timeout=5000)
    running = state(harness)
    assert (running["until"], running["silent"]) == (NOW + timedelta(hours=1), False)
    assert current_page(page) == "about" and page.inner_text("#tb-paused-t") == "Blocks paused · 1 h left"
    assert page.is_hidden(ICON) and page.is_hidden("#tb-pause")
    page.wait_for_function("document.activeElement.id === 'tb-resume'", timeout=5000)
    page.keyboard.press("Enter")
    page.wait_for_selector(ICON, timeout=5000)
    assert state(harness) is None and page.is_visible("#tb-pause")


def test_the_icon_uses_the_length_and_the_silent_option_from_the_page(shell, page, harness):
    shell(route="antibypass")
    page.wait_for_selector('[data-k="p-seg"] button', timeout=8000)
    page.click('[data-k="p-seg"] button[data-v="10"]')
    page.wait_for_function("document.querySelector('#tb-pause-now').title === 'Pause blocks for 10 min'", timeout=5000)
    page.click('[data-k="p-silent"]')
    page.wait_for_function("document.querySelector('#tb-pause-now').title.endsWith('for 10 min and silence notifications')", timeout=5000)
    page.click('#nav [data-nav="about"]')
    page.click(ICON)
    page.wait_for_function(PAUSED, timeout=5000)
    running = state(harness)
    assert (running["until"], running["silent"]) == (NOW + timedelta(minutes=10), True)
    assert current_page(page) == "about" and page.inner_text("#tb-paused-t") == "Blocks paused · 10 min left"


def test_the_icon_pauses_for_a_saved_own_time_and_for_the_rest_of_the_day(shell, page, harness):
    pause.save_length(harness.db, {**pause.DEFAULT_LENGTH, "pick": "own", "own": 25})
    shell(route="about")
    assert page.get_attribute(ICON, "title") == "Pause blocks for 25 min"
    page.click(ICON)
    page.wait_for_function(PAUSED, timeout=5000)
    assert state(harness)["until"] == NOW + timedelta(minutes=25)
    pause.resume(harness.db, NOW)
    pause.save_length(harness.db, {**pause.DEFAULT_LENGTH, "pick": "day"})
    page.reload()
    page.wait_for_selector(ICON, timeout=8000)
    assert page.get_attribute(ICON, "title") == "Pause blocks for the rest of the day"
    page.click(ICON)
    page.wait_for_function(PAUSED, timeout=5000)
    assert f"{state(harness)['until']:%H:%M}" == "00:00"


def test_the_challenge_opens_on_the_current_page_and_a_canceled_one_changes_nothing(shell, page, harness):
    ab.save(harness.db, {**ab.settings(harness.db), "phrase": True, "length": 30})
    shell(route="about")
    page.dblclick(ICON)                                        # (2 clicks open 1 challenge)
    page.wait_for_selector("#dlg[open] .ch-phrase", timeout=5000)
    assert "Pause all your blocks for 1 h (until 16:42)" in page.inner_text("#dlg")
    assert harness.rpc_count("pause_start") == 1
    page.keyboard.press("Escape")
    page.wait_for_function(CLOSED, timeout=8000)
    assert state(harness) is None and current_page(page) == "about" and focused(page) == "tb-pause-now"
    page.click(ICON)
    page.wait_for_selector("#dlg[open] textarea.typed", timeout=5000)
    text = page.evaluate("document.querySelector('.ch-phrase').textContent")
    page.focus("#dlg textarea.typed")
    page.keyboard.type(text, delay=45)
    page.wait_for_function(CLOSED, timeout=8000)
    page.wait_for_function(PAUSED, timeout=5000)
    assert state(harness)["until"] == NOW + timedelta(hours=1) and current_page(page) == "about"


def test_a_failed_pause_shows_the_reason_and_the_icon_can_be_used_again(shell, page, harness, monkeypatch):
    from webapi.core import ApiError
    started = pause.start

    def refused(*_a, **_k):
        raise ApiError("The pause changed. Start the request again.")
    monkeypatch.setattr(pause, "start", refused)
    shell(route="about")
    page.click(ICON)
    page.wait_for_function("document.getElementById('toast').textContent.includes('The pause changed')", timeout=5000)
    assert state(harness) is None and page.is_visible(ICON)
    monkeypatch.setattr(pause, "start", started)
    page.click(ICON)
    page.wait_for_function(PAUSED, timeout=5000)


def test_a_narrow_window_has_the_icon_without_the_text(shell, page, harness):
    shell(width=860, height=700, route="about")
    assert page.is_visible(ICON) and page.is_hidden("#tb-pause") and page.is_hidden("#tb-active")
    page.click(ICON)
    page.wait_for_function(PAUSED, timeout=5000)
    assert state(harness)["until"] == NOW + timedelta(hours=1)


def test_the_icon_is_a_square_button_beside_the_text(shell, page, harness):
    shell()
    icon, text = page.locator(ICON).bounding_box(), page.locator("#tb-pause").bounding_box()
    assert icon["width"] == icon["height"] == text["height"] and icon["y"] == text["y"]
    assert text["x"] == icon["x"] + icon["width"]
