import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from buysignal.config import DATA_DIR

LOG_FILE = DATA_DIR / "buysignal.log"
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 3

_OURS = "_buysignal_handler"  # marks our handlers, so calling it again replaces them

# libraries that log every socket at DEBUG
_NOISY = ("urllib3", "charset_normalizer", "matplotlib", "selenium", "yfinance", "peewee")


def configure(path: Path | str = LOG_FILE, level: str | None = None) -> None:
    wanted = (level or os.environ.get("LOG_LEVEL") or "INFO").upper()
    root = logging.getLogger()
    resolved = logging.getLevelName(wanted)
    root.setLevel(resolved if isinstance(resolved, int) else logging.INFO)

    for handler in [h for h in root.handlers if getattr(h, _OURS, False)]:
        root.removeHandler(handler)
        handler.close()

    if not isinstance(resolved, int):
        root.warning("Unknown LOG_LEVEL %r; logging at INFO", wanted)

    for name in _NOISY:
        logging.getLogger(name).setLevel(logging.WARNING)

    _install(root, logging.StreamHandler())
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        _install(root, RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT))
    except OSError as exc:
        root.warning("File logging disabled, %s not writable (%s: %s)", path, type(exc).__name__, exc)


def _install(root: logging.Logger, handler: logging.Handler) -> None:
    handler.setFormatter(logging.Formatter(FORMAT))
    setattr(handler, _OURS, True)
    root.addHandler(handler)
