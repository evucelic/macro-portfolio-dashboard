from datetime import datetime, timezone
from pathlib import Path

import pandas as pd


def refreshed_today(filepath: Path | str, today: pd.Timestamp | None = None) -> bool:
    filepath = Path(filepath)
    if not filepath.exists():
        return False
    today = pd.Timestamp(today) if today is not None else pd.Timestamp.now()
    return datetime.fromtimestamp(filepath.stat().st_mtime).date() == today.date()


def last_modified(filepath: Path | str) -> datetime | None:
    filepath = Path(filepath)
    if not filepath.exists():
        return None
    return datetime.fromtimestamp(filepath.stat().st_mtime, tz=timezone.utc)
