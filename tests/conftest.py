import pytest

from macro_portfolio_dashboard.signals.base import SubSignal
from dataclasses import replace

from macro_portfolio_dashboard.signals.readings import assess


@pytest.fixture(autouse=True)
def no_broker(monkeypatch):
    """A local .env could have a real IBKR token."""
    for name in ("IBKR_FLEX_TOKEN", "IBKR_FLEX_QUERY_ID", "IBKR_FLEX_TOKEN_EXPIRES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FRED_API_KEY", "t" * 32)   # not a real key


@pytest.fixture(autouse=True)
def checklist_log_path(monkeypatch, tmp_path):
    """Keeps tests away from the real log in data/."""
    from macro_portfolio_dashboard.analysis import checklist_log

    from macro_portfolio_dashboard.telegram_bot import app

    path = tmp_path / "checklistlog.jsonl"
    monkeypatch.setattr(checklist_log, "CHECKLIST_LOG", path)
    # the closes would come from Yahoo
    monkeypatch.setattr(app, "_etf_closes", lambda now: {})
    return path


@pytest.fixture
def make_subsignal():
    def _make(name, state="none", detail="", passes=False, score=0.0, advisory=False):
        return SubSignal(name, score, state, detail, passes=passes, advisory=advisory)

    return _make


@pytest.fixture
def make_readings():
    def _make(subsignals, state=None, missing_signals=None):
        result = assess(subsignals, missing_signals or [])
        return result if state is None else replace(result, state=state)

    return _make
