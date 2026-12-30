"""Blocking > Overview's batch actions: the Api method draft_batch.
Reason: disabling, enabling, moving or removing several items and groups is 1 draft edit, with 1 challenge for the
whole batch while Anti-Bypass is locked.
Defines: draft_batch, ACTIONS, MAX_TARGETS."""
from webapi import core
from webapi import draft as drafts
from webapi.core import ApiError

ACTIONS = ("disable", "enable", "move", "remove")
MAX_TARGETS = 1000          # more than any real list: a bigger request is refused whole


def _targets(targets) -> list[tuple[str, int]]:
    """[(kind, id)] from the page's [{t, id}]: items and groups, each once, in the order given."""
    if not isinstance(targets, list) or not targets or len(targets) > MAX_TARGETS:
        raise ApiError("Pick at least 1 item or group.")
    out, seen = [], set()
    for target in targets:
        kind, tid = (target.get("t"), target.get("id")) if isinstance(target, dict) else (None, None)
        if kind not in ("item", "group") or type(tid) is not int:
            raise ApiError("Bad request: an item or a group expected.")
        if (kind, tid) not in seen:
            seen.add((kind, tid))
            out.append((kind, tid))
    return out


def _move(d, item_ids: list[int], gid: int):
    """The items into group `gid` first (so none is dropped as an orphan on the way), then out of their other groups."""
    target = d.groups[gid]
    members = dict(target["members"])
    for item_id in item_ids:
        members.setdefault(item_id, {})
    d.set_group(gid, target["name"], target["rules"], members)
    for group in [g for g in d.groups.values() if g["id"] != gid]:
        kept = {k: v for k, v in group["members"].items() if k not in item_ids}
        if len(kept) != len(group["members"]):
            d.set_group(group["id"], group["name"], group["rules"], kept)


def _apply(d, action: str, kind: str, tid: int):
    """One target's part of the batch (a group removed earlier in it may already have taken an orphan item along)."""
    pool = d.items if kind == "item" else d.groups
    if tid not in pool:
        return
    if action == "remove":
        d.remove_item(tid) if kind == "item" else d.remove_group(tid)
    elif kind == "item":
        d.set_disabled(tid, action == "disable")
    else:
        d.set_group_disabled(tid, action == "disable")


@core.loosen
def draft_batch(ctx, action, targets, gid=None):
    """`action` on all targets in 1 draft edit. disable / enable / remove: items and groups. move: items only, into
    group `gid` and out of their other groups. The save uses the guard, with 1 challenge for the loosening changes of
    the batch. -> {action, count, group}."""
    if action not in ACTIONS:
        raise ApiError("Bad request: unknown action.")
    picked = _targets(targets)
    if action == "move":
        if type(gid) is not int:
            raise ApiError("Pick a group.")
        if any(kind == "group" for kind, _tid in picked):
            raise ApiError("Only items can go into a group.")

    def edit(d):
        d.refresh_if_clean()
        gone = [tid for kind, tid in picked if tid not in (d.items if kind == "item" else d.groups)]
        if gone:
            raise ApiError(f"{len(gone)} of these {'was' if len(gone) == 1 else 'were'} already removed.")
        group = d.groups.get(gid) if action == "move" else None
        if action == "move" and group is None:
            raise ApiError("That group does not exist.")
        with d.batch():
            if action == "move":
                _move(d, [tid for _kind, tid in picked], gid)
            else:
                for kind, tid in picked:
                    _apply(d, action, kind, tid)
        return {"action": action, "count": len(picked), "group": group["name"] if group else None}
    return drafts.run_edit(ctx, edit)
