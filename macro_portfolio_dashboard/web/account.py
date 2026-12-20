"""The account as the web process sees it: the bot's last IBKR statement and cached prices, never a fetch.

The bot refreshes the caches on its own schedule and leaves its notes (failed reads, token expiry) in STATUS.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os

import pandas as pd

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.portfolio import account as acct, plan, quotes
from macro_portfolio_dashboard.web import watch

STATUS = config.DATA_DIR / "web" / "status.json"
STALE_AFTER_SEC = 2 * 86400


def write_status(notes: list[str], now: datetime | None = None) -> None:
    """Bot side: what its last account read had to say."""
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    temp = STATUS.with_suffix(".tmp")
    temp.write_text(json.dumps({"at": (now or datetime.now(timezone.utc)).isoformat(), "notes": notes}))
    os.replace(temp, STATUS)


def status() -> dict:
    try:
        return json.loads(STATUS.read_text())
    except (OSError, ValueError):
        return {}


def read(store, now: datetime | None = None) -> acct.Account:
    now = now or datetime.now(timezone.utc)
    listed = quotes.all_quotes(store, now=now, refresh=False)
    eurusd, _, _ = quotes.eurusd(store, now=now, refresh=False)
    closes, _ = quotes.daily_closes(store, now=now, refresh=False)
    history, _ = quotes.eurusd_history(store, now=now, refresh=False)
    benchmarks, _ = quotes.benchmarks(store, now=now, refresh=False)
    positions = store.positions()
    notes = list(status().get("notes") or [])
    old = []
    for symbol in closes:
        cached = store.quote(symbol + ":daily")
        if cached and (now - pd.Timestamp(cached["retrieved_at"])).total_seconds() > STALE_AFTER_SEC:
            old.append(symbol)
    if old:
        notes.append("prices not refreshed for two days: " + ", ".join(old))
    prices, currencies = plan.prices(listed, positions), {}
    for symbol in watch.new_targets(store):
        price, currency = watch.listing(store, symbol)
        if price is not None:
            prices[symbol], currencies[symbol] = price, currency
    return acct.Account(
        positions=positions, holdings=store.holdings(), cash=store.cash(), nav=store.nav(), deposits=store.deposits(),
        trades=store.trades(), meta=store.account(), targets=store.targets(), prices=prices,
        quotes=listed, eurusd=eurusd, closes=closes, eurusd_history=history, benchmarks=benchmarks,
        history_complete=store.history_complete(), today=now.date(), notes=notes, currencies=currencies)


def fed() -> tuple[pd.DataFrame | None, bool]:
    """The latest FedWatch snapshot and whether it is past the bot's own freshness limit."""
    from macro_portfolio_dashboard.collectors import fed_rate
    try:
        return fed_rate.latest_fedwatch(), False
    except (OSError, ValueError, TypeError):
        try:
            return pd.read_csv(config.FEDWATCH_CSV, parse_dates=["meeting_date"]), True
        except (OSError, ValueError):
            return None, True


def checklist():
    """The five conditions from cached readings only."""
    from macro_portfolio_dashboard.signals import readings
    return readings._compute_signal(None, allow_refresh=False)
