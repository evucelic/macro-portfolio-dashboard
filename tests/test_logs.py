"""Logging: the handlers it installs, where they write, the level they honour, and the credentials that never reach them."""

import logging
import sys
import threading
from datetime import datetime, timezone

import pytest

from macro_portfolio_dashboard import logs
from macro_portfolio_dashboard.logs import public_env, redact, redact_strings
from macro_portfolio_dashboard.schedule.journal import RefreshJournal


@pytest.fixture(autouse=True)
def restore_root_logger():
    """configure() mutates loggers that outlive any one test."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    noisy = {name: logging.getLogger(name).level for name in logs._NOISY}
    hooks = sys.excepthook, threading.excepthook
    yield
    root.handlers = handlers
    root.setLevel(level)
    for name, restored in noisy.items():
        logging.getLogger(name).setLevel(restored)
    sys.excepthook, threading.excepthook = hooks
    logging.captureWarnings(False)


def _ours(root=None):
    root = root or logging.getLogger()
    return [h for h in root.handlers if getattr(h, logs._OURS, False)]


def test_configure_installs_a_stream_and_a_file_handler(tmp_path):
    logs.configure(tmp_path / "macro-portfolio-dashboard.log")

    assert len(_ours()) == 2


def test_configure_is_idempotent(tmp_path):
    """__main__.py calls it once, but a re-import or a second entrypoint must not double every line."""
    logs.configure(tmp_path / "macro-portfolio-dashboard.log")
    logs.configure(tmp_path / "macro-portfolio-dashboard.log")

    assert len(_ours()) == 2


def test_configure_writes_records_to_the_configured_path(tmp_path):
    path = tmp_path / "macro-portfolio-dashboard.log"
    logs.configure(path)

    logging.getLogger("macro_portfolio_dashboard.collectors.fed_rate").info("FedWatch cache updated")

    written = path.read_text()
    assert "FedWatch cache updated" in written
    assert "macro_portfolio_dashboard.collectors.fed_rate" in written
    assert "INFO" in written


def test_configure_honours_the_log_level_env_var(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    logs.configure(tmp_path / "macro-portfolio-dashboard.log")

    assert logging.getLogger().level == logging.DEBUG


def test_configure_defaults_to_info(tmp_path, monkeypatch):
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    logs.configure(tmp_path / "macro-portfolio-dashboard.log")

    assert logging.getLogger().level == logging.INFO


def test_configure_quiets_the_noisy_libraries_even_at_debug(tmp_path, monkeypatch):
    """LOG_LEVEL=DEBUG is for our own retry chatter, not a line per socket from urllib3."""
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    logs.configure(tmp_path / "macro-portfolio-dashboard.log")

    assert logging.getLogger("urllib3").level == logging.WARNING


def test_configure_keeps_logging_to_stderr_when_the_file_cannot_be_opened(tmp_path):
    unwritable = tmp_path / "file.txt"
    unwritable.write_text("not a directory")

    logs.configure(unwritable / "macro-portfolio-dashboard.log")

    assert len(_ours()) == 1


def test_log_lines_tracebacks_and_uncaught_thread_errors_are_redacted(tmp_path, monkeypatch):
    token = "123456789:AAFakeTelegramTokenForTestsOnly_abcdefg"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    path = tmp_path / "macro-portfolio-dashboard.log"
    logs.configure(path)
    log = logging.getLogger("macro_portfolio_dashboard.test")
    log.warning("GET https://api.telegram.org/bot%s/getUpdates failed", token)
    try:
        raise ValueError(f"bad url https://api.telegram.org/bot{token}/sendMessage")
    except ValueError:
        log.exception("send failed")
    worker = threading.Thread(target=lambda: (_ for _ in ()).throw(RuntimeError(f"boom {token}")), name="poller")
    worker.start()
    worker.join()
    for handler in _ours():
        handler.flush()
    text = path.read_text()
    assert "send failed" in text and "Uncaught exception in thread poller" in text
    assert token not in text and text.count("[redacted]") >= 3


TOKEN = "123456789:AAFakeTelegramTokenForTestsOnly_abcdefg"
FLEX = "987654321098765432109876"
FRED = "abcdef0123456789abcdef0123456789"
NOW = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)


def _secrets(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("IBKR_FLEX_TOKEN", FLEX)
    monkeypatch.setenv("FRED_API_KEY", FRED)


def test_tokens_are_redacted_as_written_and_as_encoded_in_a_url(monkeypatch):
    _secrets(monkeypatch)
    assert FLEX not in redact(f"HTTPError: 500 for url: https://host/FlexWebService/SendRequest?t={FLEX}&q=1&v=3")
    assert redact(f"https://api.telegram.org/bot{TOKEN}/sendMessage") == "https://api.telegram.org/bot[redacted]/sendMessage"
    assert redact(TOKEN.replace(":", "%3A")) == "[redacted]"
    assert FRED not in redact(f"Max retries exceeded with url: /fred/series/observations?series_id=BAA10Y&api_key={FRED}")
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "")
    assert redact("nothing set") == "nothing set"  # an empty variable blanks nothing


def test_every_string_in_an_outgoing_payload_is_redacted(monkeypatch):
    _secrets(monkeypatch)
    payload = {"text": f"⚠️ failed: ?t={FLEX}", "media": {"caption": TOKEN},
               "reply_markup": {"inline_keyboard": [[{"text": FLEX}]]}, "chat_id": 42}
    clean = redact_strings(payload)
    assert FLEX not in str(clean) and TOKEN not in str(clean) and clean["chat_id"] == 42
    assert payload["text"].endswith(FLEX)  # the caller's payload is left as it was


def test_journal_errors_are_stored_redacted(monkeypatch, tmp_path):
    _secrets(monkeypatch)
    path = tmp_path / "journal.json"
    RefreshJournal(path).record("ibkr", ok=False, error=f"HTTPError for ?t={FLEX}", now=NOW)
    assert FLEX not in path.read_text()
    assert RefreshJournal(path).statuses()[0].error == "HTTPError for ?t=[redacted]"


def test_the_browser_gets_no_credentials(monkeypatch):
    _secrets(monkeypatch)
    env = public_env()
    assert not {"TELEGRAM_BOT_TOKEN", "IBKR_FLEX_TOKEN", "FRED_API_KEY"} & env.keys() and "PATH" in env
