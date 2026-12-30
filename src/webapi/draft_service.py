"""The save of the draft in the service: the changes of the tray app's draft are applied on the current config.db and
written, through the service's own guard for a loosening change.
Reason: only the service writes config.db, and a loosening change is judged against the current content of that file.
Defines: OUTCOME, APPROVED, MAX_SETTING, apply(), block_now(), set_autosave(), read_change(), revision(),
revision_digest(), online_draft(), draft_state_for_approval(), setting_ok()."""
import hashlib
import json
import threading
from datetime import datetime

import alerts
import applog
import applog_changes
import supervisor_actions
from gui.draft import AUTOSAVE_KEY, RULE_FIELDS, Draft, _group_key, _item_key
from reminders import MIN_INTERVAL_SEC
from rules import TIME_FMT

from .core import ApiError

OUTCOME = "draft_outcome"         # {seq, saved}: a save was written, or its challenge ended without passing
APPROVED = "draft_approved"       # {revision}: a supervisor's online approval wrote a draft (revision_digest of it)
MAX_SEQ = 64                      # characters of the token that ties an outcome to the tray app's save
MAX_SETTING = 2000                # characters of a notification text setting
ITEM_TYPES = ("site", "app", "category")      # kinds from blocking_edit (a category blocks the apps of the category)
_SCALARS = (str, int, float, type(None))      # types of a rule field (bool is an int)
_WRITE_LOCK = threading.Lock()                # one draft written at a time, judged on the rows it is written onto

# Number settings: whole digits within these limits (minutes: 1 to 60, repeat seconds: 0 = off, else MIN_INTERVAL_SEC
# to a day). Other keys: "1"/"0", a known format, the steps of the warning for the app in front ("5, 1"), or free text
# (the messages).
_NUMBER_RANGES = {"notify.cooldown_min": (1, 1440), "notify.warn.minutes": (1, 1440), "notify.warn.repeat_sec": (MIN_INTERVAL_SEC, 86400)}


def setting_ok(key: str, value: str) -> bool:
    if key == "notify.front.steps":     # "5, 1": 1-3 steps of 1-30 minutes, in the one form that is saved
        try:
            return value == alerts.front_steps_text(alerts.parse_front_steps(value))
        except ValueError:
            return False
    if key in _NUMBER_RANGES:
        if not (value.isascii() and value.isdigit()):
            return False
        low, high = _NUMBER_RANGES[key]
        number = int(value)
        return low <= number <= high or (key == "notify.warn.repeat_sec" and number == 0)
    if key == "notify.format":
        return value in alerts.FORMATS
    if key.startswith("notify.msg."):
        return True
    return alerts.DEFAULTS[key] in ("1", "0") and value in ("1", "0")


# ---------------------------------------------------------------- the operations (service_ops.OPERATIONS)

def apply(ctx, change):
    """draft_apply: save the changes of the tray app's draft (read_change) to config.db. Changes that loosen no block
    are written without a challenge. Other changes go through the guard: written while Anti-Bypass is free, or under
    the guard's ticket after the challenge passes, on the config.db of that time. OUTCOME reports the write or a
    challenge that ended without passing."""
    change = read_change(change)
    seq = change["seq"]
    with _WRITE_LOCK:
        draft = _rebased(ctx, change)
        changes = draft.loosening()
        if not changes:
            draft.save()
    if not changes:
        return _saved(ctx, seq)
    return ctx.guard.request(changes, lambda: _write(ctx, seq, change),
                             lambda: ctx.publish(OUTCOME, {"seq": seq, "saved": False}), online=online_draft(draft))


def block_now(ctx, owner_id, until, group):
    """draft_block_now: Block now on a saved item or group until `until` (TIME_FMT), or until a later existing end
    (db.block_now). Block now only adds blocking and needs no challenge. The App log has a line for it."""
    if type(owner_id) is not int or type(group) is not bool or not isinstance(until, str):
        raise ApiError("Bad request: an item or group and a time expected.")
    try:
        datetime.strptime(until, TIME_FMT)
    except ValueError:
        raise ApiError("Bad request: a time expected.") from None
    db = ctx.db
    owner = next((o for o in (db.list_groups() if group else db.list_items()) if o["id"] == owner_id), None)
    if owner is None:
        raise ApiError("Save this item or group before using Block now.")
    try:
        end = db.block_now(owner_id, until, group)
    except ValueError as error:
        raise ApiError(str(error)) from None
    from .blocking import _short_when
    name = owner["name"] if group else owner["display_name"]
    applog.record("change", f"{name}: Block saved until {_short_when(datetime.strptime(end, TIME_FMT))}.", db)
    return end


def set_autosave(ctx, on):
    """draft_autosave: Auto-save on or off (the AUTOSAVE_KEY setting, "1" or "0")."""
    if type(on) is not bool:
        raise ApiError("Bad request: on or off expected.")
    ctx.db.set_setting(AUTOSAVE_KEY, "1" if on else "0")


def _write(ctx, seq, change) -> dict:
    with _WRITE_LOCK:
        _rebased(ctx, change).save()    # (no guard on this Draft: the service's guard has already let it through)
    return _saved(ctx, seq)


def _saved(ctx, seq) -> dict:
    """OUTCOME once the lock is free: run here (a test), the tray app's draft may save again as it follows it."""
    ctx.publish(OUTCOME, {"seq": seq, "saved": True})
    return {"saved": True}


def _rebased(ctx, change) -> Draft:
    """The current config.db with the change applied: items and groups of the change replace the ones in config.db, an
    id below 0 is added, an id missing in config.db is skipped, removed ones are deleted, and the settings are set. An
    item has config.db's kind, source and app path: no edit changes those, and the app path selects the helper
    processes and python -m modules the service blocks with the app (antibypass.item_looser does not compare the
    path)."""
    draft = Draft(ctx.db)
    for item_id, item in change["items"].items():
        saved = draft.saved_items.get(item_id)
        if item_id < 0:
            draft.items[item_id] = {**item, "id": item_id}
        elif saved is not None:
            draft.items[item_id] = {**item, "id": item_id, "item_type": saved["item_type"], "source": saved["source"],
                                    "app_path": saved.get("app_path")}
    for item_id in change["removed_items"]:
        draft.items.pop(item_id, None)
    for group_id, group in change["groups"].items():
        if group_id < 0 or group_id in draft.saved_groups:
            draft.groups[group_id] = {**group, "id": group_id}
    for group_id in change["removed_groups"]:
        draft.groups.pop(group_id, None)
    draft.settings.update(change["settings"])
    return draft


# ---------------------------------------------------------------- reading what the tray app sent

def read_change(raw) -> dict:
    """draft_apply's argument in checked form, or ApiError: {seq, items: {id: item}, removed_items: [id], groups: {id:
    group}, removed_groups: [id], settings: {key: value}}. The ids are JSON object keys, and an id below 0 is new.
    Only the fields gui.draft.Draft saves are used, each with a type check."""
    raw = _object(raw, "a change")
    seq = raw.get("seq")
    if not isinstance(seq, str) or not 0 < len(seq) <= MAX_SEQ:
        raise ApiError("Bad request: the change has no token.")
    settings = _object(raw.get("settings"), "settings")
    for key, value in settings.items():
        if key not in alerts.DEFAULTS or not isinstance(value, str) or len(value) > MAX_SETTING \
                or not setting_ok(key, value):
            raise ApiError("That value isn't valid.")
    return {"seq": seq,
            "items": {_id(k, "item"): _item(v) for k, v in _object(raw.get("items"), "items").items()},
            "removed_items": [_id(i, "item") for i in _list(raw.get("removed_items"), "removed items")],
            "groups": {_id(k, "group"): _group(v) for k, v in _object(raw.get("groups"), "groups").items()},
            "removed_groups": [_id(i, "group") for i in _list(raw.get("removed_groups"), "removed groups")],
            "settings": dict(settings)}


def _object(value, what) -> dict:
    if not isinstance(value, dict):
        raise ApiError(f"Bad request: {what} expected.")
    return value


def _list(value, what) -> list:
    if not isinstance(value, list):
        raise ApiError(f"Bad request: {what} expected.")
    return value


def _id(value, what) -> int:
    if isinstance(value, str) and value.isascii() and value.lstrip("-").isdigit():
        value = int(value)
    if type(value) is not int:
        raise ApiError(f"Bad request: {what} id expected.")
    return value


def _text(value, what, optional=False):
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise ApiError(f"Bad request: {what} expected.")
    return value


def _flag(value) -> int:
    """disabled: 0, 1, a bool or null (config.db holds NULL for a row from before the column)."""
    if value is not None and type(value) not in (int, bool):
        raise ApiError("Bad request: on or off expected.")
    return int(bool(value))


def _rule(raw) -> dict:
    """A rule's RULE_FIELDS (gui.draft._finalize keeps only those), each plain text, a number or null."""
    rule = {k: v for k, v in _object(raw, "a rule").items() if k in RULE_FIELDS}
    if any(not isinstance(v, _SCALARS) for v in rule.values()):
        raise ApiError("Bad request: a rule can have only text and numbers.")
    return rule


def _rules(raw) -> list:
    rules = [_rule(r) for r in _list(raw, "rules")]
    if any(not isinstance(r.get("rule_type"), str) for r in rules):
        raise ApiError("Bad request: a rule has no type.")
    return rules


def _item(raw) -> dict:
    raw = _object(raw, "an item")
    item = {"display_name": _text(raw.get("display_name"), "a name"), "target": _text(raw.get("target"), "a target"),
            "item_type": _text(raw.get("item_type"), "a kind"), "source": _text(raw.get("source"), "a source"),
            "notify": _text(raw.get("notify"), "an alert choice", True),
            "block_type": _text(raw.get("block_type"), "a block type", True),
            "app_path": _text(raw.get("app_path"), "an app path", True),
            "disabled": _flag(raw.get("disabled", 0)), "rules": _rules(raw.get("rules"))}
    if not item["target"].split() or item["item_type"] not in ITEM_TYPES:
        raise ApiError("Bad request: an item needs a target and a kind.")
    return item


def _group(raw) -> dict:
    raw = _object(raw, "a group")
    members = {_id(k, "item"): {t: _rule(r) for t, r in _object(extras or {}, "a member's rules").items()}
               for k, extras in _object(raw.get("members"), "members").items()}
    ways = _object(raw.get("member_blocks") or {}, "member ways")
    return {"name": _text(raw.get("name"), "a group name"), "rules": _rules(raw.get("rules")), "members": members,
            "disabled": _flag(raw.get("disabled", 0)),
            "app_block": _text(raw.get("app_block"), "a way to block apps", True),
            "site_block": _text(raw.get("site_block"), "a way to block sites", True),
            "member_blocks": {_id(k, "item"): _text(w, "a way to block a member", True) for k, w in ways.items()},
            "icon": _text(raw.get("icon"), "an icon", True), "color": _text(raw.get("color"), "a color", True)}


# ---------------------------------------------------------------- the content of a draft, for comparing 2 drafts

def revision(items, groups, settings) -> tuple:
    """Everything a draft holds that a save writes (gui.draft's _item_key / _group_key), in a steady order."""
    return (tuple(sorted((i, _item_key(it)) for i, it in items.items())),
            tuple(sorted((g, _group_key(gr)) for g, gr in groups.items())), tuple(sorted(settings.items())))


def revision_digest(items, groups, settings) -> str:
    """revision() as SHA-256 text, the same in the tray app and the service (APPROVED carries it)."""
    return hashlib.sha256(repr(revision(items, groups, settings)).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- the request a supervisor can approve online

def draft_state_for_approval(d, saved=False):
    prefix = "saved_" if saved else ""
    state = {key: getattr(d, prefix + key) for key in ("items", "groups", "settings")}
    return json.loads(json.dumps(state, sort_keys=True))


def online_draft(d):
    if d.settings != d.saved_settings:
        return None   # The notification settings are not described by draft_lines.
    lines = applog_changes.draft_lines(d.saved_items, d.items, d.saved_groups, d.groups,
                                      d.is_unsaved, d.is_group_unsaved)
    if not lines:
        return None
    items = {**d.saved_items, **d.items}
    changed = [item for iid, item in items.items() if iid not in d.items or d.is_unsaved(iid)]
    sites = [item for item in changed if item["item_type"] == "site"]
    lines.extend(f'{item["display_name"]} addresses: {item["target"]}' for item in sites)
    host = sites[0]["target"].split()[0] if len(changed) == len(sites) == 1 else None
    app = changed[0]["target"] if len(changed) == 1 and changed[0]["item_type"] == "app" else None
    return supervisor_actions.operation("draft", lines, host=host, app=app, requested=draft_state_for_approval(d),
                                        expected=supervisor_actions.fingerprint(draft_state_for_approval(d, saved=True)))


def _checked_draft(ctx, action):
    fresh = Draft(ctx.db)
    if supervisor_actions.fingerprint(draft_state_for_approval(fresh, saved=True)) != action["expected"]:
        raise ApiError("Your saved rules changed. Start the edit again.")
    return fresh


def _check_draft_request(ctx, action):
    _checked_draft(ctx, action)
    return action


def _approve_draft(ctx, action):
    """supervisor_actions.apply: write the whole approved draft while the saved rules are the ones of the request.
    APPROVED informs the tray app, and the tray app's own draft may have these edits or others."""
    with _WRITE_LOCK:
        draft = _checked_draft(ctx, action)
        change = action["requested"]
        draft.items = {int(i): item for i, item in change["items"].items()}
        draft.groups = {
            int(g): {**group, **{key: {int(i): data for i, data in (group.get(key) or {}).items()}
                                for key in ("members", "member_blocks")}}
            for g, group in change["groups"].items()
        }
        draft.settings = change["settings"]
        written = revision_digest(draft.items, draft.groups, draft.settings)
        draft.save()
    ctx.publish(APPROVED, {"revision": written})
    return {"saved": True}
