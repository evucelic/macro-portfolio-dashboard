"""The dashboard's data, as JSON-ready dicts, from the bot's stored account, quote cache and archives.

Every payload says how old its data is; a missing source is reported, never filled in.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import logging
import math
import threading
import time
from typing import Callable

import numpy as np
import pandas as pd

from buysignal.analysis import moves
from buysignal.portfolio import goals as goal_rules, instruments, panels, performance, plan, sellplan, tax
from buysignal.web import watch

log = logging.getLogger(__name__)

RANGES = ("1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "MAX")
_DAYS = {"1M": 31, "3M": 92, "6M": 183, "1Y": 366, "3Y": 1096, "5Y": 1827}
ACCOUNT_TTL = 120
CHECKLIST_TTL = 600
MARKETS_TTL = 300   # its sources refresh hourly at most; parsing ~40 cached series costs about a second
MAX_POINTS = 900
HEAT_PERIODS = (("d1", None, 1), ("w1", 7, None), ("m1", 30, None), ("m3", 91, None), ("ytd", None, None), ("y1", 365, None))
STRIP = 22
# (id, name, unit) of the macro readings: "" a level, "%" a fraction, "pp" percentage points
READINGS = (("vix", "VIX", ""), ("fed", "Fed cut odds, 6 mo", "%"), ("margin_debt", "Margin debt, m/m", "%"),
            ("market_dip", "S&P 500 vs 3-mo high", "%"), ("credit", "Baa spread", "pp"), ("yield_curve", "10y − 3m", "pp"))
HEADLINE_DAYS = 30
# which regions' tier-2 news belongs on a chart; tier 1 goes everywhere, global news on every chart
REGIONS = {"VUAA": {"US"}, "VWCG": {"EU"}, "AVWS": {"US", "EU", "JP"}, "^GSPC": {"US"}, "^NDX": {"US"}, "^RUT": {"US"},
           "RSP": {"US"}, "^STOXX": {"EU"}, "^STOXX50E": {"EU"}, "^GDAXI": {"EU"}, "^FTSE": {"EU"}, "^N225": {"JP"},
           "000300.SS": {"CN", "EM"}, "^HSI": {"CN", "EM"}, "EEM": {"EM", "CN"}}
PER_DAY = 3


def cut(series: pd.Series, range_key: str, today: date) -> pd.Series:
    series = series.dropna().sort_index()
    if range_key == "YTD":
        start = pd.Timestamp(today.year, 1, 1)
        before = series[series.index < start]
        return series[series.index >= (before.index[-1] if len(before) else start)]
    days = _DAYS.get(range_key)
    return series if days is None else series[series.index >= pd.Timestamp(today) - pd.Timedelta(days=days)]


def points(series: pd.Series, digits: int = 4, limit: int = MAX_POINTS) -> list:
    """[[YYYY-MM-DD, value], …], thinned to at most `limit` by keeping every n-th and the last."""
    series = series.dropna()
    step = max(1, math.ceil(len(series) / limit))
    if step > 1:
        series = pd.concat([series.iloc[::step], series.iloc[-1:]])
        series = series[~series.index.duplicated(keep="last")]
    return [[day.strftime("%Y-%m-%d"), round(float(value), digits)] for day, value in series.items() if math.isfinite(value)]


def _period_base(closes: pd.Series, today: date, days: int | None, sessions: int | None):
    if sessions:
        return closes.iloc[:-sessions] if len(closes) > sessions else closes.iloc[0:0]
    if days is None:
        return closes[closes.index < pd.Timestamp(today.year, 1, 1)]
    return closes[closes.index <= closes.index[-1] - pd.Timedelta(days=days)]


def _heat_row(sid: str, name: str, closes: pd.Series, today: date) -> dict | None:
    """Change over each period; the past year's annualised volatility; the last STRIP sessions day by day, each with
    its size in daily standard deviations so the notable ones can be picked out."""
    closes = closes.dropna()
    closes = closes[closes > 0]
    if len(closes) < 30:
        return None
    logs = np.log(closes).diff().dropna()
    sigma = float(logs.iloc[-252:].std())
    sigma = sigma if math.isfinite(sigma) and sigma > 0 else None
    cells = {}
    for key, days, sessions in HEAT_PERIODS:
        base = _period_base(closes, today, days, sessions)
        cells[key] = float(closes.iloc[-1] / base.iloc[-1] - 1) if len(base) else None
    recent = logs.iloc[-STRIP:]
    return {"id": sid, "name": name, "asof": _iso(closes.index[-1].date()), "cells": cells, "last": float(closes.iloc[-1]),
            "vol": sigma * math.sqrt(252) if sigma else None,
            "strip": [[d.strftime("%Y-%m-%d"), round(math.expm1(v), 5), round(v / sigma, 2) if sigma else None] for d, v in recent.items()]}


def _day(value) -> str:
    return f"{pd.Timestamp(value):%-d %b %y}"


def _iso(value) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _num(value) -> float | None:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


class Api:
    def __init__(self, store: Callable, account: Callable, *, data_dir=None, headlines: Callable | None = None,
                 checklist: Callable | None = None, fed: Callable | None = None,
                 clock: Callable[[], float] = time.time, today: Callable[[], date] | None = None):
        self._store, self._build, self._data_dir, self._headlines = store, account, data_dir, headlines
        self._checklist, self._fed = checklist, fed
        self._clock = clock
        self._today = today or (lambda: datetime.now(timezone.utc).date())
        self._lock = threading.Lock()
        self._cached: dict[str, tuple[float, object]] = {}

    def _memo(self, name: str, ttl: float, build: Callable):
        with self._lock:
            hit = self._cached.get(name)
            if hit and self._clock() - hit[0] < ttl:
                return hit[1]
        value = build()
        with self._lock:
            self._cached[name] = (self._clock(), value)
        return value

    def forget(self) -> None:
        with self._lock:
            self._cached.clear()

    def account(self):
        return self._memo("account", ACCOUNT_TTL, lambda: self._build(self._store()))

    def get(self, name: str, params: dict):
        handler = {"home": self.home, "markets": self.markets, "series": self.series, "portfolio": self.portfolio,
                   "goals": self.goals}.get(name)
        return handler(params) if handler else None

    def post(self, name: str, body: dict):
        handler = {"calc/buy": self.calc_buy, "calc/sell": self.calc_sell, "goals/save": self.save_goal,
                   "goals/delete": self.delete_goal, "targets/save": self.save_targets}.get(name)
        return handler(body) if handler else None

    # series by id: h:<held symbol>, y:<Yahoo symbol>, fx:<currency against the euro>

    def _held(self, account) -> dict[str, tuple[str, str, pd.Series, str]]:
        result = {}
        for instrument in instruments.all():
            closes = account.closes.get(instrument.symbol) if account else None
            if closes is not None and len(closes):
                result[instrument.symbol] = (instrument.name or instrument.symbol, instrument.currency, closes, instrument.exchange)
        return result

    def _fed_history(self) -> pd.Series | None:
        """Odds of a lower rate in six months, in percent, one point per day it was fetched."""
        from buysignal import config
        try:
            frame = pd.read_csv(config.FEDWATCH_HISTORY_CSV if self._data_dir is None else
                                self._data_dir / config.FEDWATCH_HISTORY_CSV.name)
            column = "prob_ease"
            frame = frame[frame["horizon"] == "six_month"]
            stamp = frame["fetched_at"] if "fetched_at" in frame else frame.get("source_asof")
            series = pd.Series(pd.to_numeric(frame[column], errors="coerce").values * 100,
                               index=pd.DatetimeIndex(pd.to_datetime(stamp, utc=True, errors="coerce")).tz_convert(None).normalize())
            series = series[series.index.notna()].dropna()
            series = series[~series.index.duplicated(keep="last")].sort_index()
            return series if len(series) else None
        except (OSError, KeyError, ValueError, AttributeError, TypeError):
            return None

    def _one(self, sid: str, account, store) -> dict:
        """{name, kind, unit, closes (as quoted), euros (prices in euros), currency, calendar, regions}.
        Ids: h:<held symbol>, y:<Yahoo symbol>, fx:<currency against the euro>, r:<macro reading>."""
        kind, _, ref = sid.partition(":")
        if kind == "h":
            held = self._held(account)
            if ref not in held:
                return {"missing": True, "name": ref}
            name, currency, closes, calendar = held[ref]
            euros = performance.in_euros(closes, currency, account.eurusd_history) if currency != "EUR" else closes
            return {"name": ref, "long": name, "kind": "price", "unit": currency, "closes": closes, "euros": euros,
                    "currency": currency, "calendar": calendar, "regions": REGIONS.get(ref, {"US", "EU"})}
        if kind == "y":
            closes, meta = watch.load(store, ref)
            if closes is None:
                return {"missing": True, "name": meta["name"], "kind": meta["kind"], "reason": "not fetched yet"}
            if meta["kind"] == "level":
                return {"name": meta["name"], "kind": "level", "unit": "", "closes": closes, "currency": meta["currency"],
                        "calendar": "XNYS", "regions": REGIONS.get(ref, {"US"})}
            euros, _ = watch.in_euros(store, closes, meta["currency"])
            return {"name": meta["name"], "kind": "price", "unit": meta["currency"] or "", "closes": closes, "euros": euros,
                    "currency": meta["currency"], "calendar": "XNYS" if meta["currency"] == "USD" else "XETR",
                    "regions": REGIONS.get(ref, {"US", "EU"})}
        if kind == "fx":
            rates = account.eurusd_history if ref == "USD" and account is not None else watch.fx(store, ref) if store else None
            if rates is None or not len(rates):
                return {"missing": True, "name": f"EUR/{ref}", "kind": "level", "reason": "no ECB rate"}
            return {"name": f"EUR/{ref}", "kind": "level", "unit": f"{ref} per €", "closes": rates.dropna()}
        if kind == "r":
            series = self._reading_series(ref)
            name, unit = next(((n, u) for i, n, u in READINGS if i == ref), (ref, ""))
            if series is None or not len(series):
                return {"missing": True, "name": name, "kind": "level", "reason": "no data"}
            return {"name": name, "kind": "level", "unit": unit, "closes": series}
        return {"missing": True, "name": sid}

    def markets(self, params):
        return self._memo("markets", MARKETS_TTL, self._markets)

    def _markets(self):
        """The macro readings, industry earnings, the S&P 500 with its headline days, returns in each market's own
        currency with their volatility, the euro against other currencies, news."""
        account = self.account()
        store = self._store()
        today = self._today()
        returns = []
        held = [self._one("h:" + k, account, store) | {"id": "h:" + k} for k in self._held(account)] if account else []
        groups = [("Your funds", held)]
        for group in dict.fromkeys(g for _, _, g, kind in watch.CATALOG if kind == "price"):
            groups.append((group, [self._one("y:" + s, account, store) | {"id": "y:" + s}
                                   for s, _, g, kind in watch.CATALOG if g == group and kind == "price"]))
        for group, ones in groups:
            rows = [r | {"currency": one.get("currency")} for one in ones if not one.get("missing")
                    and (r := _heat_row(one["id"], one["name"], one["closes"], today))]
            if rows:
                returns.append({"group": group, "rows": rows})
        fx = []
        for code in watch.FX:
            one = self._one("fx:" + code, account, store)
            row = None if one.get("missing") else _heat_row("fx:" + code, one["name"], one["closes"], today)
            if row:
                fx.append(row)
        days = self._day_headlines(today)
        story = self.series({"id": "y:^GSPC", "range": "3M"})
        return {"readings": self._readings(), "fed": self._fed_block(), "earnings": self._earnings(), "story": story,
                "headline_days": self._headline_days(store, days), "returns": returns, "fx": fx, "days": days,
                "years": {"d1": 1 / 252, "w1": 5 / 252, "m1": 21 / 252, "m3": 63 / 252, "y1": 1.,
                          "ytd": max(1, (today - date(today.year, 1, 1)).days) / 365},
                "news": self._news({"US", "EU", "JP", "CN", "EM"}, days=3, limit=10)}

    def _headline_days(self, store, days: dict) -> list:
        """The last sessions with headlines on file, newest first, with the S&P 500's move that session."""
        closes, _ = watch.load(store, "^GSPC") if store else (None, None)
        moves_ = closes.pct_change() if closes is not None else pd.Series(dtype=float)
        result = []
        for t in sorted(days, reverse=True)[:HEADLINE_DAYS]:
            r = moves_.get(pd.Timestamp(t))
            result.append({"t": t, "r": _num(r), "headlines": days[t]})
        return result

    # macro readings: values and history, no verdicts

    def _signals(self) -> dict:
        if self._checklist is None:
            return {}
        try:
            result = self._memo("checklist", CHECKLIST_TTL, self._checklist)
        except Exception:
            log.exception("Readings unavailable")
            return {}
        return {s.name: s for s in result.subsignals}

    def _reading_series(self, ref: str) -> pd.Series | None:
        """A reading's whole stored history in its own unit."""
        from buysignal import config
        if ref == "fed":
            series = self._fed_history()
            return series / 100 if series is not None else None
        signal = self._signals().get(ref)
        h = signal.history if signal is not None else None
        if h is None or not len(h):
            return None
        try:
            if ref == "vix":
                return _dated(h, "date", "vix")
            if ref == "margin_debt":
                return _dated(h, "month", "debit_balances").pct_change().dropna()
            if ref == "market_dip":
                closes = h["SPY"].dropna()
                return (closes / closes.shift(1).rolling(config.MARKET_DRAWDOWN_SESSIONS).max() - 1).dropna()
            if ref in ("credit", "yield_curve"):
                return _dated(h, "date", "spread")
        except (KeyError, ValueError, TypeError, AttributeError):
            log.exception("No history for %s", ref)
        return None

    def _readings(self, limit: int = 260) -> list:
        """Each reading's latest value, its change over a month, a fact line, and its last year."""
        signals, today = self._signals(), self._today()
        fed = self._fed_block()
        rows = []
        for ref, name, unit in READINGS:
            series = self._reading_series(ref)
            row = {"id": ref, "name": name, "unit": unit, "kind": "bars" if ref == "margin_debt" else "line", "facts": []}
            if series is None or not len(series):
                rows.append(row | {"missing": True})
                continue
            year = cut(series, "1Y", today) if ref != "margin_debt" else series.iloc[-24:]
            month_ago = series[series.index <= series.index[-1] - pd.Timedelta(days=30)]
            row.update(value=float(series.iloc[-1]), asof=_iso(series.index[-1].date()),
                       points=points(year, 4, limit), change=float(series.iloc[-1] - month_ago.iloc[-1]) if len(month_ago) else None,
                       over="1m")
            m = signals[ref].metrics if ref in signals else {}
            if ref == "vix" and m.get("change") is not None:
                row["facts"] = [f"{m['change'] * 100:+.1f}% on the day".replace("-", "−")]
            elif ref == "margin_debt":
                row["change"], row["over"] = m.get("yearly"), "1y"
                row["facts"] = [f"${m['latest'] / 1000:,.0f} bn"] if m.get("latest") else []
            elif ref == "market_dip" and m.get("peak"):
                row["facts"] = [f"SPY ${m['price']:,.2f}", f"high ${m['peak']:,.2f} on {_day(m['peak_date'])}"]
            elif ref == "fed" and fed and fed.get("range"):
                row["facts"] = [f"funds {fed['range'][0]:.2f}–{fed['range'][1]:.2f}%"]
            rows.append(row)
        return rows

    def _earnings(self) -> dict | None:
        """The largest industries' forward EPS growth and 90-day revision, each with its companies."""
        from buysignal import config
        from buysignal.collectors import sectors
        base = self._data_dir or config.DATA_DIR
        try:
            frame = pd.read_csv(base / config.SECTORS_CSV.name)
        except (OSError, ValueError):
            return None
        members = sectors.companies(base / config.SECTOR_COMPANIES_CSV.name)
        industries = []
        for _, r in frame.iterrows():
            rows = members[members["industry_key"] == r["key"]] if len(members) else members
            companies = []
            for _, c in rows.iterrows():
                eps, then = _num(c.get("eps_1y")), _num(c.get("eps_90d_ago"))
                companies.append({"symbol": str(c["symbol"]), "name": str(c.get("name") or c["symbol"]), "weight": _num(c.get("weight")),
                                  "growth": _num(c.get("growth_1y")), "growth_0y": _num(c.get("growth_0y")),
                                  "analysts": _num(c.get("analysts")), "up": _num(c.get("up_30d")), "down": _num(c.get("down_30d")),
                                  "revision": eps / then - 1 if eps and then and then > 0 else None})
            industries.append({"key": str(r["key"]), "name": str(r["industry"]), "cap": _num(r.get("market_cap")),
                               "growth": _num(r.get("earnings_growth_estimate_1y")), "growth_0y": _num(r.get("earnings_growth_estimate_0y")),
                               "revision": _num(r.get("revision_90d")), "coverage": _num(r.get("estimate_coverage")),
                               "covered": _num(r.get("covered_companies")), "sampled": _num(r.get("sampled_companies")),
                               "companies": sorted(companies, key=lambda c: -(c["weight"] or 0))})
        stamp = str(frame["fetched_at"].iloc[0]) if "fetched_at" in frame and len(frame) else None
        stale = stamp is None or (datetime.now(timezone.utc) - pd.Timestamp(stamp)).total_seconds() > config.SECTOR_MAX_CACHE_AGE_HOURS * 3600
        return {"asof": stamp, "stale": stale, "industries": industries}

    def _day_headlines(self, today: date) -> dict:
        """{session: the day's most important headlines}, for the heatmap's daily strip."""
        if self._headlines is None:
            return {}
        end = datetime.now(timezone.utc) + timedelta(minutes=5)
        try:
            items = self._headlines(end - timedelta(days=45), end)
        except Exception:
            log.exception("Headlines unavailable for the heatmap")
            return {}
        by_day: dict[str, list] = {}
        seen = set()
        for item in sorted(items, key=lambda i: i.get("tier") or 4):
            title, tier = item.get("title", ""), item.get("tier") or 4
            if tier > 2 or title.lower() in seen or tier == 2 and (item.get("region") or "global") != "global":
                continue
            published = item.get("published_at")
            try:
                session = published.date() if item.get("precision") == "day" else moves.first_close_after(published, "XNYS")
            except Exception:
                continue
            day = pd.Timestamp(session).strftime("%Y-%m-%d")
            if len(by_day.setdefault(day, [])) < PER_DAY:
                seen.add(title.lower())
                by_day[day].append({"title": title, "url": item.get("url", ""), "source": item.get("source", ""), "tier": tier})
        return by_day

    def series(self, params):
        """One series as quoted (in euros with eur=1, for prices), with the headlines that landed on its sessions."""
        sid = str(params.get("id") or "")
        range_key = str(params.get("range", "1Y")).upper()
        range_key = range_key if range_key in RANGES else "1Y"
        one = self._one(sid, self.account(), self._store())
        if one.get("missing"):
            return {"id": sid, "name": one.get("name", sid), "missing": True, "reason": one.get("reason", "no data")}
        euros = str(params.get("eur", "")) == "1" and one.get("euros") is not None
        closes = one["euros"] if euros else one["closes"]
        window = cut(closes, range_key, self._today())
        result = {"id": sid, "name": one["name"], "kind": one["kind"], "unit": "EUR" if euros else one.get("unit", ""),
                  "range": range_key, "points": points(window), "asof": _iso(closes.index[-1].date()), "markers": []}
        if one["kind"] == "price" and len(window):
            result["markers"] = self._markers(window, moves.zscores(one["closes"]), one.get("calendar") or "XNYS",
                                              one.get("regions") or {"US"}, range_key)
        return result

    def _markers(self, window: pd.Series, sized: pd.DataFrame, calendar: str, regions: set, range_key: str) -> list:
        """Headlines on the first close they could reach. Tier 1 always, tier 2 on its region's chart, tier 3 only
        on a notable move; long ranges keep tier 1 and notable days only; at most PER_DAY a day, most important first."""
        if self._headlines is None or not len(window):
            return []
        start = window.index[0].to_pydatetime().replace(tzinfo=timezone.utc) - timedelta(days=4)
        end = window.index[-1].to_pydatetime().replace(tzinfo=timezone.utc) + timedelta(days=1)
        try:
            items = self._headlines(start, end)
        except Exception:
            log.exception("Headlines unavailable for the chart")
            return []
        long_range = range_key in ("3Y", "5Y", "MAX")
        by_day: dict[str, list] = {}
        seen = set()
        for item in items:
            published, tier = item.get("published_at"), item.get("tier") or 4
            if published is None or tier >= 4 or item.get("title", "").lower() in seen:
                continue
            region = item.get("region") or "global"
            if tier == 2 and region != "global" and region not in regions:
                continue
            try:
                session = published.date() if item.get("precision") == "day" else moves.first_close_after(published, calendar)
            except Exception:
                continue
            day = pd.Timestamp(session)
            if day not in window.index:
                continue
            z = float(sized.loc[day, "z"]) if day in sized.index else None
            notable = z is not None and abs(z) >= moves.NOTABLE
            if (tier == 3 or long_range and tier == 2) and not notable:
                continue
            seen.add(item.get("title", "").lower())
            by_day.setdefault(day.strftime("%Y-%m-%d"), []).append({
                "t": day.strftime("%Y-%m-%d"), "title": item.get("title", ""), "source": item.get("source", ""),
                "url": item.get("url", ""), "category": item.get("category", ""), "tier": tier,
                "published": _iso(published), "z": None if z is None else round(z, 2)})
        return [m for day in sorted(by_day) for m in sorted(by_day[day], key=lambda m: m["tier"])[:PER_DAY]]

    # portfolio

    def _lots(self, account):
        history_from = panels._history_from(account)
        lots, realised = tax.lots(account.trades, account.positions, account.prices, account.eurusd, account.eurusd_history, history_from)
        return lots, realised, history_from

    def _fee(self, account):
        store = self._store()
        currencies = {s: p.get("currency") for s, p in account.positions.items()}
        return sellplan.fee_model(currencies, account.eurusd, store.fees() if store else None)

    def portfolio(self, params, full: bool = True):
        account = self.account()
        today = self._today()
        if account is None or not account.positions:
            return {"connected": False}
        store = self._store()
        mix = plan.allocation(account.holdings, account.prices, account.eurusd, account.targets, account.cash)
        past = panels.history(account)
        range_key = params.get("range", "MAX").upper()
        result = {"connected": True, "asof": account.meta.get("statement_to"), "synced_at": account.meta.get("synced_at"),
                  "issues": [*account.notes, *([m] if (m := panels.reconcile(account)) else [])]}
        if mix:
            result["allocation"] = [{"symbol": r["symbol"], "value": r["value"], "weight": r["weight"], "target": r["target"],
                                     "gap": r["gap"]} for r in mix["rows"]]
            result["total"], result["cash"], result["invested"] = mix["total"], mix["cash"], mix["invested"]
        if past is not None:
            past = self._marked(account, past, mix["cash"] if mix else 0.)
            value = cut(past.value, range_key, today)
            result["value"] = points(value, 2)
            result["paid"] = points(past.paid.reindex(value.index), 2)
            result["gain"] = float(value.iloc[-1] - past.paid.reindex(value.index).iloc[-1]) if len(value) else None
            deposits = [(d, a) for d, a in account.deposits if pd.Timestamp(d) > value.index[0]]
            twr = performance.time_weighted(value, deposits)
            result["twr"] = float(twr.iloc[-1]) if len(twr) else None
            ytd = cut(past.value, "YTD", today)
            ytd_twr = performance.time_weighted(ytd, [(d, a) for d, a in account.deposits if len(ytd) and pd.Timestamp(d) > ytd.index[0]])
            result["ytd"] = float(ytd_twr.iloc[-1]) if len(ytd_twr) else None
            if full:
                result["comparisons"] = self._comparisons(account, store, value, deposits)
        result["trades"] = self._trades(account)
        result["deposits"] = [{"day": _iso(d), "amount": a} for d, a in account.deposits]
        lots, realised, history_from = self._lots(account)
        summary = tax.cash_out(lots, realised, today, history_from)
        result["tax"] = {"if_sold_today": summary["tax"], "taxable_gain": summary["taxable_gain"], "exempt_gain": summary["exempt_gain"],
                         "realised_this_year": summary["realised"], "gain": summary["gain"], "cost": summary["cost"],
                         "due": f"{today.year + 1}-02-28"}
        result["lots"] = [{"symbol": l.symbol, "bought": _iso(l.bought), "shares": l.quantity, "cost": l.cost, "value": l.value,
                           "gain": l.gain, "free_from": _iso(l.free_from(history_from))} for l in lots]
        result["funds"] = self._funds(account, lots, mix, today)
        result["free_calendar"] = [{**row, "day": _iso(row["day"])} for row in sellplan.free_calendar(lots, today, history_from)]
        if mix and full:
            result["rebalance"] = self._rebalance(account, mix, lots, realised, history_from, today)
        return result

    def _funds(self, account, lots, mix, today) -> list[dict]:
        """Each holding's euro gain split into the market's move and the currency's: a lot bought at rate b (euros per
        unit) and worth V euros at today's rate n made V·b/n − cost in its own market and V·(1 − b/n) from the rate."""
        weight = {r["symbol"]: r["weight"] for r in (mix or {}).get("rows", [])}
        held = self._held(account)
        rows = {}
        for lot in lots:
            row = rows.setdefault(lot.symbol, {"symbol": lot.symbol, "shares": 0., "value": 0., "cost": 0., "fx_gain": 0.})
            row["shares"] += lot.quantity
            row["value"] += lot.value
            row["cost"] += lot.cost
            if lot.local > 0 and lot.quantity > 0:
                bought = lot.cost / lot.local
                price = account.prices.get(lot.symbol)
                now = lot.value / (lot.quantity * price) if price else bought
                row["fx_gain"] += lot.value * (1 - bought / now) if now else 0.
        result = []
        for symbol, row in rows.items():
            name, currency, closes, _ = held.get(symbol, (symbol, "", None, ""))
            year = cut(closes, "1Y", today) if closes is not None else None
            result.append(row | {"name": name, "currency": currency, "weight": weight.get(symbol), "gain": row["value"] - row["cost"],
                                 "spark": points(year, 4, 60) if year is not None else [],
                                 "local_1y": float(year.iloc[-1] / year.iloc[0] - 1) if year is not None and len(year) > 1 else None})
        return sorted(result, key=lambda r: -r["value"])

    def _marked(self, account, past, cash: float):
        """IBKR's daily totals end at the statement; after it, today's holdings at later closes plus the statement's cash,
        so the chart, the gain and the headline value agree."""
        mix = self._mix_closes(account)
        if mix is None or not len(past.value):
            return past
        after = mix[mix.index > past.value.index[-1]] + cash
        if not len(after):
            return past
        value = pd.concat([past.value, after])
        paid = past.paid.reindex(value.index).ffill()
        return type(past)(value, paid, past.benchmarks)

    def _comparisons(self, account, store, value: pd.Series, deposits) -> list[dict]:
        """Your own buys and sales replayed into each alternative: the same euros on the same days, your cash left as it was.

        The gap is then the fund choice alone. Investing deposits on arrival instead would also credit the alternative for
        the cash you kept and the days you waited. Commissions stay in the cash on both sides.
        """
        start = value.index[0]
        nav_cash = pd.Series({pd.Timestamp(day): cash for day, cash, _ in account.nav}, dtype=float).sort_index()
        cash = nav_cash.reindex(value.index.union(nav_cash.index)).ffill().reindex(value.index).fillna(0.)
        held = value - cash
        buys = [(t["trade_date"], float(t["quantity"]) * float(t["price"]) * float(t.get("fx_rate") or 1))
                for t in account.trades if pd.Timestamp(t["trade_date"]) > start]
        opening = float(held.iloc[0])
        final_held = float(held.iloc[-1])
        candidates = dict(watch.comparison_closes(store)) if store else {}
        for name, closes in (account.benchmarks or {}).items():   # the bot's own copies, if the watch cache lacks them
            candidates.setdefault({"All-World": "FTSE All-World"}.get(name, name), closes)
        groups = {name: group for _, name, group in watch.COMPARISONS}
        groups.update({name: "Strategy" for name in watch.STRATEGIES})
        rows = []
        weights = {s: w for s, w in account.targets.items() if w > 0 and s != "CASH"}
        if weights:
            mixed = performance.same_deposits_in_mix(panels._euro_closes(account), weights, buys, value.index, start_value=opening)
            if mixed is not None and len(mixed.dropna()) > 1:
                rows.append(("Your target mix", "Strategy", mixed.dropna()))
        for name, closes in candidates.items():
            if closes.index[0] > start + pd.Timedelta(days=7):
                continue   # it did not exist for the whole range
            same = performance.same_deposits_in(closes, buys, value.index, start_value=opening).dropna()
            if len(same) > 1:
                rows.append((name, groups.get(name, "Market"), same))
        result = []
        for name, group, same in rows:
            end = float(same.iloc[-1])
            total = cash.reindex(same.index) + same
            result.append({"name": name, "group": group, "end": float(total.iloc[-1]), "vs_you": end - final_held,
                           "points": points(total, 2, 400)})
        return sorted(result, key=lambda r: -r["end"])

    def _trades(self, account) -> list[dict]:
        card = plan.scorecard(account.trades, account.closes)
        by_key = {(r["date"], r["symbol"], r["quantity"], r["price"]): r for r in card["rows"]}
        rows = []
        for t in account.trades:
            quantity, price = float(t["quantity"]), float(t["price"])
            fx = float(t.get("fx_rate") or 1)
            match = by_key.get((t["trade_date"], t["symbol"], quantity, price)) or {}
            rows.append({"day": t["trade_date"], "symbol": t["symbol"], "shares": quantity, "price": price, "currency": t["currency"],
                         "euros": quantity * price * fx, "fee": float(t.get("commission") or 0), "fee_currency": t.get("commission_currency"),
                         "vs_month": match.get("diff"), "month_done": match.get("complete")})
        return rows

    def _rebalance(self, account, mix, lots, realised, history_from, today) -> dict:
        """For each listing above its target: what selling the excess costs now, the relative fall that would make
        paying it worthwhile, when the same shares turn tax-free, and how long deposits alone take to close the gap."""
        fee = self._fee(account)
        euro = panels._euro_closes(account)
        queues = sellplan.queues(lots)
        already = sum(g for when, g in realised if when.year == today.year)
        monthly = self._monthly_deposit(account, today)
        targets = {r["symbol"]: r["target"] for r in mix["rows"] if r.get("target") is not None}
        rows = []
        for r in mix["rows"]:
            symbol = r["symbol"]
            row = {"symbol": symbol, "weight": r["weight"], "target": r.get("target"), "value": r["value"], "gap": r.get("gap")}
            rows.append(row)
            if symbol not in queues or r.get("target") is None or r["weight"] - r["target"] < 0.005:
                continue
            queue = queues[symbol]
            price = sellplan.unit_price(queue)
            excess = (r["weight"] - r["target"]) * mix["total"]
            shares = int(excess // price) if price > 0 else 0
            if shares < 1:
                continue
            ladder = sellplan.ladder(queue, today, history_from, shares)
            proceeds, taxable, exempt, _ = ladder[shares]
            owed = sellplan.extra_tax(float(taxable), already)
            fees = float(fee(symbol, float(proceeds)))
            cost = owed + fees
            row.update({"excess": excess, "shares": shares, "proceeds": float(proceeds), "taxable_gain": float(taxable),
                        "tax": owed, "fees": fees, "cost": cost, "break_even": cost / float(proceeds) if proceeds else None})
            free_day = None
            for day in sorted({l.free_from(history_from) for l in queue if l.free_from(history_from)}):
                if day > today and sellplan.ladder(queue, day, history_from, shares)[shares][1] <= 0.01:
                    free_day = day
                    break
            row["free_day"] = _iso(free_day) if row["tax"] > 0.005 else None
            row["deposit_months"] = excess / monthly if monthly else None
            horizon = min([d for d in [free_day and (free_day - today).days,
                                       row["deposit_months"] and row["deposit_months"] * 30.44] if d] or [182])
            row["horizon_days"] = round(horizon)
            others = {s: w for s, w in targets.items() if s != symbol and s in euro and w > 0}
            if symbol in euro and others and row["break_even"]:
                rest = _weighted_index(euro, others)
                odds = sellplan.relative_odds(euro[symbol], rest, sellplan.sessions_between(today, today + timedelta(days=horizon)),
                                              row["break_even"]) if rest is not None else None
                row["odds"] = {k: _iso(v) if k == "from" else v for k, v in odds.items()} if odds else None
        return {"rows": rows, "monthly_deposit": monthly}

    def _monthly_deposit(self, account, today) -> float | None:
        recent = [a for d, a in account.deposits if d >= today - timedelta(days=365) and a > 0]
        if not recent:
            return None
        first = min(d for d, a in account.deposits if d >= today - timedelta(days=365) and a > 0)
        months = max(1., (today - first).days / 30.44)
        return sum(recent) / months

    # goals

    def _available(self, account, today):
        lots, realised, history_from = self._lots(account)
        summary = tax.cash_out(lots, realised, today, history_from)
        cash = sum(plan.to_euros(float(a), c, account.eurusd) or 0. for c, a in account.cash.items())
        return summary["value"] - summary["tax"] + cash, cash, lots, realised, history_from

    def _mix_closes(self, account) -> pd.Series | None:
        """The current holdings' euro value through history, as if held throughout: what a goal's money rides on."""
        weights = {s: float(h["quantity"]) for s, h in account.holdings.items()}
        euro = panels._euro_closes(account)
        parts = [euro[s] * q for s, q in weights.items() if s in euro]
        if not parts:
            return None
        frame = pd.concat(parts, axis=1, join="inner").dropna()
        return frame.sum(axis=1) if len(frame) else None

    def goals(self, params):
        store = self._store()
        listed = store.goals() if store else []
        today = self._today()
        account = self.account()
        if not listed or account is None or not account.positions:
            return {"goals": [_goal_dict(g) for g in goal_rules.by_sale(listed)], "available": None}
        available, cash, lots, realised, history_from = self._available(account, today)
        mix = self._mix_closes(account)
        fee = self._fee(account)
        rows = []
        cash_left = cash
        for row in goal_rules.funding(listed, available, today):
            goal = row["goal"]
            entry = {**_goal_dict(goal), "claimed": row["claimed"], "funded": row["funded"], "months_to_sell": row["months_to_sell"],
                     "sell_day": _iso(goal.sell_day)}
            from_cash = min(cash_left, row["claimed"])
            cash_left -= from_cash
            to_sell = row["claimed"] - from_cash
            entry["from_cash"], entry["to_sell"] = from_cash, to_sell
            sell = goal.sell_day
            if sell and sell > today and mix is not None:
                entry["risk"] = _risk(mix, sellplan.sessions_between(today, sell), to_sell, today, sell)
            if sell and to_sell > 1:
                day = max(sell, today)
                until = day + timedelta(days=round(goal.slip_months * 30.44)) if goal.slip_months else day
                waits = sellplan.waiting(lots, to_sell, day, until, fee=fee, realised=realised, history_from=history_from)
                if waits:
                    entry["sale"] = _plan(waits[0])
                    if len(waits) > 1:
                        entry["cheaper_later"] = {"day": _iso(waits[-1].day), "saving": waits[0].cost - waits[-1].cost}
            rows.append(entry)
        return {"goals": rows, "available": available, "cash": cash}

    def save_goal(self, body):
        store = self._store()
        today = self._today()
        goal = _goal_from(body, today)
        original = str(body.get("original") or "").strip()
        listed = store.goals()
        order = [g.name for g in listed]
        if original and original.lower() != goal.name.lower():
            if any(g.name.lower() == goal.name.lower() for g in listed):
                raise ValueError("Another goal has that name")
            store.remove_goal(original)
            order = [goal.name if n.lower() == original.lower() else n for n in order]
        elif not original and any(g.name.lower() == goal.name.lower() for g in listed):
            raise ValueError("A goal with that name exists")
        if len(listed) >= 20 and not original:
            raise ValueError("Twenty goals at most")
        store.save_goal(goal)
        store.order_goals(order + [goal.name])
        return self.goals({})

    def delete_goal(self, body):
        store = self._store()
        if not store.remove_goal(str(body.get("name") or "")[:60]):
            raise ValueError("No such goal")
        return self.goals({})

    # settings

    def save_targets(self, body):
        weights = body.get("weights")
        if not isinstance(weights, dict) or not weights or len(weights) > 20:
            raise ValueError("weights: {symbol: percent}")
        self._store().set_targets({str(k): str(v) for k, v in weights.items()})
        self.forget()
        return self.portfolio({"range": "MAX"})

    # home

    def home(self, params):
        account = self.account()
        today = self._today()
        store = self._store()
        result = {"today": _iso(today), "portfolio": None, "goals": [], "tape": self._readings(limit=60), "buy": None,
                  "tax": None, "moves": [], "news": [], "issues": []}
        held = set(account.closes) if account is not None else set()
        regions = set().union(*(REGIONS.get(k, {"US", "EU"}) for k in held)) if held else {"US", "EU"}
        result["news"] = self._news(regions)
        if account is None or not account.positions:
            return result
        folio = self.portfolio({"range": "MAX"}, full=False)
        past = panels.history(account)
        p = {k: folio.get(k) for k in ("total", "cash", "ytd", "twr", "gain", "asof")}
        if past is not None:
            past = self._marked(account, past, folio.get("cash") or 0.)
        mix = self._mix_closes(account)
        if mix is not None and len(mix) > 6:
            p["day"] = float(mix.iloc[-1] / mix.iloc[-2] - 1)
            p["day_eur"] = float(mix.iloc[-1] - mix.iloc[-2])
            week_base = mix[mix.index.to_period("W") < mix.index[-1].to_period("W")]
            p["week"] = float(mix.iloc[-1] / week_base.iloc[-1] - 1) if len(week_base) else None
            p["priced"] = mix.index[-1].strftime("%Y-%m-%d")
        if past is not None:
            p["spark"] = points(cut(past.value, "1Y", today), 2, 120)
            p["paid_spark"] = points(cut(past.paid, "1Y", today), 2, 120)
        result["portfolio"] = p
        calendar = folio.get("free_calendar") or []
        result["tax"] = {"if_sold_today": folio["tax"]["if_sold_today"], "realised_this_year": folio["tax"]["realised_this_year"],
                         "next_free": calendar[0] if calendar else None,
                         "free_90d": sum(r["gain"] for r in calendar if (date.fromisoformat(r["day"]) - today).days <= 90)}
        result["issues"] = folio.get("issues", [])
        for key, (name, _, closes, calendar_name) in self._held(account).items():
            sized = moves.zscores(closes)
            notable = sized[(sized.index >= pd.Timestamp(today) - pd.Timedelta(days=21)) & (sized["z"].abs() >= moves.NOTABLE)]
            if not len(notable):
                continue
            marks = self._markers(closes[closes.index >= notable.index[0] - pd.Timedelta(days=1)], sized, calendar_name,
                                  REGIONS.get(key, {"US", "EU"}), "1M")
            for day, row in notable.iterrows():
                t = day.strftime("%Y-%m-%d")
                result["moves"].append({"id": "h:" + key, "name": key, "t": t, "z": round(float(row.z), 2), "r": float(row["return"]),
                                        "headlines": [{"title": m["title"], "url": m["url"]} for m in marks if m["t"] == t][:2]})
        result["moves"].sort(key=lambda m: (m["t"], abs(m["z"])), reverse=True)
        result["goals"] = [{k: g.get(k) for k in ("name", "amount", "funded", "claimed", "sell_day", "to_sell")}
                           | {"p10_euros": (g.get("risk") or {}).get("p10_euros")} for g in self.goals({}).get("goals", [])]
        result["buy"] = self._buy_day(account, folio, today)
        return result

    def _buy_day(self, account, folio, today) -> dict | None:
        """Whole shares for the cash on the account; with less than a share's worth there, for the usual monthly deposit."""
        cash = folio.get("cash") or 0.
        held = {r["symbol"]: r["value"] for r in folio.get("allocation") or []}
        prices = [held[s] / float(h["quantity"]) for s, h in account.holdings.items() if s in held and float(h.get("quantity") or 0) > 0]
        cheapest = min(prices, default=None)
        monthly = self._monthly_deposit(account, today)
        if cheapest and cash >= cheapest:
            amount, basis = cash, "cash"
        elif monthly:
            amount, basis = round(monthly, -1), "usual deposit"
        else:
            return None
        try:
            plan_ = self.calc_buy({"amount": amount})
        except ValueError:
            return None
        return {"amount": amount, "basis": basis, "chosen": plan_.get("chosen"),
                "mix": [{k: r[k] for k in ("symbol", "weight", "target")} for r in folio.get("allocation") or [] if r["symbol"] != "CASH"]}

    def _fed_block(self) -> dict | None:
        if self._fed is None:
            return None
        try:
            frame, stale = self._fed()
        except Exception:
            log.exception("FedWatch unavailable")
            return None
        if frame is None or frame.empty:
            return None
        label = {"nearest": "Next meeting", "six_month": "In 6 months", "one_year": "In a year"}
        meetings = []
        for _, row in frame.sort_values("meeting_date").iterrows():
            meetings.append({"horizon": label.get(row.get("horizon"), row.get("horizon")), "date": _iso(pd.Timestamp(row["meeting_date"]).date()),
                             "cut": _num(row.get("prob_ease")), "hold": _num(row.get("prob_no_change")), "hike": _num(row.get("prob_hike")),
                             "d_cut": _num(row.get("delta_ease_pp")), "d_hike": _num(row.get("delta_hike_pp"))})
        first = frame.iloc[0]
        low, high = _num(first.get("reference_lower_bps")), _num(first.get("reference_upper_bps"))
        return {"meetings": meetings, "stale": stale, "asof": str(first.get("source_asof") or first.get("fetched_at") or "") or None,
                "range": [low / 100, high / 100] if low is not None and high is not None else None}

    def _news(self, regions: set, days: int = 3, limit: int = 8) -> list:
        if self._headlines is None:
            return []
        end = datetime.now(timezone.utc) + timedelta(minutes=5)
        try:
            items = self._headlines(end - timedelta(days=days), end)
        except Exception:
            log.exception("News unavailable")
            return []
        seen, result = set(), []
        for item in sorted(items, key=lambda i: (i.get("tier") or 4, -i["published_at"].timestamp())):
            title = item.get("title", "")
            tier, region = item.get("tier") or 4, item.get("region") or "global"
            if tier > 2 or title.lower() in seen or tier == 2 and region != "global" and region not in regions:
                continue
            seen.add(title.lower())
            result.append({"title": title, "source": item.get("source", ""), "url": item.get("url", ""), "tier": tier,
                           "category": item.get("category", ""), "region": item.get("region", ""), "published": _iso(item["published_at"])})
        return sorted(result[:limit], key=lambda i: i["published"], reverse=True)

    def glance(self, params=None):
        o = self.home({})
        p = o.get("portfolio") or {}
        goal = next(iter(o.get("goals") or []), None)
        return {"total": p.get("total"), "week": p.get("week"), "ytd": p.get("ytd"),
                "goal": goal and {"name": goal["name"], "funded": goal["funded"]},
                "next_free": (o.get("tax") or {}).get("next_free"), "move": (o.get("moves") or [None])[0], "asof": p.get("priced")}

    # calculators

    def calc_buy(self, body):
        amount = _amount(body.get("amount"))
        account = self.account()
        if account is None:
            raise ValueError("IBKR not connected")
        store = self._store()
        targets = {s: w for s, w in account.targets.items() if s != instruments.CASH}
        if not targets:
            raise ValueError("Set a target mix first (Portfolio → Mix)")
        fees = store.fees() if store else {}
        result = plan.purchase_plan(amount, account.holdings, account.prices, account.eurusd, targets, fees, fees.get("FX"),
                                    currencies=account.currencies)
        if result is None:
            waiting = [s for s in targets if s not in account.prices]
            raise ValueError(f"No price yet for {', '.join(waiting)}" if waiting else "A price or the EUR/USD rate is missing")
        return {**result, "targets": targets}

    def calc_sell(self, body):
        need = _amount(body.get("need"))
        today = self._today()
        try:
            day = date.fromisoformat(body.get("day") or today.isoformat())
            until = date.fromisoformat(body.get("until") or day.isoformat())
        except (TypeError, ValueError):
            raise ValueError("Dates are YYYY-MM-DD") from None
        day, until = max(day, today), max(until, day, today)
        if until > today + timedelta(days=3 * 365):
            raise ValueError("Plan at most three years ahead")
        account = self.account()
        if account is None or not account.positions:
            raise ValueError("IBKR not connected")
        lots, realised, history_from = self._lots(account)
        fee = self._fee(account)
        rebuild = min(max(int(_num(body.get("rebuild_days")) or 180), 30), 730)
        compared = sellplan.compare(lots, need, day, fee=fee, realised=realised, history_from=history_from,
                                    targets=account.targets, prices=panels._euro_closes(account), rebuild_days=rebuild)
        if compared["cheapest"] is None:
            raise ValueError("The holdings cannot raise that much")
        waits = sellplan.waiting(lots, need, day, until, fee=fee, realised=realised, history_from=history_from)
        mix = self._mix_closes(account)
        waiting_rows = []
        for wait in waits[1:]:
            saving = waits[0].cost - wait.cost
            odds = sellplan.move_odds(mix, sellplan.sessions_between(day, wait.day), saving / need) if mix is not None else None
            waiting_rows.append({**_plan(wait), "saving": saving, "break_even": saving / need,
                                 "odds": odds and {k: _iso(v) if k == "from" else v for k, v in odds.items()}})
        pairs = [{**p, "odds": p["odds"] and {k: _iso(v) if k == "from" else v for k, v in p["odds"].items()}} for p in compared["pairs"]]
        return {"need": need, "day": _iso(day), "until": _iso(until),
                "cheapest": _plan(compared["cheapest"]), "keep_mix": _plan(compared["keep_mix"]) if compared["keep_mix"] else None,
                "saving": compared.get("saving"), "shifted": compared.get("shifted"), "break_even": compared.get("break_even"),
                "pairs": pairs, "rebuild_days": rebuild, "waiting": waiting_rows}


def _dated(frame: pd.DataFrame, date: str, column: str) -> pd.Series:
    index = pd.DatetimeIndex(pd.to_datetime(frame[date]))
    series = pd.Series(pd.to_numeric(frame[column], errors="coerce").values,
                       index=index.tz_localize(None) if index.tz is None else index.tz_convert(None)).dropna()
    return series[~series.index.duplicated(keep="last")].sort_index()


def _recent(series: pd.Series, days: int) -> pd.Series:
    return series[series.index >= series.index[-1] - pd.Timedelta(days=days)]


def _weighted_index(closes: dict[str, pd.Series], weights: dict[str, float]) -> pd.Series | None:
    frame = pd.concat([closes[s] for s in weights], axis=1, join="inner").dropna()
    if frame.empty:
        return None
    frame.columns = list(weights)
    total = sum(weights.values())
    return sum((frame[s] / frame[s].iloc[0]) * w / total for s, w in weights.items())


def _risk(mix: pd.Series, sessions: int, at_risk: float, today: date, sell: date) -> dict | None:
    """What the money still invested could do by the sell day, from the current holdings' own history.

    Empirical: every overlapping window of today's holdings at past euro closes; p10/p50/p90 are percentiles of the
    window returns. The fan repeats that for shorter windows, so the cone shows how the range opens towards the sell day.
    """
    returns = sellplan.returns_over(mix, sessions)
    if len(returns) < 60:
        return {"sessions": sessions, "insufficient": True, "from": _iso(mix.index[0].date()), "days": len(mix)}
    fan = [[_iso(today), 0., 0., 0.]]
    for step in range(1, 9):
        n = max(1, round(sessions * step / 8))
        window = sellplan.returns_over(mix, n)
        if len(window) >= 60:
            fan.append([_iso(today + (sell - today) * step / 8), *(round(float(window.quantile(q)), 4) for q in (.1, .5, .9))])
    p10 = float(returns.quantile(.1))
    return {"sessions": sessions, "windows": len(returns), "independent": len(returns) // sessions,
            "from": _iso(mix.index[0].date()), "p10": p10, "p50": float(returns.quantile(.5)), "p90": float(returns.quantile(.9)),
            "p10_euros": p10 * at_risk, "at_risk": at_risk, "fan": fan}


def _goal_dict(goal) -> dict:
    return {"name": goal.name, "amount": goal.amount, "start": _iso(goal.start), "end": _iso(goal.end), "sell": _iso(goal.sell),
            "hard": goal.hard, "shrink": goal.shrink, "slip_months": goal.slip_months, "note": goal.note}


def _goal_from(body: dict, today: date) -> goal_rules.Goal:
    name = str(body.get("name") or "").strip()
    if not 0 < len(name) <= 40:
        raise ValueError("Name: 1 to 40 characters")
    amount = _amount(body.get("amount"))

    def day(key):
        text = body.get(key)
        if not text:
            return None
        try:
            return date.fromisoformat(str(text)[:10])
        except ValueError:
            raise ValueError(f"{key}: a date") from None
    start, end, sell = day("start"), day("end"), day("sell")
    if start and not end:
        end = start
    if end and not start:
        start = today
    if start and end and end < start:
        raise ValueError("The window ends before it starts")
    if end and end < today:
        raise ValueError("That date has passed")
    if sell and end and sell > end:
        raise ValueError("Sell on or before the window ends")
    shrink = _num(body.get("shrink")) or 0.
    slip = int(_num(body.get("slip_months")) or 0)
    if not 0 <= shrink < 1 or not 0 <= slip <= 36:
        raise ValueError("Shrink 0–99%, slip 0–36 months")
    return goal_rules.Goal(name, amount, start, end, sell, bool(body.get("hard")), shrink, slip, str(body.get("note") or "")[:200])


def _plan(p: sellplan.Plan) -> dict:
    return {"day": _iso(p.day), "sales": [vars(s) for s in p.sales], "proceeds": p.proceeds, "fees": p.fees, "tax": p.tax,
            "net": p.net, "cost": p.cost, "taxable_gain": p.taxable_gain, "exempt_gain": p.exempt_gain, "weights_after": p.weights_after}


def _amount(value) -> float:
    amount = _num(value)
    if amount is None or not 0 < amount <= 10_000_000:
        raise ValueError("Enter a positive amount in euros")
    return amount
