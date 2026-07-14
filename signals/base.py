from dataclasses import dataclass

NONE = "none"
SOFT = "soft"
STRONG = "strong"


@dataclass
class SubSignal:
    name: str
    score: float
    state: str      # none/soft/strong for vix, cutting/flat/hiking for the Fed
    detail: str
    passes: bool = False
