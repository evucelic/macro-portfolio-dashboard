"""10y-3m Treasury spread, and 2y minus fed funds, built from two series because FRED dropped it."""

from __future__ import annotations

import logging
import random
import time
from pathlib import Path

import pandas as pd

from buysignal.collectors.fred import fetch_series_with_retries
from buysignal.config import (
    FED_FUNDS_SERIES,
    FETCH_JITTER_SEC,
    TWO_YEAR_SERIES,
    YIELD_CURVE_CSV,
    YIELD_CURVE_SERIES,
)


log = logging.getLogger(__name__)


def _fetch_policy_spread() -> tuple[pd.DataFrame | None, str | None]:
    two_year, error = fetch_series_with_retries(TWO_YEAR_SERIES, "2y Treasury")
    if two_year is None:
        return None, f"policy spread: {error}"

    fed_funds, error = fetch_series_with_retries(FED_FUNDS_SERIES, "Fed funds")
    if fed_funds is None:
        return None, f"policy spread: {error}"

    merged = two_year.merge(fed_funds, on="date", suffixes=("_2y", "_ffr"))
    merged["policy_spread"] = merged["value_2y"] - merged["value_ffr"]
    return merged[["date", "policy_spread"]], None


def _cached_policy_spread(filepath: Path) -> pd.DataFrame | None:
    """A failed fetch shouldn't lose the years already saved."""
    if not filepath.exists():
        return None

    try:
        cached = pd.read_csv(filepath, parse_dates=["date"])
    except Exception:
        return None  # cut off mid-write, the new file replaces it

    if "policy_spread" not in cached.columns:
        return None

    kept = cached[["date", "policy_spread"]].dropna(subset=["policy_spread"])
    return kept if not kept.empty else None


def update_yield_curve_data(filepath: Path | str = YIELD_CURVE_CSV) -> str | None:
    filepath = Path(filepath)
    time.sleep(random.uniform(*FETCH_JITTER_SEC))

    history, error = fetch_series_with_retries(YIELD_CURVE_SERIES, "Yield curve")
    if history is None:
        return error or "unknown error"

    history = history.rename(columns={"value": "spread"})

    # save the curve even when this one fails
    policy, policy_error = _fetch_policy_spread()
    if policy is None or policy.empty:  # no dates in common
        policy = _cached_policy_spread(filepath)
    if policy is not None:
        history = history.merge(policy, on="date", how="left")

    filepath.parent.mkdir(parents=True, exist_ok=True)
    history.to_csv(filepath, index=False)

    latest = history.iloc[-1]
    # fed funds comes a business day later, so the last row is usually empty
    policy_note = ""
    if "policy_spread" in history.columns:
        valid = history.dropna(subset=["policy_spread"])
        if not valid.empty:
            policy_note = (
                f", 2y-FFR {valid['policy_spread'].iloc[-1]:+.2f}pp "
                f"({valid['date'].iloc[-1].date()})"
            )
    log.info(
        "Yield curve cache updated: %d days, latest %s = %+.2fpp%s",
        len(history),
        latest["date"].date(),
        latest["spread"],
        policy_note,
    )
    return policy_error


def yield_curve_history(filepath: Path | str = YIELD_CURVE_CSV) -> pd.DataFrame:
    df = pd.read_csv(filepath, parse_dates=["date"])
    return df.sort_values("date").reset_index(drop=True)


def _cache_has_policy_spread(filepath: Path) -> bool:
    try:
        return "policy_spread" in pd.read_csv(filepath, nrows=0).columns
    except Exception:
        return False


def demands_refresh(filepath: Path | str = YIELD_CURVE_CSV) -> bool:
    return not _cache_has_policy_spread(Path(filepath))


if __name__ == "__main__":
    from buysignal import logs

    logs.configure()
    update_yield_curve_data()
    print(yield_curve_history().tail(6).to_string(index=False))
