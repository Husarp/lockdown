"""Ctrl+K search over the whole window (js/command_search.js): the Api method search_index.
Reason: the search finds your items, groups and modes by name with 1 small read. The pages, settings and actions are
listed in js/search_index.js.
Defines: search_index."""
import modes
from webapi import blocking, core
from webapi import draft as drafts


def _sub(item: dict) -> str:
    """The grey line under an item's name: its first 2 sites, its program file, or "Category"."""
    if item["item_type"] == "app":
        return item["target"]
    if item["item_type"] == "site":
        return " · ".join(item["target"].split()[:2])
    return "Category"


@core.read
def search_index(ctx):
    """{items: [{id, name, type, sub, icon, disabled}], groups: [{id, name, count, disabled, look}], modes: [{id, name}]},
    items and groups by name. They are the draft's, as the Overview shows them: an unsaved new item is there too. A
    group's look is its icon and color ({icon, color}), as its card paints them."""
    d = drafts.draft_of(ctx)
    with drafts.lock:
        d.refresh_if_clean()
        items, groups = d.sorted_items(), d.sorted_groups()
    return {
        "items": [{"id": i["id"], "name": i["display_name"], "type": i["item_type"], "sub": _sub(i),
                   "icon": blocking._icon(i), "disabled": bool(i.get("disabled"))} for i in items],
        "groups": [{"id": g["id"], "name": g["name"], "count": len(g["members"]), "disabled": bool(g.get("disabled")),
                    "look": blocking._look(g)} for g in groups],
        "modes": [{"id": m["id"], "name": m["name"]} for m in modes.load(ctx.db)],
    }
