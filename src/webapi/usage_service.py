"""The usage tracker's writes in the service: the tray app counts the use of the app in front and sends batches, and
the service checks the kind and bounds of each entry before writing.
Reason: limits and allowances block by the used time in config.db, and only the service writes that file.
Defines: MAX_ENTRIES, SPAN_BUCKETS, OPENING_BUCKETS, batch_of(), usage_flush()."""
import math
import re
from datetime import date, datetime, timedelta

from quota_accounting import COUNTED_KEY
from rules import TIME_FMT

from .core import ApiError

MAX_ENTRIES = 50_000              # of each kind in one batch (the tracker writes every few seconds)
MAX_NAME = 300                    # characters of an owner, a bucket, a program or a site
MAX_MINUTE_SEC = 120              # seconds one (minute, program, site) entry can gain in one batch
MAX_OPENINGS = 100_000            # one opening counter's increase in one batch
MARK_PAST = timedelta(days=7)     # how far behind the service's trusted time a batch's mark may be
MARK_AHEAD = timedelta(minutes=5)
# The buckets the tracker counts into (rules.py usage_targets, visit_targets, switch_targets): a batch names no other.
SPAN_BUCKETS = ("day:", "week:", "month:", "win:")
OPENING_BUCKETS = ("op:", "sw:")
_MINUTE_RE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d")


def batch_of(mark, spans, openings, activity, switches) -> dict:
    """The tracker's batch (monitor/usage.py UsageTracker.flush) as plain JSON for usage_flush."""
    return {"mark": mark, "spans": [[owner, bucket, lo.isoformat(), hi.isoformat()] for (owner, bucket), lo, hi in spans],
            "openings": [[owner, bucket, day.isoformat() if isinstance(day, date) else day, count]
                         for owner, bucket, day, count in openings],
            "activity": [list(entry) for entry in activity],
            "switches": [[when.strftime(TIME_FMT), exe, site] for when, exe, site in switches]}


def usage_flush(ctx, batch):
    """usage_flush: 1 batch of the tracker with counted time (spans), openings, screen time and switches, and the
    counted-until mark (a trusted timestamp, or null for screen time only). Written in 1 transaction like in the
    tracker (db.commit_quota / db.add_tracked) after a check of all entries."""
    if not isinstance(batch, dict):
        raise _bad("a usage batch")
    mark = batch.get("mark")
    spans, openings = _list(batch.get("spans")), _list(batch.get("openings"))
    activity, switches = _list(batch.get("activity")), _list(batch.get("switches"))
    if mark is None:
        if spans or openings:
            raise _bad("a mark for counted time")
        ctx.db.add_tracked(activity=_activity(activity), switches=_switches(switches))
        return True
    if type(mark) not in (int, float) or not math.isfinite(mark):
        raise _bad("a mark")
    end = datetime.fromtimestamp(mark)
    now = ctx.now()
    if not now - MARK_PAST <= end <= now + MARK_AHEAD:
        raise ApiError("That usage batch is not from now.")
    return ctx.db.commit_quota(COUNTED_KEY, end, _spans(spans, end), _openings(openings),
                               _activity(activity), _switches(switches))


def _bad(what):
    return ApiError(f"Bad request: {what} expected.")


def _list(value) -> list:
    if not isinstance(value, list) or len(value) > MAX_ENTRIES:
        raise _bad("a list of entries")
    return value


def _name(value, empty=False) -> str:
    if not isinstance(value, str) or len(value) > MAX_NAME or (not empty and not value):
        raise _bad("a name")
    return value


def _bucket(value, kinds) -> str:
    if not _name(value).startswith(kinds):
        raise ApiError("That usage batch has an unknown bucket.")
    return value


def _spans(rows, end) -> list:
    out = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 4:
            raise _bad("a counted span")
        try:
            lo, hi = datetime.fromisoformat(row[2]), datetime.fromisoformat(row[3])
        except (TypeError, ValueError):
            raise _bad("a counted span") from None
        if lo.tzinfo or hi.tzinfo or not end - MARK_PAST <= lo < hi <= end + timedelta(seconds=1):
            raise ApiError("A counted span is outside the counted time.")
        out.append(((_name(row[0]), _bucket(row[1], SPAN_BUCKETS)), lo, hi))
    return out


def _openings(rows) -> list:
    out = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 4 or type(row[3]) is not int or not 0 < row[3] <= MAX_OPENINGS:
            raise _bad("an opening")
        try:
            day = date.fromisoformat(row[2])
        except (TypeError, ValueError):
            raise _bad("an opening's day") from None
        out.append((_name(row[0]), _bucket(row[1], OPENING_BUCKETS), day.isoformat(), row[3]))
    return out


def _activity(rows) -> list:
    out = []
    for row in rows:
        if (not isinstance(row, list) or len(row) != 5 or not isinstance(row[0], str) or not _MINUTE_RE.fullmatch(row[0])
                or type(row[3]) is not int or type(row[4]) is not int or not 0 <= row[4] <= row[3] <= MAX_MINUTE_SEC):
            raise _bad("a minute of screen time")
        out.append((row[0], _name(row[1], True), _name(row[2], True), row[3], row[4]))
    return out


def _switches(rows) -> list:
    out = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise _bad("a switch")
        try:
            when = datetime.strptime(row[0], TIME_FMT)
        except (TypeError, ValueError):
            raise _bad("a switch's time") from None
        out.append((when, _name(row[1], True), _name(row[2], True)))
    return out
