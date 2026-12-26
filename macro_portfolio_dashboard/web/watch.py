"""The markets the owner follows, the funds the portfolio is compared with, and the currencies to show them in euros.

The bot fetches (it has the internet); the web process only reads what the bot stored in the quote cache.
"""
from __future__ import annotations

from datetime import datetime, timezone
import logging

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

TTL_SEC = 12 * 3600
PERIOD = "10y"


# (Yahoo symbol, name, group, "price" converts to euros and compares rebased; "level" plots as quoted)
CATALOG = [
    ("^GSPC", "S&P 500", "Indices", "price"), ("^NDX", "Nasdaq 100", "Indices", "price"),
    ("RSP", "S&P 500 equal wt", "Indices", "price"), ("^RUT", "Russell 2000", "Indices", "price"),
    ("^STOXX", "STOXX Europe 600", "Indices", "price"), ("^STOXX50E", "Euro Stoxx 50", "Indices", "price"),
    ("^GDAXI", "DAX", "Indices", "price"), ("^FTSE", "FTSE 100", "Indices", "price"),
    ("^N225", "Nikkei 225", "Indices", "price"), ("000300.SS", "CSI 300", "Indices", "price"),
    ("^HSI", "Hang Seng", "Indices", "price"), ("EEM", "Emerging mkts", "Indices", "price"),
    ("XLK", "US tech", "US sectors", "price"), ("SMH", "Semiconductors", "US sectors", "price"),
    ("XLF", "US financials", "US sectors", "price"), ("XLE", "US energy", "US sectors", "price"),
    ("XLV", "US health care", "US sectors", "price"), ("XLI", "US industrials", "US sectors", "price"),
    ("XLY", "US discretionary", "US sectors", "price"), ("XLP", "US staples", "US sectors", "price"),
    ("XLU", "US utilities", "US sectors", "price"), ("XLRE", "US real estate", "US sectors", "price"),
    ("XLB", "US materials", "US sectors", "price"), ("XLC", "US communication", "US sectors", "price"),
    ("GC=F", "Gold", "Commodities", "price"), ("SI=F", "Silver", "Commodities", "price"),
    ("BZ=F", "Brent oil", "Commodities", "price"), ("NG=F", "US natural gas", "Commodities", "price"),
    ("HG=F", "Copper", "Commodities", "price"), ("BTC-USD", "Bitcoin", "Commodities", "price"),
    ("^TNX", "US 10y yield", "Rates and risk", "level"), ("^IRX", "US 3m bill yield", "Rates and risk", "level"),
    ("^TYX", "US 30y yield", "Rates and risk", "level"), ("^VIX", "VIX", "Rates and risk", "level"),
    ("^MOVE", "MOVE", "Rates and risk", "level"), ("DX-Y.NYB", "DXY", "Rates and risk", "level"),
    ("TLT", "US Treasuries 20y+", "Bonds", "price"), ("HYG", "US high yield", "Bonds", "price"),
]
BY_SYMBOL = {symbol: (name, group, kind) for symbol, name, group, kind in CATALOG}
# Currencies shown against the euro (ECB reference rates).
FX = ["USD", "JPY", "GBP", "CHF", "CNY"]

# Euro-listed accumulating funds on Xetra: their closes are a euro investor's total return, no conversion needed.
COMPARISONS = [
    ("SXR8.DE", "S&P 500", "Market"), ("EUNL.DE", "MSCI World", "Market"), ("VWCE.DE", "FTSE All-World", "Market"),
    ("XDEW.DE", "S&P 500 equal weight", "Style"), ("SXRV.DE", "Nasdaq 100", "Style"),
    ("IS3Q.DE", "World quality", "Factor"), ("IS3R.DE", "World momentum", "Factor"), ("IS3S.DE", "World value", "Factor"),
    ("IQQ0.DE", "World minimum volatility", "Factor"), ("IUSN.DE", "World small cap", "Factor"),
    ("ZPRV.DE", "US small cap value", "Factor"),
    ("SXR7.DE", "Eurozone", "Region"), ("VJPA.DE", "Japan", "Region"), ("IS3N.DE", "Emerging markets", "Region"),
    ("4GLD.DE", "Gold", "Other"), ("EUNA.DE", "Global bonds, € hedged", "Other"),
]
# A simple strategy built from two of them: monthly rebalanced back to the weights.
STRATEGIES = {"60/40 world and bonds": {"VWCE.DE": .6, "EUNA.DE": .4}}

# A quote currency's ECB code and the factor to whole units (London quotes pence).
CURRENCY = {"GBp": ("GBP", 100.), "GBX": ("GBP", 100.), "ZAc": ("ZAR", 100.), "ILA": ("ILS", 100.)}


def key(symbol: str) -> str:
    return symbol + ":watch"


def fx_key(currency: str) -> str:
    return "EURUSD:ecb" if currency == "USD" else f"EUR{currency}:ecb"


def wanted(store) -> list[str]:
    """Every Yahoo symbol the dashboard shows: the catalog, the comparison funds and target listings not held yet."""
    return list(dict.fromkeys([*BY_SYMBOL, *(s for s, _, _ in COMPARISONS), *new_targets(store)]))


def new_targets(store) -> list[str]:
    from macro_portfolio_dashboard.portfolio import instruments
    held = {i.symbol for i in instruments.all()}
    return [s for s in (store.targets() if store else {}) if s != instruments.CASH and s not in held]


def listing(store, symbol: str) -> tuple[float | None, str | None]:
    """(last close in whole units, currency) of a cached listing; (None, None) before the bot has fetched it."""
    closes, meta = load(store, symbol)
    if closes is None or not len(closes):
        return None, None
    code, factor = CURRENCY.get(meta.get("currency") or "", (meta.get("currency"), 1.))
    return float(closes.iloc[-1]) / factor, code


def _fetch(symbol: str) -> tuple[pd.Series, dict]:
    import yfinance as yf
    from macro_portfolio_dashboard.portfolio.quotes import YAHOO_TIMEOUT_SEC
    ticker = yf.Ticker(symbol)
    frame = ticker.history(period=PERIOD, interval="1d", auto_adjust=False, timeout=YAHOO_TIMEOUT_SEC)
    if frame is None or frame.empty or "Close" not in frame:
        raise ValueError("no daily history")
    closes = pd.to_numeric(frame.Close, errors="coerce").dropna()
    closes = closes[closes > 0] if BY_SYMBOL.get(symbol, ("", "", "price"))[2] == "price" else closes
    index = pd.to_datetime(closes.index)
    closes.index = pd.DatetimeIndex(index.tz_localize(None) if index.tz is not None else index).normalize()
    closes = closes[~closes.index.duplicated(keep="last")].sort_index()
    if closes.empty:
        raise ValueError("no valid closes")
    meta = getattr(ticker, "history_metadata", None) or {}
    return closes, {"currency": meta.get("currency"), "type": meta.get("instrumentType"),
                    "name": meta.get("longName") or meta.get("shortName")}


def refresh(store, now: datetime | None = None, symbols: list[str] | None = None, fetch=_fetch, ttl: float = TTL_SEC) -> list[str]:
    """Fetch what is older than `ttl` seconds; returns the symbols that failed. Bot side only."""
    now = now or datetime.now(timezone.utc)
    failed = []
    currencies = set()
    for symbol in symbols or wanted(store):
        cached = store.quote(key(symbol))
        if cached and cached.get("currency"):
            currencies.add(cached["currency"])
        if cached and 0 <= (now - pd.Timestamp(cached["retrieved_at"])).total_seconds() < ttl:
            continue
        try:
            closes, meta = fetch(symbol)
        except Exception as exc:
            log.warning("Watch fetch failed for %s (%s)", symbol, type(exc).__name__)
            failed.append(symbol)
            continue
        store.save_quote(key(symbol), {"retrieved_at": now.isoformat(), **meta,
                                       "closes": {d.strftime("%Y-%m-%d"): float(v) for d, v in closes.items()}})
        if meta.get("currency"):
            currencies.add(meta["currency"])
    for currency in ({CURRENCY.get(c, (c, 1.))[0] for c in currencies} | set(FX)) - {"EUR", "USD", None, ""}:
        refresh_fx(store, currency, now)
    return failed


def refresh_fx(store, currency: str, now: datetime) -> None:
    from macro_portfolio_dashboard.collectors.ecb import reference_rates
    cached = store.quote(fx_key(currency))
    if cached and 0 <= (now - pd.Timestamp(cached["retrieved_at"])).total_seconds() < TTL_SEC:
        return
    try:
        rates = reference_rates(currency, start="2015-01-01")
    except Exception as exc:
        log.warning("ECB rate failed for %s (%s)", currency, type(exc).__name__)
        return
    store.save_quote(fx_key(currency), {"retrieved_at": now.isoformat(),
                                        "closes": {d.strftime("%Y-%m-%d"): float(v) for d, v in rates.items()}})


def _series(payload: dict | None) -> pd.Series | None:
    if not payload or not payload.get("closes"):
        return None
    series = pd.Series(payload["closes"], dtype=float)
    series.index = pd.to_datetime(series.index)
    return series.sort_index()


def load(store, symbol: str) -> tuple[pd.Series | None, dict]:
    """(closes as quoted, {name, currency, kind, group, retrieved_at}) from the cache."""
    payload = store.quote(key(symbol)) or {}
    name, group, kind = BY_SYMBOL.get(symbol, (payload.get("name") or symbol, "Funds in €", "price"))
    return _series(payload), {"name": name, "group": group, "kind": kind, "currency": payload.get("currency"),
                              "retrieved_at": payload.get("retrieved_at")}


def fx(store, currency: str) -> pd.Series | None:
    """Units of `currency` per euro by day (ECB), or None."""
    return _series(store.quote(fx_key(currency)))


def in_euros(store, closes: pd.Series, currency: str | None) -> tuple[pd.Series | None, str | None]:
    """(closes in euros, the ECB currency used) — (closes, None) when already euros, (None, code) when no rate."""
    if not currency or currency == "EUR":
        return closes, None
    code, factor = CURRENCY.get(currency, (currency, 1.))
    rates = fx(store, code)
    if rates is None or rates.empty:
        return None, code
    aligned = rates.reindex(closes.index.union(rates.index)).ffill().reindex(closes.index)
    return (closes / factor / aligned).dropna(), code


def comparison_closes(store) -> dict[str, pd.Series]:
    """{name: euro closes} for every comparison fund and strategy available in the cache."""
    result = {}
    loaded = {}
    for symbol, name, _ in COMPARISONS:
        closes, _ = load(store, symbol)
        if closes is not None and len(closes) > 1:
            result[name] = closes
            loaded[symbol] = closes
    for name, weights in STRATEGIES.items():
        if all(s in loaded for s in weights):
            result[name] = rebalanced(loaded, weights)
    return result


def rebalanced(closes: dict[str, pd.Series], weights: dict[str, float]) -> pd.Series:
    """Growth of 1 in `weights`, rebalanced at each month end."""
    frame = pd.concat([closes[s] for s in weights], axis=1, join="inner").dropna()
    frame.columns = list(weights)
    growth = 1 + frame.pct_change().fillna(0.).to_numpy()
    target = np.array([weights[s] for s in frame.columns])
    months = frame.index.month
    holdings, result = target.copy(), np.empty(len(frame))
    for i, row in enumerate(growth):
        holdings = holdings * row
        result[i] = holdings.sum()
        if i and months[i] != months[i - 1]:
            holdings = result[i] * target
    return pd.Series(result, index=frame.index)
