"""The rule lines of a group card (src/webapi/card_rows.py): a schedule as its 7-day strip with the windows in words as the
tooltip and the allowance as notes, a limit as one meter per period in the dashboard's tones, Permanent and Temporary as
one line each."""
import json
from datetime import datetime

from rules import BLOCK, Usage, make_schedule, no_usage, opening_bucket, time_bucket
from webapi.blocking import _group_rule
from webapi.card_rows import days_short, minutes_text, rows, schedule_lines, until_text

MONDAY_NOON = datetime(2026, 10, 12, 12, 0)          # 2026-10-12 is a Monday
OWNER = "group:7"


def w(days, start, end):
    return {"days": days, "start": start, "end": end}


def lines(*rules, now=MONDAY_NOON, usage=no_usage):
    return rows([_group_rule({"id": 7}, r) for r in rules], now, usage)


def used(**minutes):
    """Usage of the group's time limit: used(day=12, week=280) in minutes."""
    return Usage({(OWNER, time_bucket(p, MONDAY_NOON)): m * 60 for p, m in minutes.items()})


def test_windows_on_the_same_days_join_and_days_with_the_same_hours_join():
    assert schedule_lines([w([0, 1, 2, 3, 4], "00:00", "00:00"), w([5, 6], "14:00", "23:59"), w([5, 6], "00:00", "10:00")]) == [
        "Mon to Fri · all day", "Sat to Sun · 00:00 to 10:00, 14:00 to 23:59"]
    assert schedule_lines([w([1], "09:00", "17:00"), w([0], "09:00", "17:00")]) == ["Mon to Tue · 09:00 to 17:00"]
    assert schedule_lines([w([0], "09:00", "17:00"), w([2], "09:00", "17:00")]) == ["Mon, Wed · 09:00 to 17:00"]
    assert schedule_lines([w([5, 6], "10:00", "14:00"), w([0, 1, 2, 3], "22:00", "07:00"), w([0, 1, 2, 3, 4], "09:00", "17:00")]) == [
        "Mon to Fri · 09:00 to 17:00", "Mon to Thu · 22:00 to 07:00", "Sat to Sun · 10:00 to 14:00"]       # by first day, then by start
    assert schedule_lines([w(list(range(7)), "22:00", "07:00"), w([], "01:00", "02:00")]) == ["Every day · 22:00 to 07:00"]
    assert days_short([6, 5, 0, 2]) == "Mon, Wed, Sat to Sun" and days_short([3]) == "Thu"


def test_minutes_are_written_in_hours_and_minutes_and_an_end_by_its_day():
    assert [minutes_text(m) for m in (5, 30, 60, 90, 300, 1440)] == ["5 min", "30 min", "1 h", "1 h 30 min", "5 h", "24 h"]
    assert until_text(datetime(2026, 10, 12, 18, 0), MONDAY_NOON) == "until 18:00"
    assert until_text(datetime(2026, 10, 14, 9, 30), MONDAY_NOON) == "until Wed 09:30"
    assert until_text(datetime(2026, 10, 19, 0, 0), MONDAY_NOON) == "until Mon 19 Oct 00:00"


def test_a_schedule_is_its_strip_with_the_windows_as_the_tooltip_and_the_allowance_as_notes():
    sched = make_schedule(BLOCK, [([0, 1, 2, 3, 4], "00:00", "00:00"), ([5, 6], "00:00", "10:00"), ([5, 6], "14:00", "23:59")])
    [line] = lines({"rule_type": "scheduled", "schedule": sched, "allowance_min": 10})
    assert line["kind"] == "sched"
    assert line["week"] == [[[0, 1440]]] * 5 + [[[0, 600], [840, 1439]]] * 2         # the blocked minutes, Monday first
    assert line["title"] == "Blocked: Mon to Fri · all day; Sat to Sun · 00:00 to 10:00, 14:00 to 23:59"
    assert line["notes"] == ["+10 min during blocked hours", "10 min left until Sat 10:00"]
    sat = datetime(2026, 10, 17, 12, 0)                  # outside the blocked hours: the allowance alone
    assert lines({"rule_type": "scheduled", "schedule": sched, "allowance_min": 10}, now=sat)[0]["notes"] == ["+10 min during blocked hours"]
    assert "notes" not in lines({"rule_type": "scheduled", "schedule": sched})[0]


def test_allowed_only_blocks_outside_its_windows_and_each_member_has_its_own_minutes():
    sched = make_schedule("allow", [([0, 1, 2, 3, 4], "09:00", "17:00")])
    [line] = lines({"rule_type": "scheduled", "schedule": sched, "allowance_min": 15, "allowance_shared": 0})
    assert line["title"] == "Allowed only: Mon to Fri · 09:00 to 17:00"
    assert line["week"][0] == [[0, 540], [1020, 1440]] and line["week"][5] == [[0, 1440]]
    assert line["notes"] == ["+15 min each during blocked hours"]                   # (noon is inside the allowed hours)


def test_a_time_limit_is_a_meter_per_period_in_the_dashboards_tones():
    [line] = lines({"rule_type": "time_limit", "daily_limit_min": 30, "weekly_limit_min": 300}, usage=used(day=12, week=280))
    assert line["kind"] == "limit" and line["title"].startswith("Limit (group): ")
    assert line["meters"] == [{"text": "12 min of 30 min today", "frac": 0.4, "tone": "ok"},
                              {"text": "4 h 40 min of 5 h this week", "frac": 0.933, "tone": "bad"}]
    [line] = lines({"rule_type": "time_limit", "daily_limit_min": 30}, usage=used(day=20))
    assert line["meters"] == [{"text": "20 min of 30 min today", "frac": 0.667, "tone": "warn"}]
    [line] = lines({"rule_type": "time_limit", "daily_limit_min": 30}, usage=used(day=45))
    assert line["meters"] == [{"text": "45 min of 30 min today", "frac": 1.0, "tone": "bad"}]        # reached: a full bar
    [line] = lines({"rule_type": "time_limit", "daily_limit_min": 30})
    assert line["meters"] == [{"text": "0 min of 30 min today", "frac": 0.0, "tone": "ok"}]


def test_a_limit_set_per_weekday_with_none_today_says_so():
    days = json.dumps([None, 60, 60, 60, 60, 120, 120])          # Monday has no limit
    [line] = lines({"rule_type": "time_limit", "daily_limit_days": days, "weekly_limit_min": 600})
    assert line["notes"] == ["No limit today"] and [m["text"] for m in line["meters"]] == ["0 min of 10 h this week"]


def test_openings_and_switches_are_meters_too():
    rule = {"rule_type": "switch_limit", "daily_switch_limit": 3, "weekly_switch_limit": 10}
    usage = Usage({(OWNER, opening_bucket(_group_rule({"id": 7}, rule), "day", MONDAY_NOON)): 2})
    [line] = lines(rule, usage=usage)
    assert line["kind"] == "opens"
    assert [(m["text"], m["tone"]) for m in line["meters"]] == [("2 of 3 openings today", "warn"), ("0 of 10 openings this week", "ok")]
    [line] = lines({"rule_type": "switch_limit", "daily_switch_limit": 1, "switch_mode": "switch"})
    assert [m["text"] for m in line["meters"]] == ["0 of 1 switch today"]


def test_temporary_and_permanent_are_one_line():
    assert lines({"rule_type": "temporary", "temp_until": "2026-10-12 18:00:00"})[0]["text"] == "Temporary until 18:00"
    assert lines({"rule_type": "temporary", "temp_until": "2026-10-14 09:30:00"})[0]["text"] == "Temporary until Wed 09:30"
    assert lines({"rule_type": "temporary", "temp_until": "2026-10-12 08:00:00"})[0]["text"] == "Temporary block ended"
    assert lines({"rule_type": "temporary", "duration_min": 150})[0] == {
        "kind": "temp", "text": "Temporary for 2 h 30 min after saving", "title": "Temporary: 2h 30m (starts when saved)"}
    assert lines({"rule_type": "permanent"}) == [{"kind": "block", "text": "Permanent", "title": "Blocked until this rule is removed"}]


def test_lines_follow_the_rules_order():
    sched = make_schedule(BLOCK, [([0], "09:00", "17:00")])
    out = lines({"rule_type": "time_limit", "daily_limit_min": 90}, {"rule_type": "scheduled", "schedule": sched})
    assert [line["kind"] for line in out] == ["limit", "sched"] and lines() == []
