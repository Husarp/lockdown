"""A click on a chart mark lists the apps and sites of the mark (js/usage_details.js, webapi/usage_details.py), in
Chrome against the real Python Api (see harness.py): the Today strip, the 7-day bars, the trend, the heat map, the
split and the hours of Switches, the marks by keyboard, the category chip with the shared category list, the link to
Screen Time on the day or the range, and a Dashboard without a ResizeObserver loop error at a 1500 x 900 window."""
import re

from harness import NOW

WINDOW_ERRORS = "window.__errs = []; window.addEventListener('error', (e) => window.__errs.push(String(e.message)));"


def open_dash(shell, page, **kw):
    shell(route="dashboard", **kw)
    page.wait_for_selector('[data-card="today"] svg.ch [data-pick]', timeout=8000)
    return page


def open_st(shell, page, tab="overview"):
    shell(route="screentime")
    page.wait_for_function("() => !!document.querySelector('.st-pane:not([hidden]) .st-content :is(.card, .vl-row)')", timeout=8000)
    if tab != "overview":
        page.click(f'.tabs [data-tab="{tab}"]')
    page.wait_for_selector(f'[data-pane="{tab}"] svg.ch [data-pick]', timeout=8000)


def dialog(page):
    page.wait_for_selector("#dlg[open] .ud .ud-sub:not(:empty)", timeout=8000)
    return page.evaluate("""() => { const d = document.querySelector('#dlg');
      return { title: d.querySelector('.dlg-h h2').textContent, sub: d.querySelector('.ud-sub').textContent,
               rows: [...d.querySelectorAll('.ud-row')].map((r) => ({ name: r.querySelector('.ud-nm b').textContent,
                 cat: r.querySelector('.ud-chip span').textContent, nums: r.querySelector('.ud-num').innerText })) }; }""")


def click(page, selector):
    page.locator(selector).first.scroll_into_view_if_needed()
    page.locator(selector).first.click(force=True)


def test_a_stretch_of_the_today_strip_lists_what_was_in_front(shell, page, harness):
    open_dash(shell, page)
    stretch = page.locator('[data-card="today"] svg.ch [data-pick]').first.get_attribute("data-pick")
    start, length, _ = stretch.split(",")
    click(page, '[data-card="today"] svg.ch [data-pick]')
    d = dialog(page)
    hm = lambda m: f"{int(m) // 60 % 24:02d}:{int(m) % 60:02d}"
    assert d["title"] == f"Today, {hm(start)} to {hm(int(start) + int(length))}"
    assert d["rows"] and re.fullmatch(r"(\d+ h )?\d+ m active( · \d+ switch(es)?)?", d["sub"])
    assert all(r["cat"] for r in d["rows"])
    assert harness.rpc_count("usage_details") == 1


def test_a_day_bar_opens_that_day_and_screen_time_opens_on_it(shell, page, harness):
    open_dash(shell, page)
    click(page, '[data-card="week"] svg.ch [data-pick="5"]')
    d = dialog(page)
    assert d["title"] == "Yesterday" and len(d["rows"]) > 3
    page.click('#dlg .dlg-f button:has-text("Open in Screen Time")')
    page.wait_for_function("document.querySelector('.tabs [data-tab=\"calendar\"]')?.getAttribute('aria-selected') === 'true'", timeout=8000)
    yesterday = NOW.date().toordinal() - 1
    from datetime import date
    y = date.fromordinal(yesterday)
    page.wait_for_function(f"document.querySelector('[data-pane=\"calendar\"] [data-k=\"daytitle\"]')?.textContent.includes('{y.day:02d}')", timeout=8000)
    assert page.locator('[data-pane="calendar"] .dc.sel').count() == 1


def test_the_keyboard_reaches_the_marks(shell, page, harness):
    open_dash(shell, page)
    stops = page.locator('[data-card="today"] svg.ch [data-pick][tabindex="0"]')
    assert stops.count() == 1
    first = stops.first.get_attribute("data-pick")
    stops.first.focus()
    page.wait_for_selector(".ch-tip:not([hidden])")
    page.keyboard.press("ArrowRight")
    focused = page.evaluate("document.activeElement.getAttribute('data-pick')")
    assert focused and focused != first
    assert page.locator('[data-card="today"] svg.ch [data-pick][tabindex="0"]').first.get_attribute("data-pick") == focused
    page.keyboard.press("Enter")
    assert dialog(page)["title"].startswith("Today, ")


def test_screen_time_marks_open_their_day_cell_part_and_hour(shell, page, harness):
    open_st(shell, page)
    page.wait_for_selector('[data-pane="overview"] [data-charts="done"]', timeout=8000)
    click(page, '[data-card="trend"] svg.ch [data-pick="28"]')
    assert dialog(page)["title"] == "Yesterday"
    page.keyboard.press("Escape")
    cell = page.evaluate("""() => [...document.querySelectorAll('[data-card="heat"] svg.ch [data-pick]')]
      .filter((c) => !c.getAttribute('class').includes('ch-h0')).map((c) => c.getAttribute('data-pick')).pop()""")
    click(page, f'[data-card="heat"] svg.ch [data-pick="{cell}"]')
    hour = int(cell.split(",")[1])
    assert dialog(page)["title"] == f"Today, {hour:02d}:00 to {(hour + 1) % 24:02d}:00"
    page.keyboard.press("Escape")
    page.locator('[data-card="donut"] svg.ch [data-pick]').first.focus()
    page.keyboard.press("Enter")
    part = dialog(page)
    assert part["title"].endswith(" · Today") and len({r["cat"] for r in part["rows"]}) == 1
    page.keyboard.press("Escape")
    page.click('.tabs [data-tab="switches"]')
    page.wait_for_selector('[data-pane="switches"] svg.ch [data-pick]', timeout=8000)
    peak = page.locator('[data-pane="switches"] svg.ch path.ch-bar.peak')
    assert peak.count() == 1
    click(page, '[data-pane="switches"] svg.ch [data-pick]')
    d = dialog(page)
    counts = [int(re.match(r"(\d+) switch", r["nums"]).group(1)) for r in d["rows"]]
    assert counts == sorted(counts, reverse=True) and d["title"].startswith("Today, ")


def test_a_rows_chip_opens_the_category_list_and_its_button_opens_screen_time(shell, page, harness):
    open_dash(shell, page)
    click(page, '[data-card="week"] svg.ch [data-pick="5"]')
    dialog(page)
    page.locator("#dlg .ud-row .ud-chip").first.click()
    page.wait_for_selector("#dlg #menu:not([hidden]) button", timeout=8000)
    assert page.locator("#dlg #menu").inner_text().count("Not assigned") >= 1
    page.keyboard.press("Escape")
    row = page.locator("#dlg .ud-row").first
    kind = "apps" if row.get_attribute("data-key").startswith("app:") else "websites"
    row.locator('[data-act="open"]').click()
    page.wait_for_function(f"document.querySelector('.tabs [data-tab=\"{kind}\"]')?.getAttribute('aria-selected') === 'true'", timeout=8000)
    assert page.locator('[data-seg="range"] [aria-pressed="true"]').first.get_attribute("data-v") == "Yesterday"


def test_the_dashboard_raises_no_resize_observer_loop_error(page, harness):
    page.add_init_script(WINDOW_ERRORS)
    from harness import open_shell
    open_shell(page, harness, 1500, 900, "dashboard")
    page.wait_for_selector('[data-card="week"] svg.ch', timeout=8000)
    page.wait_for_timeout(2500)
    assert page.evaluate("window.__errs") == []
