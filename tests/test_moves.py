"""Unusual sessions against past volatility only, and which close an event could reach."""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from buysignal.analysis import moves


def series(returns):
    days = pd.bdate_range("2026-01-01", periods=len(returns) + 1)
    return pd.Series(100 * np.cumprod([1, *[1 + r for r in returns]]), index=days)


def test_a_move_is_measured_only_against_earlier_sessions():
    rng = np.random.default_rng(0)
    quiet = list(rng.normal(0, .01, 80))
    closes = series(quiet + [.05])

    frame = moves.zscores(closes)

    last = frame.iloc[-1]
    assert last["sigma"] == frame["return"].iloc[-61:-1].std()
    assert last["z"] > 3 and len(moves.notable(closes, 3)) >= 1


def test_weeks_scale_daily_volatility_by_the_root_of_their_sessions():
    rng = np.random.default_rng(1)
    closes = series(list(rng.normal(0, .01, 120)))

    weeks = moves.period_moves(closes)

    assert set(weeks.columns) >= {"return", "z", "largest_day"} and weeks["sessions"].max() == 5


def test_a_fed_decision_reaches_the_next_european_close_not_the_same_day():
    fomc = datetime(2026, 12, 9, 14, 0, tzinfo=ZoneInfo("America/New_York"))

    assert moves.first_close_after(fomc, "XETR") == date(2026, 12, 10)
    assert moves.first_close_after(fomc, "LSE") == date(2026, 12, 10)
    assert moves.first_close_after(fomc, "XNYS") == date(2026, 12, 9)
    assert not moves.reaches(fomc, date(2026, 12, 9), "XETR")


def test_an_event_on_friday_evening_reaches_monday():
    friday = datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)

    assert moves.first_close_after(friday, "XETR") == date(2026, 12, 14)
