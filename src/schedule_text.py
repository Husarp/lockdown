"""Schedule windows in plain words: windows on the same days are 1 line, and a full day is "all day".

Reason: rules.describe_rule (rule chips: "Monday to Friday all day") and webapi/card_rows.py (group cards: "Mon to Fri
· all day") need the same schedule text.
Exports: hours_text(window), window_lines(windows, day_text, sep)."""


def hours_text(window: dict) -> str:
    """"all day" for 00:00 to 00:00, else "22:00 to 07:00" (an end before the start runs past midnight)."""
    if window["start"] == window["end"] == "00:00":
        return "all day"
    return f"{window['start']} to {window['end']}"


def window_lines(windows: list[dict], day_text, sep: str) -> list[str]:
    """One line per set of days: day_text(days), then `sep`, then the hours. Windows on the same days join ("Sat to Sun ·
    00:00 to 10:00, 14:00 to 23:59"), and days with the same hours join too ("Mon to Tue · 09:00 to 17:00" from a Monday window and
    a Tuesday window). Lines are in the order of their first day, then of their first start time."""
    by_days: dict[tuple, list[tuple[str, str]]] = {}
    for w in sorted(windows, key=lambda w: w["start"]):
        if w["days"]:
            hours = by_days.setdefault(tuple(sorted(set(w["days"]))), [])
            if hours_text(w) not in [text for _, text in hours]:
                hours.append((w["start"], hours_text(w)))
    by_hours: dict[tuple, set] = {}
    for days, hours in by_days.items():
        by_hours.setdefault(tuple(hours), set()).update(days)
    lines = sorted((min(days), hours[0][0], sorted(days), [text for _, text in hours]) for hours, days in by_hours.items())
    return [f"{day_text(days)}{sep}{', '.join(texts)}" for _, _, days, texts in lines]
