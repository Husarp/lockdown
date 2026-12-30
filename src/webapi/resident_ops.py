"""The tray app's own writes outside the page, made by the service: each operation checks its values (the key, the
kind of value, the bounds) before writing to config.db.
Reason: only the service writes config.db, and the tray app's workers send their writes (service_writes.py).
Defines: the operations listed in service_ops.OPERATIONS under "the tray app's workers", MAX_ALERTS, REMINDER_RESULTS."""
import json
import re
import threading

import alerts
import antibypass
import applog
import digest
import emergency
import pause
import retention
import updates

from .core import ApiError

MAX_ALERTS = 2000                 # maximum number of "last notified" entries of the alert worker (a week)
MAX_NOTICE = 2000                 # maximum characters of a notice in Notifications > History
MAX_SEEN_GAMES = 5000             # program names one games pass may hand over
RETENTION_BUDGET_SEC = 20         # time limit of 1 retention call (the tray app calls again until all is done)
REMINDER_RESULTS = frozenset({"emergency", "taken", "away", "started", "with break", "snoozed", "dismissed",
                              "off tonight", "done", "really done", "not done"})
_VERSION_RE = re.compile(r"[0-9][0-9A-Za-z.+-]{0,31}")
_EXE_RE = re.compile(r"[^\\/:*?\"<>|]{1,255}\.exe", re.IGNORECASE)


def _bad(what):
    return ApiError(f"Bad request: {what} expected.")


# ---------------------------------------------------------------- the App log (applog.py in the tray app)

def applog_record(ctx, kind, text):
    """An App log line from the tray app: one of applog.KINDS, one line of text (applog.clip trims it), source agent."""
    if kind not in applog.KINDS or not isinstance(text, str) or not text.strip():
        raise _bad("an App log kind and a line")
    return applog.record(kind, text, ctx.db, source="agent")


def applog_started(ctx, version, extra):
    """The tray app started (applog.process_started): its "updated", "not closed normally" and "started" lines and its
    run mark."""
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version) or not isinstance(extra, str) \
            or len(extra) > applog.MAX_TEXT:
        raise _bad("a version")
    applog.process_started(ctx.db, version, "agent", extra)


def applog_stopped(ctx, text):
    """The tray app ended normally (applog.process_stopped): its "stopped" line, and its run mark cleared."""
    if not isinstance(text, str) or len(text) > applog.MAX_TEXT:
        raise _bad("a line")
    applog.process_stopped(ctx.db, "agent", text)


# ---------------------------------------------------------------- the agent and its workers

def notification_recorded(ctx, timestamp, message):
    """The text of 1 notice shown by the tray app (resident/notices.py Notices.record), for Notifications > History: a
    Unix time and the notice, cut to MAX_NOTICE characters."""
    if type(timestamp) not in (int, float) or not 0 < timestamp < 1e11 or not isinstance(message, str) or not message:
        raise _bad("a time and a notice")
    ctx.db.record_notification(float(timestamp), message[:MAX_NOTICE])


def agent_exited(ctx, on):
    """The tray Exit flag (antibypass.EXITED_KEY): "1" after a tray Exit, "0" once Lockdown is opened again."""
    if type(on) is not bool:
        raise _bad("on or off")
    ctx.db.set_setting(antibypass.EXITED_KEY, "1" if on else "0")


def digest_shown(ctx):
    """The weekly summary was shown: this week is marked, by the service's trusted date."""
    digest.mark_shown(ctx.db, ctx.now())


def reminder_logged(ctx, what, result):
    """One line of the reminder log (reminders.log): what it was about (break, sleep or a reminder's id) and one of
    REMINDER_RESULTS, at the service's trusted time."""
    if not isinstance(what, str) or not 0 < len(what) <= 64 or result not in REMINDER_RESULTS:
        raise _bad("a reminder and a result")
    import reminders
    reminders.log(ctx.db, what, result, ctx.now())


def alerts_saved(ctx, data):
    """The alert worker's "last notified" times (alerts.LAST_ALERT_KEY): {item id or "null": seconds}."""
    if (not isinstance(data, dict) or len(data) > MAX_ALERTS
            or any(not (k == "null" or k.lstrip("-").isdigit()) or len(k) > 20 or type(v) not in (int, float)
                   for k, v in data.items())):
        raise _bad("last notified times")
    ctx.db.set_setting(alerts.LAST_ALERT_KEY, json.dumps(data))


def retention_run(ctx):
    """Retention (retention.run) when it is due by the service's trusted date, for at most RETENTION_BUDGET_SEC.
    -> {rolled: detail rows rolled into daily totals, done: false while there is more to roll up}."""
    db, today = ctx.db, ctx.now().date()
    if not retention.due(db, today):
        return {"rolled": 0, "done": True}
    stop = threading.Event()
    timer = threading.Timer(RETENTION_BUDGET_SEC, stop.set)
    timer.start()
    try:
        rolled = retention.run(db, today, stop)
    finally:
        timer.cancel()
    return {"rolled": rolled, "done": not retention.due(db, today)}


def bedtime_emergency(ctx, tier):
    """The bedtime screen's Emergency: 1 use of the kind `tier` (null: the shortest kind with a use left) pauses the
    bedtime and break alerts. emergency.unlock checks for a use left. -> the end time of the pause."""
    if tier is not None and (not isinstance(tier, str) or len(tier) > 64):
        raise _bad("an emergency kind")
    now = ctx.now()
    try:
        return emergency.unlock(ctx.db, [], now, alerts=True, tier=tier or emergency.shortest_left(ctx.db, now))
    except ValueError as error:
        raise ApiError(str(error)) from None


def icons_download(ctx, on):
    """Settings > "Download icons for my sites" (resident.icons.DOWNLOAD_KEY)."""
    if type(on) is not bool:
        raise _bad("yes or no")
    from resident import icons
    ctx.db.set_setting(icons.DOWNLOAD_KEY, "1" if on else "0")


def lockdown_on(ctx):
    """Turn Lockdown back on after it was switched off (antibypass.switch_on): it only adds protection."""
    antibypass.switch_on(ctx.db)


def pause_end(ctx):
    """End "Pause my blocks" early (pause.resume): blocking is back at once."""
    pause.resume(ctx.db)


# ---------------------------------------------------------------- the update check (updates.py)

def update_tried(ctx):
    updates.trying(ctx.db, ctx.now())


def update_checked(ctx, found):
    """A check got an answer: `found` null, or {version, url, asset, size, newer}, kept while it is newer."""
    if found is not None:
        if (not isinstance(found, dict) or not isinstance(found.get("version"), str)
                or not _VERSION_RE.fullmatch(found["version"]) or type(found.get("newer", False)) is not bool
                or not (found.get("url") is None or (isinstance(found["url"], str) and found["url"].startswith("https://")))
                or not isinstance(found.get("asset", ""), (str, type(None)))
                or type(found.get("size", 0)) is not int or found.get("size", 0) < 0):
            raise _bad("a release")
        found = {k: found[k] for k in ("version", "url", "asset", "size", "newer") if k in found}
    updates.checked(ctx.db, ctx.now(), found)


def update_snoozed(ctx):
    updates.snooze(ctx.db, ctx.now())


def update_said(ctx, version):
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        raise _bad("a version")
    updates.said(ctx.db, version)


# ---------------------------------------------------------------- automatic entries

def categories_seed(ctx):
    """The built-in distracting and games lists into the categories (importer.distracting.seed)."""
    from importer import distracting
    return distracting.seed(ctx.db)


def games_seed(ctx, exes):
    """The installed games the tray app's catalog found (program names only) into Games (seed_games)."""
    if not isinstance(exes, list) or len(exes) > MAX_SEEN_GAMES \
            or any(not isinstance(e, str) or not _EXE_RE.fullmatch(e) for e in exes):
        raise _bad("program names")
    from importer import distracting
    return distracting.seed_games(ctx.db, exes)


def database_migrate(ctx):
    """config.db brought to this version's schema: opening it does that (db.Database), in the service."""
    from db import Database
    Database(ctx.db.path, service=True).close()
