"""A backup import in the service: the tray app sends the file's content, never a path, and the service checks and
restores the content through its own guard.
Reason: an import replaces all blocks and settings in config.db, and only the service writes that file.
Defines: MAX_BACKUP_BYTES, MAX_ALLOWED_WORDS, RESTORED, pack(), read(), check_shape(), restore()."""
import base64
import json
import zlib

import antibypass
import backup
import challenge_secrets
import reminders
from blocker.site_block import (MINIMIZE_INTERVAL_DEFAULT, MINIMIZE_INTERVAL_KEY, MINIMIZE_INTERVAL_MAX,
                                MINIMIZE_INTERVAL_MIN)

from .core import ApiError

MAX_BACKUP_BYTES = 32 * 1024 * 1024
MAX_ALLOWED_WORDS = 2000          # (webapi.protection.MAX_ALLOWED: the allowed list is never longer)
MAX_NAME = 260                    # characters of the file's name, as the challenge and the App log show it
RESTORED = "backup_restored"      # published once an import replaced the blocks: the tray app reads its draft again


def pack(raw: bytes) -> str:
    """The bytes of a backup file for backup_import: zlib, then base64 text, small enough for 1 pipe message."""
    return base64.b64encode(zlib.compress(raw, 9)).decode("ascii")


def _unpack(packed) -> bytes:
    try:
        inflate = zlib.decompressobj()
        raw = inflate.decompress(base64.b64decode(packed.encode("ascii"), validate=True), MAX_BACKUP_BYTES + 1)
    except (ValueError, zlib.error):
        raise ApiError("Bad request: the backup's content can't be read.") from None
    if len(raw) > MAX_BACKUP_BYTES or inflate.unconsumed_tail:
        raise ApiError("That file is too big to be a Lockdown backup.")
    return raw


def read(raw: bytes) -> dict:
    """A backup file's bytes parsed (backup.loads) and checked for shape, or ApiError."""
    try:
        data = backup.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as e:
        raise ApiError(f"Couldn't read that file ({e}).") from None
    except ValueError as e:
        raise ApiError(str(e)) from None
    check_shape(data)
    return data


# ---------------------------------------------------------------- the operation (service_ops.OPERATIONS)

def restore(ctx, packed, name):
    """backup_import: replace all blocks and settings with the backup's (`packed`, see pack). Always through the guard
    (the challenge when Anti-Bypass is on). The restored content is the content of the call, the same as in the
    preview. `name` is the file name for the challenge. -> the guard's answer: {items, groups[, warnings]} or
    {needs_challenge, ticket}."""
    if not isinstance(packed, str) or not isinstance(name, str) or not 0 < len(name) <= MAX_NAME:
        raise ApiError("Bad request: a backup expected.")
    reviewed = read(_unpack(packed))
    saved_challenge = reviewed.get("settings", {}).get(antibypass.SETTINGS_KEY)
    new_challenge = None
    if saved_challenge is not None:
        try:
            cfg = json.loads(saved_challenge)
        except ValueError:
            cfg = {}
        if not isinstance(cfg, dict):
            raise ApiError("The backup's Anti-Bypass settings are damaged.")
        new_challenge = antibypass.with_defaults(cfg)
    changes_challenge = (new_challenge is not None
                         and antibypass.changes_challenge(antibypass.settings(ctx.db), new_challenge,
                                                         challenge_secrets.ready(ctx.db)))

    def run():
        from .settings import PAGES, _dirty, _minimize_interval_lock
        data = {**reviewed, "settings": {k: v for k, v in reviewed.get("settings", {}).items()
                                         if k != antibypass.OFF_KEY}}
        data["settings"].setdefault(MINIMIZE_INTERVAL_KEY, str(MINIMIZE_INTERVAL_DEFAULT))
        with _minimize_interval_lock, antibypass.settings_lock:
            if new_challenge is not None:
                old = antibypass.settings(ctx.db)
                if antibypass.challenge_only(old) and antibypass.changes_challenge(
                        old, new_challenge, challenge_secrets.ready(ctx.db)):
                    if not antibypass.challenge_edit_open(old, ctx.now()):
                        raise ApiError("Complete the current challenge before importing these challenge settings.")
            warnings = backup.restore(ctx.db, data)
        ctx.publish(RESTORED, {})
        _dirty(ctx, *PAGES)
        return {"items": len(data["items"]), "groups": len(data.get("groups", [])),
                **({"warnings": warnings} if warnings else {})}

    return ctx.guard.request([f"Import settings from {name} (replaces your blocks and settings)"], run,
                             protect_challenge=changes_challenge)


# ---------------------------------------------------------------- the required fields of a backup

def _is_text_map(value) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())


def _scalar(value) -> bool:
    """A value a database column takes as it is (what a rule field or a way is stored as)."""
    return value is None or (isinstance(value, (str, int, float)) and not isinstance(value, bool))


def _text_or_none(value) -> bool:
    return value is None or isinstance(value, str)


def _rules_ok(rules) -> bool:
    return isinstance(rules, list) and all(isinstance(r, dict) and isinstance(r.get("rule_type"), str)
                                           and all(_scalar(v) for v in r.values()) for r in rules)


def _group_ok(g) -> bool:
    if not isinstance(g, dict):
        return False
    members, ways = g.get("members", {}), g.get("member_blocks") or {}
    return (isinstance(g.get("name"), str) and _rules_ok(g.get("rules", []))
            and isinstance(members, dict) and all(o is None or isinstance(o, dict) for o in members.values())
            and isinstance(ways, dict) and all(_text_or_none(w) for w in ways.values())
            and _text_or_none(g.get("app_block")) and _text_or_none(g.get("site_block")))


def _break_allow_ok(sets) -> bool:
    """The break settings' "Allowed during breaks" list, when the backup has one: a list of at most
    reminders.BREAK_ALLOW_MAX short names. (A backup from before it existed has none: it reads as the default.)"""
    try:
        b = json.loads(sets.get(reminders.BREAK_KEY) or "null")
    except ValueError:
        return True                                       # (unreadable settings are read as the defaults)
    allow = b.get("allow") if isinstance(b, dict) else None
    return allow is None or (isinstance(allow, list) and len(allow) <= reminders.BREAK_ALLOW_MAX
                             and all(isinstance(e, str) and len(e) <= 260 for e in allow))


def _protection_ok(sets) -> bool:
    """The protection setting, when the backup has one: a JSON object whose "allowed_words" (the allowed sites that skip
    blocked words), when present, is a list of at most MAX_ALLOWED_WORDS short texts. (A backup from before it existed has
    none: no allowed site skips the words, as before.)"""
    try:
        p = json.loads(sets.get("protection") or "null")
    except ValueError:
        return True                                       # (unreadable settings are read as the defaults)
    words = p.get("allowed_words") if isinstance(p, dict) else None
    return words is None or (isinstance(words, list) and len(words) <= MAX_ALLOWED_WORDS
                             and all(isinstance(h, str) and len(h) <= 260 for h in words))


def check_shape(data: dict):
    """Refuse an incomplete backup before any change: checks every field restore() reads and its type (backup.restore
    is also 1 transaction, and a file that still fails changes nothing)."""
    items, groups, cats, sets = data.get("items"), data.get("groups", []), data.get("categories", []), data.get("settings", {})
    ok = (isinstance(items, list) and isinstance(groups, list) and isinstance(cats, list) and _is_text_map(sets)
          and all(isinstance(i, dict) and isinstance(i.get("display_name"), str) and isinstance(i.get("target"), str)
                  and isinstance(i.get("item_type"), str) and "id" in i and _scalar(i["id"])
                  and _rules_ok(i.get("rules", [])) and all(_text_or_none(i.get(k)) for k in
                                                           ("source", "notify", "block_type", "app_path"))
                  for i in items)
          and all(isinstance(c, dict) and all(isinstance(c.get(k), str) for k in ("kind", "name", "category"))
                  for c in cats))
    ok = ok and all(_group_ok(g) for g in groups) and _break_allow_ok(sets) and _protection_ok(sets)
    if ok and MINIMIZE_INTERVAL_KEY in sets:
        ok = sets[MINIMIZE_INTERVAL_KEY] in {str(s) for s in range(MINIMIZE_INTERVAL_MIN, MINIMIZE_INTERVAL_MAX + 1)}
    if not ok:
        raise ApiError("The backup file is damaged and can't be imported.")
