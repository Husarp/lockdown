"""Api for Blocking > Add / Edit (BLUEPRINT 3.2, R20): the suggestions under the search box, reading one item to edit it,
adding / merging / saving an item, and disabling or enabling one.

Everything that changes the blocklist goes through the agent's Draft (webapi/draft.py `run_edit`), so what loosens a block
is judged where it always was - `antibypass.draft_changes` when the Draft saves - and nothing here compares old with new:
an edit that loosens (a looser rule on an item that is already there, a lighter way, disabling, deleting) comes back as
`{needs_challenge, ticket}` and nothing is applied until Python has checked the challenge. Adding something new, a
stricter rule and a stricter way are free.

The page is untrusted, so `draft_submit_item` takes what the owner typed and picked - never rule dicts or a block type:
the rule FORMS are read again by `rule_forms` (the same code as `rules_validate`), the ways are checked against the kind
(a program file can only be closed or minimised, Close and Minimize exclude each other ...), the address is tidied, a
known site brings its other host names and Windows' own programs (and Lockdown) are refused.
"""
import ntpath

import block_method
import rule_forms
import search
import search_limits
import site_categories
from blocker import hosts
from blocker.apps import (FLAGS as APP_FLAGS, PROTECTED, block_flags, exe_name, in_folder, is_hosted, make_block_type,
                          typed_path)
from blocker.site_block import CHOOSE_WAY, FLAGS as SITE_FLAGS, make_site_block_type, site_flags
from gui.draft import RULE_FIELDS
from paths import APP_DIR

from . import blocking, categories
from . import core
from . import draft as drafts
from . import shared, sites as site_list
from .core import ApiError

SUGGEST_KINDS = ("all", "sites", "apps")
SUGGEST_PLACES = {"dropdown": "suggest", "list": "list"}       # place of the suggestions -> field in search_limits
MAX_QUERY = 100
MAX_TARGET = 400                # an address, a file name or a full path
MAX_NAME = 80
MAX_FORMS = 20


class _Invalid(Exception):
    """Something the owner has to fix: {rule_type, field, message} for each, sent back as the answer (not an error)."""

    def __init__(self, errors):
        super().__init__(errors[0]["message"])
        self.errors = errors


def _bad(message: str, field: str = "target") -> _Invalid:
    return _Invalid([{"rule_type": None, "field": field, "message": message}])


def _id(value, what="item") -> int:
    if type(value) is not int:
        raise ApiError(f"Bad request: a {what} number expected.")
    return value


# ---------------------------------------------------------------- known sites

@core.internal
def popular_hosts(host: str) -> tuple[str, list[str]] | None:
    """(name, all its host names) of the known site this host is - from the ~500 bundled sites (webapi/sites.py)."""
    return site_list.lookup(host)


@core.internal
def guess_name(host: str) -> str:
    entry = popular_hosts(host)
    return entry[0] if entry else host.split(".")[-2].capitalize()


# ---------------------------------------------------------------- suggestions

def _query(value) -> str:
    if not isinstance(value, str):
        raise ApiError("Bad request: the search must be text.")
    return value.strip()[:MAX_QUERY]


def _mine(db) -> list[tuple]:
    """(name, host) of the sites you used before (mine), one entry per host."""
    seen, out = set(), []
    for h in db.history():
        if h["hostname"] not in seen:
            seen.add(h["hostname"])
            out.append((h["display_name"], h["hostname"]))
    return out


def _suggest(ctx, query, kind, limit) -> tuple[list, int]:
    """(the rows of `suggest`, at most `limit` of them or every one for 0; how many matches the cap left out)."""
    text = _query(query)
    if kind not in SUGGEST_KINDS:
        raise ApiError("Unknown kind.")
    rows = []          # (score, group, tier, position, row): mine, then sites, then apps at the same score and tier
    apps_left = 0      # matching apps the catalog's own cut left out
    if kind != "apps":
        q = search.normalize(text).strip()
        seen = set()
        for i, (name, host) in enumerate(_mine(ctx.db)):
            known = site_list.lookup_site(host)
            seen.update({host, known["domains"][0]} if known else {host})      # (a bundled site you used is not shown twice)
            score = search.score(text, f"{name} {host}") if text else 0
            if score is not None:
                rows.append((score, 0, site_list.tier(q, search.normalize(name), [host.removeprefix("www.")]) if text else 0, i,
                             {"kind": "site", "name": name, "host": host, "mine": True,
                             "category": known.get("category", "") if known else "",
                             "hosts": list(known["domains"]) if known else [host]}))
        for score, tier, i, row in site_list.suggest(text):
            if row["host"] in seen:
                continue
            rows.append((score, 1 if text else 2, tier, i, row))
    if kind != "sites":
        listed = shared._catalog(ctx).search("all", text, limit)
        apps_left = listed["total"] - len(listed["apps"])
        scores = listed.get("scores")         # (the catalog's own scores: scoring every match again costs more than the search)
        for i, app in enumerate(listed["apps"]):
            if scores is not None:
                score = scores[i]
            else:
                score = search.score(text, f"{app['name']} {app['exe']}" + (" steam" if app["steam"] else "")) if text else 0
            rows.append((score or 0, 2 if text else 1, 3, i, {"kind": "app", "name": app["name"], "exe": app["exe"],
                                                              "path": app["path"], "steam": app["steam"],
                                                              "running": app["running"]}))
    rows.sort(key=lambda r: r[:4])
    cats = site_categories.matching(text) if kind == "all" else []      # (a category of the site list leads its sites)
    shown, more = search_limits.cut(cats + [r[4] for r in rows], limit)
    return shown, more + apps_left


@core.read
def suggest(ctx, query, kind="all", limit=None):
    """Matches for the typed text, best first: your earlier sites (mine), the ~500 bundled popular sites and the
    installed apps / Steam games, with the ranking of search.rank (all words found, small typos allowed, exact first).
    On a tie, names that start with the text are first, then addresses, then words of the name, then the more popular
    sites (webapi/sites.py). `limit`: the maximum number of matches, 0 = all, default: the dropdown cap of Settings >
    Search (search_limits.py). `kind` "sites" or "apps" returns 1 kind. An empty text lists all in a steady order
    (mine, apps, popular). With kind "all", a matching category of the built-in site list is first
    (site_categories.matching).
    -> [{kind: "site", name, host, mine, category, hosts: [all host names]} | {kind: "app", name, exe, path, steam,
    running}
    | {kind: "category", key, name, count}]"""
    if limit is None:
        limit = search_limits.cap(ctx.db, "suggest")
    elif type(limit) is not int or not 0 <= limit <= search_limits.MOST:
        raise ApiError("Bad request: how many.")
    return _suggest(ctx, query, kind, limit)[0]


@core.read
def suggest_counted(ctx, query, kind="all", place="dropdown"):
    """The rows of `suggest` with the number of matches the cap left out. `place` picks the cap of Settings > Search:
    "dropdown" (under a search box) or "list" (the Add picker's list).
    -> {rows, more: the matches left out, cap: the cap used, 0 = none}"""
    field = SUGGEST_PLACES.get(place) if isinstance(place, str) else None
    if field is None:
        raise ApiError("Bad request: a suggestion list expected.")
    cap = search_limits.cap(ctx.db, field)
    rows, more = _suggest(ctx, query, kind, cap)
    return {"rows": rows, "more": more, "cap": cap}


@core.ui
def suggest_clear_history(ctx):
    """"Clear my suggestions": forget the sites you added before. Ungated - it blocks nothing."""
    ctx.db.clear_history()


# ---------------------------------------------------------------- reading one item

def _ways_of(item: dict) -> list[str]:
    """The flags of the item's way, in the order the page lists them."""
    if block_method.kind(item) == "site":
        flags = site_flags(item.get("block_type"))
        return [f for f in SITE_FLAGS if f in flags]
    flags = block_flags(item.get("block_type"))
    return [f for f in APP_FLAGS if f in flags]


def _rule_view(rule: dict) -> dict:
    return {k: rule[k] for k in RULE_FIELDS if rule.get(k) is not None}


def _item_view(d, item: dict, now) -> dict:
    kind = block_method.kind(item)
    groups = [{"id": g["id"], "name": g["name"], "chose": block_method.group_way(g, kind) is not None}
              for g in d.groups_of(item["id"])]
    targets = item["target"].split()
    return {"id": item["id"], "name": item["display_name"], "kind": item["item_type"], "target": targets[0] if targets else "",
            "targets": targets, "source": item.get("source"), "ways": _ways_of(item), "app_path": item.get("app_path"),
            "notify": item.get("notify"), "disabled": bool(item.get("disabled")), "hosted": is_hosted(item["target"]),
            "rules": [_rule_view(r) for r in item["rules"]], "groups": groups, "unsaved": d.is_unsaved(item["id"]),
            "now": now.isoformat(timespec="seconds")}


@core.read
def item_get(ctx, item_id=None, target=None):
    """One item from the draft (what Edit shows): {id, name, kind: site | app | category, target, targets, ways: [flag],
    app_path, notify, disabled, hosted, rules: [rule], groups: [{id, name, chose}], unsaved, now}. `chose`: that group
    has its own way of blocking its members, which is used instead of the item's when the group blocks it.
    Ask by `item_id`, or by `target` (a host name or an .exe: null when nothing on the list covers it) - the way "Block
    it..." from another page finds out whether to open Edit instead."""
    d = drafts.draft_of(ctx)
    with drafts.lock:
        d.refresh_if_clean()
        if item_id is not None:
            item = d.items.get(_id(item_id))
            if item is None:
                raise ApiError("That item is already gone.")
        else:
            if not isinstance(target, str) or len(target) > MAX_TARGET:
                raise ApiError("Bad request: a site or an app.")
            text = target.strip().strip('"').lower()
            if "\\" in text or "/" in text:
                text = exe_name(text)                       # (a full path: it is the file that is on the list)
            item = d.find_item(text) if text else None
            if item is None:
                return None
        now = ctx.now()
        return {**_item_view(d, item, now),
                "extra_today": blocking._extra_today(item["id"], False, now, ctx.db.usage_lookup(now))}


# ---------------------------------------------------------------- reading what the page sends

def _name(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError("Bad request: the name must be text.")
    text = " ".join(value.split())
    if len(text) > MAX_NAME:
        raise _bad(f"A name can be at most {MAX_NAME} letters.", "name")
    return text


def _flag_set(value, allowed) -> set | None:
    """The ways the page ticked (None: it sent none)."""
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(w, str) and w in allowed for w in value):
        raise ApiError("Bad request: how it is blocked.")
    return set(value)


def _site_way(flags: set) -> str:
    if not flags:
        raise _bad(CHOOSE_WAY, "ways")
    if {"close", "back"} <= flags:
        raise _bad("Close the tab and Go back do the same thing: pick one.", "ways")
    return make_site_block_type(flags)


def _app_way(flags: set, hosted: bool) -> str:
    """The block type for an app, a program file or a category. A program file runs inside java / python / cmd, which other
    programs use too: only closed or minimised (blocker.apps.hosted_way). "Grey it" (the app stays open, the screen goes grey
    while it is in front) is the lightest way: closing and minimizing cover it, so it goes with neither."""
    if hosted:
        flags = flags - {"internet", "background"}
        if not flags & {"close", "minimize"}:
            raise _bad("Tick Close app or Minimize.", "ways")
    elif not flags - {"background"}:
        raise _bad("Tick at least one of Close app / Minimize / Grey it / Block internet.", "ways")
    if {"close", "minimize"} <= flags:
        raise _bad("Close app and Minimize do the same thing: pick one.", "ways")
    if "grey" in flags and flags & {"close", "minimize"}:
        raise _bad("Grey it can't go with Close app or Minimize (they cover it): pick one.", "ways")
    if "close" not in flags:
        flags = flags - {"background"}           # (the background processes go with Close app)
    return make_block_type(flags)


def _default_app_ways(ctx, exe: str) -> set:
    """What an app is closed with when the page says nothing: Close app - and for a Steam game also its background
    processes, a game can run from several exes or a launcher (gui/target_picker._fill_app)."""
    games = shared._catalog(ctx).search("games", exe, 5)["apps"]
    return {"close", "background"} if any(a["exe"] == exe for a in games) else {"close"}


def _clean_path(path: str | None) -> str | None:
    """Where a program is, tidied so a path can't hide where it points (the check on Lockdown's own folder reads this):
    slashes turned round, "." and ".." resolved. It has to be a full path on a drive or on a network share (the old window
    took those too); a relative path, a "device" path or a character a file name can't have is refused."""
    if not path:
        return None
    drive, rest = ntpath.splitdrive(ntpath.normpath(path.strip().strip('"').strip().replace("/", "\\")))
    on_drive = len(drive) == 2 and drive[1] == ":" and drive[0].isascii() and drive[0].isalpha()
    on_share = drive.startswith("\\\\") and drive.count("\\") == 3 and drive[2] not in "?."
    if not (on_drive or on_share) or not rest.startswith("\\"):
        raise _bad("Write the program's full path, like C:\\Games\\Foo\\Foo.exe - or just its file name.")
    if any(c in '<>"|?*:' or ord(c) < 32 for c in rest):
        raise _bad("That path has a character a file name can't have.")
    return shared.long_path(drive + rest)


def _new_target(ctx, spec: dict) -> dict:
    """The thing to add, checked: {kind, targets, name, source, block_type, app_path}. Raises _Invalid."""
    kind = spec.get("kind")
    if kind not in ("site", "app", "category"):
        raise ApiError("Bad request: a site, an app or a category.")
    text = spec.get("target")
    if text is not None and (not isinstance(text, str) or len(text) > MAX_TARGET):
        raise ApiError("Bad request: the site or app.")
    text = (text or "").strip()
    if not text:
        raise _bad("Pick a site, an app or a category first.")
    name = _name(spec.get("name"))
    listed = site_categories.find(text) if kind == "category" else None       # a category of the built-in site list
    flags = _flag_set(spec.get("ways"), SITE_FLAGS if kind == "site" or listed else APP_FLAGS)
    if kind == "site":
        try:
            host = hosts.normalize_host(text)
        except ValueError:
            raise _bad(f"Write a site like reddit.com ({text!r} isn't one).") from None
        entry = popular_hosts(host)          # a known site: all of its host names
        return {"kind": "site", "targets": list(entry[1]) if entry else [host], "name": name or guess_name(host),
                "source": "popular" if entry else "manual", "block_type": _site_way(flags if flags is not None else {"dns"}),
                "app_path": None}
    if listed:
        return {"kind": "category", "targets": [listed["key"]], "name": name or listed["name"], "source": "category",
                "block_type": _site_way(flags if flags is not None else {"dns"}), "app_path": None}
    if kind == "category":
        found = next((c for c in categories.load(ctx.db) if c["key"] == text), None)
        if found is None:
            raise _bad("That category doesn't exist (any more).")
        return {"kind": "category", "targets": [found["key"]], "name": name or found["name"], "source": "category",
                "block_type": _app_way(flags if flags is not None else {"close"}, False), "app_path": None}
    path = spec.get("app_path")
    if path is not None and (not isinstance(path, str) or len(path) > MAX_TARGET):
        raise ApiError("Bad request: the app's path.")
    exe = exe_name(text)
    path = _clean_path(path or typed_path(text))
    if path and exe_name(path) != exe:
        path = None                          # (a path of some other file says nothing about this one)
    hosted = is_hosted(exe)
    if not exe or not (exe.endswith(".exe") or hosted):
        raise _bad("Write the program's file name, like discord.exe - or use Browse apps.")
    if exe in PROTECTED or in_folder(path, str(APP_DIR).lower()):
        raise _bad(f"{exe} is part of Windows (or Lockdown) and can't be blocked.")
    return {"kind": "app", "targets": [exe], "name": name or exe.rsplit(".", 1)[0].title(),
            "source": "app-browser" if spec.get("picked") is True else "manual",
            "block_type": _app_way(flags if flags is not None else _default_app_ways(ctx, exe), hosted),
            "app_path": path}


def _stored_end(d, item_id) -> str | None:
    """When the item's running temporary block ends, as saved - what "keep" means. Only the saved end counts: the page's
    own idea of it (the form's keep_until) could be any time, and "keep" with an end a minute short would shorten the
    block for free (rule_looser lets a minute through) again and again."""
    saved = d.saved_items.get(_id(item_id))
    rule = next((r for r in (saved or {}).get("rules", ()) if r["rule_type"] == "temporary"), None)
    return rule.get("temp_until") if rule else None


def _rules(ctx, spec: dict, d=None) -> list[dict]:
    """The rule dicts for the forms the page sent (rule_forms is the authority). Raises _Invalid. `d`: the draft, when an
    item is being edited - its "keep" takes the end from the saved block; adding something new has none to keep."""
    forms = spec.get("rules", [])
    if not isinstance(forms, list) or len(forms) > MAX_FORMS:
        raise ApiError("Bad request: rules must be a list of forms.")
    end = _stored_end(d, spec.get("id")) if d is not None else None
    forms = [{**f, "keep_until": end} if isinstance(f, dict) and f.get("rule_type") == "temporary"
             and f.get("choice") == "keep" else f for f in forms]
    found, errors = rule_forms.check_forms(forms, False, ctx.now(), False)
    if errors:
        raise _Invalid(errors)
    return found


def _merge(old: list[dict], new: list[dict]) -> list[dict]:
    """Adding something that is already on the list: keep the blockers it has, and let the ones just ticked replace those
    of the same kind (an item has one rule per kind). A replacement that is looser than what it replaces is a loosening
    like any other - the Draft asks for the challenge when it saves."""
    merged = {r["rule_type"]: r for r in old}
    merged.update({r["rule_type"]: r for r in new})
    return list(merged.values())


# ---------------------------------------------------------------- adding, merging, saving

def _group_of(d, spec: dict) -> dict | None:
    """The group for a new item (the Add tab's Group), or None. An id that isn't a whole number and a removed group
    are mistakes."""
    gid = spec.get("group_id")
    if gid is None:
        return None
    if type(gid) is not int:
        raise _Invalid([{"rule_type": None, "field": "group", "message": "The group id is not a whole number."}])
    if gid not in d.groups:
        raise _Invalid([{"rule_type": None, "field": "group", "message": "That group was removed. Choose another group."}])
    return d.groups[gid]


def _join(d, group: dict, item_id: int) -> bool:
    """Put the item in the group as a plain member (the group's rules, no extra limits). False when it is in it already."""
    if item_id in group["members"]:
        return False
    d.set_group(group["id"], group["name"], group["rules"], {**group["members"], item_id: {}})
    return True


def _add(d, spec: dict, target: dict, rules: list[dict], group: dict | None = None) -> dict:
    existing = d.find_item(target["targets"][0])
    if existing:
        name = existing["display_name"]
        if not rules and not group:       # nothing ticked: open it for editing, its blockers loaded
            return {"result": "opened_existing", "id": existing["id"], "name": name,
                    "notice": f"{name} is already on the list - its blockers are loaded, change them and Save."}
        joined = _join(d, group, existing["id"]) if group else False
        if not rules:
            return {"result": "grouped", "id": existing["id"], "name": name,
                    "notice": f"{name} {'added to' if joined else 'is already in'} {group['name']}"}
        current = d.find_item(target["targets"][0])        # (with Auto-save the join saved it: its id may be the real one now)
        d.set_rules(current["id"], _merge(current["rules"], rules))
        note = " (it is disabled - enable it to apply them)" if existing.get("disabled") else ""
        also = f". Group: {group['name']}" if joined else ""
        return {"result": "merged", "id": current["id"], "name": name,
                "notice": f"{name} was already on the list{note}. Blockers merged{also}"}
    if not rules and not group:
        raise _Invalid([{"rule_type": None, "field": "rules", "message": "Tick at least one blocker."}])
    item = d.add_item(target["name"], target["targets"], target["source"], target["kind"], target["block_type"],
                      target["app_path"])
    if group:                   # (first: an item without its own blocker needs a group)
        _join(d, group, item["id"])
    if rules:
        current = d.find_item(target["targets"][0])    # (with Auto-save the join saved it: its id may be the real one now)
        d.set_rules(current["id"], rules)
    saved = d.find_item(target["targets"][0])            # (with Auto-save it has its real id now)
    notice = f"{target['name']} added to {group['name']}" if group else f"{target['name']} blocker added"
    return {"result": "added", "id": (saved or item)["id"], "name": target["name"], "notice": notice}


def _edit(d, spec: dict, rules: list[dict]) -> dict:
    item_id = _id(spec.get("id"))
    item = d.items.get(item_id)
    if item is None:
        raise ApiError("That item is already gone.")
    name = _name(spec.get("name")) or item["display_name"]
    site = block_method.kind(item) == "site"
    flags = _flag_set(spec.get("ways"), SITE_FLAGS if site else APP_FLAGS)
    if flags is not None:
        item["block_type"] = (_site_way(flags) if site
                              else _app_way(flags, is_hosted(item["target"])))
    if not rules and not d.groups_of(item_id):
        # nothing left on it and no group to carry it: it goes (Draft.set_rules) - a removal, so it is guarded
        d.set_rules(item_id, [], name)
        return {"result": "deleted", "id": item_id, "name": name, "notice": f"{name} removed"}
    d.set_rules(item_id, rules, name)
    return {"result": "saved", "id": item_id, "name": name, "notice": f"{name} saved"}


@core.loosen
def draft_submit_item(ctx, spec):
    """Add an item, or save the one being edited, over the draft.
    spec: {mode: "new" | "edit", rules: [form per ticked blocker (rule_forms)], name, ways: [flag]} and
      new:  kind "site" | "app" | "category", target (the address, the program's file name or path, the category's key),
            app_path, picked (chosen from the app list), group_id (the group for the new item, or
            None, with a group no blocker is required);
      edit: id (the target itself can't change).
    -> {dirty, autosave, change_summary, result: {result: added | merged | grouped | opened_existing | saved | deleted | invalid,
       id, name, notice | errors: [{rule_type, field, message}]}}. A mistake the owner can fix is `invalid` with its errors
    (rule_type null: the target, ways or "rules" as a whole), not an error. Something already on the list gets the new
    blockers merged into it; what loosens it while Anti-Bypass is locked comes back as {needs_challenge, ticket} and the
    old blockers stay until the challenge is passed. Python re-checks everything - nothing the page says is trusted: a
    temporary blocker's "keep" keeps the SAVED end of the running block (the form's keep_until is not read; adding has none)."""
    if not isinstance(spec, dict) or spec.get("mode") not in ("new", "edit"):
        raise ApiError("Bad request: new or edit.")
    try:
        rules = _rules(ctx, spec) if spec["mode"] == "new" else None
        target = _new_target(ctx, spec) if spec["mode"] == "new" else None

        def mutate(d):
            d.refresh_if_clean()
            return _add(d, spec, target, rules, _group_of(d, spec)) if target else _edit(d, spec, _rules(ctx, spec, d))
        return drafts.run_edit(ctx, mutate)
    except _Invalid as e:
        d = drafts.draft_of(ctx)
        return core.ok({**drafts.state_of(d), "result": {"result": "invalid", "errors": e.errors}})


@core.loosen
def draft_set_disabled(ctx, item_id, disabled):
    """Disable an item (it keeps its blockers, none of them apply, and it moves to Overview > Disabled) or enable it again.
    Disabling is a loosening: guarded. Enabling only blocks more."""
    item_id = _id(item_id)
    if type(disabled) is not bool:
        raise ApiError("Bad request: on or off expected.")

    def edit(d):
        d.refresh_if_clean()
        item = d.items.get(item_id)
        if item is None:
            raise ApiError("That item is already gone.")
        d.set_disabled(item_id, disabled)
        return {"id": item_id, "name": item["display_name"], "disabled": disabled}
    return drafts.run_edit(ctx, edit)
