"""Api for Blocking > Groups (R21): the list of groups, one group for the editor, the member search, and saving a group.

A group is named rules shared by its members. Everything here edits the agent's ONE Draft (webapi/draft.py), so the
checks on what loosens a block are the existing ones and run in Python when the draft is saved:
    antibypass.draft_changes -> group_looser: looser group rules (a raised shared limit ...), a member taken out, a
    member's extra rule removed or relaxed, a group switched off, and ways_looser (the group's "How members are blocked"
    or a member's own way got lighter). Adding a member, an extra rule or a stricter way is free.
The page never says what loosens and never says "confirmed": `draft_set_group` takes what the owner typed - FORMS for the
rules (src/rule_forms.py reads them, same code as Add / Edit), ways as plain flags - checks it all again here, and the
Draft's guard asks for the challenge (a ticket) when the save would loosen something.

Disable / Enable and Remove group are R18's `draft_set_group_disabled` / `draft_remove_group` (webapi/blocking.py).
The group's icon and colour (src/group_look.py) are looks only: `draft_set_group` takes them as an optional `look`, checks
them against the lists the page's picker offers, and they are never part of what the guard compares - picking is free.

Classification: `draft_set_group` is `loosen` (it can take a member out or lighten a way); the rest only read.
"""
import re
from datetime import datetime

import block_method
import group_look
import rule_forms
import search
import search_limits
import site_categories
from blocker import hosts, site_block
from blocker.apps import FLAGS as APP_FLAGS
from blocker.apps import exe_name, is_hosted, make_block_type
from gui.draft import RULE_FIELDS
from rules import TIME_FMT, block_end, blocked_text, item_block

from . import blocking, blocking_edit, card_rows, categories, core, shared
from . import sites as site_list
from . import draft as drafts
from .core import ApiError

CUSTOMIZABLE = rule_forms.CUSTOMIZABLE          # what a member can be given on top of the group's rules
MAX_NAME = 100
MAX_DISPLAY = 80
MAX_MEMBERS = 500
MAX_PENDING = 100
MAX_NAMES = 8                                   # member names on a list card, then "and N more" (the page adds it)
MAX_ICONS = 6                                   # member icons on a list card, before the "+N" count
NEW_WAYS = {"app": "close", "site": "dns"}      # a new group starts as an item does (close the app / can't load the site)
APP_WORDS = (("close", "closed"), ("background", "background processes"), ("minimize", "minimized"),
             ("grey", "grayed"), ("internet", "internet cut"))
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _id(value, what="group") -> int:
    if type(value) is not int:
        raise ApiError(f"Bad request: a {what} number expected.")
    return value


# ---------------------------------------------------------------- how a group is described (gui/groups.py, no Tk)

def _ways_text(group: dict) -> str:
    """How its members are blocked, for the list: "Apps closed · sites can't load"."""
    app, site = group.get("app_block"), group.get("site_block")
    parts = [f"apps {' + '.join(w for f, w in APP_WORDS if f in block_method.flags('app', app))}" if app
             else "apps as each is set",
             f"sites {site_block.text(site)}" if site else "sites as each is set"]
    text = " · ".join(parts)
    return text[:1].upper() + text[1:]


def _ways_rows(group: dict) -> list[dict]:
    """The card's block method lines, by kind of member: "Apps: closed, internet cut" and "Sites: can't load"."""
    app, site = group.get("app_block"), group.get("site_block")
    apps = ", ".join(w for f, w in APP_WORDS if f in block_method.flags("app", app)) if app else "set per app"
    sites = site_block.text(site).replace(" + ", ", ") if site else "set per site"
    return [{"kind": "app", "text": f"Apps: {apps}"}, {"kind": "site", "text": f"Sites: {sites}"}]


def _clean_rule(rule: dict) -> dict:
    """A rule as the editors take it: only the fields a rule has (the database row also holds ids)."""
    return {k: rule[k] for k in RULE_FIELDS if rule.get(k) is not None}


def _live(overrides: dict, now) -> dict:
    """A member's extra rules, less an extra temporary block that has run out (it blocks nothing, and clearing it away
    is free): it would otherwise show as "Keep (-3h left)" and keep the "+ extra limits" mark."""
    return {t: r for t, r in (overrides or {}).items()
            if not (t == "temporary" and r.get("temp_until") and _ended(r["temp_until"], now))}


def _ended(stamp: str, now) -> bool:
    try:
        return datetime.strptime(stamp, TIME_FMT) <= now
    except ValueError:
        return False


def _sub(item: dict) -> str:
    """The grey line of a member: what it covers."""
    if item["item_type"] == "category":
        if site_categories.is_list(item["target"]):
            return f"category · {site_categories.count_text(item['target'])}"
        return "category · everything in it"
    return f"{item['item_type']} · " + " · ".join(item["target"].split())


def _row(item: dict) -> dict:
    """A thing on the blocklist as the Members box shows it."""
    return {"id": item["id"], "name": item["display_name"], "kind": block_method.kind(item), "type": item["item_type"],
            "icon": blocking._icon(item), "sub": _sub(item), "targets": item["target"].lower().split(),
            "hosted": item["item_type"] == "app" and is_hosted(exe_name(item.get("target") or "")),
            "item_way": item.get("block_type")}


def _member(group: dict, item: dict, now) -> dict:
    return {**_row(item), "way": block_method.member_own(group, item["id"]),
            "overrides": {t: _clean_rule(r) for t, r in _live(group["members"].get(item["id"]), now).items()}}


# ---------------------------------------------------------------- the list

def _status(b, group: dict) -> dict:
    """{k, text, until?, title?, until_text?}: Not applied / Disabled / k of n blocked now / Allowed now. A group with
    a blocking rule of its own also has the end time: until_text ("until Mon 00:00") for the card's state line and
    title ("Blocked (until Mon 00:00)") for the tooltip."""
    d = b.d
    if d.is_group_unsaved(group["id"]):
        return {"k": "unsaved", "text": "Not applied (unsaved)"}
    if group.get("disabled"):
        return {"k": "disabled", "text": "Disabled (nothing is enforced)"}
    status = b.group_status(group)
    if status["k"] == "blocked":
        own = [blocking._group_rule(group, r) for r in group["rules"]]
        if item_block(own, b.now, b.usage):
            end = block_end(own, b.now, b.usage)
            status = {**status, "until": blocking._iso(end), "title": blocked_text(end, b.now)}
            if end != datetime.max:                                   # (a permanent block has no end to name)
                status["until_text"] = card_rows.until_text(end, b.now)
    return status


def _card(b, group: dict) -> dict:
    d = b.d
    members = sorted((d.items[i] for i in group["members"] if i in d.items), key=lambda i: i["display_name"].lower())
    own = [blocking._group_rule(group, r) for r in group["rules"]]
    return {"id": group["id"], "name": group["name"], "disabled": bool(group.get("disabled")), "count": len(members),
            "names": [m["display_name"] for m in members[:MAX_NAMES]], "icons": [blocking._icon(m) for m in members[:MAX_ICONS]],
            "chips": blocking._chips(own, b.now, b.usage, own), "rows": card_rows.rows(own, b.now, b.usage),
            "ways": _ways_text(group), "ways_rows": _ways_rows(group), "status": _status(b, group), **group_look.look(group)}


@core.read
def groups_list(ctx):
    """The Groups tab: {now, groups: [{id, name, disabled, count, names, chips, rows, ways, status, icon, color, icon_picked,
    color_picked}]}, by name. `names`: the first members (the card says "N members · a, b, c"); chips: [{t, k, r}] as
    in the Overview; rows: the card's rule lines (webapi/card_rows.py); ways_rows: its block method lines; status: {k, text, until?, title?} with k unsaved / disabled / empty / allowed / pending / blocked;
    icon / color: the picked icon key and hue, or else the automatic ones (the *_picked flags say which). The unsaved
    draft is shown, with "Not applied (unsaved)" on what is still waiting for Save."""
    db, now = ctx.db, ctx.now()
    d = drafts.draft_of(ctx)
    usage = db.usage_lookup(now)
    running = blocking._service_running(db)
    with drafts.lock:
        d.refresh_if_clean()
        b = blocking._Build(d, now, usage, running)
        cards = [_card(b, g) for g in d.sorted_groups()]
    return {"now": blocking._iso(now), "groups": cards}


# ---------------------------------------------------------------- one group, for the editor

@core.read
def group_get(ctx, group_id=None):
    """One group for the editor (`group_id` None: the starting values of a new group):
    {id, name, disabled, icon, color, icon_picked, color_picked, auto_color, rules: [rule dict], ways: {app, site}, members:
    [{id, name, kind, type, icon, sub, targets, hosted, item_way, way, overrides: {rule_type: rule dict}}], now, new}.
    icon / color: the picked ones or the automatic ones (a new group: a folder, the first automatic colour); auto_color:
    the colour it has while none is picked (the picker's "Automatic").
    `ways` is what the group chose for its members ("how members are blocked", None = each member keeps the way it was
    set when it was added). `member.way` is what that member does on its own in this group (an app's replaces the
    group's, a site's is added on top); `item_way` the member's own setting (what applies while the group has not
    chosen). Reads the draft (unsaved groups too)."""
    now = ctx.now()
    d = drafts.draft_of(ctx)
    with drafts.lock:
        d.refresh_if_clean()
        if group_id is None:
            return {"id": None, "name": "", "disabled": False, **group_look.look({}), "auto_color": group_look.auto_hue(None),
                    "rules": [], "ways": dict(NEW_WAYS), "members": [], "now": blocking._iso(now), "new": True}
        g = d.groups.get(_id(group_id))
        if g is None:
            raise ApiError("That group isn't there (any more).")
        members = sorted((_member(g, d.items[i], now) for i in g["members"] if i in d.items),
                         key=lambda m: m["name"].lower())
        return {"id": g["id"], "name": g["name"], "disabled": bool(g.get("disabled")), **group_look.look(g),
                "auto_color": group_look.auto_hue(g["id"]), "rules": [_clean_rule(r) for r in g["rules"]],
                "extra_today": blocking._extra_today(g["id"], True, now, ctx.db.usage_lookup(now)),
                "ways": {"app": g.get("app_block") or None, "site": g.get("site_block") or None},
                "members": members, "now": blocking._iso(now), "new": False}


# ---------------------------------------------------------------- finding members to add

def _clip(text) -> str:
    if not isinstance(text, str) or len(text) > 200:
        raise ApiError("Bad request: the search must be text.")
    return " ".join(text.split())


@core.read
def group_member_search(ctx, query=""):
    """Matches for the text in the Members box: {items, categories, apps, site, sites, loading, more}.
      items  things already on your blocklist (the draft) that match, each {id, name, kind, type, icon, sub, targets, hosted, item_way}
              (best first);
      apps   installed apps / Steam games that match and are not on the list yet, each {name, exe, path, steam};
      sites  popular sites of the bundled list (webapi/sites.py, ranked like the Add tab's suggestions) that match and are not
              on the list yet, each {name, host, hosts, category} - `hosts` are all its host names;
      site   {host} when the text reads as a website address that is not on the list yet (and is not one of `sites`), else null.
      categories  matching categories of the built-in site list that are not on the list yet, each
              {kind: "category", key, name, count} (site_categories.matching).
      more   {items, apps, sites}: the number of matches left out by the caps of Settings > Search (search_limits.py:
              member_items caps items and apps, member_sites caps sites).
    Ticking an item adds it; ticking an app, a site or the typed site makes a new blocklist item when the group is saved."""
    query = _clip(query or "")
    if not query:
        return {"items": [], "categories": [], "apps": [], "site": None, "sites": [], "loading": False,
                "more": {"items": 0, "apps": 0, "sites": 0}}
    caps = search_limits.load(ctx.db)
    d = drafts.draft_of(ctx)
    with drafts.lock:
        d.refresh_if_clean()
        items = list(d.items.values())
        tokens = {t for i in items for t in i["target"].lower().split()}
        found, more_items = search_limits.cut(search.rank(items, query, lambda i: f"{i['display_name']} {i['target']}",
                                                         tie=lambda i: i["display_name"].lower()), caps["member_items"])
        rows = [_row(i) for i in found]
        taken = {i["target"].lower() for i in items if i["item_type"] == "category"}
    cats = [c for c in site_categories.matching(query) if c["key"] not in taken]
    listed = shared._catalog(ctx).search("all", query, limit=0)
    apps, more_apps = search_limits.cut([{"name": a["name"], "exe": a["exe"], "path": a["path"], "steam": a["steam"]}
                                         for a in listed["apps"] if a["exe"] not in tokens], caps["member_items"])
    bare = {t.removeprefix("www.") for t in tokens}

    def listed_site(row):                  # a bundled site none of whose host names is on the blocklist yet
        site = site_list.lookup_site(row["host"])
        if site is None or bare & set(site["domains"]):
            return None
        return {"name": site["name"], "host": site["domains"][0], "hosts": list(site["domains"]), "category": site.get("category", "")}

    sites = []
    typed = None
    if "." in query and " " not in query:
        try:
            host = hosts.normalize_host(query)
        except ValueError:
            host = None
        if host and host not in tokens:
            typed = {"host": host}
            known = site_list.lookup_site(host)
            if known:                      # a bundled site typed by one of its addresses: the site row, with its friendly name
                typed = None
                one = listed_site({"host": host})
                if one:
                    sites.append(one)
    seen = {s["host"] for s in sites}
    for _score, _tier, _i, row in site_list.suggest(query):
        one = listed_site(row)
        if one and one["host"] not in seen:
            seen.add(one["host"])
            sites.append(one)
    sites, more_sites = search_limits.cut(sites, caps["member_sites"])
    return {"items": rows, "categories": cats, "apps": apps, "site": typed, "sites": sites,
            "loading": bool(listed.get("loading")), "more": {"items": more_items, "apps": more_apps, "sites": more_sites}}


# ---------------------------------------------------------------- saving a group (the page is untrusted)

def _way(kind: str, value, who: str, own: bool = False, hosted: bool = False):
    """A way read from the page, tidied the way the tick boxes do (closing covers minimizing / going back; "its
    background processes" only goes with closing; closing covers "Grey it" too, minimizing covers it). None / "" = nothing
    chosen. `own`: a member's own way - an app's needs close, minimize, grey or internet; a program file (`hosted`) is closed
    or minimised only."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 60:
        raise ApiError(f"Bad request: {who} must be a way of blocking.")
    flags = {f.strip() for f in value.split(",")}
    allowed = set(APP_FLAGS) if kind == "app" else set(site_block.FLAGS)
    if flags - allowed:
        raise ApiError(f"Bad request: {who} has a way Lockdown doesn't know.")
    if kind == "site":
        return block_method.merge("site", site_block.make_site_block_type(flags))
    if hosted and flags & {"internet", "background", "grey"}:
        raise ApiError(f"{who}: a program file is closed or minimized only.")
    if "close" in flags:
        flags -= {"minimize", "grey"}
    else:
        flags.discard("background")
        if "minimize" in flags:
            flags.discard("grey")
    if own and not flags:
        raise ApiError(f"{who}: choose Close app, Minimize, Gray it or Block internet.")
    return make_block_type(flags) or None


def _keep_stored(form, end):
    """A temporary blocker's "keep" keeps the SAVED end of the running block (`end`, None when there is none): the
    form's own keep_until is never read - an end a little short would shorten the block for free (R28, as
    blocking_edit._stored_end)."""
    if isinstance(form, dict) and form.get("rule_type") == "temporary" and form.get("choice") == "keep":
        return {**form, "keep_until": end}
    return form


def _temp_end(rules) -> str | None:
    """The saved end of the temporary rule among `rules` (a list of rule dicts), or None."""
    rule = next((r for r in rules or () if r.get("rule_type") == "temporary"), None)
    return rule.get("temp_until") if rule else None


def _overrides(value, name: str, now, errors: list, saved: dict | None = None):
    """{rule_type: form} -> {rule_type: rule dict} for one member; what is wrong goes to `errors` (with the member).
    `saved`: the member's own rules as saved in this group ({rule_type: rule}), for "keep"."""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > len(CUSTOMIZABLE):
        raise ApiError("Bad request: a member's own limits must be a list of forms.")
    out = {}
    for t, form in value.items():
        if t not in CUSTOMIZABLE or not isinstance(form, dict) or form.get("rule_type") != t:
            raise ApiError(f"Bad request: {name} can't be given an own {t}.")
        form = _keep_stored(form, ((saved or {}).get("temporary") or {}).get("temp_until"))
        try:
            out[t] = rule_forms.rule_from_form(form, False, now)
        except rule_forms.RuleFormError as e:
            errors.append({"rule_type": t, "field": e.field, "message": str(e), "member": name})
    return out


def _pending_target(ctx, entry) -> dict:
    """A new thing to put on the blocklist as a member, made the way the Add tab makes it (blocking_edit._new_target): a
    popular site brings its other host names and its friendly name, an app is closed - with its background processes when it
    is a Steam game - and a category must be yours or from the built-in site list. {kind, targets, name, source,
    block_type, app_path}. Raises ApiError.
    The page's `display` is kept when it is a real name; the site's own address (all the page can show) is not one."""
    if not isinstance(entry, dict):
        raise ApiError("Bad request: no such app or site.")
    kind, name = entry.get("kind"), entry.get("name")
    if kind == "category":
        if not isinstance(name, str) or len(name) > categories.MAX_TARGET:
            raise ApiError("Bad request: no such category.")
    else:
        kind, name = categories._target(kind, name)
    display = entry.get("display")
    if display is not None and (not isinstance(display, str) or len(display) > 400 or _CONTROL.search(display)):
        raise ApiError("Bad request: the name is not valid.")
    display = " ".join(display.split())[:MAX_DISPLAY] if isinstance(display, str) else ""
    if kind == "site":
        typed = name
        try:
            name = hosts.normalize_host(name)
        except ValueError:
            raise ApiError("That isn't a website address Lockdown can block.") from None
        if display.lower() in (typed, name):
            display = ""
    path = categories._known_path(ctx, entry.get("path")) if kind == "app" else None
    try:
        return blocking_edit._new_target(ctx, {"kind": kind, "target": name, "name": display, "app_path": path, "picked": True})
    except blocking_edit._Invalid as e:
        raise ApiError(e.errors[0]["message"]) from None


def _group_name(value) -> str:
    if not isinstance(value, str) or len(value) > MAX_NAME * 4 or _CONTROL.search(value):
        raise ApiError("Bad request: the name must be text.")
    return " ".join(value.split())


def _look(value) -> dict | None:
    """The look the page sent -> {icon?, color?} to set, or None for "not given". A field that is missing stays as it was;
    None is automatic; anything but a key / hue of group_look is refused (the page is untrusted)."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"icon", "color"}:
        raise ApiError("Bad request: the look needs an icon and a color.")
    out = {}
    for field, allowed in (("icon", group_look.KEYS), ("color", group_look.HUES)):
        if field in value:
            if value[field] is not None and not (isinstance(value[field], str) and value[field] in allowed):
                raise ApiError(f"Bad request: that {field} isn't one Lockdown has.")
            out[field] = value[field]
    return out


@core.loosen
def draft_set_group(ctx, group_id, name, rules, members, ways, pending_targets=None, look=None):
    """Create (`group_id` None) or change a group in the draft - "Done" in the group editor.
      name             the group's name (required)
      rules            the group's blockers as FORMS (what the rail's rail.forms() holds); at least one
      members          [{id, overrides: {rule_type: form}, way}] for what is on the blocklist already: `overrides` are the
                       member's own extra rules on top of the group's (scheduled / time_limit / switch_limit / temporary),
                       `way` its own way of being blocked in this group (null = the group's)
      ways             {app_block, site_block}: how the group blocks its members; null = each as it was set
      pending_targets  [{kind: app|site|category, name, display, path, overrides, way}] new members, put on the blocklist
                       with the group the way the Add tab would (an existing item with that name is used instead; the same
                       member twice is refused; a category must be one of yours)
      look             {icon, color}: a key of group_look.KEYS / a hue of group_look.HUES, null = automatic, a field left
                       out stays as it was; the whole argument left out changes nothing. Looks only: never asks for the
                       challenge, also while Anti-Bypass is locked.
    Everything is read again here (rule_forms for the blockers). A mistake comes back as result {saved: false, errors:
    [{rule_type, field, message, member?}]} and nothing changes. Otherwise the draft changes and result is {saved: true,
    added, name}; if the save would loosen a block (a raised shared limit, a member taken out, a member's extra rule
    removed, a lighter way ...) the reply is {needs_challenge, ticket, changes} and nothing is saved until the challenge
    has passed. A group's disabled flag is kept; items left with no blockers and no group are dropped."""
    gid = None if group_id is None else _id(group_id)
    name = _group_name(name)
    if not isinstance(members, list) or len(members) > MAX_MEMBERS:
        raise ApiError("Bad request: members must be a list.")
    pending = [] if pending_targets is None else pending_targets
    if not isinstance(pending, list) or len(pending) > MAX_PENDING:
        raise ApiError("Bad request: new members must be a list.")
    if not isinstance(ways, dict) or set(ways) - {"app_block", "site_block"}:
        raise ApiError("Bad request: ways must say how apps and sites are blocked.")
    picked = _look(look)
    now = ctx.now()

    def edit(d):
        if gid is not None and gid not in d.groups:
            raise ApiError("That group is already gone.")
        errors = []
        if not name or len(name) > MAX_NAME:
            errors.append({"rule_type": None, "field": "name", "message": "Give the group a name." if not name
                           else f"The name can be at most {MAX_NAME} letters."})
        before = d.saved_groups.get(gid) or {}            # (what is saved: "keep" keeps its running block's end)
        end = _temp_end(before.get("rules"))
        forms = [_keep_stored(f, end) for f in rules] if isinstance(rules, list) else rules
        group_rules, rule_errors = rule_forms.check_forms(forms, True, now, True)
        errors += rule_errors
        app_way = _way("app", ways.get("app_block"), "Block method for apps")
        site_way = _way("site", ways.get("site_block"), "Block method for sites")
        chosen, targets, member_ways = {}, [], {}          # item id -> overrides; new ones; item id / key -> own way

        def check_member(label, kind, hosted, entry_overrides, entry_way, item_id=None):
            overrides = _overrides(entry_overrides, label, now, errors, before.get("members", {}).get(item_id))
            return overrides, _way(kind, entry_way, label, own=True, hosted=hosted)

        for entry in members:
            if not isinstance(entry, dict):
                raise ApiError("Bad request: a member must be an object.")
            item = d.items.get(_id(entry.get("id"), "member"))
            if item is None:
                raise ApiError("1 of the members was removed from your list. Reopen the editor.")
            if item["id"] in chosen:
                errors.append({"rule_type": None, "field": "members", "message": f"{item['display_name']} is in this group twice.",
                               "member": item["display_name"]})
                continue
            hosted = item["item_type"] == "app" and is_hosted(exe_name(item.get("target") or ""))
            chosen[item["id"]], member_ways[item["id"]] = check_member(
                item["display_name"], block_method.kind(item), hosted, entry.get("overrides"), entry.get("way"), item["id"])
        seen = set()
        for entry in pending:
            target = _pending_target(ctx, entry)
            existing = next((i for i in map(d.find_item, target["targets"]) if i), None)
            key = existing["id"] if existing else target["targets"][0]
            if key in chosen or key in seen:
                errors.append({"rule_type": None, "field": "members", "message": f"{target['name']} is already in this group.",
                               "member": target["name"]})
                continue
            seen.add(key)
            if existing:                      # an existing item decides the kind and the hosted status, not the entry
                kind = block_method.kind(existing)
                hosted = existing["item_type"] == "app" and is_hosted(exe_name(existing.get("target") or ""))
            else:                             # (a category is blocked like an app)
                kind = "site" if target["kind"] == "site" else "app"
                hosted = target["kind"] == "app" and is_hosted(target["targets"][0])
            overrides, way = check_member(target["name"], kind, hosted, entry.get("overrides"), entry.get("way"),
                                          existing["id"] if existing else None)
            targets.append((target, existing, overrides, way))
        if errors:
            return {"saved": False, "errors": errors}

        # nothing is wrong: change the draft
        member_rules = dict(chosen)
        for target, existing, overrides, way in targets:
            item = existing or d.add_item(target["name"], target["targets"], target["source"], target["kind"],
                                          target["block_type"], target["app_path"])
            member_rules[item["id"]] = overrides
            member_ways[item["id"]] = way
        new_ways = {"app_block": app_way, "site_block": site_way,
                    "member_blocks": {i: w for i, w in member_ways.items() if w}}
        now_look = None if picked is None else {**{k: d.groups.get(gid, {}).get(k) for k in ("icon", "color")}, **picked}
        d.set_group(gid, name, group_rules, member_rules, new_ways, now_look)
        return {"saved": True, "added": gid is None, "name": name}
    return drafts.run_edit(ctx, edit)

