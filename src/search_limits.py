"""Search caps of Settings > Search: the maximum number of matches in the search lists. 0 shows all matches.

The dropdown under a search box, the pick lists of Blocking > Add and a mode's editor, the group member search and the
App browser have separate caps, stored in 1 JSON setting KEY as {field: whole number from 0 to MOST}. A missing or
invalid field reads as 0. CARD has the labels for the Search card (webapi/settings.py settings_get) and the App log
(applog_changes.py).
Globals: KEY, MOST, CARD, FIELDS, LABELS, card, parse, load, cap, cut."""
import json

KEY = "search.limits"
MOST = 100_000
CARD = (        # (field, label, gray line) in the order of the Search card
    ("suggest", "Search box suggestions", "The dropdown under a search box while typing."),
    ("list", "Pick lists", "The lists under the search box of Blocking > Add and of a mode's editor."),
    ("member_items", "Group members: your items and apps", ""),
    ("member_sites", "Group members: built-in sites", ""),
    ("apps", "App browser", "Also the Installed apps filter of Blocking > Add."),
)
FIELDS = tuple(field for field, _label, _note in CARD)
LABELS = {field: label for field, label, _note in CARD}


def card() -> list[dict]:
    """The Search card's rows: [{field, label, note}] in CARD's order."""
    return [{"field": field, "label": label, "note": note} for field, label, note in CARD]


def parse(text) -> dict:
    """{field: cap} for every field of the saved text. A missing field, or one that is not a whole number from 0 to MOST,
    is 0."""
    try:
        saved = json.loads(text) if text else {}
    except ValueError:
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    caps = {}
    for field in FIELDS:
        value = saved.get(field)
        caps[field] = value if type(value) is int and 0 <= value <= MOST else 0
    return caps


def load(db) -> dict:
    """The saved caps, parsed once per saved text (db.parsed). The dict is shared: a caller copies it before changing it."""
    return db.parsed(KEY, parse)


def cap(db, field: str) -> int:
    """The saved cap of one list (0: every match)."""
    return load(db)[field]


def cut(rows: list, limit: int) -> tuple[list, int]:
    """(the rows a list shows, how many its cap left out). A limit of 0 shows every row."""
    shown = rows[:limit] if limit else rows
    return shown, len(rows) - len(shown)
