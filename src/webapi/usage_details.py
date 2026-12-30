"""Api for the details of 1 chart mark: the apps and sites of a stretch of the Today strip, a day's bar or trend
point, a heat-map cell, an hour's bar or a category of the split, with time, switches and category.

Reason: the charts show only totals. Read only, with 1 grouped query on the per-minute detail (`activity`,
`switch_events`). A whole day in the daily totals is read from there, and a part of such a day has no details.
Defines: usage_details.
"""
from datetime import date, datetime, timedelta

import stats
from rules import DAY_NAMES

from . import core
from .core import ApiError
from .screentime import MONTH_NAMES, _Req

KEYS = {"from", "to", "day", "hour", "range", "category", "sort"}
MAX_ROWS = 60                          # listed rows (the rest is a count)
MAX_SPAN = timedelta(days=1)           # a from / to stretch (the Today strip) is never longer than a day
BAD = "Bad request: pick a stretch of time."
RANGE_TEXT = {"Today": "Today", "Yesterday": "Yesterday", "7 days": "The last 7 days", "30 days": "The last 30 days"}


def _minute(text) -> datetime:
    if not isinstance(text, str) or len(text) != 16:
        raise ApiError(BAD)
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M")
    except ValueError:
        raise ApiError(BAD) from None


def _day(text) -> date:
    if not isinstance(text, str) or len(text) != 10:
        raise ApiError(BAD)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ApiError(BAD) from None


def _day_text(d: date, today: date) -> str:
    if d == today:
        return "Today"
    if d == today - timedelta(days=1):
        return "Yesterday"
    return f"{DAY_NAMES[d.weekday()]} {d.day} {MONTH_NAMES[d.month - 1]}"


def _hours_text(hour: int) -> str:
    return f"{hour:02d}:00 to {(hour + 1) % 24:02d}:00"


def _span(q, today: date) -> dict:
    """The validated query: {start, end (datetimes, end excluded), hour (0..23 or None), category, sort, title}."""
    if not isinstance(q, dict) or not q or set(q) - KEYS:
        raise ApiError(BAD)
    forms = [k for k in ("from", "day", "range") if k in q]
    if len(forms) != 1:
        raise ApiError(BAD)
    hour = q.get("hour")
    if hour is not None and (isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23):
        raise ApiError(BAD)
    sort = q.get("sort", "time")
    if sort not in ("time", "switches"):
        raise ApiError(BAD)
    category = q.get("category")
    if category is not None and (not isinstance(category, str) or not 0 < len(category) <= 64):
        raise ApiError(BAD)
    if "from" in q:
        if hour is not None or "to" not in q:
            raise ApiError(BAD)
        start, end = _minute(q["from"]), _minute(q["to"])
        if not timedelta(0) < end - start <= MAX_SPAN:
            raise ApiError(BAD)
        title = f"{_day_text(start.date(), today)}, {start:%H:%M} to {end:%H:%M}"
    elif "to" in q:
        raise ApiError(BAD)
    elif "day" in q:
        d = _day(q["day"])
        start = datetime(d.year, d.month, d.day, hour or 0)
        end = start + (timedelta(hours=1) if hour is not None else timedelta(days=1))
        title = _day_text(d, today) + (f", {_hours_text(hour)}" if hour is not None else "")
        hour = None                    # (a day's hour is already the whole stretch)
    else:
        if q["range"] not in stats.RANGES:
            raise ApiError(BAD)
        first, last = stats.range_dates(q["range"], today)
        start, end = datetime(first.year, first.month, first.day), datetime(last.year, last.month, last.day)
        title = RANGE_TEXT[q["range"]] + (f", {_hours_text(hour)}" if hour is not None else "")
    return {"start": start, "end": end, "hour": hour, "category": category, "sort": sort, "title": title}


def _whole_days(s: dict) -> bool:
    return s["hour"] is None and s["start"].time() == s["end"].time() == datetime.min.time()


def _times(db, s: dict) -> tuple[dict, bool]:
    """({(exe, site): seconds}, rolled) - rolled: part of the stretch is on a day only daily totals are kept for."""
    sql = ("SELECT exe, site, SUM(COALESCE(seconds, active_seconds)) FROM activity WHERE minute >= ? AND minute < ?"
           + (" AND substr(minute, 12, 2) = ?" if s["hour"] is not None else "") + " GROUP BY exe, site")
    args = [f"{s['start']:%Y-%m-%d %H:%M}", f"{s['end']:%Y-%m-%d %H:%M}"] + ([f"{s['hour']:02d}"] if s["hour"] is not None else [])
    out = {(exe, site or ""): sec for exe, site, sec in db.conn.execute(sql, args)}
    first, last = s["start"].date().isoformat(), (s["end"] - timedelta(microseconds=1)).date().isoformat()
    rolled = db.conn.execute("SELECT EXISTS(SELECT 1 FROM daily_activity WHERE day >= ? AND day <= ?)", (first, last)).fetchone()[0]
    if rolled and _whole_days(s):
        for exe, site, sec in db.conn.execute(
                "SELECT exe, site, SUM(COALESCE(seconds, active_seconds)) FROM daily_activity WHERE day >= ? AND day <= ? "
                "GROUP BY exe, site", (first, last)):
            out[(exe, site or "")] = out.get((exe, site or ""), 0) + sec
        rolled = False
    return out, bool(rolled)


def _switches(db, s: dict) -> dict:
    """{(exe, site): switches to it} for the stretch (daily counts for whole days retention rolled up)."""
    sql = ("SELECT COALESCE(exe, ''), COALESCE(site, ''), COUNT(*) FROM switch_events WHERE timestamp >= ? AND timestamp < ?"
           + (" AND substr(timestamp, 12, 2) = ?" if s["hour"] is not None else "") + " GROUP BY 1, 2")
    args = [f"{s['start']:%Y-%m-%d %H:%M:%S}", f"{s['end']:%Y-%m-%d %H:%M:%S}"] + ([f"{s['hour']:02d}"] if s["hour"] is not None else [])
    out = {(exe, site): n for exe, site, n in db.conn.execute(sql, args)}
    if _whole_days(s):
        first, last = s["start"].date().isoformat(), (s["end"] - timedelta(microseconds=1)).date().isoformat()
        for exe, site, n in db.conn.execute("SELECT exe, site, SUM(count) FROM daily_switches WHERE day >= ? AND day <= ? "
                                            "GROUP BY exe, site", (first, last)):
            out[(exe, site)] = out.get((exe, site), 0) + n
    return out


def _open_range(s: dict, today: date) -> str | None:
    """The Screen Time range whose Apps / Websites tables cover the stretch, or None when it is older than 30 days."""
    first, last = s["start"].date(), (s["end"] - timedelta(microseconds=1)).date()
    if first == last == today:
        return "Today"
    if first == last == today - timedelta(days=1):
        return "Yesterday"
    if first >= today - timedelta(days=6) and last <= today:
        return "7 days"
    if first >= today - timedelta(days=29) and last <= today:
        return "30 days"
    return None


@core.read
def usage_details(ctx, query):
    """The apps and sites of one stretch of time. `query` is one of {from, to} ("YYYY-MM-DD HH:MM", end excluded, at most a
    day), {day: "YYYY-MM-DD", hour?} or {range: a Screen Time range, hour?: that hour on each day}, plus category? (only
    that category) and sort? ("time" or "switches"). Returns {title, sub, total, switches, rows: [{key, kind, name, display,
    path, sec, time, switches, cat, cat_name, color}], more, rolled, range, day}."""
    req = _Req(ctx, "Today")
    today = req.today
    s = _span(query, today)
    cats = req.cats
    if s["category"] is not None and s["category"] not in cats.keys:
        raise ApiError("Bad request: no such category.")
    times, rolled = _times(req.db, s)
    switches = _switches(req.db, s)
    things: dict = {}
    for pairs, field in ((times, 0), (switches, 1)):
        for (exe, site), v in pairs.items():
            key = ("site", site) if site else ("app", exe)
            if not key[1]:
                continue
            t = things.setdefault(key, [0, 0])
            t[field] += v
    rows = []
    for (kind, name), (sec, n) in things.items():
        cat = cats.category(kind, name)
        if (s["category"] is not None and cat != s["category"]) or (sec < 1 and n < 1):
            continue
        display, path = req.app_info(name) if kind == "app" else (name, None)
        rows.append({"key": f"{kind}:{name}", "kind": kind, "name": name, "display": display, "path": path, "sec": sec,
                     "time": stats.hm(sec) if sec >= 60 else "under 1 m" if sec > 0 else "0 m", "switches": n,
                     "cat": cat, "cat_name": cats.names[cat], "color": cats.colors[cat]})
    order = (lambda r: (-r["switches"], -r["sec"], r["display"].lower())) if s["sort"] == "switches" \
        else (lambda r: (-r["sec"], -r["switches"], r["display"].lower()))
    rows.sort(key=order)
    total, total_sw = sum(r["sec"] for r in rows), sum(r["switches"] for r in rows)
    sub = [f"{stats.hm(total)} active"]
    if total_sw:
        sub.append(f"{total_sw} switch{'es' * (total_sw != 1)}")
    if rolled:
        sub.append("this day has only daily totals")
    title = s["title"] if s["category"] is None else f"{cats.names[s['category']]} · {s['title']}"
    one_day = s["start"].date() == (s["end"] - timedelta(microseconds=1)).date()
    return {"title": title, "sub": " · ".join(sub), "total": total, "switches": total_sw, "rows": rows[:MAX_ROWS],
            "more": max(0, len(rows) - MAX_ROWS), "rolled": rolled, "range": _open_range(s, today),
            "day": s["start"].date().isoformat() if one_day else None}
