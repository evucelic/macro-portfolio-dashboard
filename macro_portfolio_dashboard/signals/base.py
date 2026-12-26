"""What an indicator is made of and where it sits in its own history."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

NONE = "none"
SOFT = "soft"
STRONG = "strong"

MIN_OBSERVATIONS = 120  # too few for a percentile


@dataclass
class SubSignal:
    name: str             # "vix", "fed_rate", "margin_debt", ...
    score: float
    state: str            # none/soft/strong for vix, cutting/flat/hiking for the Fed
    detail: str
    passes: bool = False
    advisory: bool = False    # shown next to the checklist, not part of it
    observed_at: str | None = None  # when the source measured it, not when it was saved
    metrics: dict = field(default_factory=dict)
    history: pd.DataFrame | None = field(default=None, repr=False, compare=False)


def _clean(values) -> np.ndarray:
    array = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(dtype=float)
    return array[np.isfinite(array)]


def share_at_or_below(values, current: float) -> float | None:
    array = _clean(values)
    if len(array) < MIN_OBSERVATIONS or current is None or not np.isfinite(current):
        return None
    return float((array <= current).mean())


def usual_range(values) -> tuple[float, float] | None:
    """25th to 75th percentile."""
    array = _clean(values)
    if len(array) < MIN_OBSERVATIONS:
        return None
    low, high = np.percentile(array, [25, 75])
    return float(low), float(high)


def describe(values, current: float, dates=None) -> dict:
    facts = {"percentile": share_at_or_below(values, current), "usual_low": None, "usual_high": None, "since": None}
    band = usual_range(values)
    if band:
        facts["usual_low"], facts["usual_high"] = band
    if dates is not None and len(dates):
        facts["since"] = str(pd.Timestamp(pd.Series(dates).iloc[0]).date())
    return facts
