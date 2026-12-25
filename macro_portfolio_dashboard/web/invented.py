"""A made-up market for the public demo: the sources' own numbers may not be republished.

One market drives everything. Its volatility comes in clusters, and each series follows it by a beta plus moves of
its own. The seeds are fixed, so a day once drawn never changes and the next day only adds to it. Indices start at 100 and
funds at 10.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import json
import math
import zlib

import numpy as np
import pandas as pd
import pandas_market_calendars as mcal

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.collectors import fed_rate, headlines
from macro_portfolio_dashboard.portfolio import instruments, quotes
from macro_portfolio_dashboard.web import watch

START = date(2008, 1, 2)
YEAR = 252
DAILY_VOL = .0115
DRIFT = .08

# beta to the market, yearly volatility of its own
GROUPS = {"Indices": (1., .05), "US sectors": (1., .09), "Commodities": (.25, .17), "Bonds": (-.1, .06),
          "Market": (.95, .03), "Style": (1., .05), "Factor": (.95, .05), "Region": (.9, .08), "Other": (.1, .05)}
OWN = {"^GSPC": (1., 0.), "BTC-USD": (1.2, .5), "NG=F": (.1, .45), "HYG": (.35, .04), "EUNA.DE": (0., .04)}
# listings of the same thing: a euro listing of a dollar index moves with the euro too
SAME = {"VUAA": "^GSPC", "SPY": "^GSPC", "SXR8.DE": "^GSPC", "^IXIC": "^NDX", "SXRV.DE": "^NDX", "XDEW.DE": "RSP",
        "VWCG": "^STOXX", "AVWS": "IUSN.DE", "IS3N.DE": "EEM", "4GLD.DE": "GC=F"}
CURRENCY = {"^STOXX": "EUR", "^STOXX50E": "EUR", "^GDAXI": "EUR", "^FTSE": "GBP", "^N225": "JPY", "000300.SS": "CNY",
            "^HSI": "HKD", "VWCG": "EUR", "AVWS": "EUR"}
# around, pull back a day, step a day
LEVELS = {"^TNX": (3.6, .002, .045), "^IRX": (2.9, .0015, .03), "EURUSD": (1.12, .002, .005), "EURJPY": (145., .002, .8),
          "EURGBP": (.86, .003, .003), "EURCHF": (1.02, .003, .003), "EURCNY": (7.7, .003, .03), "DX-Y.NYB": (100., .003, .4)}
INDUSTRIES = ["Semiconductors", "Software", "Banks", "Drug makers", "Internet retail", "Consumer electronics", "Oil and gas",
              "Insurance", "Car makers", "Aerospace", "Household goods", "Utilities"]
COMPANIES = 8
MEETING_EVERY = 42
HORIZONS = {"nearest": 0, "six_month": 183, "one_year": 365}
NEWS_DAYS = 3 * 365
NEWS = ["oil slips as supply grows", "Chinese exports beat forecasts", "ECB holds rates and waits for more data", "crude climbs after a refinery outage",
        "Bank of Japan keeps policy unchanged", "Chinese factory growth slows", "oil steady before a producers' meeting"]


def through(now: datetime) -> date:
    """The day the data runs to: the VIX is expected from 3:00 in Chicago, before any exchange's daily close."""
    return (pd.Timestamp(now).tz_convert("America/Chicago") - pd.Timedelta(hours=3)).date()


def _draws(name: str, days: int) -> np.ndarray:
    return np.random.default_rng(zlib.crc32(name.encode())).standard_normal(days)


@lru_cache(maxsize=2)
def _market(last: date) -> pd.DataFrame:
    """The market's daily log return, the variance expected before it and the one expected after it, on every weekday."""
    days = pd.bdate_range(START, last)
    usual = variance = DAILY_VOL ** 2
    rows = []
    for draw in _draws("market", len(days)):
        move = DRIFT / YEAR + math.sqrt(variance) * draw
        # a fall raises tomorrow's volatility more than a rise does
        ahead = .03 * usual + .87 * variance + (.16 if draw < 0 else .03) * min(move ** 2, 25 * usual)
        rows.append((move, variance, ahead))
        variance = ahead
    return pd.DataFrame(rows, days, ["move", "variance", "ahead"])


@lru_cache(maxsize=2)
def _sessions(calendar: str, last: date) -> pd.DatetimeIndex:
    return mcal.get_calendar(calendar).valid_days(START, last).tz_localize(None)


def _wander(name: str, last: date) -> pd.Series:
    around, pull, step = LEVELS[name]
    days, value, values = _market(last).index, around, []
    for draw in _draws(name, len(days)):
        value = max(value + pull * (around - value) + step * draw, around / 10)
        values.append(value)
    return pd.Series(values, days)


def vix(last: date) -> pd.Series:
    market = _market(last)
    return (100 * np.sqrt(YEAR * market.ahead) * np.exp(.03 * _draws("vix", len(market))) + 1).round(2)


def _level(symbol: str, last: date) -> pd.Series:
    if symbol == "^VIX":
        return vix(last)
    if symbol == "^MOVE":
        return 60 + 2 * vix(last)
    if symbol == "^TYX":
        return _wander("^TNX", last) + .5
    return _wander(symbol, last)


def closes(symbol: str, last: date) -> pd.Series:
    """Daily closes on the listing's own sessions."""
    same = SAME.get(symbol, symbol)
    _, group, kind = watch.BY_SYMBOL.get(same) or ("", next((g for s, _, g in watch.COMPARISONS if s == same), "Indices"), "price")
    if kind == "level":
        series = _level(same, last)
    else:
        beta, own = OWN.get(same) or GROUPS[group]
        market = _market(last)
        moves = beta * market.move + own / math.sqrt(YEAR) * _draws(same, len(market))
        fund = symbol.endswith(".DE") or symbol in {i.symbol for i in instruments.DEFAULTS}
        series = (10 if fund else 100) * np.exp(moves.cumsum())
        if symbol.endswith(".DE") and currency(same) == "USD":
            dollars = _wander("EURUSD", last)
            series = series * dollars.iloc[0] / dollars
    listed = "XETR" if currency(symbol) == "EUR" else "XNYS"
    return series[series.index.isin(_sessions(listed, last))].round(4)


def currency(symbol: str) -> str:
    return CURRENCY.get(symbol, "EUR" if symbol.endswith(".DE") else "USD")


# what the bot would have stored

def _payload(series: pd.Series, now: datetime, **meta) -> dict:
    return {"retrieved_at": now.isoformat(), **meta, "closes": {day.strftime("%Y-%m-%d"): float(v) for day, v in series.items()}}


def quote_cache(now: datetime) -> dict[str, dict]:
    """Every entry of the quote cache the dashboard reads."""
    last, result = through(now), {}
    recent = pd.Timestamp(last) - pd.DateOffset(years=10)
    for fund in instruments.DEFAULTS:
        series = closes(fund.symbol, last)
        seen = min(now, datetime.combine(series.index[-1], datetime.min.time(), timezone.utc) + timedelta(hours=16))
        result[fund.symbol] = {"symbol": fund.symbol, "currency": fund.currency, "price": float(series.iloc[-1]),
                               "change": float(series.iloc[-1] / series.iloc[-2] - 1), "observed_at": seen.isoformat(), "interval": "1d",
                               "retrieved_at": now.isoformat(), "last_attempt": now.isoformat(), "refresh_failed": False}
        result[fund.symbol + ":daily"] = _payload(series[recent:], now)
    names = {**{s: n for s, n, _ in watch.COMPARISONS}, **{s: n for s, (n, _, _) in watch.BY_SYMBOL.items()}}
    for symbol, name in names.items():
        result[watch.key(symbol)] = _payload(closes(symbol, last)[recent:], now, currency=currency(symbol), name=name,
                                             type="ETF" if symbol.endswith(".DE") else "INDEX")
    for symbol in quotes.BENCHMARKS.values():
        result[symbol + ":bench"] = _payload(closes(symbol, last)[recent:], now)
    for code in watch.FX:
        result[watch.fx_key(code)] = _payload(_wander("EUR" + code, last)[recent:].round(4), now)
    result["EURUSD:fx"] = _payload(_wander("EURUSD", last)[-5:].round(4), now)
    return result


def _write(frame: pd.DataFrame, path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False)


def _volatility_files(last: date, now: datetime) -> None:
    daily = vix(last)
    daily = daily[daily.index.isin(_sessions("XNYS", last))]
    _write(pd.DataFrame({"date": daily.index, "vix": daily.values}), config.VIX_HISTORY_CSV)
    recent = daily[-2 * YEAR:]
    seen = [min(day.tz_localize("UTC") + pd.Timedelta(hours=14), pd.Timestamp(now)) for day in recent.index]
    highs = recent * (1 + .04 * np.abs(_draws("high", len(daily))[-len(recent):]))
    _write(pd.DataFrame({"Datetime": seen, "Close": recent.values, "High": highs.round(2).values}), config.VIX_CSV)


def _market_files(last: date, now: datetime) -> None:
    listed = {**config.INDEX_TICKERS, **config.OPTIONAL_INDEX_TICKERS}
    frame = pd.DataFrame({name: closes(symbol, last) for name, symbol in listed.items()})
    _write(frame.rename_axis("date").reset_index(), config.MARKET_DAILY_CSV)
    config.MARKET_DAILY_CSV.with_suffix(".meta.json").write_text(json.dumps({"last_success": now.isoformat(), "errors": {}}))


def _rates_files(last: date) -> None:
    calm = vix(last).rolling(10, min_periods=1).mean()
    ten, bill = _wander("^TNX", last), _wander("^IRX", last)
    days = ten.index[:-1]   # published a day behind
    _write(pd.DataFrame({"date": days, "spread": (1.2 + .05 * calm[days]).round(2).values}), config.CREDIT_CSV)
    _write(pd.DataFrame({"date": days, "spread": (ten - bill)[days].round(2).values,
                         "policy_spread": (.4 * (ten - bill))[days].round(2).values}), config.YIELD_CURVE_CSV)


def _margin_file(last: date) -> None:
    behind = 1 if last.day >= config.MARGIN_REFRESH_WINDOW_DAY else 2
    monthly = closes("SPY", last).groupby(lambda day: day.to_period("M")).mean()
    monthly = monthly[monthly.index <= pd.Period(last, "M") - behind]
    debt = 3000 * monthly ** .9
    _write(pd.DataFrame({"month": monthly.index.to_timestamp(), "debit_balances": debt.round().values,
                         "free_credit_cash": (.2 * debt).round().values, "free_credit_margin": (.18 * debt).round().values}), config.MARGIN_DEBT_CSV)


def _meeting(after: date) -> date:
    first = date(2008, 1, 9)
    return first + timedelta(days=math.ceil((after - first).days / MEETING_EVERY) * MEETING_EVERY)


def _odds(day: date, last: date) -> pd.DataFrame:
    """The chance of a cut, a hold and a hike at three meetings, as priced on `day`."""
    lean = float(_draws("odds", 9999)[: (day - START).days][-90:].mean()) * 6
    lower = math.floor(float(_wander("^IRX", last).iloc[-1]) * 4) * 25
    stamp = datetime.combine(day, datetime.min.time(), timezone.utc) + timedelta(hours=9)
    rows = []
    for horizon, ahead in HORIZONS.items():
        reach = .3 + ahead / 365
        weights = np.exp([reach * (.8 + lean), 1.5 - reach, reach * (-.4 - lean)])
        cut, hold = (weights / weights.sum())[:2].round(3)
        rows.append({"reference_lower_bps": lower, "reference_upper_bps": lower + 25, "source_asof": stamp.isoformat(),
                     "meeting_date": _meeting(day + timedelta(days=ahead)), "prob_ease": cut, "prob_no_change": hold,
                     "prob_hike": round(1 - cut - hold, 3), "horizon": horizon, "fetched_at": stamp.isoformat()})
    return pd.DataFrame(rows)


def _fed_files(last: date) -> None:
    past = [_odds(last - timedelta(days=n), last) for n in range(180, 0, -1)]
    snapshot = _odds(last, last)
    snapshot["meeting_date"] = pd.to_datetime(snapshot["meeting_date"])
    snapshot = fed_rate._add_comparisons(snapshot, past[-1])
    _write(snapshot, config.FEDWATCH_CSV)
    _write(pd.concat([*past, snapshot]), config.FEDWATCH_HISTORY_CSV)


def _earnings_files(now: datetime) -> None:
    industries, companies = [], []
    for rank, industry in enumerate(INDUSTRIES):
        key, size, draws = industry.lower().replace(" ", "-"), 6e12 * .8 ** rank, _draws(industry, 5 * COMPANIES).reshape(5, COMPANIES)
        weight = .3 * .75 ** np.arange(COMPANIES)
        growth, growth_now = .12 + .1 * draws[0], .1 + .12 * draws[1]
        revision, eps, analysts = .02 + .05 * draws[2], 5 + np.abs(3 * draws[3]), (15 + 5 * np.abs(draws[4])).astype(int)
        for n in range(COMPANIES):
            companies.append({"industry_key": key, "symbol": f"{key[:3].upper()}{n + 1}", "name": f"{industry} company {n + 1}", "weight": weight[n],
                              "growth_1y": growth[n], "growth_0y": growth_now[n], "eps_1y": eps[n], "analysts": analysts[n],
                              "eps_90d_ago": eps[n] / (1 + revision[n]), "eps_30d_ago": eps[n] / (1 + revision[n] / 3),
                              "up_30d": max(0, round(4 + 40 * revision[n])), "down_30d": max(0, round(4 - 40 * revision[n])), "fetched_at": now.isoformat()})
        share = weight / weight.sum()
        industries.append({"industry": industry, "key": key, "market_cap": size, "earnings_growth_estimate_1y": growth @ share,
                           "earnings_growth_estimate_0y": growth_now @ share, "revision_90d": revision @ share, "sampled_companies": COMPANIES,
                           "covered_companies": COMPANIES, "sampled_weight": weight.sum(), "covered_weight": weight.sum(), "estimate_coverage": 1.,
                           "analysts_min": analysts.min(), "analysts_max": analysts.max(), "fetched_at": now.isoformat()})
    _write(pd.DataFrame(industries), config.SECTORS_CSV)
    _write(pd.DataFrame(companies), config.SECTOR_COMPANIES_CSV)


def _news(last: date):
    """(day, title): monthly data, rate decisions, one small story a day, and a line on each day the market jumped."""
    market = _market(last)[-NEWS_DAYS * 5 // 7:]
    for day, move, variance in zip(market.index, market.move, market.variance):
        n = day.toordinal()
        yield day, NEWS[n % len(NEWS)]
        if abs(move) > 2.2 * math.sqrt(variance):
            yield day, "stocks rally as worries fade" if move > 0 else "stocks sell-off on growth worries"
        if day.weekday() == 4 and day.day <= 7:
            yield day, f"jobs report shows {'more' if n % 2 else 'less'} hiring than expected"
        if 10 <= day.day <= 14 and day.weekday() == 2:
            yield day, f"inflation report comes in {('lower than', 'higher than', 'as')[n % 3]} expected"
        if day.date() == _meeting(day.date()):
            yield day, "Fed holds rates and says it will wait"


def _headlines_file(last: date, now: datetime) -> None:
    headlines.DB.unlink(missing_ok=True)
    items = [{"title": "Example: " + title, "summary": "", "url": "", "precision": "minute",
              "published_at": min(day.to_pydatetime().replace(tzinfo=timezone.utc) + timedelta(hours=8), now)} for day, title in _news(last)]
    db = headlines.connect()
    try:
        headlines.store(db, "invented", items, now, "other", "global")
        db.commit()
    finally:
        db.close()


def write_files(now: datetime) -> None:
    """The collectors' files, as config names them."""
    last = through(now)
    _volatility_files(last, now)
    _market_files(last, now)
    _rates_files(last)
    _margin_file(last)
    _fed_files(last)
    _earnings_files(now)
    _headlines_file(last, now)
