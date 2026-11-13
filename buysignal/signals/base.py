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
    name: str             # "vix", "fed_rate", "margin_debt", ...
    score: float
    state: str            # none/soft/strong for vix, cutting/flat/hiking for the Fed
    detail: str
    passes: bool = False
    advisory: bool = False    # shown next to the checklist, not part of it
    observed_at: str | None = None  # when the source measured it, not when it was saved
    metrics: dict = field(default_factory=dict)
    history: pd.DataFrame | None = field(default=None, repr=False, compare=False)


def format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(str(cell)) for cell in col) for col in zip(headers, *rows)]

    def fmt(row: list[str]) -> str:
        return "  ".join(str(cell).ljust(w) for cell, w in zip(row, widths))

    lines = [fmt(headers), "  ".join("-" * w for w in widths)]
    lines += [fmt(row) for row in rows]
    return "\n".join(lines)
