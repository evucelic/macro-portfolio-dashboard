"""Finds unusual days, and the first close after a news event. A move is measured against the listing's
volatility before it.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import math

import pandas as pd
import pandas_market_calendars as mcal

WINDOW = 60          # sessions used for the volatility
MIN_WINDOW = 20
NOTABLE, LABEL = 2., 3.


def zscores(closes: pd.Series, window: int = WINDOW) -> pd.DataFrame:
    closes = closes.dropna().sort_index()
    returns = closes.pct_change()
    # at least 0.1% a day, or a flat series makes everything look extreme
    sigma = returns.rolling(window, min_periods=MIN_WINDOW).std().shift(1).clip(lower=.001)
    frame = pd.DataFrame({"close": closes, "return": returns, "sigma": sigma})
    frame["z"] = frame["return"] / frame["sigma"]
    return frame.dropna(subset=["z"])


def notable(closes: pd.Series, threshold: float = NOTABLE, window: int = WINDOW) -> pd.DataFrame:
    frame = zscores(closes, window)
    return frame[frame["z"].abs() >= threshold]


def period_moves(closes: pd.Series, freq: str = "W-FRI", window: int = WINDOW) -> pd.DataFrame:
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
    """With a few weeks either side, in UTC."""
    return _calendar(name).schedule(start_date=date(year, 1, 1) - timedelta(days=7),
                                    end_date=date(year + 1, 1, 1) + timedelta(days=20))["market_close"]


def first_close_after(moment: datetime, calendar: str) -> date | None:
    """`moment` needs a time zone."""
    if moment.tzinfo is None:
        raise ValueError("An event time needs its timezone.")
    closes = _closes(calendar, moment.astimezone(timezone.utc).year)
    later = closes[closes > pd.Timestamp(moment).tz_convert("UTC")]
    return later.index[0].date() if len(later) else None


def reaches(moment: datetime, session: date, calendar: str) -> bool:
    first = first_close_after(moment, calendar)
    return first is not None and first == session
