"""Return calculations: time-weighted, against benchmarks and in euros."""
from __future__ import annotations


import numpy as np
import pandas as pd


def flows(deposits, index: pd.DatetimeIndex) -> pd.Series:
    """Net deposits per day. One on a day without a value moves to the next."""
    deposits = list(deposits)   # two funds can be bought on the same day
    series = pd.Series([float(amount) for _, amount in deposits], index=pd.DatetimeIndex([pd.Timestamp(day) for day, _ in deposits]), dtype=float)
    if series.empty or len(index) == 0:
        return pd.Series(0., index=index)
    positions = index.searchsorted(series.index)
    landed = pd.Series(series.to_numpy(), index=positions).groupby(level=0).sum()
    result = pd.Series(0., index=index)
    for position, amount in landed.items():
        if position < len(index):
            result.iloc[position] += amount
    return result


def time_weighted(nav: pd.Series, deposits) -> pd.Series:
    nav = nav.dropna()
    flow = flows(deposits, nav.index)
    previous = nav.shift(1)
    daily = ((nav - flow) / previous - 1).where(previous > 0).fillna(0.)
    return (1 + daily).cumprod() - 1


def same_deposits_in(prices: pd.Series, deposits, index: pd.DatetimeIndex, start_value: float = 0.) -> pd.Series:
    """What the account would be worth if every deposit had bought the benchmark that day."""
    aligned = prices.sort_index().reindex(index.union(prices.index)).ffill().reindex(index)
    flow = flows(deposits, index)
    flow.iloc[0] += start_value
    units = (flow / aligned).replace([np.inf, -np.inf], np.nan).fillna(0.).cumsum()
    return (units * aligned).where(aligned.notna())


def same_deposits_in_mix(closes: dict[str, pd.Series], weights: dict[str, float], deposits, index: pd.DatetimeIndex,
                         start_value: float = 0.) -> pd.Series | None:
    """The same with the target mix, without rebalancing. None when a listing has no prices."""
    total = sum(weights.values())
    if total <= 0:
        return None
    value = pd.Series(0., index=index)
    for symbol, weight in weights.items():
        share = weight / total
        if symbol == "CASH":
            flow = flows(deposits, index)
            flow.iloc[0] += start_value
            value = value + (flow * share).cumsum()
            continue
        prices = closes.get(symbol)
        if prices is None or prices.dropna().empty:
            return None
        part = same_deposits_in(prices, [(day, amount * share) for day, amount in deposits], index, start_value * share)
        value = value + part
    return value.dropna()


def drawdown(cumulative: pd.Series) -> pd.Series:
    wealth = 1 + cumulative
    return wealth / wealth.cummax() - 1


def window(series: pd.Series, start) -> pd.Series:
    return series[series.index >= start]


def in_euros(closes: pd.Series, currency: str, eurusd: pd.Series | None) -> pd.Series | None:
    if currency == "EUR":
        return closes
    if currency == "USD" and eurusd is not None and len(eurusd):
        rate = eurusd.sort_index().reindex(closes.index.union(eurusd.index)).ffill().reindex(closes.index)
        return (closes / rate).dropna()
    return None
