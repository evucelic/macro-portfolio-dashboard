"""The web process's account read: cached data only, new target listings priced from the bot's watch cache."""
from datetime import datetime, timezone

import pandas as pd
import pytest

from macro_portfolio_dashboard.portfolio import instruments, plan
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.web import account as web_account, watch
from tests.accounts import STATEMENT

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
