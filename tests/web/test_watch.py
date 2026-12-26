"""The bot fetches what the dashboard shows, in euros at ECB rates; the web process prices new target listings from that cache."""

from datetime import datetime, timezone

import pandas as pd
import pytest

from macro_portfolio_dashboard.portfolio import instruments, plan
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.web import account as web_account, watch
from tests.accounts import STATEMENT


def test_refresh_fetches_stale_symbols_and_their_currency(tmp_path, monkeypatch):
    store = PortfolioStore(tmp_path / "p.sqlite3")
    days = pd.bdate_range("2026-01-01", periods=5)
    fetched, rates = [], []
    monkeypatch.setattr(watch, "refresh_fx", lambda s, code, now: rates.append(code))

    def fake(symbol):
        fetched.append(symbol)
        if symbol == "BAD":
            raise ValueError("no data")
        return pd.Series([1., 2, 3, 4, 5], index=days), {"currency": "GBp", "name": symbol}
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    assert watch.refresh(store, now, ["VOD.L", "BAD"], fetch=fake) == ["BAD"]
    assert watch.refresh(store, now, ["VOD.L"], fetch=fake) == [] and fetched == ["VOD.L", "BAD"]
    assert rates.count("GBP") == 2 and set(rates) == {"GBP", *watch.FX} - {"USD"}


def test_pence_convert_to_euros_at_the_ecb_rate():
    days = pd.bdate_range("2026-01-01", periods=3)

    class Store:
        def quote(self, key):
            return {"closes": {d.strftime("%Y-%m-%d"): .8 for d in days}} if key == "EURGBP:ecb" else None
    euros, code = watch.in_euros(Store(), pd.Series([800., 880, 960], index=days), "GBp")
    assert code == "GBP" and list(euros) == pytest.approx([10, 11, 12])
    assert watch.in_euros(Store(), pd.Series([1.], index=days[:1]), "CHF") == (None, "CHF")


def test_a_rebalanced_mix_returns_to_its_weights_each_month():
    days = pd.bdate_range("2026-01-01", "2026-03-31")
    up, flat = pd.Series(range(1, len(days) + 1), index=days, dtype=float), pd.Series(1., index=days)
    mixed = watch.rebalanced({"A": up, "B": flat}, {"A": .5, "B": .5})
    assert mixed.iloc[0] == pytest.approx(1) and 1 < mixed.iloc[-1] < up.iloc[-1] / up.iloc[0]


NOW = datetime(2026, 11, 18, 7, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    s = PortfolioStore(tmp_path / "portfolio.sqlite3")
    s.save_statement(STATEMENT, NOW)
    yield s
    instruments.set_current(None)


def test_a_target_listing_not_held_is_fetched_by_the_bot_then_priced_and_bought_in_whole_shares(store):
    store.set_targets({"VUAA": 40, "VWCG": 20, "AVWS": 20, "VWCE.DE": 20})
    assert "VWCE.DE" in watch.wanted(store)
    days = pd.bdate_range("2026-01-02", "2026-11-17")
    store.save_quote(watch.key("VWCE.DE"), {"retrieved_at": NOW.isoformat(), "currency": "EUR",
                                            "closes": {d.strftime("%Y-%m-%d"): 140. for d in days}})

    account = web_account.read(store, now=NOW)
    result = plan.purchase_plan(3000, account.holdings, account.prices, 1.1, account.targets, currencies=account.currencies)

    assert account.prices["VWCE.DE"] == 140. and account.currencies == {"VWCE.DE": "EUR"}
    bought = {o["symbol"]: o["quantity"] for o in result["chosen"]["orders"]}
    assert bought.get("VWCE.DE", 0) >= 1
