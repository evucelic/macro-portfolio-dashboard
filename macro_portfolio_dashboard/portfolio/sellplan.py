"""Which shares to sell for an amount, and whether waiting for a lot to turn tax-free pays off. Tax rules are in
tax.py. Prices are today's for every day, so the risk of waiting comes from history.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import math

import numpy as np
import pandas as pd

from macro_portfolio_dashboard.portfolio import plan, tax

SESSIONS_PER_YEAR = 252


@dataclass
class Sale:
    symbol: str
    shares: int
    proceeds: float       # euros before fees
    cost: float
    taxable_gain: float
    exempt_gain: float
    fee: float


@dataclass
class Plan:
    day: date
    sales: list[Sale]
    proceeds: float
    fees: float
    tax: float            # extra tax for the year
    net: float
    taxable_gain: float
    exempt_gain: float
    weights_after: dict = field(default_factory=dict)

    @property
    def cost(self) -> float:
        return self.tax + self.fees

    @property
    def shares(self) -> dict:
        return {sale.symbol: sale.shares for sale in self.sales}


def queues(lots: list[tax.Lot]) -> dict[str, list[tax.Lot]]:
    result: dict[str, list[tax.Lot]] = {}
    for lot in lots:
        if lot.quantity > 1e-9:
            result.setdefault(lot.symbol, []).append(lot)
    return result


def unit_price(queue: list[tax.Lot]) -> float:
    quantity = sum(lot.quantity for lot in queue)
    return sum(lot.value for lot in queue) / quantity if quantity else 0.


def _taxable(lot: tax.Lot, day: date, history_from: date | None) -> bool:
    free = lot.free_from(history_from)
    return free is None or day < free


def ladder(queue: list[tax.Lot], day: date, history_from: date | None, limit: int | None = None):
    price = unit_price(queue)
    held = math.floor(sum(lot.quantity for lot in queue) + 1e-9)
    count = held if limit is None else min(held, limit)
    rows = np.zeros((count + 1, 4))
    index, left = 0, queue[0].quantity if queue else 0.
    for k in range(1, count + 1):
        need, taxable, exempt, cost = 1., 0., 0., 0.
        while need > 1e-9 and index < len(queue):
            lot = queue[index]
            used = min(need, left)
            share_cost = lot.cost / lot.quantity * used
            gain = price * used - share_cost
            if _taxable(lot, day, history_from):
                taxable += gain
            else:
                exempt += gain
            cost += share_cost
            need -= used
            left -= used
            if left <= 1e-9:
                index += 1
                left = queue[index].quantity if index < len(queue) else 0.
        rows[k] = rows[k - 1] + (price, taxable, exempt, cost)
    return rows


def fee_model(currencies: dict, eurusd: float | None, overrides: dict | None = None):
    overrides = overrides or {}
    fx_minimum, fx_rate = overrides.get("FX") or plan.DEFAULT_FX

    def fee(symbol: str, value: float) -> float:
        if value <= 0:
            return 0.
        currency = currencies.get(symbol, plan.REPORT_CURRENCY)
        minimum, rate = overrides.get(symbol) or plan.DEFAULT_FEES.get(currency, plan.DEFAULT_FEES[plan.REPORT_CURRENCY])
        charged = max(plan.to_euros(minimum, currency, eurusd) or minimum, rate * value)
        if currency != plan.REPORT_CURRENCY:
            charged += max(fx_minimum, fx_rate * value)
        return charged
    return fee


def _year_realised(realised, day: date) -> float:
    return sum(gain for when, gain in realised if when.year == day.year)


def extra_tax(taxable_gain: float, already: float) -> float:
    """After the year's earlier gains and losses."""
    return tax.RATE * (max(0., already + taxable_gain) - max(0., already))


def _build(day, picks, ladders, fee, already, held_values) -> Plan:
    sales = []
    for symbol, shares in picks.items():
        if shares <= 0:
            continue
        proceeds, taxable, exempt, cost = ladders[symbol][shares]
        sales.append(Sale(symbol, int(shares), float(proceeds), float(cost), float(taxable), float(exempt),
                          float(fee(symbol, proceeds))))
    proceeds = sum(s.proceeds for s in sales)
    fees = sum(s.fee for s in sales)
    taxable = sum(s.taxable_gain for s in sales)
    owed = extra_tax(taxable, already)
    after = {symbol: value - sum(s.proceeds for s in sales if s.symbol == symbol) for symbol, value in held_values.items()}
    total = sum(after.values())
    weights = {symbol: value / total for symbol, value in after.items()} if total > 0 else {}
    return Plan(day, sales, proceeds, fees, owed, proceeds - fees - owed, taxable,
                sum(s.exempt_gain for s in sales), weights)


def cheapest(lots: list[tax.Lot], need: float, day: date, *, fee, realised=(), history_from: date | None = None,
             allowed: set | None = None) -> dict[int, Plan]:
    """The cheapest plan for each number of orders. Searched over rounded proceeds, then recalculated from the share
    counts.
    """
    by_symbol = {s: q for s, q in queues(lots).items() if allowed is None or s in allowed}
    held_values = {s: sum(lot.value for lot in q) for s, q in queues(lots).items()}
    if not by_symbol or need <= 0 or need > sum(held_values[s] for s in by_symbol):
        return {}
    already = _year_realised(realised, day)
    top_price = max(unit_price(q) for q in by_symbol.values())
    cap = int(math.ceil((need + 50 + 10 * len(by_symbol)) / (1 - tax.RATE) + top_price)) + 1
    ladders, scores, steps = {}, {}, {}
    for symbol, queue in by_symbol.items():
        price = unit_price(queue)
        if price <= 0:
            continue
        rows = ladder(queue, day, history_from, limit=int(cap / price) + 1)
        ladders[symbol] = rows
        fees = np.array([fee(symbol, p) for p in rows[:, 0]])
        # on the gain alone, the year's losses are applied when the plan is recalculated
        scores[symbol] = tax.RATE * rows[:, 1] + fees
        steps[symbol] = np.floor(rows[:, 0]).astype(int)
    symbols = list(ladders)
    orders = len(symbols)
    best = np.full((orders + 1, cap + 1), np.inf)
    best[0, 0] = 0.
    choices = []
    for symbol in symbols:
        nxt = best.copy()
        pick = np.zeros(best.shape, dtype=int)
        for k in range(1, len(ladders[symbol])):
            shift = steps[symbol][k]
            if shift > cap:
                break
            candidate = best[:-1, :cap + 1 - shift] + scores[symbol][k]
            target = nxt[1:, shift:]
            better = candidate < target
            target[better] = candidate[better]
            pick[1:, shift:][better] = k
        choices.append(pick)
        best = nxt
    plans = {}
    for count in range(1, orders + 1):
        found = first = None
        # rounding down loses under a euro per order
        floor = max(0, int(need) - count - 1)
        for bucket in floor + np.nonzero(np.isfinite(best[count, floor:]))[0]:
            picks, o, b = {}, count, int(bucket)
            for symbol, pick in zip(reversed(symbols), reversed(choices)):
                k = int(pick[o, b])
                if k:
                    picks[symbol] = k
                    o, b = o - 1, b - steps[symbol][k]
            result = _build(day, picks, ladders, fee, already, held_values)
            if result.net + 1e-9 < need or len(result.sales) != count:
                continue
            # don't oversell just to realise a loss, one extra share is fine
            first = first if first is not None else result.proceeds
            if result.proceeds > first + top_price:
                break
            if found is None or (round(result.cost, 9), result.proceeds) < (round(found.cost, 9), found.proceeds):
                found = result
        if found is not None:
            plans[count] = found
    return plans


def keep_mix(lots: list[tax.Lot], need: float, day: date, *, fee, realised=(), history_from: date | None = None,
             targets: dict | None = None) -> Plan | None:
    """Sells one share at a time from the listing furthest above its weight, to compare with the cheapest plan."""
    by_symbol = queues(lots)
    held_values = {s: sum(lot.value for lot in q) for s, q in by_symbol.items()}
    total = sum(held_values.values())
    if total <= 0 or need <= 0:
        return None
    weights = {s: (targets or {}).get(s) for s in by_symbol}
    if any(w is None for w in weights.values()):
        weights = {s: v / total for s, v in held_values.items()}
    share = sum(weights.values())
    weights = {s: w / share for s, w in weights.items()} if share else weights
    price = {s: unit_price(q) for s, q in by_symbol.items()}
    ladders = {s: ladder(q, day, history_from) for s, q in by_symbol.items()}
    already = _year_realised(realised, day)
    picks = {s: 0 for s in by_symbol}
    while True:
        result = _build(day, picks, ladders, fee, already, held_values)
        if result.net + 1e-9 >= need:
            return result
        left = {s: held_values[s] - picks[s] * price[s] for s in by_symbol}
        remaining = sum(left.values())
        open_ = [s for s in by_symbol if picks[s] + 1 < len(ladders[s])]
        if not open_:
            return None
        symbol = max(open_, key=lambda s: left[s] - weights[s] * remaining)
        picks[symbol] += 1


def free_calendar(lots: list[tax.Lot], today: date, history_from: date | None) -> list[dict]:
    rows = []
    for lot in lots:
        free = lot.free_from(history_from)
        if free is not None and today < free and lot.quantity > 1e-9:
            rows.append({"day": free, "symbol": lot.symbol, "shares": lot.quantity, "gain": lot.gain,
                         "undated": lot.bought is None})
    return sorted(rows, key=lambda row: (row["day"], row["symbol"]))


def best_plan(plans: dict[int, Plan]) -> Plan | None:
    return min(plans.values(), key=lambda p: (p.cost, p.proceeds)) if plans else None


def waiting(lots: list[tax.Lot], need: float, start: date, until: date, *, fee, realised=(),
            history_from: date | None = None) -> list[Plan]:
    """Also checks each later day when a lot turns tax-free. A new year alone changes nothing, the rate is the same.
    """
    days = {start}
    days.update(row["day"] for row in free_calendar(lots, start, history_from) if start < row["day"] <= until)
    result = []
    for day in sorted(days):
        found = best_plan(cheapest(lots, need, day, fee=fee, realised=realised, history_from=history_from))
        if found is not None and (not result or found.cost < result[-1].cost - .01):
            result.append(found)
    return result


def sessions_between(start: date, end: date) -> int:
    return max(1, round((end - start).days * SESSIONS_PER_YEAR / 365))


def returns_over(series: pd.Series, sessions: int) -> pd.Series:
    series = series.dropna()
    return (series / series.shift(sessions) - 1).dropna()


def move_odds(series: pd.Series, sessions: int, threshold: float) -> dict | None:
    """Windows overlap, so they aren't independent."""
    moves = returns_over(series, sessions)
    if len(moves) < 2 * sessions or len(moves) < 60:
        return None
    return {"share_worse": float((moves < -threshold).mean()), "p10": float(moves.quantile(.1)),
            "p50": float(moves.quantile(.5)), "p90": float(moves.quantile(.9)),
            "windows": len(moves), "independent": len(moves) // sessions, "from": moves.index[0].date()}


def relative_odds(keep: pd.Series, sold: pd.Series, sessions: int, threshold: float) -> dict | None:
    both = pd.concat([keep, sold], axis=1, join="inner").dropna()
    if both.empty:
        return None
    return move_odds(both.iloc[:, 0] / both.iloc[:, 1], sessions, threshold)


def break_even(saving: float, amount: float) -> float | None:
    """The price move that would cancel the saving."""
    return saving / amount if amount > 0 else None


def compare(lots: list[tax.Lot], need: float, day: date, *, fee, realised=(), history_from: date | None = None,
            targets: dict | None = None, prices: dict[str, pd.Series] | None = None, rebuild_days: int = 180) -> dict:
    """The cheapest plan against keeping the mix. The saving is lost if the kept fund trails the sold one by more
    than the break-even.
    """
    plans = cheapest(lots, need, day, fee=fee, realised=realised, history_from=history_from)
    low = best_plan(plans)
    neutral = keep_mix(lots, need, day, fee=fee, realised=realised, history_from=history_from, targets=targets)
    result = {"plans": plans, "cheapest": low, "keep_mix": neutral, "pairs": []}
    if low is None or neutral is None:
        return result
    saving = neutral.cost - low.cost
    result["saving"] = saving
    sold_more = {s.symbol: s.proceeds for s in low.sales}
    kept_more = {s.symbol: s.proceeds for s in neutral.sales}
    shifted = {s: kept_more.get(s, 0.) - sold_more.get(s, 0.) for s in set(sold_more) | set(kept_more)}
    kept = {s: v for s, v in shifted.items() if v > 1}
    sold = {s: -v for s, v in shifted.items() if v < -1}
    amount = sum(kept.values())
    result["shifted"] = amount
    result["break_even"] = break_even(saving, amount)
    sessions = sessions_between(day, day + timedelta(days=rebuild_days))
    for keep_symbol in kept:
        for sold_symbol in sold:
            row = {"keep": keep_symbol, "sold": sold_symbol, "sessions": sessions, "odds": None}
            if prices and keep_symbol in prices and sold_symbol in prices and result["break_even"] is not None:
                row["odds"] = relative_odds(prices[keep_symbol], prices[sold_symbol], sessions, result["break_even"])
            result["pairs"].append(row)
    return result
