from __future__ import annotations

from decimal import Decimal
from itertools import combinations
import math

import pandas as pd

from buysignal.portfolio.instruments import INSTRUMENTS

REPORT_CURRENCY = "EUR"
MIN_MONTH_CLOSES = 10   # fewer sessions aren't a month's average
MIN_NOISE_MONTHS = 6    # months needed to know the normal spread
IBKR = {"tiered": {"EUR": (1.25, .0005), "USD": (1.70, .0005)},
        "fixed": {"EUR": (3.00, .0005), "USD": (4.00, .0005)}}
DEFAULT_FEES = IBKR["tiered"]
DEFAULT_FX = (0., .0003)   # automatic conversion, 0.03% (euros, share)
MAX_FEE_SHARE = .005    # skip plans with higher fees than this


def allocation(holdings: dict, quotes, eurusd: float | None, targets: dict | None = None) -> dict | None:
    targets = targets or {}
    prices = {q["symbol"]: q.get("price") for q in quotes}
    rows = []
    for instrument in INSTRUMENTS:
        held = holdings.get(instrument.symbol)
        if not held and instrument.symbol not in targets:
            continue
        value = 0.
        if held:
            price = prices.get(instrument.symbol)
            if price is None:
                return None
            value = float(held["quantity"]) * float(price)
            if instrument.currency == "USD":
                if not eurusd:
                    return None
                value /= eurusd
            elif instrument.currency != REPORT_CURRENCY:
                return None
        rows.append({"symbol": instrument.symbol, "value": value})
    total = sum(row["value"] for row in rows)
    if total <= 0:
        return None
    for row in rows:
        row["weight"] = row["value"] / total
        row["target"] = targets.get(row["symbol"], 0.) if targets else None
        row["gap"] = row["value"] - row["target"] * total if targets else None
    destination = min(rows, key=lambda row: row["gap"])["symbol"] if targets else None
    return {"rows": rows, "total": total, "destination": destination, "eurusd": eurusd}


def month_noise(closes: pd.Series) -> float | None:
    if closes is None or closes.empty:
        return None
    groups = closes.groupby(closes.index.to_period("M"))
    relative = (closes / groups.transform("mean") - 1)[groups.transform("count") >= MIN_MONTH_CLOSES]
    if relative.index.to_period("M").nunique() < MIN_NOISE_MONTHS:
        return None
    return float(relative.std())


def scorecard(purchases, closes: dict) -> dict:
    rows, squares = [], 0.
    paid = fees = Decimal(0)
    for item in sorted(purchases, key=lambda p: (p["trade_date"], p["id"])):
        if item.get("voided_at"):
            continue
        cost = Decimal(item["quantity"]) * Decimal(item["price"])
        paid, fees = paid + cost, fees + Decimal(item["fees"])
        row = {"date": item["trade_date"], "symbol": item["symbol"], "price": float(item["price"]),
               "average": None, "diff": None, "complete": False,
               "fee_share": float(Decimal(item["fees"]) / cost) if cost else None}
        series = closes.get(item["symbol"])
        if series is not None and not series.empty:
            month = pd.Timestamp(item["trade_date"]).to_period("M")
            within = series[series.index.to_period("M") == month]
            row["complete"] = bool(series.index[-1].to_period("M") > month) and len(within) >= MIN_MONTH_CLOSES
            if len(within):
                row["average"] = float(within.mean())
                row["diff"] = row["price"] / row["average"] - 1
            noise = month_noise(series)
            row["noise"] = noise
        rows.append(row)
    judged = [row for row in rows if row["complete"] and row["diff"] is not None and row.get("noise")]
    summary = None
    if judged:
        count = len(judged)
        squares = sum(row["noise"] ** 2 for row in judged)
        mean = sum(row["diff"] for row in judged) / count
        chance = 2 * math.sqrt(squares) / count
        summary = {"count": count, "mean": mean, "chance": chance,
                   "below": sum(row["diff"] < 0 for row in judged),
                   "verdict": "within chance" if abs(mean) <= chance else "better than chance" if mean < 0 else "worse than chance"}
    return {"rows": rows, "summary": summary, "fee_share": float(fees / paid) if paid else None,
            "fees": float(fees), "count": len(rows)}


def _euro_prices(quotes, eurusd: float | None, symbols) -> dict | None:
    prices = {q["symbol"]: q.get("price") for q in quotes}
    result = {}
    for instrument in INSTRUMENTS:
        if instrument.symbol not in symbols:
            continue
        price = prices.get(instrument.symbol)
        if price is None or (instrument.currency == "USD" and not eurusd) or instrument.currency not in ("USD", REPORT_CURRENCY):
            return None
        result[instrument.symbol] = float(price) / eurusd if instrument.currency == "USD" else float(price)
    return result


def order_cost(instrument, quantity: int, price_eur: float, eurusd: float | None, fees: dict, fx: tuple) -> dict:
    minimum, rate = fees.get(instrument.symbol) or DEFAULT_FEES[instrument.currency]
    value = quantity * price_eur
    rate_to_eur = 1 / eurusd if instrument.currency == "USD" else 1.
    commission = max(minimum * rate_to_eur, rate * value)
    conversion = max(fx[0], fx[1] * (value + commission)) if instrument.currency != REPORT_CURRENCY else 0.
    return {"value": value, "commission": commission, "conversion": conversion, "total": value + commission + conversion}


def purchase_plan(cash: float, holdings: dict, quotes, eurusd: float | None, targets: dict,
                  fees: dict | None = None, fx: tuple | None = None, max_fee_share: float = MAX_FEE_SHARE) -> dict | None:
    fees, fx = fees or {}, fx or DEFAULT_FX
    symbols = set(targets) | set(holdings)
    prices = _euro_prices(quotes, eurusd, symbols)
    if prices is None or not targets:
        return None
    by_symbol = {i.symbol: i for i in INSTRUMENTS}
    held = {s: float(holdings[s]["quantity"]) * prices[s] if s in holdings else 0. for s in symbols}
    base = sum(held.values())

    def off_mix(values):
        total = sum(values.values())
        return max(abs(values[s] / total - targets.get(s, 0.)) for s in symbols) if total else None

    def cost(symbol, quantity):
        return order_cost(by_symbol[symbol], quantity, prices[symbol], eurusd, fees, fx)

    options = {}
    buyable = [s for s in (i.symbol for i in INSTRUMENTS) if targets.get(s, 0) > 0]
    for size in range(1, len(buyable) + 1):
        for group in combinations(buyable, size):
            quantity = {s: 1 for s in group}
            if sum(cost(s, 1)["total"] for s in group) > cash:
                continue
            while True:
                spent = sum(cost(s, q)["total"] for s, q in quantity.items())
                wanted = sorted(group, key=lambda s: held[s] + quantity[s] * prices[s] - targets[s] * (base + cash))
                step = next((s for s in wanted if spent - cost(s, quantity[s])["total"] + cost(s, quantity[s] + 1)["total"] <= cash), None)
                if step is None:
                    break
                quantity[step] += 1
            orders = [{"symbol": s, "quantity": q, "price_eur": prices[s], **cost(s, q)} for s, q in quantity.items()]
            spent = sum(order["total"] for order in orders)
            charged = sum(order["commission"] + order["conversion"] for order in orders)
            option = {"orders": orders, "spent": spent, "fees": charged, "fee_share": charged / spent, "left": cash - spent,
                      "off_mix": off_mix({s: held[s] + quantity.get(s, 0) * prices[s] for s in symbols})}
            best = options.get(size)
            if best is None or (option["off_mix"], option["fees"]) < (best["off_mix"], best["fees"]):
                options[size] = option
    if not options:
        return {"cash": cash, "options": [], "chosen": None, "off_mix_now": off_mix(held), "eurusd": eurusd}
    ranked = [options[size] for size in sorted(options)]
    within = [option for option in ranked if option["fee_share"] <= max_fee_share]
    chosen = min(within, key=lambda o: (o["off_mix"], o["fees"])) if within else min(ranked, key=lambda o: o["fee_share"])
    return {"cash": cash, "options": ranked, "chosen": chosen, "off_mix_now": off_mix(held), "eurusd": eurusd,
            "max_fee_share": max_fee_share}


def paid_to_hold(forward_pe: float | None, real_yield: float | None) -> tuple[float | None, float | None]:
    if not forward_pe or forward_pe <= 0:
        return None, None
    earned = 1 / forward_pe
    return earned, None if real_yield is None else earned - real_yield
