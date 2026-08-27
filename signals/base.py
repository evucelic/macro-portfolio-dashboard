from dataclasses import dataclass

NONE = "none"
SOFT = "soft"
STRONG = "strong"


@dataclass
class SubSignal:
    name: str
    score: float
    state: str            # none/soft/strong for vix, cutting/flat/hiking for the Fed
    detail: str
    passes: bool = False
    table: str | None = None
    advisory: bool = False
    footer: str | None = None


def format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(str(cell)) for cell in col) for col in zip(headers, *rows)]

    def fmt(row: list[str]) -> str:
        return "  ".join(str(cell).ljust(w) for cell, w in zip(row, widths))

    lines = [fmt(headers), "  ".join("-" * w for w in widths)]
    lines += [fmt(row) for row in rows]
    return "\n".join(lines)
