"""A By time window's range control (js/rules/hoursbar.js) and the Presets menu of the By time editor
(js/rules/hours_editor.js) on the rule-editors test page, and Python's reading of an All day window.

Checked here: All day (00:00 to 00:00, with the replaced times back on a second choice), the times and check marks of
Work hours, Evening and Night, an overnight window, 15-minute steps by dragging and on the track, the arrow, Page and
Home / End keys, typed times, and Python's all-day block and quick times."""
import json
from datetime import datetime

from rules import BLOCK, make_schedule, schedule_until
from test_rule_editors import editors, js, summary_of, tick  # noqa: F401

ED = '.rule-ed[data-type="scheduled"]'
QUICK = [["00:00", "00:00"], ["09:00", "17:00"], ["17:00", "22:00"], ["22:00", "07:00"]]


def open_hours(page, editors):
    editors()
    tick(page, "scheduled")


def times(page, n=0):
    """The From and To boxes of window `n` as "hh:mm"."""
    return page.evaluate("""(n) => [...document.querySelectorAll('.rule-ed[data-type=scheduled] [data-win]')[n].querySelectorAll('.tp')]
      .map((b) => b.querySelector('.tp-h').value + ':' + b.querySelector('.tp-m').value)""", n)


def select(page, n):
    """Select window `n` (the focus in its row does)."""
    page.locator(f"{ED} [data-win]").nth(n).locator(".tp-h").first.focus()


def menu_of(page, n=0):
    """(labels, checked labels) of the Presets menu with window `n` selected; the menu is closed again."""
    select(page, n)
    page.click(f"{ED} [data-presets]")
    page.wait_for_selector("#menu:not([hidden])")
    out = page.evaluate("""() => [[...document.querySelectorAll('#menu button[role=menuitem]')].map((b) => b.querySelector('span').textContent),
      [...document.querySelectorAll('#menu button:has(.mk)')].map((b) => b.querySelector('span').textContent)]""")
    page.keyboard.press("Escape")
    page.wait_for_selector("#menu", state="hidden")
    return out


def pressed(page, n=0):
    """The presets that match window `n`'s times: the checked items of its Presets menu."""
    return menu_of(page, n)[1]


def preset(page, label, n=0):
    """Choose a preset for window `n`."""
    select(page, n)
    page.click(f"{ED} [data-presets]")
    page.locator("#menu").get_by_role("menuitem", name=label, exact=True).click()


def bar(page, n=0):
    """Window `n`'s handles as [minutes, text] and its shown fills as [left %, width %], to 0.1."""
    return page.evaluate("""(n) => { const b = document.querySelectorAll('.rule-ed[data-type=scheduled] [data-bar]')[n];
      const r = (v) => Math.round(parseFloat(v) * 10) / 10;
      return { h: [...b.querySelectorAll('.hb-h')].map((h) => [+h.getAttribute('aria-valuenow'), h.getAttribute('aria-valuetext')]),
               f: [...b.querySelectorAll('.hb-fill')].filter((f) => !f.hidden).map((f) => [r(f.style.left), r(f.style.width)]) }; }""", n)


def test_all_day_sets_00_00_to_00_00_and_pressing_it_again_puts_back_the_times(page, editors):
    open_hours(page, editors)
    assert times(page) == ["09:00", "17:00"] and pressed(page) == ["Work hours"]
    assert bar(page) == {"h": [[540, "09:00"], [1020, "17:00"]], "f": [[37.5, 33.3]]}
    preset(page, "All day")
    assert times(page) == ["00:00", "00:00"] and pressed(page) == ["All day"]
    assert bar(page) == {"h": [[0, "00:00"], [1440, "24:00"]], "f": [[0, 100]]}
    assert page.locator(f"{ED} [data-next]").is_hidden()
    assert summary_of(page, "scheduled") == "Allowed only 00:00 to 00:00 Every day"
    assert js(page, "() => rail.forms()[0].windows") == [{"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "00:00"}]
    preset(page, "All day")
    assert times(page) == ["09:00", "17:00"] and pressed(page) == ["Work hours"]
    preset(page, "Night")
    preset(page, "All day")
    preset(page, "All day")
    assert times(page) == ["22:00", "07:00"]                                 # (the times All day replaced)


def test_work_hours_evening_and_night_set_their_times_and_an_overnight_window_wraps(page, editors):
    open_hours(page, editors)
    assert menu_of(page)[0] == ["All day", "Work hours", "Evening", "Night"]
    nxt = page.locator(f"{ED} [data-next]")
    preset(page, "Night")
    assert times(page) == ["22:00", "07:00"] and pressed(page) == ["Night"]
    assert bar(page) == {"h": [[1320, "22:00"], [420, "07:00"]], "f": [[91.7, 8.3], [0, 29.2]]}
    assert nxt.is_visible() and nxt.inner_text() == "ends next day"
    preset(page, "Evening")
    assert times(page) == ["17:00", "22:00"] and pressed(page) == ["Evening"] and nxt.is_hidden()
    preset(page, "Work hours")
    assert times(page) == ["09:00", "17:00"] and pressed(page) == ["Work hours"]
    assert summary_of(page, "scheduled") == "Allowed only 09:00 to 17:00 Every day"
    page.click(f"{ED} [data-add]")                                           # a new window gets its own range control
    assert bar(page, 1)["h"] == [[540, "09:00"], [1020, "17:00"]] and pressed(page, 1) == ["Work hours"]
    preset(page, "Night", 1)                                                # a preset fills the selected window only
    assert times(page, 1) == ["22:00", "07:00"] and times(page, 0) == ["09:00", "17:00"]


def test_dragging_a_handle_or_pressing_on_the_track_moves_in_15_minute_steps(page, editors):
    open_hours(page, editors)
    page.locator(f"{ED} .hb-track").scroll_into_view_if_needed()
    t = page.locator(f"{ED} .hb-track").bounding_box()
    x = lambda minutes: t["x"] + t["width"] * minutes / 1440                # noqa: E731
    y = t["y"] + t["height"] / 2
    page.mouse.move(x(540), y)                                               # the From handle at 09:00
    page.mouse.down()
    page.mouse.move(x(367), y, steps=4)                                      # 06:07 snaps to 06:00
    page.mouse.up()
    assert times(page) == ["06:00", "17:00"] and summary_of(page, "scheduled") == "Allowed only 06:00 to 17:00 Every day"
    assert page.evaluate("document.activeElement.dataset.h") == "start"
    page.mouse.move(x(1020), y)                                              # the To handle at 17:00, dragged past the right end
    page.mouse.down()
    page.mouse.move(x(1440) + 40, y, steps=4)
    page.mouse.up()
    assert times(page) == ["06:00", "00:00"] and bar(page)["h"][1] == [1440, "24:00"]
    nxt = page.locator(f"{ED} [data-next]")
    assert nxt.is_visible() and nxt.inner_text() == "ends at midnight"
    page.mouse.click(x(1290), y)                                             # a press on the track moves the nearer handle there
    assert times(page) == ["06:00", "21:30"]
    assert js(page, "() => rail.forms()[0].windows[0]") == {"days": [0, 1, 2, 3, 4, 5, 6], "start": "06:00", "end": "21:30"}


def test_arrow_page_and_home_end_keys_move_a_focused_handle(page, editors):
    open_hours(page, editors)
    page.focus(f"{ED} .hb-h[data-h=start]")
    page.keyboard.press("ArrowRight")
    assert times(page)[0] == "09:15"
    page.keyboard.press("PageUp")
    assert times(page)[0] == "10:15"
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowDown")
    assert times(page)[0] == "09:45"
    page.keyboard.press("Home")
    page.keyboard.press("ArrowLeft")                                         # (still at 00:00)
    assert times(page)[0] == "00:00"
    page.focus(f"{ED} .hb-h[data-h=end]")
    page.keyboard.press("End")
    assert times(page) == ["00:00", "00:00"] and pressed(page) == ["All day"]
    page.focus(f"{ED} .hb-h[data-h=end]")                                   # (reading the Presets menu moved the focus)
    page.keyboard.press("PageDown")
    assert times(page)[1] == "23:00"
    h = page.locator(f"{ED} .hb-h[data-h=end]")
    assert (h.get_attribute("role"), h.get_attribute("aria-label"), h.get_attribute("aria-valuetext")) == ("slider", "To", "23:00")
    assert summary_of(page, "scheduled") == "Allowed only 00:00 to 23:00 Every day"


def test_typing_a_time_moves_the_bar_and_a_half_typed_time_hides_its_fills(page, editors):
    open_hours(page, editors)
    page.fill(f"{ED} .tp-h >> nth=0", "22")                                  # 22:00 to 17:00 runs overnight
    assert bar(page) == {"h": [[1320, "22:00"], [1020, "17:00"]], "f": [[91.7, 8.3], [0, 70.8]]} and pressed(page) == []
    page.fill(f"{ED} .tp-m >> nth=1", "")
    assert page.locator(f"{ED} .hb.hb-off").count() == 1 and page.locator(f"{ED} .hb-off .hb-h").first.is_hidden()
    page.fill(f"{ED} .tp-m >> nth=1", "30")
    assert page.locator(f"{ED} .hb.hb-off").count() == 0 and bar(page)["h"][1] == [1050, "17:30"]


def test_python_blocks_the_whole_day_for_00_00_to_00_00():
    every = make_schedule(BLOCK, [(list(range(7)), "00:00", "00:00")])
    assert schedule_until(every, datetime(2026, 10, 12, 13, 5)) == datetime.max
    monday = make_schedule(BLOCK, [([0], "00:00", "00:00")])                 # 2026-10-12 is a Monday
    assert schedule_until(monday, datetime(2026, 10, 12, 0, 0)) == datetime(2026, 10, 13, 0, 0)
    assert schedule_until(monday, datetime(2026, 10, 12, 23, 59)) == datetime(2026, 10, 13, 0, 0)
    assert schedule_until(monday, datetime(2026, 10, 13, 0, 0)) is None


def test_python_accepts_every_quick_time(page, editors):
    editors()
    answers = js(page, """async (pairs) => { const out = [];
      for (const [start, end] of pairs) out.push(await ld.call("rules_validate", [{ rule_type: "scheduled", mode: "block", allowance: "0",
        windows: [{ days: [0, 1, 2, 3, 4, 5, 6], start, end }] }], { shared: false }));
      return out; }""", QUICK)
    for (start, end), a in zip(QUICK, answers):
        assert a["valid"] is True, (start, end, a)
        assert json.loads(a["rules"][0]["schedule"])["windows"] == [{"days": [0, 1, 2, 3, 4, 5, 6], "start": start, "end": end}]
