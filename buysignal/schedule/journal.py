"""When each source was last fetched and whether it failed. On disk, so a redeploy doesn't start over."""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol

from buysignal.config import REFRESH_RETRY_BACKOFF
from buysignal.redaction import redact


log = logging.getLogger(__name__)


class Refreshable(Protocol):
    name: str

    def demands_refresh(self) -> bool: ...


@dataclass(frozen=True)
class CollectorStatus:
    name: str
    attempted_at: datetime | None
    ok: bool
    error: str | None


@dataclass
class _Entry:
    attempted_at: datetime
    ok: bool
    error: str | None
    reported_on: date | None  # the day it was last reported, once a day is enough


class RefreshJournal:
    def __init__(self, path: Path | str, backoff: timedelta = REFRESH_RETRY_BACKOFF):
        self._path = Path(path)
        self._backoff = backoff
        self._lock = threading.Lock()
        self._entries = self._load()

    def retain(self, names) -> None:
        with self._lock:
            gone = set(self._entries) - set(names)
            if gone:
                for name in gone:
                    del self._entries[name]
                self._save()

    def due(self, collector: Refreshable, now: datetime) -> bool:
        with self._lock:
            entry = self._entries.get(collector.name)
            if entry is not None and not entry.ok and now - entry.attempted_at < self._backoff:
                return False

        if collector.demands_refresh():  # outside the lock, these rules read files
            return True
        if entry is None:
            return True
        if not entry.ok:
            return True
        return entry.attempted_at.date() != now.date()

    def record(self, name: str, ok: bool, error: str | None, now: datetime) -> None:
        with self._lock:
            previous = self._entries.get(name)
            self._entries[name] = _Entry(
                attempted_at=now,
                ok=ok,
                error=None if ok else redact(error or "unknown error"),
                # carried over, so an hourly failure is reported once a day
                reported_on=previous.reported_on if previous is not None else None,
            )
            self._save()

    def unreported_failures(self, now: datetime) -> list[tuple[str, str]]:
        """The caller marks what was sent, so nothing is lost while Telegram is down."""
        with self._lock:
            return [
                (name, entry.error or "unknown error")
                for name, entry in self._entries.items()
                if not entry.ok and entry.reported_on != now.date()
            ]

    def mark_reported(self, name: str, now: datetime) -> None:
        with self._lock:
            entry = self._entries.get(name)
            if entry is None:
                return
            entry.reported_on = now.date()
            self._save()

    def statuses(self) -> list[CollectorStatus]:
        with self._lock:
            return [
                CollectorStatus(name, entry.attempted_at, entry.ok, entry.error)
                for name, entry in self._entries.items()
            ]

    def _load(self) -> dict[str, _Entry]:
        """A missing or broken file counts as empty."""
        try:
            raw = json.loads(self._path.read_text())
        except Exception:
            return {}
        if not isinstance(raw, dict):
            return {}

        entries: dict[str, _Entry] = {}
        for name, payload in raw.items():
            try:
                reported_on = payload.get("reported_on")
                entries[name] = _Entry(
                    attempted_at=datetime.fromisoformat(payload["attempted_at"]),
                    ok=bool(payload["ok"]),
                    error=payload.get("error"),
                    reported_on=date.fromisoformat(reported_on) if reported_on else None,
                )
            except Exception:
                continue  # one bad entry shouldn't lose the others
        return entries

    def _save(self) -> None:
        """The caller holds the lock."""
        payload = {
            name: {
                "attempted_at": entry.attempted_at.isoformat(),
                "ok": entry.ok,
                "error": entry.error,
                "reported_on": entry.reported_on.isoformat() if entry.reported_on else None,
            }
            for name, entry in self._entries.items()
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2))
            os.replace(tmp, self._path)  # atomic, half a file would read as empty
        except OSError as exc:
            # not worth stopping the refresh for
            log.error("Refresh journal write failed (%s: %s); state is in-memory only.", type(exc).__name__, exc)
