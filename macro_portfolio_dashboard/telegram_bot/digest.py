"""What the bot writes on its own schedule: the daily close and the week and month reviews.

A close lists the day's figures and any new event (cash to invest, an unusual move, a lot turning tax-free,
a goal falling short or near its sale). It arrives silently unless an event is new, so the sound means "look".
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time

import pandas as pd

from macro_portfolio_dashboard.signals.readings import Readings, usable
from macro_portfolio_dashboard.telegram_bot.transport import esc, minus

CLOSE_AT = time(22, 30)       # local: after the NYSE close, so every held fund has its day's price
REVIEW_HOUR = 20
MOVE_DAYS = 3                 # an unusual day is news for this long
FREE_DAYS = 7                 # a lot turning tax-free is announced this far ahead
SELL_DAYS = 30                # a goal's sale is announced this far ahead
INDEXES = (("SPY", "S&P 500"), ("NASDAQ", "Nasdaq"), ("DOW", "Dow"), ("EURO50", "Euro50"))


@dataclass(frozen=True)
class Event:
    key: str      # stays the same while the condition holds; announced once, the first time it appears
    text: str
    view: str     # dashboard tab the event's button opens


def _eur(value: float) -> str:
    return minus(f"€{value:,.0f}")


def _signed_eur(value: float) -> str:
    return minus(f"{'+' if value >= 0 else '-'}€{abs(value):,.0f}")


def _pct(value: float | None, spec: str = "+.1%") -> str:
    return "—" if value is None else minus(format(value, spec))


def _day(value) -> str:
    day = pd.Timestamp(value)
    return f"{day.day} {day:%b}"


def close_due(local: datetime, sent: str | None) -> bool:
    """After CLOSE_AT, once per local date; `sent` is the ISO date of the last close handled."""
    return local.time() >= CLOSE_AT and sent != local.date().isoformat()


def reviews_due(local: datetime, sent: dict) -> list[str]:
    """Week review on Sunday evening, month review on the evening of the 1st, once each."""
    if local.hour < REVIEW_HOUR:
        return []
    due = []
    if local.weekday() == 6 and sent.get("week") != local.date().isoformat():
        due.append("week")
    if local.day == 1 and sent.get("month") != local.date().isoformat():
        due.append("month")
    return due


def events(home: dict, today: date) -> list[Event]:
    """Every condition worth a look that holds today, from the dashboard's own Home payload."""
    found = []
    buy = home.get("buy") or {}
    chosen = buy.get("chosen") or {}
    if buy.get("basis") == "cash" and chosen.get("orders"):
        orders = ", ".join(f"{o['quantity']} {o['symbol']}" for o in chosen["orders"])
        found.append(Event("cash", f"Cash {_eur(buy['amount'])} · plan {esc(orders)} {_eur(chosen['spent'])}", "home"))
    for move in home.get("moves") or []:
        if (today - date.fromisoformat(move["t"])).days > MOVE_DAYS:
            continue
        text = f"{esc(move['name'])} {_pct(move['r'])} on {_day(move['t'])} ({minus(format(move['z'], '+.1f'))}σ)"
        if move.get("headlines"):
            text += " · " + esc(move["headlines"][0]["title"][:110])
        found.append(Event(f"move:{move['name']}:{move['t']}", text, "home"))
    free = (home.get("tax") or {}).get("next_free")
    if free and 0 <= (date.fromisoformat(free["day"]) - today).days <= FREE_DAYS:
        found.append(Event(f"free:{free['day']}:{free['symbol']}",
                           f"{esc(free['symbol'])} tax-free from {_day(free['day'])} · {_signed_eur(free['gain'])} gain", "portfolio"))
    for goal in home.get("goals") or []:
        name = esc(goal["name"])
        if goal.get("p10_euros") is not None and goal.get("claimed") is not None:
            bad = goal["claimed"] + goal["p10_euros"]
            if goal.get("funded", 0) >= 1 and bad < goal["amount"]:
                found.append(Event(f"short:{goal['name']}", f"{name} bad case {_eur(bad)} of {_eur(goal['amount'])}", "goals"))
        sell = goal.get("sell_day")
        if sell and 0 <= (date.fromisoformat(sell) - today).days <= SELL_DAYS and goal.get("to_sell"):
            found.append(Event(f"sell:{goal['name']}:{sell}", f"{name} sale {_day(sell)} · {_eur(goal['to_sell'])} of shares", "goals"))
    return found


def _markets(result: Readings | None) -> str:
    if result is None:
        return ""
    by_name = {s.name: s for s in result.subsignals}
    parts = []
    market = by_name.get("market_dip")
    changes = market.metrics.get("index_changes", {}) if market else {}
    for key, label in (INDEXES[0], INDEXES[3]):
        if key in changes:
            parts.append(f"{label} {_pct(changes[key]['changes'][0])}")
    if usable(by_name.get("vix")):
        parts.append(f"VIX {by_name['vix'].score:.1f}")
    return " · ".join(parts)


def close(home: dict, result: Readings | None, new: list[Event], today: date) -> str:
    lines = []
    p = home.get("portfolio") or {}
    if p.get("total") is not None:
        head = f"<b>{_eur(p['total'])}</b>"
        if p.get("day_eur") is not None:
            head += f" {_signed_eur(p['day_eur'])} ({_pct(p.get('day'))})"
        head += f" · week {_pct(p.get('week'))} · YTD {_pct(p.get('ytd'))}"
        if p.get("priced") and p["priced"] != today.isoformat():
            head += f" · prices {_day(p['priced'])}"
        lines.append(head)
    markets = _markets(result)
    if markets:
        lines.append(markets)
    if new:
        lines.append("")
        lines += [event.text for event in new]
    lines += ["⚠️ " + esc(issue) for issue in home.get("issues") or []]
    return "\n".join(lines or ["No portfolio or market data"])


def _before(series: pd.Series, day: pd.Timestamp):
    """The last value before `day`: the base a change over a period starting that day is measured from."""
    prior = series.loc[:day - pd.Timedelta(days=1)]
    return None if prior.empty else prior.iloc[-1]


def _table(rows: list[tuple]) -> str:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = [" ".join(cell.ljust(w) if i == 0 else cell.rjust(w) for i, (cell, w) in enumerate(zip(row, widths))).rstrip()
             for row in rows]
    return "<pre>" + esc("\n".join(lines)) + "</pre>"


def _vix(result: Readings) -> pd.Series | None:
    signal = next((s for s in result.subsignals if s.name == "vix"), None)
    frame = signal.history if signal is not None else None
    if frame is None or frame.empty or "vix" not in frame or "date" not in frame:
        return None
    return pd.Series(pd.to_numeric(frame["vix"], errors="coerce").to_numpy(), index=pd.to_datetime(frame["date"])).dropna().sort_index()


def review(result: Readings, holdings: pd.Series | None, total: float | None, period: str, cutoff: date) -> str | None:
    """Week or month through `cutoff`: today's holdings as if held throughout (in €) beside the indices, each from a fixed start."""
    market = next((s for s in result.subsignals if s.name == "market_dip"), None)
    if market is None or market.history is None or "SPY" not in market.history:
        return None
    spy = market.history["SPY"].dropna().loc[:pd.Timestamp(cutoff)]
    if spy.empty:
        return None
    end = spy.index[-1]
    year = end.replace(month=1, day=1)
    if period == "week":
        start = spy.loc[end - pd.Timedelta(days=end.weekday()):].index[0]
        title = f"<b>Week</b> · {_day(start)}–{_day(end)} {end:%Y}"
        labels, anchors = ("Week", "MTD", "YTD"), (start, end.replace(day=1), year)
    else:
        start = end.replace(day=1)
        title = f"<b>{end:%B %Y}</b>"
        labels, anchors = ("Month", "YTD", "1Y"), (start, year, start - pd.DateOffset(months=11))
    series = [("Current mix", holdings)] if holdings is not None else []
    series += [(label, market.history[key]) for key, label in INDEXES if key in market.history]
    vix = _vix(result)
    rows, notes = [("", *labels)], []
    for label, closes in series:
        closes = closes.dropna().loc[:end]
        bases = [_before(closes, anchor) for anchor in anchors]
        if not len(closes) or bases[0] is None:
            continue
        rows.append((label, *["—" if base is None else _pct(closes.iloc[-1] / base - 1) for base in bases]))
        if closes.index[-1].normalize() < end:
            notes.append(f"{label} to {_day(closes.index[-1])}")
    lines = [title + (f" · {_eur(total)}" if total is not None else ""), _table(rows)]
    if vix is not None and len(vix.loc[:end]):
        vix = vix.loc[:end]
        base = _before(vix, anchors[0])
        lines.append(f"VIX {vix.iloc[-1]:.1f}" + ("" if base is None else f" ({minus(f'{vix.iloc[-1] - base:+.1f}')})"))
    if notes:
        lines.append(esc(" · ".join(notes)))
    return "\n".join(lines)
