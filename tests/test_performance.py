"""Returns with and without deposits, and the benchmark bought with the same deposits."""

import pandas as pd
import pytest

from macro_portfolio_dashboard.portfolio import performance

DAYS = pd.bdate_range("2026-01-05", periods=5)


def test_a_deposit_is_not_counted_as_a_gain():
    value = pd.Series([1000., 1010., 2010., 2030.1, 2030.1], index=DAYS)  # +1%, a 1,000 deposit, +1%, flat

    twr = performance.time_weighted(value, [(DAYS[2].date(), 1000)])

    assert twr.iloc[-1] == pytest.approx(1.01 * 1.01 - 1)


def test_a_deposit_on_a_day_without_a_value_counts_on_the_next_one():
    flows = performance.flows([(pd.Timestamp("2026-01-04").date(), 500)], DAYS)  # a Sunday

    assert flows.tolist() == [500, 0, 0, 0, 0]


def test_the_benchmark_is_bought_with_the_same_deposits_on_the_same_days():
    prices = pd.Series([100., 100., 50., 50., 100.], index=DAYS)

    value = performance.same_deposits_in(prices, [(DAYS[0].date(), 1000), (DAYS[2].date(), 1000)], DAYS)

    assert value.iloc[-1] == pytest.approx(10 * 100 + 20 * 100)  # 10 units at 100, then 20 at 50


def test_dollar_closes_are_converted_at_each_days_rate():
    closes = pd.Series([110., 110.], index=DAYS[:2])
    eurusd = pd.Series([1.10, 1.00], index=DAYS[:2])

    assert performance.in_euros(closes, "USD", eurusd).tolist() == pytest.approx([100, 110])


def test_the_target_mix_is_bought_with_each_deposit_and_keeps_its_cash_share():
    days = pd.bdate_range("2026-01-05", periods=3)
    closes = {"A": pd.Series([10., 20., 20.], index=days), "B": pd.Series([10., 10., 5.], index=days)}

    value = performance.same_deposits_in_mix(closes, {"A": .5, "B": .3, "CASH": .2}, [(days[0], 100.)], days)

    assert list(value.round(6)) == [100., 150., 135.]



def test_two_buys_on_one_day_both_count():
    index = pd.bdate_range("2026-01-05", periods=3)
    flat = pd.Series(10., index=index)
    buys = [("2026-01-05", 100.), ("2026-01-05", 50.), ("2026-01-06", 25.)]
    assert performance.flows(buys, index).tolist() == [150., 25., 0.]
    assert performance.same_deposits_in(flat, buys, index).tolist() == [150., 175., 175.]
