"""R18: Blocking page shell + Overview + save bar + Emergency unlock dialog (js/pages/blocking.js, blocking/overview.js,
emergency.js, draft.js) in Chrome against the REAL Python Api on a temporary database (see harness.py).

What is checked: the list (rows, group boxes, statuses, the Disabled section), the menus and two-click Remove, that a
removal while Anti-Bypass is locked opens the challenge and the row stays, the save bar's "what changed" and Discard,
filter / search on 200 rows, live pushes, the emergency dialog (kinds, items, errors, the success notice), the Locked strip,
the entry points, and the numbers (first open, search, scroll, nothing running while hidden).

What can only be proven on Windows: the page inside WebView2 (this is Chrome), real app / site icons."""
from datetime import timedelta

import pytest

import antibypass as ab
import emergency
from harness import NOW, UiHarness
from rules import make_schedule

HOURS_NOW = make_schedule("block", [(list(range(7)), "15:00", "18:00")])
HOURS_LATER = make_schedule("block", [(list(range(7)), "20:00", "22:00")])


def wait_for(page, js, timeout=6000):
    page.wait_for_function(js, timeout=timeout)


def open_page(shell, page, **kw):
    shell(route="blocking", **kw)
    page.wait_for_selector(".bo-row", timeout=8000)
    return page


LIVE = "#bo-list > .vl-row:not([hidden])"
BY_PLACE = "els => els.sort((a, b) => a._i - b._i)"          # (the nodes of a virtual list are moved, not re-ordered in the DOM)


def names(page):
    """The names in the rows that are in view, top to bottom."""
    return page.eval_on_selector_all(LIVE, f"els => ({BY_PLACE})(els).map(e => e.querySelector('.name b').textContent)")


def listed(name):
    """JS: is a row called `name` in view?"""
    return f"[...document.querySelectorAll('{LIVE}')].some(r => r.querySelector('.name b').textContent === '{name}')"


def row(page, name):
    return page.locator(f'{LIVE}:has(.name b:text-is("{name}"))').first


def option(page, name, label):
    r = row(page, name)
    r.scroll_into_view_if_needed()
    page.wait_for_timeout(120)                  # (a scroll event is 1 frame late, and a scroll closes an open menu)
    r.get_by_role("button", name="More options").click()
    return page.locator("#menu").get_by_role("menuitem", name=label, exact=True)


def removal(page, name):
    option(page, name, "Remove").click()
    return page.locator("#menu").get_by_role("menuitem", name="Confirm", exact=True)


def kinds_of_rows(page):
    return page.eval_on_selector_all(LIVE, f"els => ({BY_PLACE})(els).map(e => e.dataset.t)")


def status_of(page, name):
    """The status a row shows, whole: the column's tooltip ("Blocked (until 17:00)"); "" when it shows none."""
    return row(page, name).locator(".bo-st").get_attribute("title")


def open_group(page, name):
    """Open a group's row: its members are listed under it."""
    row(page, name).locator(".name b").click()
    wait_for(page, f"[...document.querySelectorAll('{LIVE}')].some(r => r.dataset.t === 'ghead' && "
                   f"r.getAttribute('aria-expanded') === 'true' && r.querySelector('.name b').textContent === '{name}')")


def lock(harness, **kw):
    ab.save(harness.db, {**ab.settings(harness.db), "phrase": True, "length": 30, **kw})


def autosave(harness, on):
    harness.db.set_setting("ui.autosave", "1" if on else "0")


def item_id(harness, name):
    return next(i["id"] for i in harness.db.list_items() if i["display_name"] == name)


def saved_names(harness):
    return sorted(i["display_name"] for i in harness.db.list_items())


def dialog_open(page):
    return page.evaluate("document.getElementById('dlg').open")


def dialog_closed(page, timeout=8000):
    """Wait until the dialog is closed AND its OK / close result has been handled. `open` turns false the moment dialog.close()
    runs, but the page handles the result (onClose) in the dialog's 'close' event, a task later - and then empties the dialog.
    Reading the page between those two (a busy machine) sees the old state, so wait for the emptied dialog."""
    wait_for(page, "(() => { const d = document.getElementById('dlg'); return !d.open && d.childElementCount === 0; })()", timeout)


def type_challenge(page):
    page.wait_for_selector("#dlg[open] textarea.typed", timeout=5000)
    text = page.evaluate("document.querySelector('.ch-phrase').textContent")
    page.focus("#dlg textarea.typed")
    page.keyboard.type(text, delay=45)
    page.keyboard.press("Enter")
    dialog_closed(page)


def settle(page):
    """Let the page finish what a click started (a call and its reload)."""
    page.evaluate("() => new Promise((r) => setTimeout(r, 250))")


def drain(harness, page):
    """Deliver what Python pushed (the agent's Publisher does this in the real app)."""
    pushed, harness.pushed[:] = list(harness.pushed), []
    for event, payload in pushed:
        page.evaluate("([e, p]) => window.ld.push([[e, p]])", [event, payload])


@pytest.fixture
def pushes(harness):
    """What Python pushes to the page is collected here (the agent's Publisher delivers it in the real app)."""
    harness.pushed = []
    harness.ctx.publish = lambda event, payload=None, key=None: harness.pushed.append((event, payload))
    return harness.pushed


# ================================================================ the page and its list

def test_the_page_opens_on_overview_with_the_list(shell, page, harness):
    open_page(shell, page)
    assert page.inner_text(".bk .page-h h1") == "Blocking"
    assert page.eval_on_selector_all('.bk .tabs [role="tab"]', "els => els.map(e => e.textContent)") == \
        ["Overview", "Groups", "Add", "Site protection", "Calendar"]
    assert page.get_attribute('[data-tab="overview"]', "aria-selected") == "true"
    assert page.inner_text('[data-k="title"]') == "Everything blocked (6)"
    assert "Fun" in names(page) and "Discord" in names(page) and "Steam" in names(page)
    # a group is 1 row, and the arrow opens the members directly below
    kinds = kinds_of_rows(page)
    assert kinds.count("ghead") == 1 and kinds.count("member") == 0
    assert row(page, "Fun").locator(".name > span").inner_text().startswith("3 members")
    open_group(page, "Fun")
    kinds = kinds_of_rows(page)
    assert kinds.count("member") == 3 and kinds.index("ghead") + 1 == kinds.index("member")
    assert page.locator('.vl-row[data-t="member"]:not([hidden]) .name b').all_inner_texts() == ["Reddit", "Twitch", "YouTube"]
    # the loose rows carry what Python worked out: a rule is its kind's tile and its words, the whole rule as the tooltip
    assert status_of(page, "X") == "Blocked"
    discord = row(page, "Discord")
    assert discord.locator(".bchip .kic.k-temp").count() == 1
    assert any(t.startswith("Temporary") for t in discord.locator(".bchip").evaluate_all("els => els.map(e => e.title)"))
    assert discord.get_by_role("button", name="More options").is_visible()
    assert discord.locator(".name > span").inner_text().startswith("app · discord.exe")
    assert page.locator(".bo-type").count() == 0                                       # (the line under the name has the kind)
    # statuses: a member shows its own only when it differs from what most of its group shares
    assert status_of(page, "Twitch").startswith("Blocked (until 17:00")
    assert status_of(page, "Reddit") == ""
    assert status_of(page, "Fun") == "1 of 3 blocked now"
    # what has no PC backend is not there
    for text in ("Gray screen", "Mute it", "Island"):
        assert page.locator(f"text={text}").count() == 0


def test_a_group_row_wears_the_groups_icon_and_colour_and_a_loose_row_does_not(shell, page, harness):
    g = next(g for g in harness.db.list_groups() if g["name"] == "Fun")
    harness.db.update_group(g["id"], g["name"], g["rules"], g["members"], False, None, {"icon": "car", "color": "blue"})
    open_page(shell, page)
    head = row(page, "Fun").locator(".bo-ic")
    assert head.locator(".bo-tile use").get_attribute("href") == "#i-car"
    assert "bo-grp" in head.get_attribute("class") and "hue-blue" in head.locator(".aic").get_attribute("class")   # (the tile in its color)
    assert row(page, "Fun").locator(".name .dot").count() == 0                         # (the tile has the color: no dot by the name)
    loose = row(page, "Discord")
    assert "bo-grp" not in loose.locator(".bo-ic").get_attribute("class") and "hue-" not in loose.locator(".bo-ic .aic").get_attribute("class")



def test_a_members_name_is_as_far_from_its_icon_as_a_loose_items(shell, page, harness):
    open_page(shell, page)
    open_group(page, "Fun")
    page.wait_for_function(f"() => {listed('Reddit')}")
    gap = "r => r.querySelector('.name b').getBoundingClientRect().left - r.querySelector('.bo-ic .aic').getBoundingClientRect().right"
    assert row(page, "Reddit").evaluate(gap) == pytest.approx(row(page, "Discord").evaluate(gap), abs=0.5)


def test_the_list_is_a_virtual_list(shell, page, harness):
    open_page(shell, page)
    assert page.evaluate("document.querySelector('#bo-list').classList.contains('vlist')")


def test_empty_state(shell, page, harness):
    for item in harness.db.list_items():
        harness.db.remove_item(item["id"])
    for group in harness.db.list_groups():
        harness.db.remove_group(group["id"])
    shell(route="blocking")
    page.wait_for_selector('[data-k="empty"]:not([hidden])', timeout=8000)
    assert "Nothing blocked yet" in page.inner_text('[data-k="empty"]') and "Use + Add" in page.inner_text('[data-k="empty"]')
    assert page.is_hidden('[data-k="card"]')
    page.click('[data-k="add2"]')
    page.wait_for_selector('[data-tab="add"][aria-selected="true"]')


def test_another_tab_replaces_overview_and_overview_is_shown_again_on_return(shell, page, harness):
    open_page(shell, page)
    page.click('[data-tab="groups"]')
    page.wait_for_selector('[data-pane="groups"]:not([hidden])')
    assert page.is_hidden('[data-pane="overview"]')
    assert "Coming soon" not in page.inner_text('[data-pane="groups"]')                # (every tab is built now)
    wait_for(page, "document.querySelector('[data-pane=\"groups\"]').textContent.includes('Fun')")        # the seeded group is listed
    page.click('#nav [data-nav="dashboard"]')
    page.click('#nav [data-nav="blocking"]')
    page.wait_for_selector('[data-pane="overview"]:not([hidden])')
    assert page.get_attribute('[data-tab="overview"]', "aria-selected") == "true"        # always Overview again


def test_the_tabs_follow_the_arrow_keys(shell, page, harness):
    open_page(shell, page)
    page.focus('[data-tab="overview"]')
    page.keyboard.press("ArrowRight")
    assert page.get_attribute('[data-tab="groups"]', "aria-selected") == "true"
    page.keyboard.press("ArrowLeft")
    assert page.get_attribute('[data-tab="overview"]', "aria-selected") == "true"


# ================================================================ the disabled ones, sorting

def test_disabled_items_and_groups_are_listed_last(shell, page, harness):
    autosave(harness, True)
    harness.db.write("UPDATE blocked_items SET disabled = 1 WHERE display_name = 'Steam'")
    open_page(shell, page)
    assert "Steam" not in names(page)[:-3]
    kinds = kinds_of_rows(page)
    assert kinds[-2:] == ["dhead", "drow"]
    assert page.locator('.vl-row[data-t="dhead"] .name b').text_content() == "Disabled (1)"
    assert page.locator('.vl-row[data-t="drow"] .name b').inner_text() == "Steam"
    assert page.inner_text('[data-k="title"]') == "Everything blocked (5)"


def test_the_sort_menu_remembers_the_choice(shell, page, harness):
    open_page(shell, page)
    assert page.inner_text('[data-k="sort"]') == "Blocked now first"
    page.click('[data-k="sortbtn"]')
    assert page.locator("#menu button").all_inner_texts() == ["Blocked now first", "Next block", "Date added", "Name"]
    page.click('#menu button:has-text("Name")')
    wait_for(page, "document.querySelector('[data-k=\"sort\"]').textContent === 'Name'")
    assert harness.db.get_setting("ui.blocking.sort") == "Name"
    order = [n for n in names(page) if n not in ("Reddit", "Twitch", "YouTube")]
    assert order == sorted(order, key=str.lower)
    # a fresh visit has the same order
    shell(route="blocking")
    page.wait_for_selector(".bo-row")
    assert page.inner_text('[data-k="sort"]') == "Name"


# ================================================================ filter and search

def test_the_filters_and_the_search(shell, page, harness):
    open_page(shell, page)
    page.click('[data-filter="groups"]')
    assert names(page) == ["Fun"]                                                      # (a group is still 1 row)
    page.click('[data-filter="apps"]')
    assert names(page) == ["Discord", "Steam"]
    page.click('[data-filter="sites"]')
    assert "Discord" not in names(page) and "X" in names(page)
    page.click('[data-filter="block"]')
    assert "X" in names(page) and "Steam" not in names(page)
    page.click('[data-filter="all"]')
    page.fill('[data-k="search"]', "twitch")
    wait_for(page, "document.querySelectorAll('.vl-row:not([hidden])').length === 2")
    assert names(page) == ["Fun", "Twitch"]                                            # a member matches: its group opens on it
    page.fill('[data-k="search"]', "zzzz")
    page.wait_for_selector('[data-k="nomatch"]:not([hidden])')
    page.fill('[data-k="search"]', "")
    wait_for(page, "document.querySelectorAll('.vl-row:not([hidden])').length === 4")
    assert page.is_hidden('[data-k="nomatch"]')


# ================================================================ removing, the draft, the save bar

def test_remove_is_two_clicks_and_saves_at_once_with_auto_save(shell, page, harness):
    autosave(harness, True)
    open_page(shell, page)
    btn = option(page, "Steam", "Remove")
    btn.click()
    btn = page.locator("#menu").get_by_role("menuitem", name="Confirm", exact=True)
    assert btn.is_visible()
    assert saved_names(harness).count("Steam") == 1
    btn.click()
    wait_for(page, "!" + listed("Steam"))
    assert "Steam" not in saved_names(harness)
    assert page.inner_text('[data-k="notice"]') == "Steam removed"                    # (auto-save on: nothing to press)
    assert page.inner_text('[data-k="title"]') == "Everything blocked (5)"


def test_remove_with_auto_save_off_waits_for_save_and_the_save_bar_says_what_changed(shell, page, harness):
    autosave(harness, False)
    open_page(shell, page)
    assert page.is_hidden("#sb-discard") and page.is_disabled("#sb-save") and page.inner_text("#sb-save") == "Saved"
    removal(page, "Steam").click()
    wait_for(page, "!" + listed("Steam"))
    assert page.inner_text('[data-k="notice"]') == "Steam removed. Press Save changes to apply."
    assert saved_names(harness).count("Steam") == 1                                    # not applied yet
    wait_for(page, "document.querySelector('#sb-text').textContent.includes('Removed Steam')")
    assert page.inner_text("#sb-text") == "Unsaved changes · Removed Steam"
    assert page.is_visible("#sb-discard") and page.inner_text("#sb-save") == "Save changes" and not page.is_disabled("#sb-save")
    # Discard puts the row back and clears the bar
    page.click("#sb-discard")
    wait_for(page, listed("Steam"))
    wait_for(page, "document.querySelector('#sb-text').textContent === ''")
    assert page.is_hidden("#sb-discard") and page.inner_text("#sb-save") == "Saved"
    assert "Steam" in saved_names(harness)


def test_save_applies_the_waiting_change(shell, page, harness):
    autosave(harness, False)
    open_page(shell, page)
    removal(page, "Steam").click()
    wait_for(page, "document.querySelector('#sb-save').textContent === 'Save changes'")
    page.click("#sb-save")
    wait_for(page, "document.querySelector('#sb-save').textContent === 'Saved'")
    assert "Steam" not in saved_names(harness)


def test_remove_while_locked_opens_the_challenge_and_the_row_stays(shell, page, harness):
    autosave(harness, True)
    lock(harness)
    open_page(shell, page)
    removal(page, "Steam").click()
    page.wait_for_selector("#dlg[open] .ch-phrase", timeout=5000)
    assert "Remove Steam" in page.inner_text("#dlg .ch-changes")
    assert row(page, "Steam").is_visible() and "Steam" in saved_names(harness)         # the row stays while it asks
    page.keyboard.press("Escape")                                                      # cancel
    dialog_closed(page)
    settle(page)
    assert row(page, "Steam").is_visible() and "Steam" in saved_names(harness)
    assert page.is_hidden("#sb-discard")                                               # (auto-save: the edit was thrown away)
    # again, and this time type the phrase
    removal(page, "Steam").click()
    type_challenge(page)
    wait_for(page, "!" + listed("Steam"))
    assert "Steam" not in saved_names(harness)
    assert page.inner_text('[data-k="notice"]') == "Steam removed"


def _locked_with_a_waiting_removal(shell, page, harness):
    """Anti-Bypass locked, auto-save off, and Steam's removal waiting in the draft (no challenge yet: it asks at Save)."""
    autosave(harness, False)
    lock(harness)
    open_page(shell, page)
    removal(page, "Steam").click()
    wait_for(page, "document.querySelector('#sb-save').textContent === 'Save changes'")
    assert "Steam" in saved_names(harness) and not dialog_open(page)


def test_the_save_bar_asks_the_challenge_and_saves_once_it_is_typed(shell, page, harness, pushes):
    _locked_with_a_waiting_removal(shell, page, harness)
    page.click("#sb-save")
    page.wait_for_selector("#dlg[open] .ch-phrase", timeout=5000)
    assert "Steam" in saved_names(harness)                                             # nothing is saved while it asks
    type_challenge(page)
    drain(harness, page)                                                               # (the agent pushes "saved"; the bar follows)
    wait_for(page, "document.querySelector('#sb-save').textContent === 'Saved'")
    assert "Steam" not in saved_names(harness)
    assert page.is_hidden("#sb-discard")


def test_cancelling_the_save_bars_challenge_saves_nothing_and_keeps_the_draft(shell, page, harness):
    _locked_with_a_waiting_removal(shell, page, harness)
    page.click("#sb-save")
    page.wait_for_selector("#dlg[open] .ch-phrase", timeout=5000)
    page.keyboard.press("Escape")
    dialog_closed(page)
    settle(page)
    assert "Steam" in saved_names(harness)
    assert page.inner_text("#sb-save") == "Save changes" and not page.is_disabled("#sb-save") and page.is_visible("#sb-discard")
    assert page.inner_text("#sb-text") == "Unsaved changes · Removed Steam"             # the draft is still waiting


def test_removing_a_group_and_disabling_it(shell, page, harness):
    autosave(harness, True)
    open_page(shell, page)
    option(page, "Fun", "Disable").click()
    wait_for(page, "document.querySelector('.vl-row[data-t=\"dhead\"]') !== null")
    assert page.inner_text('[data-k="notice"]') == "Group Fun disabled"
    assert harness.db.list_groups()[0]["disabled"] == 1
    assert page.locator('.vl-row[data-t="drow"] .name b').all_inner_texts()[-1] == "Fun (group)"
    # members of a disabled group are loose rows with "Fun · disabled" and the group tile
    assert "Fun · disabled" in row(page, "Twitch").locator(".bo-chips").inner_text()
    # edit it back on from the Disabled list: the Groups tab is asked to open that group
    option(page, "Fun (group)", "Edit").click()
    page.wait_for_selector('[data-tab="groups"][aria-selected="true"]')


def test_a_refused_change_shows_why(shell, page, harness):
    open_page(shell, page)
    got = page.evaluate("""async () => { const d = await import('/js/draft.js');
        const r = await d.draftCall('draft_remove_item', 99999); return [r === d.FAILED, document.getElementById('toast').textContent]; }""")
    assert got[0] is True and "That item is already gone." in got[1]


def test_remove_group_is_two_clicks(shell, page, harness):
    autosave(harness, True)
    harness.db.add_group("Spare", [{"rule_type": "permanent"}], {})
    open_page(shell, page)
    btn = option(page, "Spare", "Remove")
    btn.click()
    page.locator("#menu").get_by_role("menuitem", name="Confirm", exact=True).click()
    wait_for(page, "!" + listed("Spare"))
    assert [g["name"] for g in harness.db.list_groups()] == ["Fun"]
    assert page.inner_text('[data-k="notice"]') == "Group Spare removed"


def test_a_reused_row_never_stays_armed(shell, page, harness):
    autosave(harness, True)
    open_page(shell, page)
    btn = option(page, "Steam", "Remove")
    btn.click()
    assert page.locator("#menu").get_by_role("menuitem", name="Confirm").is_visible()
    page.click('[data-filter="groups"]')                                               # the nodes are reused for other rows
    page.click('[data-filter="all"]')
    assert page.locator("#menu").is_hidden()


# ================================================================ alerts and edit menus

def test_the_alerts_menu_sets_default_on_off(shell, page, harness):
    autosave(harness, True)
    open_page(shell, page)
    option(page, "Steam", "Blocked-visit alerts").click()
    assert page.locator("#menu button").all_inner_texts() == ["Default", "On", "Off"]
    assert page.locator('#menu button:has-text("Default") .mk').count() == 1
    page.click('#menu button:has-text("Off")')
    wait_for(page, "[...document.querySelectorAll('.vl-row')].some(r => r._row?.e?.name === 'Steam' && r._row.e.notify === 'off')")
    assert next(i for i in harness.db.list_items() if i["display_name"] == "Steam")["notify"] == "off"
    option(page, "Steam", "Blocked-visit alerts").click()
    page.click('#menu button:has-text("Default")')
    wait_for(page, "[...document.querySelectorAll('.vl-row')].some(r => r._row?.e?.name === 'Steam' && r._row.e.notify === null)")
    assert next(i for i in harness.db.list_items() if i["display_name"] == "Steam")["notify"] is None


def test_edit_opens_the_add_tab_and_a_member_click_does_too(shell, page, harness):
    open_page(shell, page)
    option(page, "Steam", "Edit").click()
    page.wait_for_selector('[data-tab="add"][aria-selected="true"]')
    page.click('[data-tab="overview"]')
    page.wait_for_selector('[data-pane="overview"]:not([hidden])')
    open_group(page, "Fun")
    row(page, "Twitch").locator(".name b").click()                                       # a member line
    page.wait_for_selector('[data-tab="add"][aria-selected="true"]')


def test_edit_with_groups_is_a_menu_with_the_groups(shell, page, harness):
    harness.db.write("UPDATE block_groups SET disabled = 1")           # its members are loose rows, still "in group Fun"
    open_page(shell, page)
    btn = option(page, "Twitch", "Edit")
    assert btn.inner_text() == "Edit"
    btn.click()
    assert page.locator("#menu button").all_inner_texts() == ["Edit its blockers", "Edit group Fun"]
    page.click('#menu button:has-text("Edit group Fun")')
    page.wait_for_selector('[data-tab="groups"][aria-selected="true"]')


def test_the_add_button_and_help(shell, page, harness):
    open_page(shell, page)
    page.click('[data-k="help"]')
    assert page.inner_text("#dlg h2") == "About this list" and "a red dot marks rules that are blocking now." in page.inner_text("#dlg")
    page.keyboard.press("Escape")
    dialog_closed(page)
    page.click('[data-k="add"]')
    page.wait_for_selector('[data-tab="add"][aria-selected="true"]')


# ================================================================ the Locked strip

def test_no_strip_when_nothing_is_locked(shell, page, harness):
    open_page(shell, page)
    assert page.is_hidden('[data-k="lock"]')


def test_the_locked_strip(shell, page, harness):
    lock(harness)
    open_page(shell, page)
    assert page.is_visible('[data-k="lock"]') and "Locked" in page.inner_text('[data-k="lock"]')
    assert page.is_enabled('[data-k="lock"] button') and page.inner_text('[data-k="lock"] button') == "Unlock to edit"
    page.click('[data-k="lock"] button')
    type_challenge(page)
    wait_for(page, "document.querySelector('[data-k=\"lock\"]').hidden")                 # unlocked: the strip goes


def test_the_locked_strip_when_closed_has_a_disabled_button(shell, page, harness):
    ab.save(harness.db, {**ab.settings(harness.db), "phrase": True, "hours": True})
    open_page(shell, page)
    assert page.is_visible('[data-k="lock"]')
    assert "only during the allowed hours" in page.inner_text('[data-k="lock"]')
    assert page.is_disabled('[data-k="lock"] button')


# ================================================================ entry points

def test_the_entry_points_other_pages_use(shell, page, harness):
    shell(route="dashboard")
    page.wait_for_selector(".page-host")
    page.evaluate("""async () => { window.BK = await import('/js/pages/blocking.js'); }""")
    page.evaluate("window.BK.editItem(%d)" % item_id(harness, "Steam"))
    page.wait_for_selector('[data-tab="add"][aria-selected="true"]')
    assert page.get_attribute('#nav [data-nav="blocking"]', "aria-current") == "page"
    page.evaluate("window.BK.editGroup(5)")
    page.wait_for_selector('[data-tab="groups"][aria-selected="true"]')
    page.evaluate("window.BK.addPrefilled({site: ['Reddit', 'reddit.com']})")
    page.wait_for_selector('[data-tab="add"][aria-selected="true"]')
    page.evaluate("window.BK.confirm('Thing added')")
    assert page.inner_text('[data-k="notice"]') == "Thing added"                     # (auto-save is on: nothing to press)
    page.evaluate("window.BK.confirm('Thing added', true)")
    assert page.inner_text('[data-k="notice"]') == "Thing added"


def test_confirm_says_to_press_save_when_auto_save_is_off(shell, page, harness):
    autosave(harness, False)
    open_page(shell, page)
    page.evaluate("async () => { window.BK = await import('/js/pages/blocking.js'); }")
    page.evaluate("window.BK.confirm('Thing added')")
    assert page.inner_text('[data-k="notice"]') == "Thing added. Press Save changes to apply."
    page.evaluate("window.BK.confirm('Thing added', true)")
    assert page.inner_text('[data-k="notice"]') == "Thing added"


def test_the_notice_goes_after_five_seconds(shell, page, harness):
    open_page(shell, page)
    page.evaluate("async () => { window.BK = await import('/js/pages/blocking.js'); window.BK.confirm('Gone soon'); }")
    assert page.is_visible('[data-k="notice"]')
    wait_for(page, "document.querySelector('[data-k=\"notice\"]').hidden", 7000)


# ================================================================ live updates

def test_pushes_reload_what_changed_and_nothing_else(shell, page, harness, push):
    autosave(harness, True)
    open_page(shell, page)
    settle(page)
    count = lambda: harness.rpc_count("blocking_overview_get")                        # noqa: E731
    n = count()
    push("draft", {"dirty": False, "autosave": True, "change_summary": "", "blocks": False})
    settle(page)
    assert count() == n                                                                # a settings edit: no reload
    push("draft", {"dirty": False, "autosave": True, "change_summary": "", "what": "saved"})
    settle(page)
    assert count() == n + 1
    push("blocks_changed", {"rev": 9})
    settle(page)
    assert count() == n + 2
    page.evaluate("""() => window.ld.push([["blocks_changed", {rev: 10}], ["draft", {dirty: false, autosave: true, change_summary: ""}]])""")
    settle(page)
    assert count() == n + 3                                                            # two pushes together reload once
    # a status push that does not touch the blocks changes nothing; one that does reloads (once per change)
    push("status", {"mode": None})
    settle(page)
    assert count() == n + 3
    push("status", {"blocks": {"count": 1, "total": 6, "next_change": None, "rev": 77}})
    settle(page)
    assert count() == n + 4
    push("status", {"blocks": {"count": 1, "total": 6, "next_change": None, "rev": 77}})
    settle(page)
    assert count() == n + 4
    push("status", {"running": False})                                              # the service stopped: "Pending · service off"
    settle(page)
    assert count() == n + 5
    push("status", {"pause": {"started": "2026-10-11T15:00:00", "until": "2026-10-11T16:00:00", "silent": False}})
    settle(page)
    assert count() == n + 6


def test_a_change_made_elsewhere_shows_up(shell, page, harness, push):
    open_page(shell, page)
    harness.db.write("UPDATE blocked_items SET display_name = 'Steam Deck' WHERE display_name = 'Steam'")
    push("blocks_changed", {"rev": 5})
    wait_for(page, listed("Steam Deck"))


def test_the_emergency_button_follows_the_setting(shell, page, harness, push):
    open_page(shell, page)
    assert page.is_visible('[data-k="emergency"]')
    push("status", {"emergency": {"enabled": False, "usable": False, "left": 0, "kinds": []}})
    wait_for(page, "document.querySelector('[data-k=\"emergency\"]').hidden")
    push("status", {"emergency": {"enabled": True, "usable": True, "left": 3, "kinds": []}})
    wait_for(page, "!document.querySelector('[data-k=\"emergency\"]').hidden")


def test_the_emergency_button_is_not_there_when_it_is_turned_off(shell, page, harness):
    harness.db.set_setting("emergency.enabled", "0")
    open_page(shell, page)
    assert page.is_hidden('[data-k="emergency"]')


def test_countdowns_tick_without_asking_python(shell, page, harness):
    harness.db.add_item("Late", ["late.example"], "site", "manual", [{"rule_type": "scheduled", "schedule": HOURS_NOW}])
    twitch = next(i for i in harness.db.list_items() if i["display_name"] == "Twitch")
    emergency.unlock(harness.db, [twitch], NOW, tier=emergency.LEGACY_TIER)
    open_page(shell, page)
    open_group(page, "Fun")
    assert status_of(page, "Twitch") == "Unlocked · 20m left"
    n = harness.rpc_count()
    page.wait_for_timeout(2600)
    assert harness.rpc_count() == n                                                     # no polling
    # the text is worked out from the end time on the page's own clock
    page.evaluate("""() => { const b = [...document.querySelectorAll('.vl-row')].find(r => r.querySelector('.name b').textContent === 'Twitch');
      b._row.e.status.until = '2026-10-11T15:50:00'; }""")
    wait_for(page, "[...document.querySelectorAll('.vl-row')].some(r => r.querySelector('.name b').textContent === 'Twitch' && r.querySelector('.bo-st').title === 'Unlocked · 7m left')", 3000)


# ================================================================ the emergency dialog

def emergency_open(page):
    page.click('[data-k="emergency"]')
    page.wait_for_selector("#dlg[open] .em-kind", timeout=5000)


def test_the_emergency_dialog_lists_durations_and_no_extra_choices(shell, page, harness):
    emergency.save_tiers(harness.db, [{"id": "a", "uses": 3, "per": "week", "minutes": 20},
                                      {"id": "b", "uses": 1, "per": "day", "minutes": 60}])
    open_page(shell, page)
    emergency_open(page)
    assert page.inner_text("#dlg h2") == "Emergency unlock"
    kinds = page.locator(".em-kind").all_inner_texts()
    assert "20 min" in kinds[0] and "3 of 3 left this week" in kinds[0] and "resets Mon 12 Oct 00:00" in kinds[0]
    assert "60 min" in kinds[1] and "1 of 1 left today" in kinds[1]
    assert page.is_checked('.em-kind input[value="a"]')                                 # the shortest one is chosen
    assert page.locator('#dlg input[type="checkbox"]').count() == 0
    assert "Lift all personal app and site blocks" in page.inner_text("#dlg")
    assert page.inner_text("#dlg .dlg-f .btn-primary") == "Unlock for 20 min"
    page.check('.em-kind input[value="b"]', force=True)
    assert page.inner_text("#dlg .dlg-f .btn-primary") == "Unlock for 60 min"


def test_unlock_two_clicks_one_use_and_the_success_notice(shell, page, harness):
    emergency.save_tiers(harness.db, [{"id": "a", "uses": 2, "per": "week", "minutes": 5}])
    open_page(shell, page)
    emergency_open(page)
    btn = page.locator("#dlg .dlg-f .btn-primary")
    assert btn.inner_text() == "Unlock for 5 min"
    btn.click()
    assert btn.inner_text() == "Confirm (uses 1 of 2)"
    btn.click()
    dialog_closed(page)
    wait_for(page, "document.querySelector('[data-k=\"notice\"]').textContent.includes('lifted')")
    assert page.inner_text('[data-k="notice"]') == "Personal blocks lifted until 15:47"
    unlocks = harness.db.unlocks_since(NOW - timedelta(days=1))
    assert len(unlocks) == 1 and unlocks[0]["all_blocks"] and unlocks[0]["until"] == NOW + timedelta(minutes=5)
    wait_for(page, "[...document.querySelectorAll('.vl-row')].some(r => r.querySelector('.name b').textContent === 'X' && r.querySelector('.bo-st').title.startsWith('Unlocked'))")


def test_a_kind_with_no_uses_left_cannot_be_picked(shell, page, harness):
    emergency.save_tiers(harness.db, [{"id": "a", "uses": 1, "per": "week", "minutes": 5}])
    twitch = next(i for i in harness.db.list_items() if i["display_name"] == "Twitch")
    emergency.unlock(harness.db, [twitch], NOW, tier="a")
    open_page(shell, page)
    emergency_open(page)
    assert page.is_disabled('.em-kind input[value="a"]')
    assert "none left" in page.inner_text(".em-kind")
    assert page.locator("#dlg .dlg-f .btn-primary").count() == 0
    assert "No emergency unlocks left until Mon 12 Oct 00:00." in page.inner_text("#dlg .dlg-f")


# ================================================================ 200 items: virtual list, search, speed

@pytest.fixture
def big(browser, tmp_path):
    (tmp_path / "big").mkdir()
    h = UiHarness(tmp_path / "big", days=3, extra_items=200)
    for g in range(20):
        ids = [i["id"] for i in h.db.list_items() if i["display_name"].startswith("Site ")][g * 5:g * 5 + 5]
        h.db.add_group(f"Group {g:02d}", [{"rule_type": "time_limit", "daily_limit_min": 90}], {i: {} for i in ids})
    h.pushed = []
    from perfkit import open_page as new_page
    ctx, page = new_page(browser, h)
    yield h, page
    errors = list(page.errors)
    ctx.close()
    h.stop()
    assert not errors, errors


def test_200_items_are_a_few_dozen_rows_and_search_is_fast(big):
    harness, page = big
    from harness import open_shell
    open_shell(page, harness, route="blocking")
    page.wait_for_selector(".bo-row", timeout=10000)
    assert page.inner_text('[data-k="title"]') == "Everything blocked (206)"
    live = page.evaluate("document.querySelectorAll('#bo-list > .vl-row').length")
    assert live < 45, live                                                           # (a virtual list: not 300 rows)
    total = page.evaluate("document.querySelector('#bo-list').scrollHeight")
    assert total > 100 * 40                                                          # (126 rows: each of the 20 groups is one)
    # search: from the key press to the next frame, after the 120 ms debounce
    for text in ("site 17", "group 03", "x"):
        took = page.evaluate("""async (text) => {
            const box = document.querySelector('[data-k="search"]');
            box.value = text;
            const t0 = performance.now();
            box.dispatchEvent(new Event('input', { bubbles: true }));
            await new Promise((r) => setTimeout(r, 135));                              // the debounce (120 ms) has fired
            const t1 = performance.now();
            await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
            return [performance.now() - t1, t1 - t0]; }""", text)
        print(f"search {text!r}: {took[0]:.1f} ms after the debounce")
        assert took[0] < 60, took
    page.fill('[data-k="search"]', "")
    for f in ("block", "low", "apps", "sites", "groups", "all"):
        ms = page.evaluate("""async (f) => { const t0 = performance.now(); document.querySelector(`[data-filter="${f}"]`).click();
            await new Promise((r) => requestAnimationFrame(() => r())); return performance.now() - t0; }""", f)
        assert ms < 60, (f, ms)


def test_scrolling_200_items_is_smooth(big, capsys):
    harness, page = big
    from harness import Perf, open_shell
    open_shell(page, harness, route="blocking")
    page.wait_for_selector(".bo-row", timeout=10000)
    r = Perf(page).scroll_frames("#bo-list", seconds=2.0, probe="#bo-list > .vl-row:not([hidden])")
    print(f"scroll 200 items: {r}")
    assert r["live_max"] < 45 and r["max_ms"] < 100


def test_the_first_open_is_fast(shell, page, harness, perf, capsys):
    shell(route="dashboard")
    page.wait_for_selector(".page-host")
    ms = perf.click_until('#nav [data-nav="blocking"]', ".bo-row", 4000)
    print(f"Blocking first open: {ms:.0f} ms")
    assert 0 < ms < 400
    page.click('#nav [data-nav="dashboard"]')
    ms = perf.click_to_frame('#nav [data-nav="blocking"]')
    print(f"Blocking re-show: {ms:.0f} ms")
    assert ms < 100


def test_nothing_runs_while_the_window_is_hidden(shell, page, harness, perf):
    open_page(shell, page)
    settle(page)
    perf.set_hidden(True)
    page.wait_for_timeout(300)
    perf.reset_timer_calls()
    n = len(harness.calls)
    page.wait_for_timeout(2500)
    assert sum(perf.timer_calls().values()) == 0 and len(harness.calls) == n
    perf.set_hidden(False)


# ================================================================ looks

@pytest.mark.parametrize("theme", ["dark", "amoled", "light"])
def test_no_console_errors_in_any_theme_and_a_narrow_window(shell, page, harness, theme):
    harness.db.set_setting("ui.theme", theme)
    open_page(shell, page, width=1000, height=650)
    page.evaluate("t => document.documentElement.dataset.theme = t", theme)
    assert page.locator(".bo-row").count() > 3
    page.click('[data-k="emergency"]')
    page.wait_for_selector("#dlg[open] .em-kind")
    page.keyboard.press("Escape")
    dialog_closed(page)
    page.set_viewport_size({"width": 800, "height": 600})
    page.wait_for_timeout(200)
    assert page.locator(".bo-row").count() > 3


def test_rules_stack_and_fit_the_card_when_the_window_shrinks(shell, page):
    short = [
        {"t": "Blocked now", "k": "danger", "r": "permanent"},
        {"t": "5 minutes allowed", "k": "allowance", "r": "allowance"},
    ]
    long_label = "Daily limit · " + "long description " * 15 + "ending"
    many = short + [
        {"t": long_label, "k": "ok", "r": "scheduled"},
        {"t": "Extra limit", "k": "warn", "r": "time_limit"},
    ]

    def multi_rules(route):
        reply = route.fetch().json()
        entries = reply["data"]["entries"]
        next(e for e in entries if e["name"] == "Discord")["chips"] = many
        next(e for e in entries if e["name"] == "Steam")["chips"] = short
        group = next(e for e in entries if e["name"] == "Fun")
        next(m for m in group["members"] if m["name"] == "Twitch")["chips"] = many
        route.fulfill(json=reply)

    page.route("**/rpc/blocking_overview_get", multi_rules)
    open_page(shell, page, width=1280, height=800)
    open_group(page, "Fun")
    two = row(page, "Steam").locator(".bo-chips")
    four = row(page, "Discord").locator(".bo-chips")
    member = row(page, "Twitch").locator(".bo-chips")
    assert two.locator(".bchip .bo-w").all_inner_texts() == [c["t"] for c in short]
    assert four.bounding_box()["height"] > two.bounding_box()["height"]
    assert two.evaluate("e => new Set([...e.children].map(c => c.getBoundingClientRect().top)).size") == 2

    # Resize the same list. Long wording and the following card must remain visible and separate.
    for width in (1280, 800, 640):
        page.set_viewport_size({"width": width, "height": 800})
        for chips in (four, member):
            assert chips.locator(".bchip .bo-w").all_inner_texts() == [c["t"] for c in many]
            assert chips.evaluate("""e => {
                const right = e.getBoundingClientRect().right;
                const bottom = e.closest('.bo-row').getBoundingClientRect().bottom;
                return [...e.children].every(c => c.getBoundingClientRect().right <= right + 1 &&
                    c.getBoundingClientRect().bottom < bottom && c.scrollWidth <= c.clientWidth);
            }""")
        wait_for(page, f"""(() => {{
            const rows = ({BY_PLACE})([...document.querySelectorAll('{LIVE}')]);
            return rows.every((r, i) => !i ||
                rows[i - 1].getBoundingClientRect().bottom <= r.getBoundingClientRect().top + 1);
        }})()""")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert page.locator("#bo-list").evaluate("e => e.scrollWidth <= e.clientWidth")

    row(page, "Twitch").locator(".name b").click()
    page.wait_for_selector('[data-tab="add"][aria-selected="true"]')


@pytest.mark.parametrize("name", ["Discord", "X", "Fun", "Twitch"])
def test_card_menu_mouse_and_keyboard(shell, page, name):
    open_page(shell, page)
    if name == "Twitch":
        open_group(page, "Fun")
    card = row(page, name)
    button = card.get_by_role("button", name="More options")
    assert card.locator(".bo-acts button").count() == 1
    for key in ["Enter", "Space"]:
        button.focus()
        button.press(key)
        menu = page.locator("#menu")
        assert menu.is_visible()
        assert button.get_attribute("aria-expanded") == "true"
        assert menu.locator("button .ic").count() == menu.locator("button").count()
        assert menu.get_by_role("menuitem", name="Edit", exact=True).evaluate("b => b === document.activeElement")
        page.keyboard.press("ArrowDown")
        assert menu.get_by_role("menuitem", name="Block now", exact=True).evaluate("b => b === document.activeElement")
        page.keyboard.press("ArrowUp")
        page.keyboard.press("Escape")
        assert menu.is_hidden()
        assert button.evaluate("b => b === document.activeElement")
        assert button.get_attribute("aria-expanded") == "false"
    button.click()
    page.locator('[data-k="title"]').click()
    assert page.locator("#menu").is_hidden()


def test_disabled_group_menu_enables_with_the_existing_draft_flow(shell, page, harness):
    autosave(harness, True)
    harness.db.write("UPDATE block_groups SET disabled = 1")
    open_page(shell, page)
    option(page, "Fun (group)", "Enable").click()
    wait_for(page, listed("Fun"))
    assert harness.db.list_groups()[0]["disabled"] == 0
    assert page.inner_text('[data-k="notice"]') == "Group Fun enabled"


@pytest.mark.parametrize("name", ["Discord", "Fun", "Twitch"])
def test_card_menu_block_now_opens_existing_duration_flow(shell, page, name):
    open_page(shell, page)
    if name == "Twitch":
        open_group(page, "Fun")
    option(page, name, "Block now").click()
    page.wait_for_selector("#dlg[open] [data-duration]")
    assert page.locator("#dlg [data-duration] option").all_inner_texts() == ["1 hour", "Rest of today", "Until..."]
    page.keyboard.press("Escape")
    dialog_closed(page)



def test_item_menu_disable_and_enable_uses_the_existing_draft_flow(shell, page, harness):
    autosave(harness, True)
    open_page(shell, page)
    option(page, "Steam", "Disable").click()
    wait_for(page, "[...document.querySelectorAll('.vl-row')].some(r => r.dataset.t === 'drow' && r._row?.e?.name === 'Steam')")
    assert next(i for i in harness.db.list_items() if i["display_name"] == "Steam")["disabled"] == 1
    option(page, "Steam", "Enable").click()
    wait_for(page, "[...document.querySelectorAll('.vl-row')].some(r => r.dataset.t === 'item' && r._row?.e?.name === 'Steam')")
    assert next(i for i in harness.db.list_items() if i["display_name"] == "Steam")["disabled"] == 0


def test_item_menu_disable_keeps_the_locked_challenge(shell, page, harness):
    autosave(harness, True)
    lock(harness)

    def steam():
        return next(i for i in harness.db.list_items() if i["display_name"] == "Steam")["disabled"]
    before = steam()                 # (an item never paused stores NULL: the column has no default)
    assert not before
    open_page(shell, page)
    option(page, "Steam", "Disable").click()
    page.wait_for_selector("#dlg[open] .ch-phrase")
    assert steam() == before
    page.keyboard.press("Escape")
    dialog_closed(page)
    settle(page)
    assert steam() == before
