"""The account as one read: the IBKR statement, cached prices and the history the dashboard draws from."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from macro_portfolio_dashboard.portfolio import instruments, performance, plan

_RECONCILE_TOLERANCE = 0.005  # holdings plus cash may differ from IBKR's total by rounding, not more


@dataclass
class Account:
    positions: dict
    holdings: dict
    cash: dict
    nav: list
    deposits: list
    trades: list
    meta: dict
    targets: dict
    prices: dict
    quotes: list
    eurusd: float | None
    closes: dict = field(default_factory=dict)          # {symbol: daily closes in the listing currency}
    eurusd_history: pd.Series | None = None
    benchmarks: dict = field(default_factory=dict)      # {name: daily closes in euros}
    history_complete: bool = True
    today: date = field(default_factory=date.today)
    notes: list = field(default_factory=list)
    currencies: dict = field(default_factory=dict)      # {target listing not held yet: its quote currency}


@dataclass
class History:
    value: pd.Series                # account value per day, base currency
    paid: pd.Series                 # deposits less withdrawals to date
    benchmarks: dict                # {name: closes in euros}


def base_cash(account: Account) -> float:
    return sum(plan.to_euros(float(amount), currency, account.eurusd) or 0 for currency, amount in account.cash.items())


def reconcile(account: Account) -> str | None:
    """Holdings plus cash against IBKR's total for the statement's last day; a message when they differ."""
    if not account.nav or not account.positions:
        return None
    day, _, total = account.nav[-1]
    if str(day) != account.meta.get("statement_to"):
        return None
    held = 0.
    for position in account.positions.values():
        rate = float(position["fx_rate"]) if position.get("fx_rate") else plan.to_euros(1., position["currency"], account.eurusd)
        if rate is None:
            return None
        held += float(position["value"]) * rate
    ours = held + base_cash(account)
    if total and abs(ours / total - 1) > _RECONCILE_TOLERANCE:
        return f"holdings plus cash €{ours:,.0f} differ from IBKR's total €{total:,.0f}"
    return None


def euro_closes(account: Account) -> dict:
    result = {}
    for symbol, series in account.closes.items():
        currency = account.holdings.get(symbol, {}).get("currency") or next((i.currency for i in instruments.all() if i.symbol == symbol), None)
        converted = performance.in_euros(series, currency, account.eurusd_history) if currency else None
        if converted is not None:
            result[symbol] = converted
    return result


def history(account: Account) -> History | None:
    # IBKR reports zeros before the first deposit; the last one lets that deposit start from €0.
    funded = next((i for i, (_, _, total) in enumerate(account.nav) if total > 0.01), len(account.nav))
    nav = account.nav[max(funded - 1, 0):]
    if len(nav) < 2:
        return None
    value = pd.Series([total for _, _, total in nav], index=pd.to_datetime([day for day, _, _ in nav]), dtype=float)
    return History(value, performance.flows(account.deposits, value.index).cumsum(), dict(account.benchmarks))


def history_from(account: Account) -> date | None:
    """Oldest day of IBKR history: the backfill's record, else the first daily value."""
    if account.meta.get("history_from"):
        return date.fromisoformat(account.meta["history_from"])
    return account.nav[0][0] if account.nav else None
