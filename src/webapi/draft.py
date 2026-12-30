"""The draft (unsaved changes) over the bridge: BLUEPRINT 3.0 "Draft" and the "Blocklist / Draft" rows of section 4.

The agent has 1 `gui.draft.Draft` (made on first use, stored on the Context): a WebDraft with all writes made by the
service. A save sends the changes of the draft (`change_of`) to the service (`draft_apply` in
webapi/draft_service.py). The service applies them on the current config.db and checks for loosening changes with
`antibypass.draft_changes`. A loosening save waits in the service's GuardService for the challenge, and the page gets
only the ticket. The result (`service_outcome`) reads the draft again, or discards the edit after a failed challenge
(below). The service alone decides about loosening changes.

- Autosave on: every edit saves at once through that guard; a challenge that is cancelled (or never passed) throws
  the edit away (`Draft.discard`), as today. Autosave off: edits stay pending until Save (also through the guard).
- Every change of the draft pushes `draft` ({dirty, autosave, change_summary, ...}); the shell's save bar and the
  Blocking page listen to it. A finished save also pushes `blocks_changed` and pokes the status worker.
- Other tickets (Add / Edit, Groups, Notifications ...) change the draft with `run_edit(ctx, lambda d: ...)`, which
  holds the draft's lock, collects a challenge ticket if the guard asked for one and returns it as the Api reply.

The Api calls come from many threads; `lock` serialises every use of the draft. The Draft's `db` is a proxy to the
calling thread's own connection (see core.Context).
"""
import itertools
import json
import secrets
import threading
import time

import alerts
from gui.draft import Draft

from . import core, service_methods
from .core import ApiError, ok
from .draft_service import MAX_SETTING, revision, revision_digest, setting_ok

lock = threading.RLock()          # every use of the draft (the Api runs on many threads; GuardService actions too)
_create = threading.Lock()
_local = threading.local()        # per call: the guard's reply, whether the push should make the Blocking page reload
_rev = itertools.count(1)         # makes every `draft` push different (the publisher drops a repeat of the same payload)

REFRESH_SEC = 30                  # a clean draft is read again from the database at least this often (the service
#                                   removes expired temporary blocks) - or at once when the blocked items changed
MAX_LINES = 20                    # what draft_get_state lists
SUMMARY_NAMES = 3                 # names in the save bar's "what changed" text, then "and N more"


class _ThreadDb:
    """The Draft's `db`: always the connection of the thread that is calling (a sqlite connection belongs to one thread
    here, see core.Context)."""

    def __init__(self, ctx):
        self._ctx = ctx

    def __getattr__(self, name):
        return getattr(self._ctx.db, name)


class WebDraft(Draft):
    """gui.draft.Draft with all writes made by the service (a save, Block now, Auto-save) and the time of the last
    read. A clean draft is read again only after a possible change."""

    def __init__(self, db, ctx):
        self.ctx = ctx
        self.loaded_at = 0.0
        self.loaded_version = None
        self.sent = None              # the save the service hasn't finished: (its seq, the draft's _revision then)
        self.waiting = None           # that save's ticket while the service holds it for the challenge
        super().__init__(db)

    def reload(self):
        super().reload()
        self.loaded_at = time.monotonic()
        self.loaded_version = self.db.items_version()

    def stale(self) -> bool:
        return self.db.items_version() != self.loaded_version or time.monotonic() - self.loaded_at > REFRESH_SEC

    def refresh_if_clean(self):
        if self.stale() and not self.dirty:
            self.reload()

    def save(self):
        """draft_apply: the service saves the changes without a wait (the outcome reads this draft again) or after the
        challenge passes (run_edit then returns the ticket)."""
        seq = secrets.token_urlsafe(9)
        self.sent, self.waiting = (seq, _revision(self)), None
        data = _answer(service_methods.service_call(self.ctx, "draft_apply", [change_of(self, seq)]))
        if isinstance(data, dict) and data.get("needs_challenge"):
            self.waiting = data.get("ticket")
            _local.reply = ok(data)

    def outcome(self, seq, saved):
        """The service finished the save `seq`. After a write, the draft is read again, or saved again for edits made
        after the send (judged like any edit, R28). Without a write (a canceled or failed challenge), the edit is
        discarded with Auto-save on and pending with Auto-save off. The outcome of an older save (a replaced ticket)
        changes nothing."""
        if self.sent is None or seq != self.sent[0]:
            return
        revision, self.sent, self.waiting = self.sent[1], None, None
        if not saved:
            if self.autosave:
                self.discard()
            else:
                self._notify("changed")
        elif _revision(self) != revision:
            self.save()
        else:
            self.reload()
            self._notify("saved")

    def approved(self, written):
        """A supervisor's approval wrote a draft (revision_digest `written`). This draft is read again when it has no
        other unsaved edits. Other edits are still pending."""
        if not self.dirty or revision_digest(self.items, self.groups, self.settings) == written:
            self.sent = self.waiting = None
            self.reload()
            self._notify("saved")

    def discard(self):
        """Throw the unsaved edits away, and the challenge the service still holds for them: passing it can't save
        them any more."""
        ticket, self.sent, self.waiting = self.waiting, None, None
        if ticket:
            from .guard import challenge_cancel
            service_methods.route(self.ctx, "challenge_cancel", challenge_cancel, (ticket,))
        super().discard()

    def _write_autosave(self, on: bool):
        _answer(service_methods.service_call(self.ctx, "draft_autosave", [on]))

    def _write_block_now(self, owner_id: int, until: str, group: bool) -> str:
        return _answer(service_methods.service_call(self.ctx, "draft_block_now", [owner_id, until, group]))


@core.internal
def change_of(d: Draft, seq: str) -> dict:
    """The changes of the draft for draft_apply (draft_service.read_change): new and changed items and groups as a
    whole, the ids of the removed ones, and the changed settings."""
    change = {"seq": seq,
              "items": {i: item for i, item in d.items.items() if d.is_unsaved(i)},
              "removed_items": sorted(set(d.saved_items) - set(d.items)),
              "groups": {g: group for g, group in d.groups.items() if d.is_group_unsaved(g)},
              "removed_groups": sorted(set(d.saved_groups) - set(d.groups)),
              "settings": {k: v for k, v in d.settings.items() if v != d.saved_settings.get(k)}}
    return json.loads(json.dumps(change))


def _answer(reply):
    """The data of the service's reply, or its error as an ApiError (the edit stays in the draft)."""
    if not reply.get("ok"):
        raise ApiError(reply.get("error") or "Not allowed.")
    return reply.get("data")


# ---------------------------------------------------------------- the one Draft

@core.internal
def draft_of(ctx) -> WebDraft:
    """The agent's Draft (made on the first call). Also hands the shell its "what changed" function."""
    d = getattr(ctx, "draft", None)
    if d is None:
        with _create:
            d = getattr(ctx, "draft", None)
            if d is None:
                d = WebDraft(_ThreadDb(ctx), ctx)
                d.listeners.append(lambda kind: _changed(ctx, d, kind))
                ctx.draft = d
                ctx.draft_state = lambda: _shell_state(d)
    return d


@core.internal
def service_outcome(ctx, payload):
    """draft_service.OUTCOME {seq, saved} from the service (service_methods._deliver) for the draft's save `seq`. The
    outcome is part of the answer to another call (submit or cancel of a challenge), and the page gets that answer
    even when this step fails."""
    d = getattr(ctx, "draft", None)
    if d is not None and isinstance(payload, dict):
        with lock:
            try:
                d.outcome(payload.get("seq"), bool(payload.get("saved")))
            except Exception:
                import traceback
                core.log_error(f"Following the service's save of the draft failed: {traceback.format_exc()}")


@core.internal
def service_approved(ctx, payload):
    """draft_service.APPROVED {revision} from the service (service_methods._deliver): an online approval wrote a draft."""
    d = getattr(ctx, "draft", None)
    if d is not None and isinstance(payload, dict):
        with lock:
            try:
                d.approved(payload.get("revision"))
            except Exception:
                import traceback
                core.log_error(f"Following an approved draft failed: {traceback.format_exc()}")


def _revision(d) -> tuple:
    """Everything the draft holds, to tell whether it changed after a save was sent."""
    return revision(d.items, d.groups, d.settings)


def _asks(reply) -> bool:
    data = reply.get("data") if isinstance(reply, dict) and reply.get("ok") else None
    return isinstance(data, dict) and bool(data.get("needs_challenge"))


# ---------------------------------------------------------------- what the save bar says

@core.internal
def change_lines(d: Draft) -> list[str]:
    """What is waiting to be saved, one short line each ("Removed YouTube"), in a steady order."""
    lines = []
    for item_id, item in sorted(d.items.items(), key=lambda kv: kv[1]["display_name"].lower()):
        saved = d.saved_items.get(item_id)
        if saved is None:
            lines.append(f"Added {item['display_name']}")
        elif d.is_unsaved(item_id):
            if bool(saved.get("disabled")) != bool(item.get("disabled")):
                lines.append(f"{'Disabled' if item.get('disabled') else 'Enabled'} {item['display_name']}")
            else:
                lines.append(f"Changed {item['display_name']}")
    for item_id in sorted(set(d.saved_items) - set(d.items), key=lambda i: d.saved_items[i]["display_name"].lower()):
        lines.append(f"Removed {d.saved_items[item_id]['display_name']}")
    for group_id, group in sorted(d.groups.items(), key=lambda kv: kv[1]["name"].lower()):
        saved = d.saved_groups.get(group_id)
        if saved is None:
            lines.append(f"Added group {group['name']}")
        elif d.is_group_unsaved(group_id):
            if bool(saved.get("disabled")) != bool(group.get("disabled")):
                lines.append(f"{'Disabled' if group.get('disabled') else 'Enabled'} group {group['name']}")
            else:
                lines.append(f"Changed group {group['name']}")
    for group_id in sorted(set(d.saved_groups) - set(d.groups), key=lambda g: d.saved_groups[g]["name"].lower()):
        lines.append(f"Removed group {d.saved_groups[group_id]['name']}")
    if d.settings != d.saved_settings:
        lines.append("Notification settings")
    return lines


@core.internal
def summary_of(lines: list[str]) -> str:
    """The short text beside "Unsaved changes": the first few lines, then "and N more"."""
    if len(lines) <= SUMMARY_NAMES:
        return ", ".join(lines)
    return ", ".join(lines[:SUMMARY_NAMES]) + f" and {len(lines) - SUMMARY_NAMES} more"


@core.internal
def state_of(d: Draft) -> dict:
    """{dirty, autosave, change_summary}: what the save bar shows (get_status carries the same three)."""
    with lock:
        dirty = d.dirty
        return {"dirty": dirty, "autosave": d.autosave, "change_summary": summary_of(change_lines(d)) if dirty else ""}


def _shell_state(d: Draft):
    """ctx.draft_state: (dirty, summary) for webapi/shell.py."""
    with lock:
        dirty = d.dirty
        return dirty, summary_of(change_lines(d)) if dirty else ""


# ---------------------------------------------------------------- telling the page

def _publish(ctx, event, payload):
    fn = getattr(ctx, "publish", None)
    if fn is not None:
        try:
            fn(event, payload)
        except Exception:
            import traceback
            core.log_error(f"Publishing {event} failed: {traceback.format_exc()}")


def _poke(ctx):
    """Tell the status worker the blocks changed (tray, mute rule and the page's counts follow at once)."""
    worker = getattr(getattr(ctx, "hub", None), "status_worker", None)
    if worker is not None:
        worker.poke()


def _changed(ctx, d, kind):
    """Draft listener: kind is "changed" / "saved" / "discarded". Runs with the lock held, on the thread that edited."""
    blocks = getattr(_local, "blocks", True)
    _publish(ctx, "draft", {**state_of(d), "what": kind, "rev": next(_rev), "blocks": blocks})
    if kind == "saved":
        notices = getattr(ctx, "notices", None)
        if notices is not None:
            notices.refresh()          # (R27: a new "Show as" counts from the next notice on)
    if kind == "saved" and blocks:
        _publish(ctx, "blocks_changed", {"rev": next(_rev)})
        _poke(ctx)


# ---------------------------------------------------------------- the way other Api modules edit the draft

@core.internal
def run_edit(ctx, mutate, blocks: bool = True):
    """Run `mutate(draft)` under the draft's lock. With autosave on the edit is saved right then, through the guard: if
    that needs the challenge the reply is {needs_challenge, ticket, changes} (the edit waits under the ticket; a cancel
    throws it away). Otherwise -> {dirty, autosave, change_summary, result}. `blocks=False` for an edit that does not
    touch the blocklist (the page then does not reload the blocks)."""
    d = draft_of(ctx)
    with lock:
        _local.reply, _local.blocks = None, blocks
        try:
            result = mutate(d)
            reply = _local.reply
        finally:
            _local.reply, _local.blocks = None, True
        state = state_of(d)
    if reply is not None and _asks(reply):
        return reply
    return ok({**state, "result": result} if result is not None else state)


# ---------------------------------------------------------------- Api

@core.read
def draft_get_state(ctx):
    """{dirty, autosave, change_summary, changes: [line]}: whether anything waits to be saved, and what."""
    d = draft_of(ctx)
    with lock:
        lines = change_lines(d)
        return {"dirty": d.dirty, "autosave": d.autosave, "change_summary": summary_of(lines) if d.dirty else "",
                "changes": lines[:MAX_LINES] if d.dirty else []}


@core.loosen
def draft_set_autosave(ctx, on):
    """Auto-save on or off. Turning it ON with unsaved edits saves them now - through the guard, so edits that loosen
    something need the challenge (and are thrown away if it is cancelled)."""
    if type(on) is not bool:
        raise ApiError("Bad request: on or off expected.")
    return run_edit(ctx, lambda d: setattr(d, "autosave", on))


@core.loosen
def draft_save(ctx):
    """Save the unsaved changes. What loosens a block needs the challenge: the reply is then {needs_challenge, ticket,
    changes} and nothing is saved until Python has checked the challenge."""
    return run_edit(ctx, lambda d: d.save())


@core.ui
def draft_discard(ctx):
    """Throw the unsaved changes away (the saved blocks are not touched)."""
    return run_edit(ctx, lambda d: d.discard())


@core.ui
def draft_set_setting(ctx, key, value):
    """A notification setting (alerts.DEFAULTS, every key is `notify.*`) as part of the draft - for the Notifications
    page. Nothing else can be set from here. The page debounces typing (js/draft.js)."""
    if not isinstance(key, str) or not key.startswith("notify.") or key not in alerts.DEFAULTS:
        raise ApiError("That setting can't be changed from here.")
    if not isinstance(value, str) or len(value) > MAX_SETTING or not setting_ok(key, value):
        raise ApiError("That value isn't valid.")
    return run_edit(ctx, lambda d: d.set_setting(key, value), blocks=False)
