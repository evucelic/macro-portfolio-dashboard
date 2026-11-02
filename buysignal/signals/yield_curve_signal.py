from __future__ import annotations

import pandas as pd

from buysignal.collectors.yield_curve import yield_curve_history
from buysignal.config import (
    POLICY_SPREAD_NEG_BUCKETS,
    YIELD_CURVE_BUCKET_DAYS,
    YIELD_CURVE_DEEP_INVERSION,
    YIELD_CURVE_STEEP,
)
from buysignal.signals.base import SubSignal, format_table

_BUCKET = f"{YIELD_CURVE_BUCKET_DAYS}D"

_BLURBS = {
    "deep_inversion": "deep persistent inversion, high recession risk",
    "inverted": "restrictive late-cycle environment",
    "flat": "neutral or transitional environment",
    "steep": "supportive growth/liquidity regime",
}


def _classify(complete: pd.Series) -> str:
    """Oldest first, needs at least one."""
    last = complete.iloc[-1]
    if len(complete) >= 2 and (complete.iloc[-2:] <= YIELD_CURVE_DEEP_INVERSION).all():
        return "deep_inversion"
    if last < 0:
        return "inverted"
    if last < YIELD_CURVE_STEEP:
        return "flat"
    return "steep"


def _bucketed(history: pd.DataFrame) -> pd.DataFrame:
    """The last block is still filling."""
    work = history.copy()
    work["thru"] = work["date"]

    aggregation = {"spread": "mean", "thru": "max"}
    if "policy_spread" in work.columns:
        aggregation["policy_spread"] = "mean"

    return work.set_index("date").resample(_BUCKET).agg(aggregation).dropna(subset=["spread"])


def _buckets_below(complete: pd.DataFrame) -> int:
    """A gap ends the run, because the old value is carried over it."""
    if "policy_spread" not in complete.columns:
        return 0

    count = 0
    for value in reversed(complete["policy_spread"].tolist()):
        if pd.isna(value) or value >= 0:
            break
        count += 1
    return count


def score() -> SubSignal:
    history = yield_curve_history()
    latest = history.iloc[-1]

    buckets = _bucketed(history)
    complete = buckets.iloc[:-1]  # still filling

    state = _classify(complete["spread"]) if not complete.empty else "flat"
    has_policy = "policy_spread" in buckets.columns and buckets["policy_spread"].notna().any()

    recent = buckets.tail(4)
    headers = ["Thru", "10y-3m"]
    rows = [
        [f"{row['thru'].date()}{'*' if start == buckets.index[-1] else ''}", f"{row['spread']:+.2f}pp"]
        for start, row in recent.iterrows()
    ]
    if has_policy:
        headers.append("2y-FFR")
        for row, (_, bucket) in zip(rows, recent.iterrows()):
            value = bucket.get("policy_spread")
            row.append(f"{value:+.2f}pp" if pd.notna(value) else "n/a")
    table = format_table(headers, rows)

    detail = f"10y-3m spread {latest['spread']:+.2f}pp ({latest['date'].date()})"
    if not complete.empty:
        detail += f" | last full 3wk avg {complete['spread'].iloc[-1]:+.2f}pp"

    footer = None
    if has_policy and not complete.empty:
        if pd.isna(complete["policy_spread"].iloc[-1]):
            # the value stopped updating, say nothing
            detail += " | 2y-FFR missing for the latest 3wk period"
        else:
            below = _buckets_below(complete)
            cuts = "cuts priced in" if below >= POLICY_SPREAD_NEG_BUCKETS else "no cuts priced in"
            detail += f" | 2y-FFR below fed funds {below} straight 3wk periods, {cuts}"
            if below >= POLICY_SPREAD_NEG_BUCKETS:
                since = complete.index[-below]
                footer = f"🔻 Cuts priced in since {since.date()}."

    return SubSignal(
        "yield_curve",
        float(latest["spread"]),
        state,
        detail,
        passes=state in ("steep", "flat"),
        table=table,
        advisory=True,
        footer=footer,
        observed_at=str(latest["date"].date()),
        history=history.tail(365).copy(),
    )
