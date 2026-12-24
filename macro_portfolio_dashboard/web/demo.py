"""A public copy of the dashboard over an invented account: `python -m macro_portfolio_dashboard.web.demo`.

It runs in a container of its own that never sees the real account. The bot exports market data to public/, by
the fixed lists below, and that folder is all the container mounts. The account is made up here, from monthly
deposits spent at the exported closes.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import time

import pandas as pd

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.broker.flex import Position, Statement, Trade
from macro_portfolio_dashboard.collectors import headlines
from macro_portfolio_dashboard.portfolio import goals, instruments, quotes
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.web import account, api as web_api, server, watch

log = logging.getLogger("macro_portfolio_dashboard.web.demo")

PUBLIC = config.ROOT / "public"
QUOTES = "quotes.json"
FILES = (config.VIX_CSV, config.VIX_HISTORY_CSV, config.FEDWATCH_CSV, config.FEDWATCH_HISTORY_CSV, config.MARGIN_DEBT_CSV,
         config.SECTORS_CSV, config.SECTOR_COMPANIES_CSV, config.MARKET_DAILY_CSV, config.CREDIT_CSV, config.YIELD_CURVE_CSV)
EXPORT_EVERY = 3600
CHECK_EVERY = 300
RETRY_EVERY = 15   # before the first export

START, OPENING, MONTHLY, FEE = date(2025, 1, 2), 3000., 450., 1.25
TARGETS = {"VUAA": 55, "VWCG": 20, "AVWS": 20, "CASH": 5}
_LISTED = {"LSE": "LSEETF", "XETR": "IBIS2"}   # as IBKR names the exchanges
# What the page asks for when each tab first opens.
VIEWS = (("home", {}), ("markets", {}), ("portfolio", {"range": "MAX"}), ("goals", {}))
CALCULATORS = ("calc/buy", "calc/sell")
MAX_REPLIES = 256


# bot side

def _keys() -> list[str]:
    """The quote cache's public series: never a listing only the owner's account or target mix names."""
    funds = [key for i in instruments.DEFAULTS for key in (i.symbol, i.symbol + ":daily")]
    watched = [watch.key(s) for s in (*watch.BY_SYMBOL, *(s for s, _, _ in watch.COMPARISONS))]
    rates = [watch.fx_key(c) for c in watch.FX]
    return list(dict.fromkeys([*funds, *watched, *rates, "EURUSD:fx", *(s + ":bench" for s in quotes.BENCHMARKS.values())]))


def _replace(path: Path, write) -> None:
    temp = path.with_name(path.name + ".tmp")
    write(temp)
    os.replace(temp, path)


def _copy_headlines(target: Path) -> None:
    target.unlink(missing_ok=True)
    source, copy = sqlite3.connect(headlines.DB, timeout=10), sqlite3.connect(target)
    try:
        source.backup(copy)
    finally:
        source.close(), copy.close()


def export(store, folder: Path = PUBLIC, now: float | None = None) -> bool:
    """Refresh the demo's market data once an hour; the quotes go last, as the demo reloads on them."""
    now = time.time() if now is None else now
    done = folder / QUOTES
    if done.exists() and now - done.stat().st_mtime < EXPORT_EVERY:
        return False
    folder.mkdir(parents=True, exist_ok=True)
    for path in FILES:
        if path.exists():
            _replace(folder / path.name, lambda temp, path=path: shutil.copyfile(path, temp))
    if headlines.DB.exists():
        _replace(folder / headlines.DB.name, _copy_headlines)
    found = {key: payload for key in _keys() if (payload := store.quote(key))}
    _replace(done, lambda temp: temp.write_text(json.dumps(found, allow_nan=False)))
    return True


# demo side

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


def fill(store: PortfolioStore, cached: dict, now: datetime) -> None:
    for key, payload in cached.items():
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
    """The dashboard's API over the latest export: calculators answer, nothing can be saved."""

    def __init__(self, public: Path = PUBLIC):
        self._public, self._loaded, self._api, self._folder = public, None, None, None
        self._replies: dict = {}
        self._lock = threading.Lock()

    def reload(self) -> bool:
        """Take in a newer export, if there is one."""
        try:
            stamp = (self._public / QUOTES).stat().st_mtime_ns
        except FileNotFoundError:
            return False
        if stamp == self._loaded:
            return False
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        for path in (*FILES, headlines.DB):
            if (self._public / path.name).exists():
                _replace(path, lambda temp, path=path: shutil.copyfile(self._public / path.name, temp))
        folder = tempfile.TemporaryDirectory(prefix="demo-", ignore_cleanup_errors=True)
        store = PortfolioStore(Path(folder.name) / "portfolio.sqlite3")
        fill(store, json.loads((self._public / QUOTES).read_text()), datetime.now(timezone.utc))
        ready = web_api.Api(lambda: store, account.read, headlines=headlines.between, checklist=account.checklist, fed=account.fed)
        # worked out before anyone asks: together they take many seconds on the server's share of a processor
        replies = {_key(*view): ready.get(*view) for view in VIEWS}
        with self._lock:
            # the folder before goes once nothing refers to it
            self._api, self._folder, self._loaded, self._replies = ready, folder, stamp, replies
        return True

    def get(self, name: str, params: dict):
        api = self._api
        if api is None:
            raise RuntimeError("no market data exported yet")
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
            raise RuntimeError("no market data exported yet")
        return self._api.post(name, body)

    def watch(self) -> None:
        while True:
            try:
                if self.reload():
                    log.info("Demo loaded the latest export")
            except Exception:
                log.exception("Demo reload failed")
            time.sleep(CHECK_EVERY if self._api else RETRY_EVERY)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    demo = Demo()
    threading.Thread(target=demo.watch, name="demo-reload", daemon=True).start()
    server.serve(demo, server.Settings(b"", 0, public=True), "0.0.0.0", int(os.environ.get("DASHBOARD_PORT", "8080")))


if __name__ == "__main__":
    main()
