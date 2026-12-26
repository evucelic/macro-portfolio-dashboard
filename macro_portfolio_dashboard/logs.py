"""Process logging: stderr plus a rotating file on the data volume.

Credentials are kept out of everything the bot writes or sends: logs, the refresh journal, Telegram, Chrome.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import quote

from macro_portfolio_dashboard.config import DATA_DIR

LOG_FILE = DATA_DIR / "macro-portfolio-dashboard.log"
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 3

SECRET_ENV = ("TELEGRAM_BOT_TOKEN", "IBKR_FLEX_TOKEN", "FRED_API_KEY")
_MIN_LENGTH = 8  # a short value would blank out ordinary words

_OURS = "_dashboard_handler"  # marks the handlers configure() owns, so a re-call replaces them

# Libraries that log every socket at DEBUG.
_NOISY = ("urllib3", "charset_normalizer", "selenium", "yfinance", "peewee")


def _secrets() -> set[str]:
    values = {value for name in SECRET_ENV if len(value := os.environ.get(name, "")) >= _MIN_LENGTH}
    return values | {quote(value, safe="") for value in values}  # as it appears inside a URL


def redact(text: str) -> str:
    for value in _secrets():
        text = text.replace(value, "[redacted]")
    return text


def redact_strings(value):
    """A copy of a JSON-like value with every string in it redacted."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: redact_strings(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_strings(item) for item in value]
    return value


def public_env() -> dict[str, str]:
    """The environment without credentials, for child processes that never need them (Chrome)."""
    return {name: value for name, value in os.environ.items() if name not in SECRET_ENV}


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure(path: Path | str = LOG_FILE, level: str | None = None) -> None:
    """Log to stderr and a rotating file at `path`; calling it again replaces those handlers."""
    wanted = (level or os.environ.get("LOG_LEVEL") or "INFO").upper()
    root = logging.getLogger()
    resolved = logging.getLevelName(wanted)  # an int for a known name, "Level FOO" otherwise
    root.setLevel(resolved if isinstance(resolved, int) else logging.INFO)

    for handler in [h for h in root.handlers if getattr(h, _OURS, False)]:
        root.removeHandler(handler)
        handler.close()

    if not isinstance(resolved, int):
        root.warning("Unknown LOG_LEVEL %r; logging at INFO", wanted)

    for name in _NOISY:
        logging.getLogger(name).setLevel(logging.WARNING)

    # Uncaught exceptions and warnings would otherwise reach stderr without the redacting formatter.
    sys.excepthook = lambda kind, exc, tb: root.critical("Uncaught exception", exc_info=(kind, exc, tb))
    threading.excepthook = lambda args: root.critical(
        "Uncaught exception in thread %s", args.thread.name if args.thread else "?",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    logging.captureWarnings(True)

    _install(root, logging.StreamHandler())
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        _install(root, RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT))
    except OSError as exc:
        # Without a log file, keep stderr.
        root.warning("File logging disabled, %s not writable (%s: %s)", path, type(exc).__name__, exc)


def _install(root: logging.Logger, handler: logging.Handler) -> None:
    handler.setFormatter(RedactingFormatter(FORMAT))
    setattr(handler, _OURS, True)
    root.addHandler(handler)
