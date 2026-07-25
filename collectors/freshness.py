from datetime import datetime
from pathlib import Path

import pandas as pd


def refreshed_today(filepath: Path | str, today: pd.Timestamp | None = None) -> bool:
    filepath = Path(filepath)
    if not filepath.exists():
        return False
    today = pd.Timestamp(today) if today is not None else pd.Timestamp.now()
    return datetime.fromtimestamp(filepath.stat().st_mtime).date() == today.date()
