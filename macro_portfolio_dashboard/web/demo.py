"""The dashboard over an invented market and account, as plain files: `python -m macro_portfolio_dashboard.web.demo FOLDER`.

Every reply the page can ask for is worked out here and written next to it, so the demo needs no server. The market
comes from invented.py; the account is made up here, from monthly deposits spent at its closes.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import shutil
import sys

import pandas as pd

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.collectors import headlines
from macro_portfolio_dashboard.collectors.ibkr import Position, Statement, Trade
from macro_portfolio_dashboard.portfolio import goals, instruments, quotes
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.web import account, api as web_api, invented, server

START, OPENING, MONTHLY, FEE = date(2025, 1, 2), 3000., 450., 1.25
TARGETS = {"VUAA": 55, "VWCG": 20, "AVWS": 20, "CASH": 5}
_LISTED = {"LSE": "LSEETF", "XETR": "IBIS2"}   # as IBKR names the exchanges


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


def replies(api: web_api.Api) -> Iterator[tuple[str, dict]]:
    """Every request the page can make, with its reply."""
    markets = api.get("markets", {})
    yield "home", api.get("home", {})
    yield "markets", markets
    yield "goals", api.get("goals", {})
    for span in web_api.RANGES:
        yield f"portfolio?range={span}", api.get("portfolio", {"range": span})
    charts = [row["id"] for group in markets["returns"] for row in group["rows"]] + [row["id"] for row in markets["fx"]]
    for chart in charts + ["r:" + reading["id"] for reading in markets["readings"]]:
        for span in web_api.RANGES:
            yield f"series?id={chart}&range={span}", api.get("series", {"id": chart, "range": span})


def file_name(request: str) -> str:
    """The same name that app.js makes from a request in the demo."""
    return re.sub(r"[^\w.-]", "_", request, flags=re.ASCII) + ".json"


def page() -> str:
    """The page marked as the demo, without Telegram's script, which only a launch from Telegram needs."""
    lines = (server.STATIC / "index.html").read_text().splitlines(keepends=True)
    return "".join(line for line in lines if "telegram-web-app.js" not in line).replace("<html ", "<html data-demo ", 1)


def build(folder: Path, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if any(config.DATA_DIR.iterdir()):
        raise SystemExit(f"{config.DATA_DIR} is not empty, and the invented files would replace what the bot stored there")
    invented.write_files(now)
    store = PortfolioStore(config.DATA_DIR / "portfolio.sqlite3")
    fill(store, now)
    api = web_api.Api(lambda: store, account.read, headlines=headlines.between, checklist=account.checklist, fed=account.fed)
    shutil.copytree(server.STATIC, folder / "static", ignore=shutil.ignore_patterns("index.html"))
    (folder / "index.html").write_text(page())
    (folder / "api").mkdir()
    for request, reply in replies(api):
        (folder / "api" / file_name(request)).write_text(json.dumps(reply, allow_nan=False, separators=(",", ":"), default=str))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
