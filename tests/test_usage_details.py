"""The details of a chart mark (webapi/usage_details.py `usage_details`): the apps and sites of a stretch of the Today
strip, a day, a heat-map cell, an hour or a category of a range, with time, switches and category, the daily totals of
a rolled-up day, the Screen Time range and day for a row, and refused bad queries."""
from datetime import datetime, timedelta

import pytest

import retention
import webapi
from db import Database
from webapi import core

NOW = datetime(2026, 10, 11, 15, 42, 17)        # a Sunday, like tests/synthdata
TODAY = NOW.date()


@pytest.fixture(autouse=True)
def _log(tmp_path, monkeypatch):
    import paths
    monkeypatch.setattr(paths, "LOG_PATH", tmp_path / "lockdown.log")


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "u.db"
    Database(path).close()
    ctx = webapi.make_context(path, clock=lambda db: NOW)
    return ctx, core.build_api(ctx), ctx.db


def put(db, day, hhmm, exe, site="", seconds=60):
    db.add_activity(f"{day} {hhmm}", exe, site, seconds, seconds)


def switch(db, day, hhmmss, exe, site=""):
    db.add_switch(datetime.fromisoformat(f"{day} {hhmmss}"), exe, site)


def ask(api, query):
    reply = api.usage_details(query)
    assert reply["ok"], reply
    return reply["data"]


def morning(db, day=TODAY):
    """09:00 to 09:29 in Code, 09:30 to 09:49 on YouTube in Chrome, 09:50 to 09:59 in Chrome on no site, 14:00 to 14:04 Steam."""
    for m in range(30):
        put(db, day, f"09:{m:02d}", "code.exe")
    for m in range(30, 50):
        put(db, day, f"09:{m:02d}", "chrome.exe", "youtube.com")
    for m in range(50, 60):
        put(db, day, f"09:{m:02d}", "chrome.exe")
    for m in range(5):
        put(db, day, f"14:{m:02d}", "steam.exe")
    switch(db, day, "09:00:05", "code.exe")
    switch(db, day, "09:30:01", "chrome.exe", "youtube.com")
    switch(db, day, "09:31:00", "chrome.exe", "youtube.com")
    switch(db, day, "09:50:00", "chrome.exe")
    switch(db, day, "14:00:00", "steam.exe")


def test_a_stretch_lists_its_apps_and_sites_by_time(env):
    ctx, api, db = env
    morning(db)
    db.set_category("site", "youtube.com", "distracting")
    d = ask(api, {"from": f"{TODAY} 09:20", "to": f"{TODAY} 09:55"})
    assert d["title"] == "Today, 09:20 to 09:55"
    assert [(r["kind"], r["name"], r["sec"]) for r in d["rows"]] == [
        ("site", "youtube.com", 1200), ("app", "code.exe", 600), ("app", "chrome.exe", 300)]
    yt = d["rows"][0]
    assert (yt["cat"], yt["cat_name"], yt["time"], yt["switches"]) == ("distracting", "Distracting", "20 m", 2)
    assert d["rows"][1]["display"] == "Code" and d["rows"][1]["cat"] == "unassigned"
    assert d["sub"] == "35 m active · 3 switches"
    assert (d["range"], d["day"], d["rolled"], d["more"]) == ("Today", TODAY.isoformat(), False, 0)


def test_a_day_and_a_heat_map_cell(env):
    ctx, api, db = env
    morning(db)
    whole = ask(api, {"day": TODAY.isoformat()})
    assert whole["title"] == "Today" and whole["total"] == 65 * 60
    assert whole["rows"][0]["name"] == "code.exe" and whole["rows"][-1]["name"] == "steam.exe"
    cell = ask(api, {"day": TODAY.isoformat(), "hour": 14})
    assert cell["title"] == "Today, 14:00 to 15:00"
    assert [(r["name"], r["sec"], r["switches"]) for r in cell["rows"]] == [("steam.exe", 300, 1)]
    older = TODAY - timedelta(days=3)
    morning(db, older)
    d = ask(api, {"day": older.isoformat()})
    assert d["title"] == "Thursday 8 October" and d["range"] == "7 days" and d["day"] == older.isoformat()


def test_an_hour_of_a_range_counts_that_hour_on_every_day(env):
    ctx, api, db = env
    morning(db)
    morning(db, TODAY - timedelta(days=2))
    d = ask(api, {"range": "7 days", "hour": 9, "sort": "switches"})
    assert d["title"] == "The last 7 days, 09:00 to 10:00"
    assert [(r["name"], r["switches"]) for r in d["rows"]] == [("youtube.com", 4), ("code.exe", 2), ("chrome.exe", 2)]
    assert d["total"] == 2 * 60 * 60 and d["range"] == "7 days" and d["day"] is None


def test_a_category_of_a_range(env):
    ctx, api, db = env
    morning(db)
    db.set_category("site", "youtube.com", "distracting")
    db.set_category("app", "steam.exe", "distracting")
    d = ask(api, {"range": "Today", "category": "distracting"})
    assert d["title"] == "Distracting · Today"
    assert [r["name"] for r in d["rows"]] == ["youtube.com", "steam.exe"]
    reply = api.usage_details({"range": "Today", "category": "no-such-thing"})
    assert not reply["ok"] and "no such category" in reply["error"]


def test_a_rolled_up_day_shows_its_daily_totals_and_has_no_hours(env):
    ctx, api, db = env
    old = TODAY - timedelta(days=40)
    morning(db, old)
    for back in range(0, 40):                    # (retention rolls up only once 32 days of detail follow)
        put(db, TODAY - timedelta(days=back), "07:00", "other.exe")
    db.conn.commit()
    retention.run(db, TODAY)
    assert db.conn.execute("SELECT COUNT(*) FROM activity WHERE minute LIKE ?", (f"{old}%",)).fetchone()[0] == 0
    whole = ask(api, {"day": old.isoformat()})
    assert whole["total"] == 65 * 60 and not whole["rolled"] and whole["range"] is None
    assert {r["name"]: r["switches"] for r in whole["rows"]}["youtube.com"] == 2
    part = ask(api, {"day": old.isoformat(), "hour": 9})
    assert part["rows"] == [] and part["rolled"] and part["sub"].endswith("this day has only daily totals")


@pytest.mark.parametrize("query", [
    None, "today", {}, {"day": "2026-10-11", "range": "Today"}, {"day": "2026-13-01"}, {"day": 20261011},
    {"day": "2026-10-11", "hour": 24}, {"day": "2026-10-11", "hour": True}, {"day": "2026-10-11", "hour": "9"},
    {"from": "2026-10-11 09:00"}, {"to": "2026-10-11 09:00"}, {"from": "2026-10-11 10:00", "to": "2026-10-11 09:00"},
    {"from": "2026-10-11 09:00", "to": "2026-10-13 09:00"}, {"from": "2026-10-11 09:00", "to": "2026-10-11 10:00", "hour": 9},
    {"range": "90 days"}, {"range": "Today", "sort": "name"}, {"range": "Today", "extra": 1}, {"range": "Today", "category": 5},
])
def test_a_bad_query_is_refused(env, query):
    ctx, api, db = env
    reply = api.usage_details(query)
    assert not reply["ok"] and "Bad request" in reply["error"]


def test_the_open_range_follows_the_stretch(env):
    ctx, api, db = env
    assert ask(api, {"day": (TODAY - timedelta(days=1)).isoformat()})["range"] == "Yesterday"
    assert ask(api, {"day": (TODAY - timedelta(days=12)).isoformat()})["range"] == "30 days"
    assert ask(api, {"range": "30 days"})["range"] == "30 days"
    assert ask(api, {"day": (TODAY - timedelta(days=31)).isoformat()})["range"] is None


def test_it_is_a_read_method_the_selftest_calls(env):
    from resident import selftest
    ctx, api, db = env
    assert dict(core.registry.methods())["usage_details"] == "read"
    timings = selftest.call_reads(ctx, strict=True)
    assert timings["usage_details"] is not None
