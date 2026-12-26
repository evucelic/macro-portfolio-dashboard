"""A stored IBKR statement and the account built from it, shared by the portfolio and web tests."""
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from macro_portfolio_dashboard.collectors import ibkr
from macro_portfolio_dashboard.portfolio import account as acct, plan

STATEMENT = ibkr.parse((Path(__file__).parent / "fixtures" / "flex_statement.xml").read_bytes())


def make_account(store):
    days = pd.bdate_range("2025-06-01", "2026-11-17")
    wave = np.sin(np.arange(len(days)) / 9.)
    closes = {"VUAA": pd.Series(110 + 8 * wave + np.arange(len(days)) * .03, index=days),
              "VWCG": pd.Series(41 + wave, index=days), "AVWS": pd.Series(25 + .7 * np.cos(np.arange(len(days)) / 5.), index=days)}
    quotes = [{"symbol": s, "price": float(c.iloc[-1])} for s, c in closes.items()]
    return acct.Account(
        positions=store.positions(), holdings=store.holdings(), cash=store.cash(), nav=store.nav(), deposits=store.deposits(),
        trades=store.trades(), meta=store.account(), targets=store.targets(), prices=plan.prices(quotes, store.positions()),
        quotes=quotes, eurusd=1.10, closes=closes, eurusd_history=pd.Series(1.10, index=days),
        benchmarks={"S&P 500": pd.Series(np.linspace(500, 600, len(days)), index=days),
                    "All-World": pd.Series(np.linspace(100, 115, len(days)), index=days)},
        history_complete=store.history_complete(), today=date(2026, 11, 18))
