"""Goals: an amount, an optional window, and the day its euros leave the market.

The money stays invested until the sell day, then goes to safe money (T-bills or XEON) until it is spent.
Goals claim the account's after-tax value in priority order; no lot belongs to a goal.
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date
import re

SEASONS = {"spring": (3, 5), "summer": (6, 8), "autumn": (9, 11), "fall": (9, 11), "winter": (12, 2)}
MONTHS = {name: number for number, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


@dataclass(frozen=True)
class Goal:
    name: str
    amount: float
    start: date | None = None     # first day the money may be spent; None for an open-ended goal
    end: date | None = None       # last day of the window
    sell: date | None = None      # when the euros leave the market; defaults to the window's start
    hard: bool = False            # the amount and the date cannot give
    shrink: float = 0.            # share of the amount that may be dropped
    slip_months: int = 0          # months the window may move later
    note: str = ""

    @property
    def sell_day(self) -> date | None:
        return self.sell or self.start


def _month_end(year: int, month: int) -> date:
    return date(year, month, monthrange(year, month)[1])


def window(text: str, today: date) -> tuple[date | None, date | None]:
    """(start, end) for '2027-06', 'by 2027-06', 'june 2027', 'summer 2027', 'during 2027', '2027' or ''."""
    text = text.strip().lower()
    if not text:
        return None, None
    by = text.startswith("by ")
    text = re.sub(r"^(by|in|during)\s+", "", text)
    if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text):
        day = date(int(m[1]), int(m[2]), int(m[3]))
        return (today if by else day), day
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})", text):
        year, month = int(m[1]), int(m[2])
        if not 1 <= month <= 12:
            raise ValueError("Month must be 1-12.")
        return (today if by else date(year, month, 1)), _month_end(year, month)
    if m := re.fullmatch(r"([a-z]+)\s+(\d{4})", text):
        word, year = m[1], int(m[2])
        if word in SEASONS:
            first, last = SEASONS[word]
            end = _month_end(year + 1, last) if first > last else _month_end(year, last)
            return (today if by else date(year, first, 1)), end
        if word[:3] in MONTHS:
            month = MONTHS[word[:3]]
            return (today if by else date(year, month, 1)), _month_end(year, month)
    if m := re.fullmatch(r"(\d{4})", text):
        year = int(m[1])
        return (today if by else date(year, 1, 1)), date(year, 12, 31)
    raise ValueError(f"Cannot read the date '{text}'. Use 2027-06, summer 2027, june 2027 or 2027.")


_FLAGS = [
    (re.compile(r"\bhard\b"), lambda m, g: replace(g, hard=True)),
    (re.compile(r"\bcan shrink (\d+(?:\.\d+)?)%"), lambda m, g: replace(g, shrink=float(m[1]) / 100)),
    (re.compile(r"\bcan slip (\d+)\s*m(?:onths?)?\b"), lambda m, g: replace(g, slip_months=int(m[1]))),
]


def parse(text: str, today: date) -> Goal:
    """'Car 10000 by 2027-06 sell 2027-03 hard' -> Goal. Name first, then the amount in euros."""
    m = re.fullmatch(r"\s*(.+?)\s+€?(\d[\d,.]*)\s*(?:eur|€)?\s*(.*)", text, flags=re.IGNORECASE)
    if not m:
        raise ValueError("Write a name and an amount: Car 10000 by 2027-06")
    name, amount_text, rest = m[1].strip(), m[2].replace(",", ""), m[3].lower()
    amount = float(amount_text)
    if not 0 < amount < 10_000_000:
        raise ValueError("The amount must be a positive number of euros.")
    goal = Goal(name, amount)
    for pattern, apply in _FLAGS:
        if found := pattern.search(rest):
            goal = apply(found, goal)
            rest = pattern.sub(" ", rest)
    sell = None
    if found := re.search(r"\bsell\s+(\S+(?:\s+\d{4})?)", rest):
        sell = window(found[1], today)[0]
        rest = rest.replace(found[0], " ")
    start, end = window(" ".join(rest.split()), today)
    if end is not None and end < today:
        raise ValueError("That date has passed.")
    if sell is not None and end is not None and sell > end:
        raise ValueError("The sell day must be before the window ends.")
    if goal.shrink >= 1:
        raise ValueError("A goal cannot shrink by 100% or more.")
    return replace(goal, start=start, end=end, sell=sell)


def by_sale(goals: list[Goal]) -> list[Goal]:
    """Earliest sale first; goals with no sell day come last, in the order they were added."""
    return sorted(goals, key=lambda g: (g.sell_day is None, g.sell_day or date.max))


def funding(goals: list[Goal], available: float, today: date) -> list[dict]:
    """Each goal's claim on `available` after-tax euros, earliest sale first."""
    left = max(0., available)
    rows = []
    for goal in by_sale(goals):
        claimed = min(left, goal.amount)
        left -= claimed
        sell = goal.sell_day
        rows.append({"goal": goal, "claimed": claimed, "funded": claimed / goal.amount,
                     "days_to_sell": (sell - today).days if sell else None,
                     "months_to_sell": round((sell - today).days / 30.44, 1) if sell else None})
    return rows
