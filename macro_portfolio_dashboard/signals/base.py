from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd

NONE = "none"
SOFT = "soft"
STRONG = "strong"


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

