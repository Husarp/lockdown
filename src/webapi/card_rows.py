"""The rule lines of a group card on Blocking > Groups: one line per rule, each led on the page by its kind's tile.

`kind` is a key of ui.js KIND: "sched" for a schedule (its 7-day strip in "week" from schedule_week.py, the windows in
words as the tooltip, the allowance as notes under the strip), "limit" and "opens" for a time or opening limit (one
meter per period: what is used of how much, in the tones of the dashboard's limits), "block" for Permanent and "temp"
for Temporary. webapi/groups.py `_card` sends them as "rows".
Exports: rows(rules, now, usage) -> [{kind, title, text?, week?, notes?, meters?}], minutes_text, days_short,
schedule_lines, until_text.
"""
from datetime import datetime

from rules import (ALLOW, DAY_NAMES, DEFAULT_CLOCK, OPEN_LIMIT_FIELDS, SWITCH, TIME_FMT, TIME_LIMIT_FIELDS,
                   allowance_left, day_limits, describe_rule, extra_time, item_block, limits, load_schedule,
                   opening_bucket, period_words, switch_mode, time_bucket)
from schedule_text import window_lines
from schedule_week import week

GOOD, WARN, BAD = "ok", "warn", "bad"       # a meter's tone, with the thresholds of the dashboard's limits (webapi/dashboard.py)


def minutes_text(minutes: int) -> str:
    """90 -> "1 h 30 min", 120 -> "2 h", 45 -> "45 min"."""
    h, m = divmod(max(0, int(minutes)), 60)
    return f"{h} h {m} min" if h and m else f"{h} h" if h else f"{m} min"


def days_short(days) -> str:
    """[0, 1, 2, 3, 4] -> "Mon to Fri", [0, 2, 5, 6] -> "Mon, Wed, Sat to Sun", all seven -> "Every day"."""
    days = sorted(set(days))
    if days == list(range(7)):
        return "Every day"
    runs: list[list[int]] = []
    for d in days:
        if runs and d == runs[-1][-1] + 1:
            runs[-1].append(d)
        else:
            runs.append([d])
    return ", ".join(DAY_NAMES[r[0]][:3] if len(r) == 1 else f"{DAY_NAMES[r[0]][:3]} to {DAY_NAMES[r[-1]][:3]}"
                     for r in runs)


def schedule_lines(windows: list[dict]) -> list[str]:
    """One line per set of days with the short day names: "Mon to Fri · all day", "Sat to Sun · 00:00 to 10:00, 14:00 to 23:59"
    (schedule_text.window_lines merges the windows)."""
    return window_lines(windows, days_short, " · ")


def until_text(end: datetime, now: datetime) -> str:
    """"until 18:00", "until Tue 18:00" on another day, "until Mon 21 Sep 18:00" from 6 days on."""
    days = (end.date() - now.date()).days
    day = DAY_NAMES[end.weekday()][:3]
    when = f"{end:%H:%M}" if days == 0 else f"{day} {end:%H:%M}" if days < 6 else f"{day} {end.day} {end:%b %H:%M}"
    return f"until {when}"


def _meter(text: str, used: float, limit: float) -> dict:
    """{text, frac, tone}: frac is the share used, 1 (a full bar) once the limit is reached."""
    frac = 1.0 if limit <= 0 else min(1.0, max(0.0, used / limit))
    return {"text": text, "frac": round(frac, 3), "tone": GOOD if frac < 0.6 else WARN if frac < 0.85 else BAD}


def _allowance_notes(rule: dict, now: datetime, usage, inert: bool) -> list[str]:
    """"+10 min each during blocked hours", then what is left of it while a blocked stretch is on. While a rule blocks,
    the state line of the card already shows until when, and the second line is left out."""
    shared = rule.get("allowance_shared")
    notes = [f"+{rule['allowance_min']} min{'' if shared is None or shared == 1 else ' each'} during blocked hours"]
    spent = None if inert else allowance_left(rule, now, usage)
    if spent:
        used, allowed, until = spent
        left = max(0, allowed - used)
        notes.append(f"{minutes_text(-(-left // 60))} left {until_text(until, now)}" if left else f"Used up {until_text(until, now)}")
    return notes


def _time_meters(rule: dict, now: datetime, usage, clock) -> list[dict]:
    """1 meter per period of a time limit: "12 min of 30 min today", "40 min of 5 h this week". Extra time given today
    is added to the day's limit."""
    owner = rule.get("usage_owner", "item")
    extra = extra_time(owner, now, usage) // 60
    out = []
    for period, limit in limits(rule, TIME_LIMIT_FIELDS, now, clock).items():
        used = usage(owner, time_bucket(period, now, clock)) // 60
        words = period_words(period, now, clock)
        if period == "day" and extra:
            out.append(_meter(f"{minutes_text(used)} of {minutes_text(limit)} + {minutes_text(extra)} extra {words}",
                              used, limit + extra))
        else:
            out.append(_meter(f"{minutes_text(used)} of {minutes_text(limit)} {words}", used, limit))
    return out


def _open_meters(rule: dict, now: datetime, usage, clock) -> list[dict]:
    """One meter per period of an opening or switch limit: "3 of 5 openings today"."""
    owner = rule.get("usage_owner", "item")
    what = ("switch", "switches") if switch_mode(rule) == SWITCH else ("opening", "openings")
    out = []
    for period, limit in limits(rule, OPEN_LIMIT_FIELDS).items():
        used = usage(owner, opening_bucket(rule, period, now, clock))
        out.append(_meter(f"{used} of {limit} {what[limit != 1]} {period_words(period, now, clock)}", used, limit))
    return out


def _line(rule: dict, now: datetime, usage, clock, inert: bool) -> dict:
    kind = rule["rule_type"]
    full = describe_rule(rule, now, usage, allowance=False).replace(":\n", ": ").replace("\n", " · ")
    if kind == "permanent":
        return {"kind": "block", "text": "Permanent", "title": "Blocked until this rule is removed"}
    if kind == "scheduled":
        s = load_schedule(rule["schedule"])
        label = "Allowed only" if s["mode"] == ALLOW else "Blocked"
        line = {"kind": "sched", "title": f"{label}: " + "; ".join(schedule_lines(s["windows"])), "week": week(rule)}
        if rule.get("allowance_min"):
            line["notes"] = _allowance_notes(rule, now, usage, inert)
        return line
    if kind == "time_limit":
        line = {"kind": "limit", "title": full, "meters": _time_meters(rule, now, usage, clock)}
        if "day" not in limits(rule, TIME_LIMIT_FIELDS, now, clock) and day_limits(rule):   # set per weekday, none today
            line["notes"] = [f"No limit {period_words('day', now, clock)}"]
        return line
    if kind == "switch_limit":
        return {"kind": "opens", "title": full, "meters": _open_meters(rule, now, usage, clock)}
    if kind == "temporary":
        if rule.get("temp_until"):
            end = datetime.strptime(rule["temp_until"], TIME_FMT)
            text = f"Temporary {until_text(end, now)}" if end > now else "Temporary block ended"
        else:
            text = f"Temporary for {minutes_text(rule['duration_min'])} after saving"
        return {"kind": "temp", "text": text, "title": full}
    return {"kind": "block", "text": full, "title": full}


def rows(rules: list[dict], now: datetime, usage) -> list[dict]:
    """The card lines of a group's own rules (each one as blocking._group_rule gives it), in the rules' order."""
    clock = getattr(usage, "clock", DEFAULT_CLOCK)
    inert = bool(rules) and bool(item_block(rules, now, usage))
    return [_line(rule, now, usage, clock, inert) for rule in rules]
