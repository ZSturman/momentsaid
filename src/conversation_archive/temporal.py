"""Deterministic event-time normalization.

The language model reports how a statement relates to the recording (now, past, future...) and copies
the time words it used. This module turns those words into a bounded interval relative to the recording
date. Model-proposed dates are never used directly, so a remembered event cannot inherit the recording
date unless the speaker said "today" or described something happening during the recording.
Intervals are half-open: earliest <= event < latest.
"""
from calendar import monthrange
from datetime import date, timedelta
import re

MONTHS = {name: i for i, names in enumerate([
    (), ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",),
    ("june", "jun"), ("july", "jul"), ("august", "aug"), ("september", "sept", "sep"),
    ("october", "oct"), ("november", "nov"), ("december", "dec")]) for name in names}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
SEASONS = {"spring": (3, 6), "summer": (6, 9), "fall": (9, 12), "autumn": (9, 12), "winter": (12, 15)}
NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
           "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
           "couple": 2, "a couple": 2, "a couple of": 2, "couple of": 2, "few": 3, "a few": 3, "several": 4}
MONTH_WORDS = "|".join(sorted(MONTHS, key=len, reverse=True))
YEAR = r"(?:19[5-9]\d|20[0-4]\d)"

# Precision labels, most to least precise. Date confidence follows the evidence basis.
CONFIDENCE = {"explicit": 0.9, "relative": 0.8, "recording": 0.75, "approximate": 0.55,
              "bounded": 0.3, "none": 0.0}


def _month_start(year, month):
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    return date(year, month, 1)


def _result(earliest, latest, precision, basis, expression=""):
    return {"earliest": earliest.isoformat() if earliest else None,
            "latest": latest.isoformat() if latest else None,
            "precision": precision, "basis": basis, "confidence": CONFIDENCE[basis],
            "expression": expression}


def _count(text):
    text = text.strip()
    if text.isdigit():
        return int(text)
    return NUMBERS.get(text)


def parse_expression(expression, recorded, relation="past"):
    """Resolve a spoken time expression against the recording date, or return None."""
    text = " " + re.sub(r"[^\w\s/'-]", " ", expression.casefold().replace("’", "'")) + " "
    text = re.sub(r"\s+", " ", text)
    if not text.strip():
        return None
    future = relation == "future"
    r = recorded

    # Explicit calendar dates.
    m = re.search(rf"\b({MONTH_WORDS})\.? (\d{{1,2}})(?:st|nd|rd|th)?,? ({YEAR})\b", text)
    if m:
        try:
            d = date(int(m[3]), MONTHS[m[1]], int(m[2]))
            return _result(d, d + timedelta(days=1), "day", "explicit", expression)
        except ValueError:
            pass
    m = re.search(rf"\b(\d{{1,2}})/(\d{{1,2}})/((?:19|20)?\d\d)\b", text)
    if m:
        year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        try:
            d = date(year, int(m[1]), int(m[2]))
            return _result(d, d + timedelta(days=1), "day", "explicit", expression)
        except ValueError:
            pass
    m = re.search(rf"\b({MONTH_WORDS})\.?(?: of)? ({YEAR})\b", text)
    if m:
        start = date(int(m[2]), MONTHS[m[1]], 1)
        return _result(start, _month_start(start.year, start.month + 1), "month", "explicit", expression)
    m = re.search(rf"\b(?:from |between )?({YEAR}) (?:to|through|until|till|and|-) ({YEAR})\b", text)
    if m and int(m[1]) <= int(m[2]):
        return _result(date(int(m[1]), 1, 1), date(int(m[2]) + 1, 1, 1), "years", "explicit", expression)
    m = re.search(rf"\b(spring|summer|fall|autumn|winter)(?: of)? ({YEAR})\b", text)
    if m:
        first, last = SEASONS[m[1]]
        return _result(date(int(m[2]), first, 1), _month_start(int(m[2]), last), "season", "explicit", expression)
    m = re.search(rf"\b(?:in |since |around |by |during |of )?({YEAR})\b", text)
    if m:
        year = int(m[1])
        return _result(date(year, 1, 1), date(year + 1, 1, 1), "year", "explicit", expression)
    # "The 90s" is a decade; "in my 30s" is an age and stays unresolved.
    m = re.search(r"\b(?:the (?:19)?|19)([5-9])0'?s\b", text)
    if m:
        decade = 1900 + int(m[1]) * 10
        return _result(date(decade, 1, 1), date(decade + 10, 1, 1), "decade", "explicit", expression)
    m = re.search(r"\b(?:the )?20([0-2])0'?s\b", text)
    if m:
        decade = 2000 + int(m[1]) * 10
        return _result(date(decade, 1, 1), date(decade + 10, 1, 1), "decade", "explicit", expression)

    # Day-level relative expressions.
    if re.search(r"\b(?:day before yesterday)\b", text):
        d = r - timedelta(days=2)
        return _result(d, d + timedelta(days=1), "day", "relative", expression)
    if re.search(r"\b(?:day after tomorrow)\b", text):
        d = r + timedelta(days=2)
        return _result(d, d + timedelta(days=1), "day", "relative", expression)
    if re.search(r"\byesterday\b", text):
        d = r - timedelta(days=1)
        return _result(d, d + timedelta(days=1), "day", "relative", expression)
    if re.search(r"\blast night\b", text):
        # Recordings made after midnight can call the same calendar evening "last night".
        return _result(r - timedelta(days=1), r + timedelta(days=1), "approximate day", "relative", expression)
    if re.search(r"\btomorrow\b", text):
        d = r + timedelta(days=1)
        return _result(d, d + timedelta(days=1), "day", "relative", expression)
    if re.search(r"\b(?:today|tonight|this (?:morning|afternoon|evening)|right now|currently|at the moment)\b", text):
        return _result(r, r + timedelta(days=1), "day", "relative", expression)
    m = re.search(r"\b(?:(last|this|next|on|that) )?(" + "|".join(WEEKDAYS) + r")s?\b", text)
    if m:
        target = WEEKDAYS.index(m[2])
        if m[1] == "next" or (future and m[1] != "last"):
            delta = (target - r.weekday()) % 7 or 7
            d = r + timedelta(days=delta)
        else:
            delta = (r.weekday() - target) % 7 or 7
            d = r - timedelta(days=delta)
        return _result(d, d + timedelta(days=1), "approximate day", "relative", expression)

    # "N units ago" and "in N units".
    m = re.search(r"\b(\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|"
                  r"(?:a )?couple(?: of)?|(?:a )?few|several) (day|week|month|year)s? ago\b", text)
    if m:
        n, unit = _count(m[1]), m[2]
        if n:
            if unit == "day":
                d = r - timedelta(days=n)
                pad = timedelta(days=0 if n <= 2 else max(1, n // 3))
                return _result(d - pad, d + timedelta(days=1) + pad, "approximate day", "relative" if n <= 2 else "approximate", expression)
            if unit == "week":
                d = r - timedelta(weeks=n)
                return _result(d - timedelta(days=4), d + timedelta(days=4), "approximate week", "approximate", expression)
            if unit == "month":
                start = _month_start(r.year, r.month - n - 1)
                return _result(start, _month_start(start.year, start.month + 3), "approximate month", "approximate", expression)
            year = r.year - n
            return _result(date(year - 1, 7, 1) if n > 1 else date(year, 1, 1),
                           date(year + 1, 7, 1) if n > 1 else date(year + 1, 1, 1),
                           "approximate year", "approximate", expression)
    m = re.search(r"\bin (\d+|an?|one|two|three|four|five|six|a couple(?: of)?|a few) (day|week|month|year)s?\b", text)
    if m and future:
        n, unit = _count(m[1]), m[2]
        if n:
            span = {"day": timedelta(days=n), "week": timedelta(weeks=n), "month": timedelta(days=30 * n),
                    "year": timedelta(days=365 * n)}[unit]
            d = r + span
            pad = span / 4
            return _result(d - pad, d + pad + timedelta(days=1), f"approximate {unit}", "approximate", expression)

    # Calendar-relative weeks, months, years and seasons.
    monday = r - timedelta(days=r.weekday())
    for word, offset in (("last", -1), ("this", 0), ("next", 1)):
        if re.search(rf"\b{word} week(?:end)?\b", text):
            start = monday + timedelta(weeks=offset)
            return _result(start, start + timedelta(days=7), "week", "relative", expression)
        if re.search(rf"\b{word} month\b", text):
            start = _month_start(r.year, r.month + offset)
            return _result(start, _month_start(start.year, start.month + 1), "month", "relative", expression)
        if re.search(rf"\b{word} year\b", text):
            return _result(date(r.year + offset, 1, 1), date(r.year + offset + 1, 1, 1), "year", "relative", expression)
    m = re.search(r"\b(?:(last|this|next|in the|over the|during the) )?(spring|summer|fall|autumn|winter)\b", text)
    if m:
        first, last = SEASONS[m[2]]
        windows = [(_month_start(y, first), _month_start(y, last)) for y in range(r.year - 2, r.year + 2)]
        if m[1] == "last":
            start, end = max(w for w in windows if w[1] <= r)
        elif m[1] == "next":
            start, end = min(w for w in windows if w[0] > r)
        elif m[1] == "this":
            start, end = min(windows, key=lambda w: (not (w[0] <= r < w[1]), abs((w[0] - r).days)))
        elif future:
            start, end = min(w for w in windows if w[1] > r)
        else:
            start, end = max(w for w in windows if w[0] <= r)
        return _result(start, end, "season", "relative", expression)
    m = re.search(r"\b(?:(last|this|next|in|since|early|late|mid) )?(january|february|march|april|may|june|"
                  r"july|august|september|october|november|december)\b", text)
    if m and (m[2] != "may" or m[1]):
        month = MONTHS[m[2]]
        year = r.year
        if m[1] == "next" or (future and m[1] != "last"):
            if month <= r.month:
                year += 1
        elif month > r.month or (m[1] == "last" and month == r.month):
            year -= 1
        start = date(year, month, 1)
        return _result(start, _month_start(year, month + 1), "month", "relative", expression)

    # Vague but bounded expressions.
    if re.search(r"\b(?:the other day|a few days ago|earlier this week|couple days ago)\b", text):
        return _result(r - timedelta(days=10), r, "approximate recent days", "approximate", expression)
    if re.search(r"\b(?:recently|lately|these days|nowadays|the past few weeks|past couple weeks)\b", text):
        return _result(r - timedelta(days=90), r + timedelta(days=1), "approximate recent", "approximate", expression)
    if re.search(r"\b(?:soon|later this week|this weekend)\b", text) and future:
        return _result(r, r + timedelta(days=14), "approximate near future", "approximate", expression)
    return None


def resolve(relation, expression, recorded_local):
    """Return the event interval for a statement, keeping the provenance of every bound."""
    recorded = date.fromisoformat(recorded_local[:10]) if recorded_local else None
    expression = (expression or "").strip()
    if recorded and expression:
        parsed = parse_expression(expression, recorded, relation)
        if parsed:
            if relation in {"past", "recent"} and parsed["earliest"] and parsed["earliest"] > recorded.isoformat():
                parsed["basis"] = "bounded"
                parsed["confidence"] = CONFIDENCE["bounded"]
                parsed["precision"] += " (conflicts with past tense)"
            return parsed
    if not recorded:
        return _result(None, None, "unknown", "none", expression)
    if relation == "now":
        return _result(recorded, recorded + timedelta(days=1), "recording day", "recording", expression)
    if relation == "recent":
        return _result(recorded - timedelta(days=30), recorded + timedelta(days=1),
                       "approximate recent", "approximate", expression)
    if relation == "ongoing":
        # A state that holds when recorded. Its start and end are unknown.
        return _result(None, None, "holds at recording", "bounded", expression)
    if relation == "past":
        return _result(None, recorded, "before recording", "bounded", expression)
    if relation == "future":
        return _result(recorded, None, "after recording", "bounded", expression)
    return _result(None, None, "unknown", "none", expression)
