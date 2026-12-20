"""Unusual sessions against past volatility only."""

import numpy as np
import pandas as pd

from macro_portfolio_dashboard.analysis import moves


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

