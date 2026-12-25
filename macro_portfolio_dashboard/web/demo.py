"""A public copy of the dashboard over an invented market and account: `python -m macro_portfolio_dashboard.web.demo`.

It runs in a container of its own that mounts nothing and never sees the real account. The market comes from
invented.py; the account is made up here, from monthly deposits spent at its closes.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import logging
import os
from pathlib import Path
import tempfile
import threading
import time

import pandas as pd

from macro_portfolio_dashboard.broker.flex import Position, Statement, Trade
from macro_portfolio_dashboard.collectors import headlines
from macro_portfolio_dashboard.portfolio import goals, instruments, quotes
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.web import account, api as web_api, invented, server

log = logging.getLogger("macro_portfolio_dashboard.web.demo")

CHECK_EVERY = 300

START, OPENING, MONTHLY, FEE = date(2025, 1, 2), 3000., 450., 1.25
TARGETS = {"VUAA": 55, "VWCG": 20, "AVWS": 20, "CASH": 5}
_LISTED = {"LSE": "LSEETF", "XETR": "IBIS2"}   # as IBKR names the exchanges
# What the page asks for when each tab first opens.
VIEWS = (("home", {}), ("markets", {}), ("portfolio", {"range": "MAX"}), ("goals", {}))
CALCULATORS = ("calc/buy", "calc/sell")
MAX_REPLIES = 256


def _money(value: float, digits: int = 2) -> Decimal:
    return Decimal(str(round(value, digits)))


def statement(closes: dict[str, pd.Series], eurusd: pd.Series, now: datetime) -> Statement:
    """An account opened on START that gets MONTHLY and puts it in whole shares of whatever is furthest under target."""
    funds = {i.symbol: i for i in instruments.DEFAULTS}
    prices = pd.concat({s: closes[s] for s in funds}, axis=1).sort_index().ffill().dropna()
    prices = prices[prices.index >= pd.Timestamp(START)]
    dollars = eurusd.reindex(prices.index.union(eurusd.index)).ffill().reindex(prices.index).bfill()
    rate = {s: 1 / dollars if i.currency == "USD" else pd.Series(1., index=prices.index) for s, i in funds.items()}
    euros = pd.concat({s: prices[s] * rate[s] for s in funds}, axis=1)
    held, cost = dict.fromkeys(funds, 0), dict.fromkeys(funds, 0.)
    cash, month = 0., None
    first = prices.index[0].date()
    trades, deposits, nav = [], [], [(first - timedelta(days=1), Decimal(0), Decimal(0))]
    for day in prices.index:
        price = euros.loc[day]
        if (day.year, day.month) != month:
            amount = OPENING if month is None else MONTHLY
            month, cash = (day.year, day.month), cash + amount
            deposits.append((day.date(), _money(amount)))
            for _ in funds:
                total = cash + sum(held[s] * price[s] for s in funds)
                short = {s: total * TARGETS[s] / 100 - held[s] * price[s] for s in funds}
                symbol = max(short, key=short.get)
                spend = min(short[symbol], cash - total * TARGETS["CASH"] / 100 - FEE)
                shares = int(spend // price[symbol])
                if shares < 1:
                    break
                quoted, fx = float(prices.loc[day, symbol]), float(rate[symbol].loc[day])
                held[symbol] += shares
                cost[symbol] += shares * quoted + FEE / fx
                cash -= shares * price[symbol] + FEE
                trades.append(Trade(f"demo-{len(trades)}", symbol, funds[symbol].currency, _LISTED[funds[symbol].exchange], day.date(),
                                    Decimal(shares), _money(quoted, 4), _money(FEE), "EUR", _money(fx, 6)))
        nav.append((day.date(), _money(cash), _money(cash + sum(held[s] * price[s] for s in funds))))
    last = prices.index[-1]
    positions = tuple(Position(s, i.name, i.currency, _LISTED[i.exchange], "", "", Decimal(held[s]), _money(prices.loc[last, s], 4),
                               _money(held[s] * prices.loc[last, s]), _money(cost[s]), last.date(), _money(float(rate[s].loc[last]), 6))
                      for s, i in funds.items())
    return Statement("EUR", first - timedelta(days=1), last.date(), now, positions, tuple(trades), {"EUR": _money(cash)}, tuple(nav), tuple(deposits))


def fill(store: PortfolioStore, now: datetime) -> None:
    for key, payload in invented.quote_cache(now).items():
        store.save_quote(key, payload)
    closes, _ = quotes.daily_closes(store, now=now, refresh=False)
    eurusd, _ = quotes.eurusd_history(store, now=now, refresh=False)
    store.save_statement(statement(closes, eurusd, now), now)
    store.set_targets(TARGETS)
    year = now.year + 1
    store.save_goal(goals.parse(f"Trip 1500 summer {year}", now.date()))
    store.save_goal(goals.parse(f"Car 6000 {year + 1}-06", now.date()))


def _key(name: str, params: dict) -> tuple:
    return (name, *sorted(params.items()))


class Demo:
    """The dashboard's API over the invented day: calculators answer, nothing can be saved."""

    def __init__(self):
        self._loaded, self._api, self._folder = None, None, None
        self._replies: dict = {}
        self._lock = threading.Lock()

    def reload(self, now: datetime | None = None) -> bool:
        """Move on to the next day, if it has begun."""
        now = now or datetime.now(timezone.utc)
        day = invented.through(now)
        if day == self._loaded:
            return False
        invented.write_files(now)
        folder = tempfile.TemporaryDirectory(prefix="demo-", ignore_cleanup_errors=True)
        store = PortfolioStore(Path(folder.name) / "portfolio.sqlite3")
        fill(store, now)
        ready = web_api.Api(lambda: store, account.read, headlines=headlines.between, checklist=account.checklist, fed=account.fed)
        # worked out before anyone asks: together they take many seconds on the server's share of a processor
        replies = {_key(*view): ready.get(*view) for view in VIEWS}
        with self._lock:
            # the folder before goes once nothing refers to it
            self._api, self._folder, self._loaded, self._replies = ready, folder, day, replies
        return True

    def get(self, name: str, params: dict):
        api = self._api
        if api is None:
            raise RuntimeError("the demo is still starting")
        key = _key(name, params)
        with self._lock:
            if key in self._replies:
                return self._replies[key]
        reply = api.get(name, params)
        with self._lock:
            if len(self._replies) >= MAX_REPLIES:
                self._replies.clear()
            if api is self._api:
                self._replies[key] = reply
        return reply

    def post(self, name: str, body: dict):
        if name not in CALCULATORS:
            raise ValueError("Nothing is saved in the demo")
        if self._api is None:
            raise RuntimeError("the demo is still starting")
        return self._api.post(name, body)

    def watch(self) -> None:
        while True:
            try:
                if self.reload():
                    log.info("Demo moved on to %s", self._loaded)
            except Exception:
                log.exception("Demo reload failed")
            time.sleep(CHECK_EVERY)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    demo = Demo()
    threading.Thread(target=demo.watch, name="demo-reload", daemon=True).start()
    server.serve(demo, server.Settings(b"", 0, public=True), "0.0.0.0", int(os.environ.get("DASHBOARD_PORT", "8080")))


if __name__ == "__main__":
    main()
