"""A scheduled rule as 7 rows of blocked minutes, Monday first, for the 7-day strips (ui/js/weekstrip.js) on the group
cards (webapi/card_rows.py) and on the Overview's rule lines (webapi/blocking.py _chips).
Exports: week(rule) -> [[[start, end], ...] x 7].
"""
from blockcal import item_day_intervals


def week(rule: dict) -> list[list[list[int]]]:
    """The minutes (0..1440) `rule` blocks on each weekday. An overnight window spills into the next morning, and an
    allow-only schedule blocks outside its windows (blockcal.item_day_intervals does both)."""
    return [[[a, b] for a, b in item_day_intervals([rule], day)] for day in range(7)]
