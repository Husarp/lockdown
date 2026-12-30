"""The By time editor's week view, its selected window and its Presets menu (js/rules/hours_editor.js, weekview.js) on
the rule-editors test page.

Checked here: segments on the window's days, an overnight window in the next day's row (Thursday's in Friday's), the
selected window after a load, a click, an add and a remove, Presets for the selected window with the matching preset
marked, and 1-line rows on a wide editor with the range control under the day tracks on a narrow one."""
from test_rule_editors import editors, js, summary_of  # noqa: F401

ED = '.rule-ed[data-type="scheduled"]'
SCHED = ('{"mode": "block", "windows": [{"days": [0, 1, 2, 3, 4], "start": "09:00", "end": "17:00"}, '
         '{"days": [5, 6], "start": "10:00", "end": "14:00"}, {"days": [0, 1, 2, 3], "start": "22:00", "end": "07:00"}]}')


def load_three(page):
    js(page, "(s) => rail.load([{ rule_type: 'scheduled', schedule: s, allowance_min: null }])", SCHED)


def week(page):
    """Each day's segments as [window, left %, width %, selected], to 0.1."""
    return page.evaluate("""() => [...document.querySelectorAll('.rule-ed[data-type=scheduled] .hw-track')].map((t) =>
      [...t.querySelectorAll('.hw-seg')].map((s) => [+s.dataset.w, Math.round(parseFloat(s.style.left) * 10) / 10,
        Math.round(parseFloat(s.style.width) * 10) / 10, s.classList.contains('sel')]).sort((a, b) => a[0] - b[0] || a[1] - b[1]))""")


def selected(page):
    return page.evaluate("() => [...document.querySelectorAll('.rule-ed[data-type=scheduled] [data-win]')].findIndex((r) => r.classList.contains('sel'))")


def times(page, n):
    return page.evaluate("""(n) => [...document.querySelectorAll('.rule-ed[data-type=scheduled] [data-win]')[n].querySelectorAll('.tp')]
      .map((b) => b.querySelector('.tp-h').value + ':' + b.querySelector('.tp-m').value)""", n)


def open_presets(page):
    page.click(f"{ED} [data-presets]")
    page.wait_for_selector("#menu:not([hidden])")
    return {"heading": page.evaluate("() => (document.querySelector('#menu .lbl') || {}).textContent || ''"),
            "items": page.eval_on_selector_all("#menu button[role=menuitem]", "els => els.map((b) => b.querySelector('span').textContent)"),
            "checked": page.eval_on_selector_all("#menu button:has(.mk)", "els => els.map((b) => b.querySelector('span').textContent)")}


def test_every_window_is_on_its_days_and_an_overnight_one_goes_on_into_the_next_day(page, editors):
    editors()
    load_three(page)
    assert page.eval_on_selector_all(f"{ED} .hw-dn", "els => els.map((e) => e.textContent)") == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert page.eval_on_selector_all(f"{ED} .hw-scale span", "els => els.map((e) => e.textContent)") == ["00:00", "06:00", "12:00", "18:00", "24:00"]
    assert page.locator(f"{ED} .hw-scale i").count() == 25                    # a tick every hour
    day, night_end, night_start, sat = [0, 37.5, 33.3, True], [2, 0, 29.2, False], [2, 91.7, 8.3, False], [1, 41.7, 16.7, False]
    assert week(page) == [[day, night_start], [day, night_end, night_start], [day, night_end, night_start],
                          [day, night_end, night_start], [day, night_end], [sat], [sat]]
    assert selected(page) == 0 and summary_of(page, "scheduled") == "Blocked 09:00 to 17:00 Monday to Friday +2 more"


def test_a_clicked_segment_selects_its_window_and_presets_fill_it(page, editors):
    editors()
    load_three(page)
    page.click(f'{ED} .hw-track[data-day="0"] .hw-seg[data-w="2"]')          # Monday 22:00, the overnight window
    assert selected(page) == 2 and all(s[3] == (s[0] == 2) for d in week(page) for s in d)
    menu = open_presets(page)
    assert menu == {"heading": "Window 3", "items": ["All day", "Work hours", "Evening", "Night"], "checked": ["Night"]}
    page.locator("#menu").get_by_role("menuitem", name="Evening").click()
    assert times(page, 2) == ["17:00", "22:00"] and times(page, 0) == ["09:00", "17:00"]
    assert week(page)[0][1] == [2, 70.8, 20.8, True] and len(week(page)[4]) == 1     # (nothing runs into Friday now)
    assert page.evaluate("document.activeElement.hasAttribute('data-presets')")
    assert page.get_attribute(f"{ED} [data-presets]", "aria-expanded") == "false"
    forms = js(page, "() => rail.forms()[0].windows")
    assert forms[2] == {"days": [0, 1, 2, 3], "start": "17:00", "end": "22:00"}


def test_a_new_window_is_selected_and_removing_it_selects_the_one_before(page, editors):
    editors()
    load_three(page)
    page.click(f"{ED} [data-add]")
    assert selected(page) == 3 and open_presets(page) == {"heading": "Window 4", "items": ["All day", "Work hours", "Evening", "Night"],
                                                          "checked": ["Work hours"]}
    page.keyboard.press("Escape")
    page.locator(f"{ED} [data-win]").nth(3).locator("[data-remove]").click()
    assert page.locator(f"{ED} [data-win]").count() == 3 and selected(page) == 2
    page.locator(f"{ED} [data-win]").nth(1).locator(".tp-m").first.focus()     # the focus selects a window too
    assert selected(page) == 1


def test_presets_on_the_only_window_have_no_heading_and_all_day_saves_as_00_00_to_00_00(page, editors):
    editors()
    page.click('.rail-row[data-t="scheduled"] .switch')
    assert selected(page) == -1                                                # (one window: no selected look)
    menu = open_presets(page)
    assert menu["heading"] == "" and menu["checked"] == ["Work hours"]
    page.locator("#menu").get_by_role("menuitem", name="All day").click()
    assert js(page, "() => rail.forms()[0].windows") == [{"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "00:00"}]
    assert week(page) == [[[0, 0, 100, True]]] * 7


def test_rows_are_one_line_when_wide_and_the_range_goes_under_the_day_tracks_when_narrow(page, editors):
    editors()
    load_three(page)
    box = lambda sel: page.locator(sel).first.bounding_box()                  # noqa: E731
    days, bar = box(f"{ED} [data-win] .days"), box(f"{ED} [data-win] .hb")
    assert abs((bar["y"] + bar["height"] / 2) - (days["y"] + days["height"] / 2)) < 4      # one line
    page.set_viewport_size({"width": 600, "height": 900})
    days, bar = box(f"{ED} [data-win] .days"), box(f"{ED} [data-win] .hb-track")
    assert bar["y"] > days["y"] + days["height"]                               # its own line
    track = box(f"{ED} .hw-track")
    assert abs(bar["x"] - track["x"]) < 2 and abs((bar["x"] + bar["width"]) - (track["x"] + track["width"])) < 2
    overflow = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 0
