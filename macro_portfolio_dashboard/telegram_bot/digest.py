"""The bot's messages: markets every morning after a US session (without a sound), alerts for the account, and a
review on Sundays and on the 1st.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
import html

import pandas as pd

from macro_portfolio_dashboard.signals.readings import Readings
from macro_portfolio_dashboard.telegram_bot.transport import esc, minus

DAILY_FROM, DAILY_UNTIL = time(7, 30), time(12)   # local time, the US close is in by then
ALERT_HOURS = range(8, 22)
REVIEW_HOUR = 20
MOVE_Z = 2.                   # in units of its own recent volatility
MOVE_GAP_DAYS = 7             # days until a smaller one is reported again
MOVE_AGE_DAYS = 4             # so Friday's move still counts on Monday
FREE_DAYS = 7                 # days ahead
SELL_DAYS = 30                # days ahead
MIN_ODDS = .05                # leave out outcomes below this
INDEXES = (("SPY", "S&P 500"), ("NASDAQ", "Nasdaq"), ("DOW", "Dow"), ("EURO50", "Euro50"))
# label, Yahoo symbol (None is the ECB dollar rate), how the change is shown
MARKETS = (("S&P 500", "^GSPC", "%"), ("Nasdaq 100", "^NDX", "%"), ("Euro50", "^STOXX50E", "%"), ("US 10y", "^TNX", "bp"),
           ("VIX", "^VIX", "points"), ("EUR/USD", None, "%"), ("Brent", "BZ=F", "%"), ("Gold", "GC=F", "%"))


@dataclass(frozen=True)
class Event:
    key: str      # same while the condition holds, so it's sent once
    text: str
    view: str     # tab the button opens


def _eur(value: float) -> str:
    return minus(f"€{value:,.0f}")


def _signed_eur(value: float) -> str:
    value = round(value)
    return minus(f"{'+' if value >= 0 else '-'}€{abs(value):,.0f}")


def _pct(value: float | None, spec: str = "+.1%") -> str:
    return "—" if value is None else _signed(format(value, spec))


def _signed(text: str) -> str:
    """No sign when it rounds to zero."""
    return minus(text if any(digit in text for digit in "123456789") else text.lstrip("+-"))


def _day(value) -> str:
    day = pd.Timestamp(value)
    return f"{day.day} {day:%b}"


def daily_due(local: datetime, sent: str | None) -> bool:
    return DAILY_FROM <= local.time() < DAILY_UNTIL and sent != local.date().isoformat()


def reviews_due(local: datetime, sent: dict) -> list[str]:
    if local.hour < REVIEW_HOUR:
        return []
    due = []
    if local.weekday() == 6 and sent.get("week") != local.date().isoformat():
        due.append("week")
    if local.day == 1 and sent.get("month") != local.date().isoformat():
        due.append("month")
    return due


def events(home: dict, today: date) -> list[Event]:
    found = []
    buy = home.get("buy") or {}
    chosen = buy.get("chosen") or {}
    if buy.get("basis") == "cash" and chosen.get("orders"):
        orders = ", ".join(f"{o['quantity']} {o['symbol']}" for o in chosen["orders"])
        found.append(Event("cash", f"<b>Cash {_eur(buy['amount'])}</b>\nPlan {esc(orders)} · {_eur(chosen['spent'])}"
                                   f" · fees €{chosen['fees']:.2f}", "home"))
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


def move(home: dict, last: dict, today: date) -> dict | None:
    """Unusual days come in clusters, so for a week only a bigger one counts."""
    p = home.get("portfolio") or {}
    if p.get("day_z") is None or abs(p["day_z"]) < MOVE_Z:
        return None
    day = date.fromisoformat(p["priced"])
    # today's bar can still be open
    if not 0 < (today - day).days <= MOVE_AGE_DAYS or last.get("t") == p["priced"]:
        return None
    if last and (day - date.fromisoformat(last["t"])).days < MOVE_GAP_DAYS and abs(p["day"]) <= abs(last["r"]):
        return None
    return {"t": p["priced"], "r": p["day"]}


@dataclass(frozen=True)
class Funds:
    """Euro closes and shares by symbol, and dollars per euro by day."""
    closes: dict
    shares: dict
    in_dollars: frozenset = frozenset()
    eurusd: pd.Series | None = None

    def change(self, start: pd.Timestamp, end: pd.Timestamp) -> tuple[dict, float | None]:
        """Euros made per fund between the two days, and how much of it came from the dollar."""
        made, dollar = {}, None
        for symbol, shares in self.shares.items():
            closes = self.closes.get(symbol)
            base = None if closes is None else _before(closes.dropna(), start)
            if base is None:
                continue
            last = closes.dropna().loc[:end].iloc[-1]
            made[symbol] = float(shares * (last - base))
            if symbol in self.in_dollars and self.eurusd is not None:
                rate, now = _before(self.eurusd, start), self.eurusd.loc[:end]
                if rate is not None and len(now):
                    dollar = (dollar or 0.) + float(shares * last * (1 - now.iloc[-1] / rate))
        return made, dollar


def _by_fund(made: dict) -> str:
    return " · ".join(f"{esc(symbol)} {_signed_eur(value)}" for symbol, value in made.items())


def move_event(found: dict, day_eur: float, funds: Funds | None) -> Event:
    day = pd.Timestamp(found["t"])
    text = f"<b>Account {_signed_eur(day_eur)}</b> ({_pct(found['r'])}) on {_day(day)}"
    made = funds.change(day, day)[0] if funds else {}
    return Event(f"move:{found['t']}", text + ("\n" + _by_fund(made) if made else ""), "portfolio")


def _level(value: float, unit: str) -> str:
    if unit == "bp":
        return f"{value:.2f}%"
    return f"{value:,.0f}" if value >= 1000 else f"{value:.1f}" if value >= 10 else f"{value:.3f}"


def _change(value: float, base: float | None, unit: str) -> str:
    if base is None:
        return "—"
    if unit == "bp":
        return _signed(f"{(value - base) * 100:+.0f}bp")
    return _signed(f"{value - base:+.1f}") if unit == "points" else _pct(value / base - 1)


def _tape(series: dict, session: date) -> tuple[str | None, list[str]]:
    end = pd.Timestamp(session)
    monday = end - pd.Timedelta(days=end.weekday())
    rows, notes = [("", "Last", "Day", "Week")], []
    for label, _, unit in MARKETS:
        closes = series.get(label)
        closes = None if closes is None else closes.dropna().loc[:end]
        if closes is None or closes.empty:
            notes.append(f"no {label}")
            continue
        last, day = closes.iloc[-1], closes.index[-1]
        rows.append((label, _level(last, unit), _change(last, _before(closes, day), unit), _change(last, _before(closes, monday), unit)))
        if day < end:
            notes.append(f"{label} to {_day(day)}")
    return (_table(rows) if len(rows) > 1 else None), notes


def fed_odds(history: pd.DataFrame | None, today: date) -> list[str]:
    """At the next meeting and in six months, with the odds a week before."""
    if history is None or history.empty:
        return []
    frame = history.assign(at=pd.to_datetime(history["fetched_at"], utc=True, errors="coerce"),
                           day=pd.to_datetime(history["meeting_date"], errors="coerce")).dropna(subset=["at", "day"])
    if frame.empty:
        return []
    latest = frame["at"].max()
    outcomes = (("cut", "prob_ease"), ("hold", "prob_no_change"), ("hike", "prob_hike"))
    lines = []
    for horizon in ("nearest", "six_month"):
        now = frame[(frame["at"] == latest) & (frame["horizon"] == horizon) & (frame["day"] >= pd.Timestamp(today))]
        if now.empty:
            continue
        now = now.iloc[0]
        age = latest - frame["at"]
        before = frame[(frame["day"] == now["day"]) & (age >= pd.Timedelta(days=6.5)) & (age <= pd.Timedelta(days=10))]
        before = before.sort_values("at").iloc[-1] if len(before) else None
        shown = [(name, column) for name, column in outcomes
                 if max(now[column], 0 if before is None else before[column]) >= MIN_ODDS]
        line = f"Fed {_day(now['day'])}: " + ", ".join(f"{name} {now[column]:.0%}" for name, column in shown)
        if before is not None:
            line += " · week ago " + ", ".join(f"{before[column]:.0%}" for _, column in shown)
        lines.append(line)
    if lines and (today - latest.date()).days > 1:
        lines[-1] += f" · odds of {_day(latest.tz_localize(None))}"
    return lines


def _link(story: dict) -> str:
    url = story.get("url") or ""
    title = esc(story["title"])
    return f'<a href="{html.escape(url)}">{title}</a>' if url.startswith(("https://", "http://")) else title


def daily(session: date, today: date, series: dict, odds: list[str], news: dict, dates: tuple[list, list], issues: list[str]) -> str | None:
    """None when there are no prices and no headlines."""
    table, notes = _tape(series, session)
    stories = news.get("stories") or []
    if table is None and not stories:
        return None
    blocks = [f"<b>{session:%a} {_day(session)}</b>" + (f"\n{_link(news['closing'])}" if news.get("closing") else "")]
    if table:
        blocks.append(table + ("\n" + esc(" · ".join(notes)) if notes else ""))
    if odds:
        blocks.append("\n".join(odds))
    if stories:
        blocks.append("\n".join(f"• {_link(story)} · {esc(story['source'])}" for story in stories))
    agenda, missing = dates
    if agenda:
        blocks.append("Next: " + " · ".join(f"{esc(event)} {'today' if day == today else _day(day)}" for day, event in agenda))
    warnings = list(issues)
    if not stories and news.get("failed"):
        warnings.append("No headlines: " + ", ".join(dict.fromkeys(news["failed"])) + " failed")
    if missing:
        warnings.append("No dates: " + ", ".join(missing) + " failed")
    if warnings:
        blocks.append("\n".join("⚠️ " + esc(text) for text in warnings))
    return "\n\n".join(blocks)


def _before(series: pd.Series, day: pd.Timestamp):
    """The last value before `day`."""
    prior = series.loc[:day - pd.Timedelta(days=1)]
    return None if prior.empty else prior.iloc[-1]


def _table(rows: list[tuple]) -> str:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = [" ".join(cell.ljust(w) if i == 0 else cell.rjust(w) for i, (cell, w) in enumerate(zip(row, widths))).rstrip()
             for row in rows]
    return "<pre>" + esc("\n".join(lines)) + "</pre>"


def review(result: Readings, holdings: pd.Series | None, total: float | None, period: str, cutoff: date,
           funds: Funds | None = None) -> str | None:
    """What each fund made in euros, then today's mix against the indices."""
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
    rows, notes = [("", *labels)], []
    for label, closes in series:
        closes = closes.dropna().loc[:end]
        bases = [_before(closes, anchor) for anchor in anchors]
        if not len(closes) or bases[0] is None:
            continue
        rows.append((label, *["—" if base is None else _pct(closes.iloc[-1] / base - 1) for base in bases]))
        if closes.index[-1].normalize() < end:
            notes.append(f"{label} to {_day(closes.index[-1])}")
    lines = [title + (f" · {_eur(total)}" if total is not None else "")]
    # the mix ends on the last day every fund traded, so its euros do too
    held = None if holdings is None else holdings.dropna().loc[:end]
    made, dollar = funds.change(start, end if held is None or held.empty else held.index[-1]) if funds else ({}, None)
    if made:
        lines.append(f"<b>{_signed_eur(sum(made.values()))}</b> · {_by_fund(made)}")
        if dollar is not None:
            lines.append(f"of which dollar {_signed_eur(dollar)}")
    lines.append(_table(rows))
    if notes:
        lines.append(esc(" · ".join(notes)))
    return "\n".join(lines)
