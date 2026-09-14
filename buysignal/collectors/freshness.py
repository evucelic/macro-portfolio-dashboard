from datetime import datetime, timezone
from pathlib import Path


def last_modified(filepath: Path | str) -> datetime | None:
    filepath = Path(filepath)
    if not filepath.exists():
        return None
    return datetime.fromtimestamp(filepath.stat().st_mtime, tz=timezone.utc)
