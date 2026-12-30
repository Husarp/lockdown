"""GuardService: the Anti-Bypass challenge, owned by Python.

Anything that loosens a block asks `ctx.guard.request(changes, action, cancel)`. If the challenge isn't needed the
action runs at once; otherwise the SERVER-BUILT action (a closure over validated data) is kept here under a one-time
ticket and the page only gets the ticket. The page then opens the challenge, which shows what Python issued
(`challenge_begin`) and hands back what was typed or tapped (`challenge_submit`). The challenge is a list of steps
(challenges.py: math, memory grid, sorting, typed phrase); a `challenges.Run` per open ticket holds the puzzle, the
answer and the progress, and Python judges every answer. When the last step is passed it unlocks (antibypass.unlock)
and only then runs the stored action. The page never says "confirmed" - there is no such argument anywhere.
The Anti-Bypass list may also hold an "Own password" / "Authenticator code" step: `secrets` (challenge_secrets.Checker:
wrong tries in a row are counted in the database, so across runs and processes) checks those. When a recovery code
exists, a real Anti-Bypass run (not a practice, not the bedtime screen) may be passed whole by it ({"recovery": code}
as the answer): it is used up, a new one is made at once and the reply carries it (`recovery_code`, shown once).
The uninstaller's challenge (`uninstall`, from `--challenge`) asks the list without the password / authenticator steps
and lets only the uninstall through: it never opens the unlock for other changes (antibypass.uninstall_pass).

One challenge is open at a time (a new request cancels the old one), a ticket works once and expires after more than
15 minutes from its first begin(). Grace (an exact revert of a tightening within 10 s needs no challenge) lives here too.

The bedtime screen's "Challenge before Dismiss" uses the same service with the PLAIN variant of `request` (steps=,
phrase_opts=, plain=True): it always asks (whatever Anti-Bypass says - there is no Anti-Bypass wait or hours question
for it), the list is the one the caller gives (reminders.challenge_steps_at), passing it opens NO unlock and starts no
wait (it only runs the action: the Dismiss, once), and the App log says "Bedtime challenge ..." instead of the
Anti-Bypass lines.
"""
import random
import secrets
import sqlite3
import threading
import time

import antibypass
import applog
import challenge_secrets
import challenges
from rules import days_text
from supervisor_actions import describe_request

from . import core
from .core import Envelope, fail, ok

MIN_MS_PER_CHAR = challenges.PHRASE_MS_PER_CHAR   # typing the phrase faster than this per character isn't a human
TICKET_TTL_SEC = 900        # more than 15 minutes from the first begin(), across every puzzle and step
GRACE_SEC = 10              # after a tightening change, this long to undo it (revert only) without the challenge
SHOWN_CHANGES = 5           # lines listed in the challenge; the rest is "and N more"
MODES = ("phrase", "grid", "math", "memory", "sort", "captcha", "password", "totp")  # something to answer
REFUSED_TEXT = {"password": "That isn't the password. Try again.",
                "totp": "That code is wrong or already used. Type the current code from your app.",
                "recovery": "That isn't the recovery code. Try again."}
REFUSED_LOG = {"password": "wrong password", "totp": "wrong authenticator code", "recovery": "wrong recovery code"}


class _Pending:
    """One request waiting for its challenge."""

    def __init__(self, changes, action, cancel, force, dry=False, plain=None, uninstall=False, unlock_only=False,
                 protect_challenge=False, online=None, supervisor_action=None):
        self.changes, self.action, self.cancel, self.force = changes, action, cancel, force
        self.protect_challenge = protect_challenge
        self.online = online
        self.supervisor_action = supervisor_action
        self.unlock_only = unlock_only  # explicit "Unlock to edit", rather than an individual change
        self.uninstall = uninstall  # the uninstaller's challenge: no password / authenticator steps, opens no unlock
        self.dry = dry              # a dry run ("Try the challenge"): a pass opens no unlock and starts no wait
        self.plain = plain          # the bedtime variant: {steps, complex, grid, title, note}, else None (Anti-Bypass)
        self.started = None        # first begin(), never reset by new puzzles or another begin()
        self.mode = None            # set by begin(): phrase | grid | math | memory | sort | password | totp | waiting | closed
        self.run = None             # the challenges.Run (steps, puzzle, progress) while a puzzle is up
        self.requirements = None    # Anti-Bypass requirements used at begin()

    def supervisor_blocked(self, cfg):
        return (self.protect_challenge and self.supervisor_action is None
                and antibypass.challenge_only(cfg))

    @property
    def phrase(self):
        """What must be typed now (a phrase puzzle), else None."""
        return self.run.puzzle.view.get("phrase") if self.run else None

    @property
    def words(self):
        """The words to type one at a time now (a phrase puzzle in grid mode), else None."""
        return self.run.puzzle.view.get("grid_words") if self.run else None


class GuardService:
    """One per agent, thread-safe. `db_provider()` gives the calling thread's own Database; `clock(db)` the trusted
    time; `monotonic` times tickets and typing (all three are swapped by the tests)."""

    def __init__(self, db_provider, clock=None, monotonic=time.monotonic, rng=random):
        self._db = db_provider
        self._clock = clock
        self._mono = monotonic
        self._rng = rng
        self._lock = threading.Lock()
        self._ticket: str | None = None
        self._open: _Pending | None = None
        self._ended: dict[str, str] = {}       # recent ticket endings, for an accurate message (bounded, no answers)
        self._grace: dict[str, tuple] = {}      # domain -> (state to revert to, expiry)
        self.secrets = challenge_secrets.Checker(db_provider)
        self.online_peer = lambda: ""

    def knows(self, ticket) -> bool:
        """Did this guard issue `ticket` (open now or ended lately)? Each process answers only its own tickets."""
        with self._lock:
            return isinstance(ticket, str) and (ticket == self._ticket or ticket in self._ended)

    def _now(self, db):
        if self._clock:
            return self._clock(db)
        from trusted_time import now_from_db
        return now_from_db(db)

    # ---------------- asking

    def request(self, changes: list[str], action, cancel=None, force: bool = False, dry: bool = False, steps=None,
                phrase_opts=None, plain: bool = False, title: str | None = None, note: str | None = None,
                uninstall: bool = False, unlock_only: bool = False, protect_challenge: bool = False,
                online=None, supervisor_action=None) -> Envelope:
        """Run `action` now if Anti-Bypass allows it (status "free"; with force - a locked mode - only while a passed
        challenge is still unlocked), else keep it under a ticket for the challenge. `cancel` undoes whatever the
        page shows if the challenge is cancelled or never passed. `dry`: always the challenge, and passing it only runs
        `action` - no unlock is opened and no wait is started (nothing is allowed by it).

        `protect_challenge` marks a change to the challenge or its protection. While Protect the challenge is
        on, it needs a personal edit window or a separately supplied `supervisor_action`. That callback
        runs only for this ticket and does not open a personal edit window. An online action must likewise
        have an explicit record for the exact change.

        The bedtime variant (`plain=True`, with `steps`, and `phrase_opts` = {"complex", "grid"}; there is no own phrase):
        it ALWAYS asks, with exactly these steps - Anti-Bypass being free, closed (hours) or waiting changes nothing; a
        pass opens no unlock and starts no wait, it only runs `action`; `title` / `note` are what the dialog says
        (begin's data) and the App log says "Bedtime challenge ..." instead of the Anti-Bypass lines.

        `uninstall` (the uninstaller's `--challenge`): the list without the password / authenticator steps; passing it
        runs `action` and opens no unlock for other changes - with a wait set, the uninstaller's own wait starts, and
        after it uninstalling is free for a while (antibypass.uninstall_open)."""
        db = self._db()
        cfg, now = antibypass.settings(db), self._now(db)
        supervisor_unlock = protect_challenge and antibypass.challenge_only(cfg) and cfg["unlocked_by_supervisor"]
        variant = None
        if plain:
            rows = challenges.read_steps(steps)
            if not rows:
                raise ValueError("A bedtime challenge needs at least one step.")
            opts = phrase_opts or {}
            variant = {"steps": rows, "complex": bool(opts.get("complex")), "grid": bool(opts.get("grid")),
                       "title": title, "note": note}
        elif (not dry and not supervisor_unlock and antibypass.status(cfg, now) == "free"
              and not (force and not antibypass.unlocked_until(cfg, now))):
            return ok(action())
        elif uninstall and antibypass.status(cfg, now) == "phrase" and antibypass.uninstall_open(db, now):
            antibypass.uninstall_used(db)               # (its own wait ran out: one uninstall)
            return ok(action())
        changes = [str(c) for c in changes]
        pending = _Pending(changes, action, cancel, force, dry, variant, uninstall=uninstall and not plain,
                           unlock_only=unlock_only and not (plain or dry or uninstall),
                           protect_challenge=protect_challenge,
                           online=online if not (plain or dry or uninstall or unlock_only) else None,
                           supervisor_action=supervisor_action)
        ticket = secrets.token_urlsafe(18)
        with self._lock:
            previous = self._end_locked("was replaced by a new challenge")
            self._ticket, self._open = ticket, pending
        self._run_cancel(previous)          # one challenge at a time: a new request cancels the one still open
        out = {"needs_challenge": True, "ticket": ticket, "changes": changes[:SHOWN_CHANGES],
               "more": max(0, len(changes) - SHOWN_CHANGES)}
        if variant:
            out.update(self._plain_text(variant))
        return ok(out)

    def _online_peer(self):
        try:
            return self.online_peer()
        except (OSError, sqlite3.Error):
            return ""

    def take_online(self, ticket, queue=None):
        """Retire the open challenge only after its exact action was durably queued."""
        pending = self._live(ticket)
        if pending is None:
            raise core.ApiError(self._unavailable(ticket)["error"])
        with self._lock:
            if self._open is not pending or pending.mode is None or not pending.online:
                raise core.ApiError("This change cannot be sent for approval. Start the change again.")
            if pending.supervisor_blocked(antibypass.settings(self._db())):
                raise core.ApiError("Complete the current challenge to change its settings.")
            if not self._online_peer():
                raise core.ApiError("Pair with a supervisor in Requests first.")
            request = describe_request(pending.online, self._now(self._db()))
            result = queue(request) if queue is not None else request
            self._end_locked("was sent for supervisor approval")
        self._run_cancel(pending)
        return result

    @staticmethod
    def _plain_text(variant: dict) -> dict:
        """What the bedtime variant tells the dialog: plain (never mention unlocking), and its title / note if any."""
        out = {"plain": True}
        out.update({k: variant[k] for k in ("title", "note") if variant.get(k)})
        return out

    def _run_cancel(self, pending):
        if pending is not None:
            pending.run = None          # (the run goes with the ticket: a new one starts at step 1 with new puzzles)
        if pending is not None and pending.cancel is not None:
            try:
                pending.cancel()
            except Exception:
                import traceback
                core.log_error(f"Challenge cancel failed: {traceback.format_exc()}")

    def _end_locked(self, reason):
        """Forget the open ticket, retaining only its ending. Caller holds the lock."""
        pending = self._open
        if self._ticket is not None:
            self._ended[self._ticket] = f"This challenge {reason}. Start the change again."
            if len(self._ended) > 128:
                del self._ended[next(iter(self._ended))]
        self._ticket = self._open = None
        return pending

    def _unavailable(self, ticket):
        message = self._ended.get(ticket) if isinstance(ticket, str) else None
        return fail(message or "This challenge is no longer active. Start the change again.")

    def _live(self, ticket):
        """The open request for `ticket`, or None (unknown, used, replaced or expired - an expired one is cancelled)."""
        expired = None
        with self._lock:
            if not isinstance(ticket, str) or ticket != self._ticket or self._open is None:
                return None
            if self._open.started is not None and self._mono() - self._open.started > TICKET_TTL_SEC:
                expired = self._end_locked("expired because it took more than 15 minutes")
            else:
                return self._open
        self._run_cancel(expired)
        return None

    # ---------------- the challenge

    def _requirements(self, pending, cfg):
        """The settings a run relies on, excluding runtime unlock timestamps and unrelated choices."""
        steps = (antibypass.uninstall_steps(cfg) if pending.uninstall
                 else antibypass.asked_steps(cfg, self.secrets.ready()))
        return {"steps": steps, "grid": bool(cfg["grid"]), "complex": bool(cfg.get("complex")),
                "own": antibypass.own_phrase(cfg), "enabled": bool(cfg["phrase"]),
                "supervisor_blocked": pending.supervisor_blocked(cfg),
                "wait": cfg["wait_min"] or 0,
                "hours": cfg["windows"] if cfg["hours"] else None}

    def begin(self, ticket) -> Envelope:
        """What the challenge shows: {mode: phrase | grid | math | memory | sort | waiting | closed, changes, more, ...}.
        A fresh run of the step list is made and kept here (new puzzles every call). The first puzzle's fields are at
        the top as before (phrase | grid_words + length, expr + find_x, size + lit + ordered, items) and `run` has the
        whole view (challenges.Run.view: the steps strip, the step, how many are done)."""
        pending = self._live(ticket)
        if pending is None:
            return self._unavailable(ticket)
        with self._lock:
            if self._open is not pending:
                return self._unavailable(ticket)
            if pending.started is None:
                pending.started = self._mono()
        db = self._db()
        cfg, now = antibypass.settings(db), self._now(db)
        requirements = None if pending.plain else self._requirements(pending, cfg)
        supervisor_blocked = requirements is not None and requirements["supervisor_blocked"]
        data = {"changes": pending.changes[:SHOWN_CHANGES], "more": max(0, len(pending.changes) - SHOWN_CHANGES),
                "unlock_min": antibypass.UNLOCK_MIN, "now": now.isoformat(timespec="seconds")}
        if supervisor_blocked:
            data["title"] = "Complete your current challenge"
        waiting, run = antibypass.waiting_until(cfg, now), None
        if not waiting and pending.uninstall:
            waiting = antibypass.uninstall_waiting(db, now)
        if pending.plain:           # the bedtime screen's own list: no Anti-Bypass wait / hours, and nothing is unlocked
            plain = pending.plain
            run = challenges.Run(plain["steps"], grid=plain["grid"], complex=plain["complex"], rng=self._rng,
                                 clock=lambda: self._mono())
            mode = self._mode(run)
            data.update(self._shown(run))
            data.update(self._plain_text(plain))
        elif waiting:
            mode = "waiting"        # passed already: never show the challenge again (doing it again restarts the wait)
            data["waiting_until"] = waiting.isoformat(timespec="seconds")
        elif antibypass.status(cfg, now) == "closed":
            mode = "closed"
            nxt = antibypass.next_hours(cfg, now)
            data["next_open"] = nxt.isoformat(timespec="seconds") if nxt else None
            data["hours_text"] = ", ".join(f"{days_text(w['days'])} {w['start']} to {w['end']}" for w in cfg["windows"])
        else:
            run = challenges.Run(requirements["steps"], grid=requirements["grid"], complex=requirements["complex"],
                                 own=requirements["own"], rng=self._rng, clock=lambda: self._mono(),
                                 kinds=challenges.AB_KINDS, secrets=self.secrets,
                                 recovery=not pending.dry)
            mode = self._mode(run)
            data.update(self._shown(run))
        data["supervisor"] = not supervisor_blocked and challenge_secrets.status(db)["supervisor"]["set"]
        if pending.online and not supervisor_blocked:
            try:
                request = describe_request(pending.online, now)
            except core.ApiError as error:
                data["request_unavailable"] = str(error)
            else:
                data.update(request=True, request_peer=self._online_peer(), request_changes=request["changes"],
                            request_host=request.get("host"), request_app=request.get("app"))
        elif pending.unlock_only:
            data["request_unavailable"] = "To send a request, open the specific edit first, such as Add time. Unlock to edit has no specific change to approve."
        elif not (pending.dry or pending.plain or pending.uninstall) and (data["supervisor"] or self._online_peer()):
            method = "your challenge or a supervisor code" if data["supervisor"] else "your challenge"
            data["request_unavailable"] = f"This change uses {method}. Online requests are available for Add time and supported settings or rule edits."
        data["mode"] = mode
        with self._lock:
            if self._open is not pending:        # replaced while we were working
                return self._unavailable(ticket)
            pending.mode = mode
            pending.run = run
            pending.requirements = requirements
        return ok(data)

    def _mode(self, run) -> str:
        """How the page shows the puzzle that is up: grid | phrase | math | memory | sort | password | totp."""
        kind = run.puzzle.kind
        return ("grid" if run.grid else "phrase") if kind == "phrase" else kind

    def _shown(self, run) -> dict:
        """The puzzle that is up, for the page: its own fields at the top and the whole run view under `run`."""
        view = run.view()
        out = {k: view[k] for k in run.puzzle.view}
        if run.puzzle.kind == "phrase":
            out["length"] = len(out.get("phrase") or " ".join(out["grid_words"]))
        out["mode"] = self._mode(run)
        out["run"] = view
        return out

    def submit(self, ticket, typed) -> Envelope:
        """The answer to the puzzle that is up: the phrase as typed (a string; in grid mode the words in order, a list),
        a number typed for a sum, the cells tapped in order (memory), the items tapped in order (sorting), the password
        or the 6-digit code typed, or {"recovery": code} instead of any answer (passes the whole run while a code
        exists - not in a practice run; the reply then carries the NEW code, `recovery_code`, shown once). Python
        judges it. A password / code that is
        not right is refused (the same step stays; after a few wrong tries in a row each next one has to wait). A
        phrase that doesn't match / came too fast is refused (fix it and send again). Any other puzzle that is
        wrong or too quick gives {wrong: true, next: <view>, message} (a new puzzle of that step); a right one with more
        to do gives {passed: false, next: <view>}. The last one right unlocks and runs the stored action - or, if a wait
        is set, cancels it and says when."""
        pending = self._live(ticket)
        if pending is None:
            return self._unavailable(ticket)
        db = self._db()
        supervisor = isinstance(typed, dict) and list(typed) == ["supervisor"]
        waiting = None
        with self._lock, antibypass.settings_lock:
            if self._open is not pending:
                return self._unavailable(ticket)
            cfg, now = antibypass.settings(db), self._now(db)
            if supervisor and pending.supervisor_blocked(cfg):
                return fail("A supervisor code cannot turn off or change this challenge.")
            if pending.requirements is not None and pending.requirements != self._requirements(pending, cfg):
                return fail("The challenge requirements changed. Start the change again.")
            if supervisor:
                # This authorizes the stored action during waits / closed hours too. Preserve existing
                # waits / unlocks unless the explicit action is "Unlock to edit".
                if pending.started is None or pending.mode is None:
                    return fail("Start the challenge first.")
                approved = self.secrets.check_supervisor(typed["supervisor"])
                if approved is None:
                    return fail("Too many wrong tries. Wait, then try again.")
                if not approved:
                    applog.record("challenge_failed", self._failed(pending, "wrong supervisor code"), db)
                    return fail("That supervisor code isn't right (or it was used already).")
                self._end_locked("has already been used")
                if pending.unlock_only:
                    antibypass.unlock(db, now, wait=False)
            else:
                run = pending.run
                if pending.mode not in MODES or run is None:
                    return fail("There is nothing to type right now.")
                if not pending.plain and (antibypass.waiting_until(cfg, now) or antibypass.status(cfg, now) == "closed"
                                          or (pending.uninstall and antibypass.uninstall_waiting(db, now))):
                    return fail("Changes like this aren't possible right now.")
                was = run.step
                result = run.answer(typed)
                if result == challenges.PASSED:
                    self._end_locked("has already been used")   # one use, whatever happens next
                    if not (pending.plain or pending.dry):
                        waiting = antibypass.uninstall_pass(db, now) if pending.uninstall else antibypass.unlock(db, now)
                else:
                    pending.mode = self._mode(run)
                shown = None if result == challenges.PASSED else self._shown(run)
        if supervisor:
            applog.record("challenge_passed", "Supervisor code accepted (" + self._for(pending) + ")", db)
            return ok({"passed": True, "result": (pending.supervisor_action or pending.action)()})
        if result == challenges.MISMATCH:
            applog.record("challenge_failed", self._failed(pending, "what was typed didn't match"), db)
            return fail("That doesn't match. Try again.")
        if result == challenges.TOO_FAST:
            applog.record("challenge_failed", self._failed(pending, "typed too fast"), db)
            return fail("That was too fast. Type the text by hand.")
        if result == challenges.WRONG:
            how = "answered too fast" if run.last_too_fast else "wrong answer"
            applog.record("challenge_failed", self._failed(pending, f"{how} in {challenges.step_label(was)}"), db)
            return ok({"wrong": True, "next": shown,
                       "message": "That was too fast. Here is a new one." if run.last_too_fast
                       else "That wasn't right. Here is a new one."})
        if result == challenges.BUSY:
            wait = max(1, int(-(-self.secrets.wait_left() // 1)))
            return fail(f"Too many wrong tries. Wait {wait} s, then try again.")
        if result == challenges.REFUSED:
            what = run.last_refused
            applog.record("challenge_failed", self._failed(pending, REFUSED_LOG.get(what, "wrong answer")), db)
            return fail(REFUSED_TEXT.get(what, "That wasn't right. Try again."))
        if result == challenges.RIGHT:
            return ok({"passed": False, "next": shown})
        new_code = {}
        if run.new_code:
            applog.record("antibypass_change", f"Anti-Bypass: recovery code used to pass the challenge "
                                               f"({self._for(pending)}), and the code is used up", db)
            applog.record("antibypass_change", "Anti-Bypass: a new recovery code was made and shown once (the old one "
                                               "no longer works)", db)
            new_code = {"recovery_code": run.new_code}
        if pending.plain:           # the bedtime Dismiss: no unlock, no wait - just the action, once
            applog.record("challenge_passed", "Bedtime challenge passed (before Dismiss)", db)
            return ok({"passed": True, "result": pending.action()})
        if pending.dry:
            applog.record("challenge_passed", "Anti-Bypass challenge passed (a practice run, nothing was changed)", db)
            return ok({"passed": True, "dry": True, "result": pending.action()})
        if waiting:
            applog.record("challenge_passed", f"Anti-Bypass challenge passed ({self._for(pending)}); the wait runs "
                                              f"until {waiting:%H:%M}, nothing was changed yet", db)
            self._run_cancel(pending)               # a cooling-off period: nothing is done now, come back later
            return ok({"passed": True, "waiting_until": waiting.isoformat(timespec="seconds"), **new_code})
        applog.record("challenge_passed", f"Anti-Bypass challenge passed ({self._for(pending)})"
                                          + (" (only this, nothing else unlocked)" if pending.uninstall else ""), db)
        return ok({"passed": True, "result": pending.action(), **new_code})

    def _failed(self, pending, how: str) -> str:
        """The App log line for a failed try: "Anti-Bypass challenge failed: <how> (for: ...)"; the bedtime Dismiss's
        own list says "Bedtime challenge failed: <how>"."""
        if pending.plain:
            return f"Bedtime challenge failed: {how}"
        return f"Anti-Bypass challenge failed: {how} ({self._for(pending)})"

    @staticmethod
    def _for(pending) -> str:
        """What the challenge was for, for the App log: the first few lines it showed."""
        shown = ", ".join(pending.changes[:3]) + (f" and {len(pending.changes) - 3} more" if len(pending.changes) > 3 else "")
        return f"for: {shown}" if shown else "no change named"

    def cancel(self, ticket) -> Envelope:
        """The challenge was closed (Cancel, Esc, OK on a waiting / closed note): run the stored cancel."""
        with self._lock:
            if not isinstance(ticket, str) or ticket != self._ticket:
                return ok()
            pending = self._end_locked("was canceled")
        self._run_cancel(pending)
        return ok()

    # ---------------- grace

    def grace_note(self, domain: str, revert_to):
        """Remember the state to revert to after a tightening change, so an accidental toggle can be undone within
        a few seconds without the challenge (see grace_ok)."""
        with self._lock:
            self._grace[domain] = (revert_to, self._mono() + GRACE_SEC)

    def grace_ok(self, domain: str, new_state) -> bool:
        """True if `new_state` exactly reverts a tightening made in this domain in the last few seconds - then the
        loosening is allowed without the challenge (and the grace is spent)."""
        with self._lock:
            entry = self._grace.get(domain)
            if entry is None:
                return False
            state, until = entry
            if self._mono() >= until:
                del self._grace[domain]
                return False
            if state == new_state:
                del self._grace[domain]
                return True
            return False


# ---------------------------------------------------------------- Api methods

@core.ui
def challenge_begin(ctx, ticket):
    """What the challenge shows for this ticket (see GuardService.begin)."""
    return ctx.guard.begin(ticket)


@core.ui
def challenge_submit(ctx, ticket, typed):
    """The answer to the puzzle that is up (the phrase typed, the grid words in order, a number, the cells or items
    tapped in order). Python decides; after the last one the stored change is made."""
    return ctx.guard.submit(ticket, typed)


@core.ui
def challenge_cancel(ctx, ticket):
    return ctx.guard.cancel(ticket)


@core.read
def antibypass_status(ctx):
    """Where Anti-Bypass stands right now, for the "Locked" strip and banners. Never the custom phrase itself."""
    db = ctx.db
    cfg, now = antibypass.settings(db), ctx.now()
    waiting = antibypass.waiting_until(cfg, now)
    until = antibypass.unlocked_until(cfg, now)
    nxt = antibypass.next_hours(cfg, now) if cfg["hours"] else None
    return {"status": antibypass.status(cfg, now), "active": antibypass.active(cfg), "phrase": cfg["phrase"],
            "grid": cfg["grid"], "complex": cfg.get("complex", False), "custom_phrase": bool(antibypass.own_phrase(cfg)),
            "length": cfg["length"], "hours": cfg["hours"], "windows": cfg["windows"], "wait_min": cfg["wait_min"],
            "unlock_min": antibypass.UNLOCK_MIN, "unlocked_until": until, "waiting_until": waiting,
            "next_open": nxt, "off": antibypass.is_off(db), "now": now}
