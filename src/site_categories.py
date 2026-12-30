"""Categories of the built-in site list (assets/sites/sites.json via importer.popular), such as News, Social and
Shopping, as items to block. 1 category item blocks all sites of the category in the current list.

A blocklist item of item_type "category" with a target that starts with PREFIX ("list:news") is a list category. Other
category items are Screen Time categories (categories.py). A list category has only sites and a site block method
(block_method.kind). modes.category_members makes 1 site item for each site of the list.
Globals: PREFIX, MIN_TYPED, key_of, is_list, all_categories, find, count_text, fits, matching, members, key_of_host."""
import re

import search
from importer import popular

PREFIX = "list:"
MIN_TYPED = 2                       # letters typed before a category row shows

_cache: tuple | None = None         # (the site list it was made from, {key: (name, [site])}, [(row, name, words)] by name)


def key_of(name: str) -> str:
    """"Video & streaming" -> "list:video-streaming": a target with no spaces (an item's target is split on them)."""
    return PREFIX + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def is_list(target) -> bool:
    return isinstance(target, str) and target.startswith(PREFIX)


def _row(key: str, name: str, sites: list) -> dict:
    return {"kind": "category", "key": key, "name": name, "count": len(sites)}


def _load() -> tuple:
    """The cache, made again when the site list is a new one. Each category's name is normalized once, here."""
    global _cache
    sites = popular.load_sites()
    if _cache is None or _cache[0] is not sites:
        cats = {}
        for site in sites:
            if site.get("category"):
                cats.setdefault(key_of(site["category"]), (site["category"], []))[1].append(site)
        rows = sorted((_row(k, n, s) for k, (n, s) in cats.items()), key=lambda c: c["name"].lower())
        _cache = (sites, cats, [(r, search.normalize(r["name"]), search.words_of(r["name"])) for r in rows])
    return _cache


def _index() -> dict:
    return _load()[1]


def all_categories() -> list[dict]:
    """[{kind: "category", key, name, count}] of every category of the list, by name."""
    return [dict(r) for r, _name, _words in _load()[2]]


def find(key) -> dict | None:
    """{kind, key, name, count} of a list category, else None."""
    found = _index().get(key) if isinstance(key, str) else None
    return _row(key, *found) if found else None


def count_text(key: str) -> str:
    """"55 sites": how many sites the list files under the category (0 for one the list no longer has)."""
    n = (find(key) or {}).get("count", 0)
    return f"{n} site{'' if n == 1 else 's'}"


def fits(words: list[str], own: list[str]) -> bool:
    """Every typed word starts a word of `own` (the words of a category name): "vid str" fits "Video & streaming"."""
    return bool(words) and all(any(w.startswith(t) for w in own) for t in words)


def matching(text: str) -> list[dict]:
    """List categories with a name that matches the typed text, best first. All typed words start a word of the name,
    with at least MIN_TYPED letters typed. Names that start with the text are first, then the rest by name."""
    query = search.normalize(text or "").strip()
    words = search.words_of(query)
    if len(query) < MIN_TYPED or not words:
        return []
    found = [(not name.startswith(query), i, dict(row)) for i, (row, name, own) in enumerate(_load()[2]) if fits(words, own)]
    return [f[2] for f in sorted(found, key=lambda f: f[:2])]


def members(key: str, block_type: str | None = None) -> list[dict]:
    """One made-up site item (id None) per site the list files under the category, blocked the category's way."""
    _name, sites = _index().get(key, ("", []))
    return [{"id": None, "display_name": s["name"], "target": " ".join(s["domains"]), "item_type": "site",
             "block_type": block_type, "app_path": None, "notify": None} for s in sites]


def key_of_host(host: str | None) -> str | None:
    """The list category of a site address (a host name of a list site or a subdomain of one), else None."""
    site = popular.site_of(host) if host else None
    return key_of(site["category"]) if site and site.get("category") else None
