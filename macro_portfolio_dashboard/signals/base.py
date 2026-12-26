"""What every reading is made of, and where it sits in its own past: descriptive, never a forecast."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

NONE = "none"
SOFT = "soft"
STRONG = "strong"

MIN_OBSERVATIONS = 120  # below this a percentile says more about the sample than the reading


@dataclass
class SubSignal:
    name: str             # "vix", "fed_rate", "margin_debt", "market_dip", "sector", "credit", ...
    score: float          # signal-specific numeric diagnostic
    state: str            # free-form label, e.g. none/soft/strong (vix) or cutting/flat/hiking (fed)
    detail: str           # one-line account for the log
    passes: bool = False
    advisory: bool = False    # context: shown beside the checklist, never one of its conditions
    observed_at: str | None = None  # source observation date/time, not cache write time
    metrics: dict = field(default_factory=dict)  # structured facts used by reports and charts
    history: pd.DataFrame | None = field(default=None, repr=False, compare=False)


def _clean(values) -> np.ndarray:
    array = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(dtype=float)
    return array[np.isfinite(array)]


def share_at_or_below(values, current: float) -> float | None:
    """Fraction of past observations at or below the current one."""
    array = _clean(values)
    if len(array) < MIN_OBSERVATIONS or current is None or not np.isfinite(current):
        return None
    return float((array <= current).mean())


def usual_range(values) -> tuple[float, float] | None:
    """The middle half of past observations (25th to 75th percentile)."""
    array = _clean(values)
    if len(array) < MIN_OBSERVATIONS:
        return None
    low, high = np.percentile(array, [25, 75])
    return float(low), float(high)


def describe(values, current: float, dates=None) -> dict:
    """Percentile, usual range and the first observation date, as plain JSON-safe facts."""
    facts = {"percentile": share_at_or_below(values, current), "usual_low": None, "usual_high": None, "since": None}
    band = usual_range(values)
    if band:
        facts["usual_low"], facts["usual_high"] = band
    if dates is not None and len(dates):
        facts["since"] = str(pd.Timestamp(pd.Series(dates).iloc[0]).date())
    return facts
