"""ECB reference rates: parsed by day, refused when malformed, and cached like the other daily series."""
import pandas as pd
import pytest

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.collectors import ecb
from macro_portfolio_dashboard.portfolio import quotes
from macro_portfolio_dashboard.portfolio.store import PortfolioStore

REPLY = "KEY,FREQ,TIME_PERIOD,OBS_VALUE\nEXR.D.USD.EUR.SP00.A,D,2026-12-14,1.0754\nEXR.D.USD.EUR.SP00.A,D,2026-12-15,1.0733\n"


class Reply:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def test_rates_are_dollars_per_euro_by_day(monkeypatch):
    sent = {}
    monkeypatch.setattr(ecb.requests, "get", lambda *a, **k: sent.update(k) or Reply(REPLY))

    rates = ecb.reference_rates()

    assert rates.to_dict() == {pd.Timestamp("2026-12-14"): 1.0754, pd.Timestamp("2026-12-15"): 1.0733}
    assert sent["headers"]["User-Agent"] == config.USER_AGENT


@pytest.mark.parametrize("text", ["KEY,VALUE\nx,1\n", REPLY.replace("1.0733", "0"), REPLY.replace("1.0733", "7.5")])
def test_a_malformed_reply_is_refused(monkeypatch, text):
    monkeypatch.setattr(ecb.requests, "get", lambda *a, **k: Reply(text))

    with pytest.raises(ValueError):
        ecb.reference_rates()


def test_history_keeps_the_last_good_copy_when_the_ecb_fails(monkeypatch, tmp_path):
    store = PortfolioStore(tmp_path / "p.sqlite3")
    now = pd.Timestamp("2026-12-15T18:00Z")
    monkeypatch.setattr(ecb.requests, "get", lambda *a, **k: Reply(REPLY))
    first, stale = quotes.eurusd_history(store, now=now)

    def down(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(ecb.requests, "get", down)
    again, stale_again = quotes.eurusd_history(store, now=now + pd.Timedelta(days=1))

    assert not stale and stale_again and again.equals(first)
