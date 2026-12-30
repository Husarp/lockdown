"""Api for the Anti-Bypass page (BLUEPRINT 3.4): the challenges, "Pause my blocks" and "Turn Lockdown off".

The page is untrusted, so nothing here believes it. What the page sends is a few plain values (a switch, a length, a
phrase, a wait as TEXT like "1h30", the hours windows); Python validates every one, builds the new settings from the
STORED ones plus only those values (the unlock state and every other key can't be smuggled in), and decides - with the
same functions the old window used (antibypass.settings_looser, pause.end_for ...) - whether it loosens anything:

- weaker Anti-Bypass (a challenge off, a shorter / simpler phrase, your own phrase switched on, no grid, no wait,
  other hours): waits under a challenge ticket (ctx.guard.request) and the page only gets the ticket;
- a stricter change of the challenge: needs a yes first, because a phrase you can't reproduce (or hours you can't
  reach) would lock you out of ever loosening a block. The page asks, then sends `confirmed=True`. That flag ONLY
  answers "are you sure?" for a change that is not loosening - the loosening check is made first, every time, and
  a loosening change gets its ticket whatever the flag says;
- everything else (and a setting not in use: your own phrase while it's off, the random one's length or numbers while
  it's on) is saved at once.

Your own password, an authenticator and the optional recovery code (challenge_secrets.py) are set up here too. Setting
the first password / authenticator is free and gives NO recovery code (forgotten / lost = only uninstalling gets you
out; uninstalling keeps the settings); changing or removing one is loosening (the challenge). Making a recovery code
(or a new one) is loosening too - it passes one whole challenge - and removing it is free. A list with a password /
authenticator step can only be saved once that is set up, and a secret a step asks can't be removed (take the step out
first).

Starting "Pause my blocks" and switching Lockdown off are loosening too (the second one even asks while no challenge is
turned on, `force`); ending a pause and switching Lockdown on are free (`pause_resume` and `antibypass_switch_on`
live in webapi/shell.py, as the top bar uses them).
"""
import secrets
import threading
import time
from datetime import datetime

import antibypass
import applog
import challenge_secrets
import challenges
import modes
import pause
import reminders
import supervisor_actions
from rules import TIME_FMT, days_text, parse_hhmm, window_until

from . import core
from .core import ApiError

MAX_PHRASE_CHARS = 2000              # the longest own phrase (as long as the longest random one)
MAX_WINDOWS = 14
SAVE_KEYS = ("phrase", "steps", "length", "grid", "complex", "use_own", "custom_phrase", "hours", "windows", "wait",
             "sort_unassigned", "challenge_only")
SAVED = "saved"                      # pause_start without a length: the one saved by pause_choose
OFF_CHANGE = "Turn Lockdown off entirely (no blocking, no limits, no reminders, until you turn it back on)"
_setup_lock = threading.Lock()
TOTP_SETUP_SEC = 600                 # an authenticator setup that isn't confirmed within this is forgotten
SECRET_WHAT = {"password": "password", "totp": "authenticator", "supervisor": "supervisor codes"}


def _iso(value):
    return value.isoformat(timespec="seconds") if value else None


@core.internal
def hours_text(cfg: dict) -> str:
    return ", ".join(f"{days_text(w['days'])} {w['start']} to {w['end']}" for w in cfg["windows"])


@core.internal
def describe(cfg: dict) -> str:
    """What loosening a block needs, in one line (the same words as the old window's confirm). A list of steps is told
    step by step; a single phrase is told as before."""
    parts = []
    if cfg["phrase"]:
        steps = antibypass.steps_of(cfg)
        if len(steps) == 1 and steps[0]["kind"] == "phrase" and steps[0]["times"] == 1:
            length = steps[0]["level"]
            which = "your own phrase" if antibypass.own_phrase(cfg) else (
                f"a {length}-character phrase" + (" (with numbers & capitals)" if cfg.get("complex") else ""))
            parts.append(f"typing {which}" + (" in a 3×3 grid" if cfg["grid"] else ""))
        else:
            parts.append(f"doing {challenges.steps_text(steps)}" + (
                " (the phrase in a 3×3 grid)" if cfg["grid"] and challenges.has_phrase(steps) else ""))
    if cfg["hours"]:
        parts.append(f"only {hours_text(cfg)}")
    if antibypass.challenge_only(cfg):
        parts.append("complete the current challenge or get supervisor approval to change it")
    return "Loosening a block needs: " + " · ".join(parts) if parts else "Off. Loosening a block needs nothing."


def _poke(ctx):
    """Tell the status worker something changed (the tray and the mute rule then see it at once). Only the agent has one."""
    hub = getattr(ctx, "hub", None)
    worker = getattr(hub, "status_worker", None)
    if worker is not None:
        worker.poke()


# ---------------------------------------------------------------- what the page shows

def _banner(cfg: dict, now) -> dict:
    """The state of the lock banner. `kind`: off / closed / unlocked / waiting / locked / free. `ends_at` is when it
    changes by itself (the page counts down to it and then asks again); `total_sec` the whole length of an unlock or a
    wait (the bar's scale)."""
    status = antibypass.status(cfg, now)
    until = antibypass.unlocked_until(cfg, now)
    waiting = antibypass.waiting_until(cfg, now)
    nxt = antibypass.next_hours(cfg, now) if cfg["hours"] else None
    ends, total = None, 0
    if not antibypass.active(cfg):
        kind = "off"
    elif status == "closed":
        kind, ends = "closed", nxt
    elif until:
        kind, ends, total = "unlocked", until, antibypass.UNLOCK_MIN * 60
    elif status == "waiting":
        kind, ends, total = "waiting", waiting, max(1, round((cfg.get("wait_min") or 0) * 60))
    elif status == "phrase":
        kind = "locked"
    else:                                   # only allowed hours, and they're on now
        kind = "free"
        ends = min((e for e in (window_until(w, now) for w in cfg["windows"]) if e), default=None)
    return {"kind": kind, "ends_at": _iso(ends), "total_sec": total, "next_open": _iso(nxt) if kind == "closed" else None,
            "summary": describe(cfg), "hours": hours_text(cfg)}


def _pause_data(db, now) -> dict:
    state = pause.state(db, now)
    mode = modes.active(db, now)
    length = pause.next_length(db)
    return {"running": bool(state), "started": _iso(state["started"]) if state else None,
            "until": _iso(state["until"]) if state else None, "silent": bool(state and state["silent"]),
            "options": [{"label": label, "minutes": minutes} for label, minutes in pause.DURATIONS.items()],
            "length": {**length, "own_text": reminders.minutes_text(length["own"])},
            "locked_mode": bool(mode and mode["locked"] and not mode["scheduled"])}


def _off_data(db) -> dict:
    since = antibypass.off_since(db)
    return {"off": bool(since), "since": since or None}


def _secrets_data(db, cfg: dict) -> dict:
    """The password / authenticator / recovery code card - never a secret or a hash: challenge_secrets.status plus
    `used` (the secret kinds the list asks) and `missing` (asked but not set up: such a step is skipped until it is)."""
    out = challenge_secrets.status(db)
    used = challenges.secret_kinds_in(cfg["steps"])
    out["used"] = sorted(used)
    out["missing"] = sorted(k for k in used if not out[k]["set"])
    return out


def _page(ctx) -> dict:
    db, now = ctx.db, ctx.now()
    cfg = antibypass.settings(db)
    return {
        "now": _iso(now),
        "config": {"phrase": bool(cfg["phrase"]), "steps": cfg["steps"], "length": cfg["length"],
                   "challenge_only": bool(cfg["challenge_only"]),
                   "sort_unassigned": bool(cfg["sort_unassigned"]),
                   "grid": bool(cfg["grid"]),
                   "complex": bool(cfg.get("complex")), "use_own": bool(antibypass.own_phrase(cfg)),
                   "custom_phrase": cfg.get("custom_phrase") or "",
                   "hours": bool(cfg["hours"]), "windows": cfg["windows"], "wait_min": cfg.get("wait_min") or 0,
                   "wait_text": reminders.minutes_text(cfg.get("wait_min") or 0)},
        "status": antibypass.status(cfg, now),
        "unlocked_until": _iso(antibypass.unlocked_until(cfg, now)),
        "waiting_until": _iso(antibypass.waiting_until(cfg, now)),
        "banner": _banner(cfg, now),
        "unlock_min": antibypass.UNLOCK_MIN,
        "lengths": antibypass.LENGTHS, "min_length": antibypass.MIN_LENGTH, "max_length": antibypass.MAX_LENGTH,
        "challenge": {**challenges.options(challenges.AB_KINDS), "estimate": challenges.estimate(
            cfg["steps"], bool(cfg["grid"]), len(antibypass.own_phrase(cfg).replace(" ", "")))},
        "secrets": _secrets_data(db, cfg),
        "pause": _pause_data(db, now),
        "lockdown": _off_data(db),
    }


@core.read
def antibypass_get(ctx):
    """Everything the page shows: the settings, the lock banner, the pause card and the Lockdown on / off card."""
    return _page(ctx)


@core.read
def pause_get(ctx):
    """The Pause my blocks card: {running, started, until, silent, options: [{label, minutes}], length:
    {pick, own, own_text, silent, minutes}, locked_mode}."""
    return _pause_data(ctx.db, ctx.now())


# ---------------------------------------------------------------- reading what the page sent

def _flag(value, label) -> bool:
    if not isinstance(value, bool):
        raise ApiError(f"{label}: yes or no expected.")
    return value


def _length(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ApiError(f"Phrase length: a number from {antibypass.MIN_LENGTH} to {antibypass.MAX_LENGTH}.")
    try:
        return antibypass.parse_length(value)
    except ValueError as e:
        raise ApiError(str(e)) from None


def _steps(value) -> list:
    try:
        return challenges.validate_steps(value, challenges.AB_KINDS)
    except ValueError as e:
        raise ApiError(str(e)) from None


def _own_phrase(value) -> str:
    if not isinstance(value, str):
        raise ApiError("Your own phrase: text expected.")
    text = " ".join(value.split())
    if len(text) > MAX_PHRASE_CHARS:
        raise ApiError(f"Your own phrase: at most {MAX_PHRASE_CHARS} characters.")
    if not text.isprintable():
        raise ApiError("Your own phrase: letters, numbers and punctuation only.")
    return text


def _wait(value):
    """The wait after passing, in minutes: typed as "Off", "10", "1h", "1h30" (like the old box) or a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ApiError("Then wait: write a time like 10, 1h or 1h30, or Off.")
    try:
        minutes = reminders.parse_minutes(str(value), least=1)
    except ValueError as e:
        raise ApiError(str(e)) from None
    return int(minutes) if minutes == int(minutes) else minutes


def _own_time(value) -> int:
    """An own time for a pause in whole minutes, typed as "45", "1h" or "1h30"."""
    try:
        minutes = reminders.parse_minutes(str(value), allow_off=False, least=1, most=pause.MOST)
    except ValueError:
        minutes = 0
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not minutes or minutes != int(minutes):
        raise ApiError("Own time: write a time from 1 min to 24 h, like 45, 1h or 1h30.")
    return int(minutes)


def _windows(value) -> list:
    """The allowed hours as stored: [{days, start, end}], times as HH:MM. A window with no day is ignored (as before)."""
    if not isinstance(value, list) or len(value) > MAX_WINDOWS:
        raise ApiError("Hours: a list of time windows expected.")
    out = []
    for w in value:
        if not isinstance(w, dict) or not isinstance(w.get("days"), list) or \
                not all(type(d) is int and 0 <= d <= 6 for d in w["days"]):
            raise ApiError("Hours: each window needs days and a start and end time.")
        if not w["days"]:
            continue
        try:
            start, end = parse_hhmm(w.get("start")), parse_hhmm(w.get("end"))
        except (ValueError, AttributeError):
            raise ApiError("Hours must look like 09:00 or 21:30.") from None
        out.append({"days": sorted(set(w["days"])), "start": f"{start:%H:%M}", "end": f"{end:%H:%M}"})
    return out


def _normal(windows) -> list:
    """Stored windows with their times as HH:MM, so "9:00" and "09:00" compare equal."""
    try:
        return _windows(windows)
    except ApiError:
        return windows


def _fields(sent: dict, old: dict) -> dict:
    """The challenge settings the page asked to change, each one checked. Anything not in SAVE_KEYS is refused."""
    if not isinstance(sent, dict):
        raise ApiError("Bad request: settings expected.")
    unknown = sorted(set(sent) - set(SAVE_KEYS))
    if unknown:
        raise ApiError(f"Bad request: unknown setting {unknown[0]!r}.")
    new = {}
    if "sort_unassigned" in sent:
        new["sort_unassigned"] = _flag(sent["sort_unassigned"], "Let me sort new apps without the challenge")
    if "phrase" in sent:
        new["phrase"] = _flag(sent["phrase"], "Random phrase")
    if "challenge_only" in sent:
        new["challenge_only"] = _flag(sent["challenge_only"], "Protect the challenge")
    if "steps" in sent:
        new["steps"] = _steps(sent["steps"])
    if "length" in sent:
        new["length"] = _length(sent["length"])
    if "grid" in sent:
        new["grid"] = _flag(sent["grid"], "3×3 grid")
    if "complex" in sent:
        new["complex"] = _flag(sent["complex"], "Numbers & CAPITALS")
    if "use_own" in sent:
        new["use_own"] = _flag(sent["use_own"], "Use my own phrase")
    if "custom_phrase" in sent:
        new["custom_phrase"] = _own_phrase(sent["custom_phrase"])
    if "hours" in sent:
        new["hours"] = _flag(sent["hours"], "Only during these hours")
    if "wait" in sent:
        new["wait_min"] = _wait(sent["wait"])
    if "windows" in sent:
        windows = _windows(sent["windows"])
        if not windows:
            raise ApiError("Turn on at least one day.")
        if windows != _normal(old["windows"]):          # (the same hours written another way aren't a change)
            new["windows"] = windows
    return new


# ---------------------------------------------------------------- saving

def _apply(ctx, fields: dict, expected=None, *, supervisor_approved=False) -> dict:
    """Write the challenge settings. Runs now, or - after a passed challenge - on whatever thread the challenge ends
    on: it reads the stored settings again, so the unlock the challenge just opened is kept."""
    with antibypass.settings_lock:
        old = antibypass.settings(ctx.db)
        if expected is not None and _challenge_request_state(old) != expected:
            raise ApiError("Anti-Bypass changed. Start the change again.")
        new = {**old, **fields}
        if not supervisor_approved and antibypass.challenge_only(old) and antibypass.changes_challenge(
                old, new, challenge_secrets.ready(ctx.db)):
            if expected is not None or not antibypass.challenge_edit_open(old, ctx.now()):
                raise ApiError("Complete the current challenge to change its settings.")
        if antibypass.challenge_only(new) and not antibypass.challenge_only(old):
            new["unlocked_from"] = new["unlocked_until"] = None
            new["unlocked_by_supervisor"] = False
        antibypass.save(ctx.db, new)
    _poke(ctx)
    return _page(ctx)


def _challenge_request_state(cfg):
    runtime = {"unlocked_from", "unlocked_until", "unlocked_by_supervisor"}
    return supervisor_actions.fingerprint({k: v for k, v in cfg.items() if k not in runtime})


def _check_challenge_request(ctx, action):
    old = antibypass.settings(ctx.db)
    if _challenge_request_state(old) != action["expected"]:
        raise ApiError("Anti-Bypass changed. Start the change again.")
    if not action.get("authorize_exact_change") and antibypass.challenge_only(old) and antibypass.changes_challenge(
            old, {**old, **action["fields"]}, challenge_secrets.ready(ctx.db)):
        raise ApiError("Complete the current challenge to change its settings.")
    return action


def _approve_challenge(ctx, action):
    return _apply(ctx, action["fields"], expected=action["expected"],
                  supervisor_approved=action.get("authorize_exact_change") is True)


def _challenge_changes(fields, old, new):
    """Describe the exact edits without putting a private custom phrase in the request."""
    names = {"phrase": "the Anti-Bypass challenge", "challenge_only": "Protect the challenge",
             "grid": "3×3 phrase grid", "complex": "Numbers & CAPITALS", "use_own": "custom phrase",
             "hours": "allowed hours", "sort_unassigned": "sorting new apps without the challenge"}
    lines = [f"Turn {'on' if fields[key] else 'off'} {name}" for key, name in names.items() if key in fields]
    if "steps" in fields and not ("length" in fields and old["steps"] == challenges.default_steps(old["length"])
                                  and new["steps"] == challenges.default_steps(new["length"])):
        lines.append(f"Challenge steps: {challenges.steps_text(old['steps'])} → {challenges.steps_text(new['steps'])}")
    if "length" in fields:
        lines.append(f"Phrase length: {old['length']} → {new['length']} characters")
    if "custom_phrase" in fields:
        lines.append("Replace the custom challenge phrase" if fields["custom_phrase"] else "Clear the custom challenge phrase")
    if "wait_min" in fields:
        lines.append(f"Wait after the challenge: {reminders.minutes_text(old['wait_min'] or 0)} → "
                     f"{reminders.minutes_text(new['wait_min'] or 0)}")
    if "windows" in fields:
        lines.append(f"Allowed hours: {hours_text(old)} → {hours_text(new)}")
    return lines


def _asked(cfg: dict) -> dict:
    """The challenge settings as they are met: the steps (in any order; a phrase's length is not met while your own
    phrase is on), your own phrase while it's on, else the random one's length and numbers."""
    own = antibypass.own_phrase(cfg)
    steps = sorted(({**s, "level": 0} if own and s["kind"] == "phrase" else s for s in antibypass.steps_of(cfg)),
                   key=lambda s: s["id"])
    return {**{k: cfg[k] for k in ("phrase", "grid", "hours", "windows", "wait_min")},
            "challenge_only": antibypass.challenge_only(cfg),
            **({"steps": steps} if cfg["phrase"] else {}),
            **({"own": own} if own else {"length": cfg["length"], "complex": cfg.get("complex")})}


@core.loosen
def antibypass_save(ctx, cfg, confirmed=False):
    """Change the challenges: `cfg` holds only what changed (phrase, steps, length, grid, complex, use_own,
    custom_phrase, hours, windows, wait). `steps` is the whole list [{id, kind, level, times}], checked strictly
    (challenges.validate_steps) and compared row by row with the stored one. -> the page data once saved;
    {needs_challenge, ticket, ...} when it weakens Anti-Bypass; {needs_confirm, line} when it is a stricter change
    that wants a yes first (send it again with confirmed=True)."""
    confirmed = _flag(confirmed, "Confirmed")
    old = antibypass.settings(ctx.db)
    fields = {k: v for k, v in _fields(cfg, old).items() if old.get(k) != v}
    if not fields:
        return _page(ctx)
    if "length" in fields and "steps" not in fields and old["steps"] == challenges.default_steps(old["length"]):
        fields["steps"] = challenges.default_steps(fields["length"])   # (a page that knows only a length)
    ready = challenge_secrets.ready(ctx.db)
    missing = challenges.secret_kinds_in(fields.get("steps", [])) - ready
    if missing:
        what = " and ".join(f"your {SECRET_WHAT[k]}" for k in sorted(missing))
        raise ApiError(f"Set up {what} first (Password & authenticator). Then the step can be saved.")
    new = {**old, **fields}
    if new["use_own"] and not new["custom_phrase"]:
        if fields.get("use_own"):
            raise ApiError("Your own phrase: write it first.")
        fields["use_own"] = new["use_own"] = False          # (your own phrase emptied: a random one is asked again)
    protect = antibypass.changes_challenge(old, new, ready)
    protected = protect and antibypass.challenge_only(old)
    looser = antibypass.settings_looser(old, new)
    if not looser and not confirmed and _asked(new) != _asked(old):
        return {"needs_confirm": True, "line": describe(new)}
    if looser or protected:                                # `confirmed` never skips the challenge
        expected = _challenge_request_state(old)
        lines = _challenge_changes(fields, old, new)
        online = supervisor_actions.operation("challenge", lines, fields=fields, expected=expected,
                                              authorize_exact_change=True)
        return ctx.guard.request(lines, lambda: _apply(ctx, fields, expected=expected if not protected else None),
                                 protect_challenge=protect, online=online,
                                 supervisor_action=lambda: _approve_challenge(ctx, online))
    return _apply(ctx, fields)


@core.tighten
def antibypass_lock(ctx):
    """Lock now: end the unlock that is running. Always free (it only makes things stricter)."""
    with antibypass.settings_lock:
        antibypass.lock(ctx.db)
    _poke(ctx)
    return _page(ctx)


def _unlock_request(ctx, line: str, force: bool):
    return ctx.guard.request([line], lambda: _page(ctx), force=force, unlock_only=True)


@core.loosen
def antibypass_unlock_to_edit(ctx):
    """"Unlock to edit": the challenge, with nothing to change - passing it opens the unlock (for a few minutes, after
    the wait if one is set)."""
    return _unlock_request(ctx, f"Allow loosening changes for {antibypass.UNLOCK_MIN} minutes", False)


@core.loosen
def antibypass_try(ctx):
    """"Try the challenge": the same challenge as a loosening change would meet, even when none is turned on or it is
    unlocked, with nothing to change. A dry run: passing it opens no unlock and starts no wait (R28)."""
    return ctx.guard.request(["Try the challenge (nothing is changed)"], lambda: _page(ctx), dry=True)


# ---------------------------------------------------------------- Pause my blocks

def _pause_request_state(db):
    return {"revision": db.get_setting(pause.REVISION_KEY, "0"),
            "mode": db.get_setting(modes.ACTIVE_KEY, ""),
            "off": antibypass.off_since(db)}


def _check_pause_request(ctx, action, now=None):
    if _pause_request_state(ctx.db) != action["expected"]:
        raise ApiError("The pause or blocking mode changed. Start the request again.")
    if action["until"] and (now or ctx.now()) >= datetime.fromisoformat(action["until"]):
        raise supervisor_actions.ApprovalExpired(action["cutoff_reason"])
    if action["minutes"] is None and pause.end_for(ctx.db, None, now or ctx.now()) != datetime.fromisoformat(action["until"]):
        raise supervisor_actions.ApprovalExpired("The original rest-of-day pause expired or the reset time changed.")
    return action


def _pause_operation(db, now, minutes, silent):
    """A pause is asked for today: the request expires at the next reset time."""
    end = pause.end_for(db, None, now)
    change = (f"Pause blocks until {end:%H:%M} (rest of the day)" if minutes is None
              else f"Pause blocks for {pause.label(minutes)} from approval")
    return supervisor_actions.operation("pause", [change, "Silence all notifications"] if silent else [change],
                                        until=end, minutes=minutes, silent=silent, expected=_pause_request_state(db),
                                        cutoff_reason="The day it was asked for ended.")


def _renew_pause(ctx, action):
    if _pause_request_state(ctx.db) != action["expected"]:
        raise ApiError("The pause or blocking mode changed. Start the request again.")
    return _pause_operation(ctx.db, ctx.now(), action["minutes"], action["silent"])


def _approve_pause(ctx, action):
    now = ctx.now()
    _check_pause_request(ctx, action, now)
    approved_end = datetime.fromisoformat(action["until"]) if action["minutes"] is None else None
    try:
        pause.start(ctx.db, now, action["minutes"], action["silent"],
                    expected_revision=action["expected"]["revision"], approved_end=approved_end)
    except ValueError as error:
        raise ApiError(str(error)) from None
    _poke(ctx)
    return _pause_data(ctx.db, ctx.now())


@core.ui
def pause_choose(ctx, change):
    """Save the length of the next pause, for all pause buttons: {"pick": "30" (minutes), "day" or "own", "own": "1h30",
    "silent": bool}. A missing field leaves the saved one unchanged. The challenge is in pause_start."""
    if not isinstance(change, dict) or not change or not set(change) <= set(pause.DEFAULT_LENGTH):
        raise ApiError("Bad request: pick, own or silent expected.")
    length = pause.next_length(ctx.db)
    if "pick" in change:
        if change["pick"] not in (*pause.PICKS, pause.OWN):
            raise ApiError("Pick a length from the list, or an own time.")
        length["pick"] = change["pick"]
    if "own" in change:
        length["own"] = _own_time(change["own"])
    if "silent" in change:
        length["silent"] = _flag(change["silent"], "Silence all notifications")
    pause.save_length(ctx.db, length)
    return _pause_data(ctx.db, ctx.now())


@core.loosen
def pause_start(ctx, minutes=SAVED, silent=None):
    """Pause every block from your own list for 1 min to 24 h or the rest of the day (`minutes` null), and optionally
    silence all notifications. Without arguments: the length and the silent option saved by pause_choose. Starting a
    pause loosens blocks and needs the challenge, also with none turned on while a locked mode is on: the pause lifts
    the blocks of that mode too. Resuming is free (pause_resume)."""
    db, now = ctx.db, ctx.now()
    if minutes == SAVED:
        length = pause.next_length(db)
        minutes, silent = length["minutes"], length["silent"]
    if not pause.allowed(minutes):
        raise ApiError("Pick a pause from 1 min to 24 h, or the rest of the day.")
    silent = _flag(silent is not None and silent, "Silence all notifications")
    end = pause.end_for(db, minutes, now)
    change = (f"Pause all your blocks {pause.how_long(minutes)} (until {end:%H:%M}): every blocked site and app, limits, hours, "
              "modes, temporary and permanent blocks" + (", and silence all notifications" if silent else ""))

    def start():
        pause.start(ctx.db, ctx.now(), minutes, silent)       # (the time it is once the challenge is done)
        _poke(ctx)
        return _pause_data(ctx.db, ctx.now())
    online = _pause_operation(db, now, minutes, silent)
    return ctx.guard.request([change], start, force=_pause_data(db, now)["locked_mode"], online=online)


# ---------------------------------------------------------------- Turn Lockdown off

def _switch_off_request_state(db):
    return {"off_revision": db.setting_revision(antibypass.OFF_KEY),
            "challenge": _challenge_request_state(antibypass.settings(db)), **_pause_request_state(db)}


def _check_switch_off_request(ctx, action):
    expected = action["expected"]
    if antibypass.is_off(ctx.db) or _switch_off_request_state(ctx.db) != expected:
        raise ApiError("Lockdown's enforcement state changed. Start the request again.")
    return action


def _approve_switch_off(ctx, action):
    db = ctx.db
    with db.conn:
        db.conn.execute("BEGIN IMMEDIATE")
        _check_switch_off_request(ctx, action)
        if not db.set_versioned_setting(antibypass.OFF_KEY, ctx.now().strftime(TIME_FMT),
                                        expected_revision=action["expected"]["off_revision"]):
            raise ApiError("Lockdown's enforcement state changed. Start the request again.")
    _poke(ctx)
    return _off_data(db)


@core.loosen
def lockdown_switch_off(ctx):
    """Switch Lockdown off entirely (nothing is enforced until it is switched on). Always asks for the challenge, even
    with none turned on. Switching it back on is free: `antibypass_switch_on` (webapi/shell.py)."""
    if antibypass.is_off(ctx.db):
        return _off_data(ctx.db)

    online = supervisor_actions.operation("switch_off", [OFF_CHANGE], expected=_switch_off_request_state(ctx.db))
    return ctx.guard.request([OFF_CHANGE], lambda: _approve_switch_off(ctx, online), force=True, online=online)


# ---------------------------------------------------------------- own password, authenticator, recovery code

def _uses_secret(cfg, kind):
    return cfg["phrase"] and kind in challenges.secret_kinds_in(antibypass.steps_of(cfg))


def _check_secret_edit(ctx, kind):
    cfg = antibypass.settings(ctx.db)
    if antibypass.challenge_only(cfg) and (kind == "recovery" or _uses_secret(cfg, kind)):
        if not antibypass.challenge_edit_open(cfg, ctx.now()):
            raise ApiError("Complete the current challenge to change its credentials.")


@core.loosen
def antibypass_password_set(ctx, password, again):
    """Set your own password (free while none is set) or change it (the challenge: whoever knows the new one could then
    loosen). Kept only as a salted hash; no recovery code comes with it. -> the page data or {needs_challenge, ticket}
    for a change."""
    try:
        text = challenge_secrets.check_password_text(password)
    except ValueError as e:
        raise ApiError(f"Password: {e}") from None
    if again != password:
        raise ApiError("The passwords don't match.")
    had = challenge_secrets.status(ctx.db)["password"]["set"]

    def apply():
        with antibypass.settings_lock:
            _check_secret_edit(ctx, "password")
            challenge_secrets.set_password(ctx.db, text, ctx.now())
        applog.record("antibypass_change", f"Anti-Bypass: own password {'changed' if had else 'set'}", ctx.db)
        return _page(ctx)
    cfg = antibypass.settings(ctx.db)
    used = _uses_secret(cfg, "password")
    if had or (used and antibypass.challenge_only(cfg)):
        return ctx.guard.request(["Change your Anti-Bypass password"], apply, protect_challenge=used)
    return apply()


@core.loosen
def antibypass_secret_remove(ctx, kind):
    """Forget your password (`kind` "password") or the authenticator ("totp"). Always the challenge; refused while a
    step of the list asks it (take the step out first - that is the challenge too)."""
    if kind not in (*challenges.SECRET_KINDS, "supervisor"):
        raise ApiError("Bad request: password or authenticator expected.")
    if not challenge_secrets.status(ctx.db)[kind]["set"]:
        return _page(ctx)
    what = SECRET_WHAT[kind]

    def check():
        if kind in challenges.secret_kinds_in(antibypass.steps_of(antibypass.settings(ctx.db))):
            raise ApiError(f"Take the {challenges.LABELS[kind]} step out of the challenge list first.")

    def apply():
        check()                                 # (again: the challenge can take minutes)
        challenge_secrets.remove(ctx.db, kind)
        applog.record("antibypass_change", f"Anti-Bypass: {'own password' if kind == 'password' else what} removed",
                      ctx.db)
        return _page(ctx)
    check()
    return ctx.guard.request([f"Remove your Anti-Bypass {what}"], apply)


@core.ui
def antibypass_totp_begin(ctx, kind="totp"):
    """Start setting up an authenticator: a new secret, kept here in memory under a one-time token (nothing is stored
    yet), with its QR code (inline SVG, "" without segno) and the key as text - shown this once. Saving it needs one
    current code of it (antibypass_totp_confirm). -> {token, qr, key, replaces, digits}."""
    if kind not in ("totp", "supervisor"):
        raise ApiError("Unknown authenticator kind.")

    def apply():
        secret = challenge_secrets.new_totp_secret()
        token = secrets.token_urlsafe(18)
        supervisor = kind == "supervisor"
        period = challenge_secrets.SUPERVISOR_PERIOD if supervisor else challenge_secrets.TOTP_PERIOD
        name = challenge_secrets.pc_name() + " supervisor" if supervisor else None
        uri = challenge_secrets.otpauth_uri(secret, name, period)
        with _setup_lock:
            previous = challenge_secrets.load(ctx.db).get(kind, {}).get("secret")
            setattr(ctx, kind + "_pending", {"token": token, "secret": secret, "at": time.monotonic(),
                                             "period": period, "replaces": previous})
        return {"token": token, "qr": challenge_secrets.qr_svg(uri), "uri": uri, "period": period,
                "key": challenge_secrets.group_key(secret), "digits": challenge_secrets.TOTP_DIGITS,
                "replaces": previous is not None}
    # Supervisor codes pass every challenge and wait: creating this access also needs authorization.
    return ctx.guard.request(["Set up supervisor codes"], apply) if kind == "supervisor" else apply()


@core.loosen
def antibypass_totp_confirm(ctx, token, code, kind="totp"):
    """Save the authenticator begun with antibypass_totp_begin once `code` is a current code of it (that code is then
    used). Free while none is set up; replacing one is the challenge (the old one stops working). No recovery code comes
    with it. -> the page data or {needs_challenge, ticket}."""
    if kind not in ("totp", "supervisor"):
        raise ApiError("Unknown authenticator kind.")
    pending = getattr(ctx, kind + "_pending", None)
    if (not isinstance(token, str) or not pending or not secrets.compare_digest(token, pending["token"])
            or time.monotonic() - pending["at"] > TOTP_SETUP_SEC):
        raise ApiError("Start the authenticator setup again.")
    at = challenge_secrets.trusted_epoch(ctx.db)
    step = (challenge_secrets.match_supervisor(pending["secret"], code, at, pending["period"])
            if kind == "supervisor" else challenge_secrets.match_code(pending["secret"], code, at))
    if step is None:
        raise ApiError("That code doesn't match. Type the 6-digit code your app shows for Lockdown now.")
    had = challenge_secrets.status(ctx.db)[kind]["set"]

    def apply():
        with _setup_lock:
            if (getattr(ctx, kind + "_pending", None) is not pending
                    or time.monotonic() - pending["at"] > TOTP_SETUP_SEC):
                raise ApiError("Start the authenticator setup again.")
            if kind == "supervisor":
                try:
                    challenge_secrets.confirm_supervisor(ctx.db, pending["secret"], step, ctx.now(),
                                                         pending["period"], pending["replaces"])
                except ValueError as exc:
                    raise ApiError(str(exc)) from None
            else:
                with antibypass.settings_lock:
                    _check_secret_edit(ctx, kind)
                    challenge_secrets.set_totp(ctx.db, pending["secret"], step, ctx.now(), kind)
            setattr(ctx, kind + "_pending", None)
        applog.record("antibypass_change", "Anti-Bypass: " + SECRET_WHAT[kind] + " " + (
            "set up again (the old one no longer works)" if had else "set up"), ctx.db)
        return _page(ctx)
    cfg = antibypass.settings(ctx.db)
    used = _uses_secret(cfg, kind)
    if had or kind == "supervisor" or (used and antibypass.challenge_only(cfg)):
        label = f"Save your {SECRET_WHAT[kind]}" + (" (the old secret stops working)" if had else "")
        return ctx.guard.request([label], apply, protect_challenge=used)
    return apply()


@core.loosen
def antibypass_recovery_new(ctx):
    """Make a recovery code, or a new one (the old one stops working). Always the challenge: the code passes one whole
    challenge. -> the page data + `recovery_code` (shown once) or {needs_challenge, ticket}."""
    had = challenge_secrets.status(ctx.db)["recovery"]["exists"]

    def apply():
        with antibypass.settings_lock:
            _check_secret_edit(ctx, "recovery")
            code = challenge_secrets.make_recovery(ctx.db, ctx.now())
        applog.record("antibypass_change", "Anti-Bypass: " + ("new recovery code made (the old one no longer works)"
                                                              if had else "recovery code made") + ", shown once", ctx.db)
        return {**_page(ctx), "recovery_code": code}
    return ctx.guard.request(["Make a new recovery code (the old one stops working)" if had
                              else "Make a recovery code (it passes one whole challenge)"], apply,
                             protect_challenge=True)


@core.tighten
def antibypass_recovery_remove(ctx):
    """Delete the recovery code: free (stricter - one way past the challenge less). -> the page data."""
    if challenge_secrets.status(ctx.db)["recovery"]["exists"]:
        challenge_secrets.remove(ctx.db, "recovery")
        applog.record("antibypass_change", "Anti-Bypass: recovery code removed", ctx.db)
    return _page(ctx)


# Other people's keys are independent of the Anti-Bypass guard.
def _supervised_pending(ctx):
    now = time.monotonic()
    return [p["secret"] for kind in ("totp", "supervisor")
            if (p := getattr(ctx, kind + "_pending", None))
            and now - p.get("at", now) <= TOTP_SETUP_SEC]


@core.read
def supervised_codes_get(ctx):
    import supervised_codes
    return supervised_codes.codes(ctx.db, _supervised_pending(ctx))


@core.ui
def supervised_codes_change(ctx, action, name="", value="", entry_id="", period=challenge_secrets.SUPERVISOR_PERIOD):
    import supervised_codes
    try:
        supervised_codes.change(ctx.db, action, name, value, entry_id, _supervised_pending(ctx), period)
    except ValueError as e:
        raise ApiError(str(e)) from None
    return supervised_codes_get(ctx)
