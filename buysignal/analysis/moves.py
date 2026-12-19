"""Which sessions moved unusually, and which close a dated event could first have reached.

A move is sized against the listing's own recent volatility, measured only from earlier sessions.
An event published after an exchange's close can only explain that exchange's next close.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import math

import pandas as pd
import pandas_market_calendars as mcal

WINDOW = 60          # sessions of past volatility a move is measured against
MIN_WINDOW = 20
NOTABLE, LABEL = 2., 3.   # |z| from which a move is worth a look, and from which it always gets a label


def zscores(closes: pd.Series, window: int = WINDOW) -> pd.DataFrame:
    """Per session: return, the volatility of the previous `window` sessions, and the return in those units."""
    closes = closes.dropna().sort_index()
    returns = closes.pct_change()
    # a floor of 0.1% a day: a flat or stale series would otherwise make every tick look extreme
    sigma = returns.rolling(window, min_periods=MIN_WINDOW).std().shift(1).clip(lower=.001)
    frame = pd.DataFrame({"close": closes, "return": returns, "sigma": sigma})
    frame["z"] = frame["return"] / frame["sigma"]
    return frame.dropna(subset=["z"])


def notable(closes: pd.Series, threshold: float = NOTABLE, window: int = WINDOW) -> pd.DataFrame:
    frame = zscores(closes, window)
    return frame[frame["z"].abs() >= threshold]


def period_moves(closes: pd.Series, freq: str = "W-FRI", window: int = WINDOW) -> pd.DataFrame:
    """Each week or month: its return, its size against daily volatility scaled by √sessions, and its largest day."""
    frame = zscores(closes, window)
    rows = []
    for end, group in frame.groupby(pd.Grouper(freq=freq)):
        if group.empty:
            continue
        total = float((1 + group["return"]).prod() - 1)
        sigma = float(group["sigma"].iloc[0]) * math.sqrt(len(group))
        biggest = group["z"].abs().idxmax()
        rows.append({"end": end, "sessions": len(group), "return": total, "z": total / sigma if sigma else None,
                     "largest_day": biggest, "largest_z": float(group.loc[biggest, "z"])})
    return pd.DataFrame(rows).set_index("end") if rows else pd.DataFrame()


@lru_cache(maxsize=8)
def _calendar(name: str):
    return mcal.get_calendar(name)


@lru_cache(maxsize=16)
def _closes(name: str, year: int) -> pd.Series:
    """Every session close of `year`, plus a few weeks either side, in UTC."""
    return _calendar(name).schedule(start_date=date(year, 1, 1) - timedelta(days=7),
                                    end_date=date(year + 1, 1, 1) + timedelta(days=20))["market_close"]


def first_close_after(moment: datetime, calendar: str) -> date | None:
    """The session whose close is the first after `moment` (timezone-aware) on that exchange's calendar."""
    if moment.tzinfo is None:
        raise ValueError("An event time needs its timezone.")
    closes = _closes(calendar, moment.astimezone(timezone.utc).year)
    later = closes[closes > pd.Timestamp(moment).tz_convert("UTC")]
    return later.index[0].date() if len(later) else None


def reaches(moment: datetime, session: date, calendar: str) -> bool:
    """Whether an event at `moment` could have moved `session`'s close: it is that close or later only if not."""
    first = first_close_after(moment, calendar)
    return first is not None and first == session
