"""Raising a net amount by selling whole shares, first in first out, at the least tax plus fees."""
from datetime import date
from itertools import product
import random

import numpy as np
import pandas as pd
import pytest

from macro_portfolio_dashboard.portfolio import sellplan, tax

TODAY = date(2026, 12, 15)


def lot(symbol, bought, shares, cost_per, price):
    return tax.Lot(symbol, date.fromisoformat(bought) if bought else None, shares, shares * cost_per, value=shares * price)


def no_fee(symbol, value):
    return 0.


def flat_fee(symbol, value):
    return 2. if value > 0 else 0.


def test_the_oldest_shares_go_first_and_only_young_gains_are_taxed():
    queue = [lot("A", "2024-01-10", 2, 50, 100), lot("A", "2026-06-01", 3, 80, 100)]

    rows = sellplan.ladder(queue, TODAY, None)

    assert rows[2, 1] == 0 and rows[2, 2] == pytest.approx(100)
    assert rows[4, 1] == pytest.approx(40) and rows[4, 0] == pytest.approx(400)


def test_a_seasoned_listing_is_sold_before_a_young_one_with_the_same_price():
    lots = [lot("OLD", "2023-03-01", 20, 50, 100), lot("NEW", "2026-03-01", 20, 50, 100)]

    best = sellplan.best_plan(sellplan.cheapest(lots, 900, TODAY, fee=no_fee))

    assert best.shares == {"OLD": 9} and best.tax == 0


def test_the_plan_nets_the_need_after_tax_and_fees_with_the_fewest_shares():
    lots = [lot("A", "2026-03-01", 30, 50, 100)]

    best = sellplan.best_plan(sellplan.cheapest(lots, 1000, TODAY, fee=flat_fee))

    # each share nets 100 - 12% of its 50 gain = 94; 11 shares net 1034 - 2 fee
    assert best.shares == {"A": 11}
    assert best.tax == pytest.approx(66) and best.net == pytest.approx(1100 - 66 - 2)


def test_losses_already_taken_this_year_absorb_the_gain():
    lots = [lot("A", "2026-03-01", 30, 50, 100)]

    best = sellplan.best_plan(sellplan.cheapest(lots, 1000, TODAY, fee=no_fee, realised=[(date(2026, 5, 1), -300.)]))

    # 10 shares net 1000 - 12% of (500 - 300) = 976, short; 11 net 1100 - 12% of 250
    assert best.shares == {"A": 11} and best.tax == pytest.approx(.12 * (550 - 300))


def test_a_lot_turning_tax_free_is_a_day_worth_waiting_for():
    lots = [lot("A", "2025-01-20", 30, 50, 100)]

    plans = sellplan.waiting(lots, 1000, TODAY, date(2027, 3, 1), fee=no_fee)

    assert [p.day for p in plans] == [TODAY, date(2027, 1, 21)]
    assert plans[0].tax > 0 and plans[1].tax == 0


def test_waiting_lists_only_days_that_make_the_sale_cheaper():
    lots = [lot("A", "2023-01-20", 30, 50, 100), lot("A", "2025-03-01", 30, 50, 100)]

    assert [p.day for p in sellplan.waiting(lots, 1000, TODAY, date(2027, 6, 1), fee=no_fee)] == [TODAY]


def test_keeping_the_mix_sells_from_both_and_the_saving_is_measured_against_it():
    lots = [lot("OLD", "2023-03-01", 50, 50, 100), lot("NEW", "2026-03-01", 50, 50, 100)]

    result = sellplan.compare(lots, 2000, TODAY, fee=no_fee)

    assert result["keep_mix"].shares.keys() == {"OLD", "NEW"}
    assert result["cheapest"].shares == {"OLD": 20}
    assert result["saving"] == pytest.approx(result["keep_mix"].tax)
    assert result["break_even"] == pytest.approx(result["saving"] / result["shifted"])


def test_relative_odds_count_how_often_the_kept_listing_trailed_by_more_than_the_saving():
    days = pd.bdate_range("2020-01-01", periods=600)
    keep = pd.Series(np.linspace(100, 100, 600), index=days)
    sold = pd.Series(np.linspace(100, 160, 600), index=days)

    odds = sellplan.relative_odds(keep, sold, 20, .01)

    assert odds["share_worse"] == 1. and odds["independent"] == len(sellplan.returns_over(keep / sold, 20)) // 20


def test_free_calendar_lists_only_lots_still_taxable():
    lots = [lot("A", "2023-01-01", 5, 50, 100), lot("A", "2026-02-02", 3, 50, 100)]

    assert [(row["day"], row["shares"]) for row in sellplan.free_calendar(lots, TODAY, None)] == [(date(2028, 2, 3), 3)]


def _brute(lots, need, fee, realised):
    by = sellplan.queues(lots)
    ladders = {s: sellplan.ladder(q, TODAY, None) for s, q in by.items()}
    already = sum(g for d, g in realised if d.year == TODAY.year)
    top = max(sellplan.unit_price(q) for q in by.values())
    feasible = {}
    for counts in product(*(range(len(ladders[s])) for s in by)):
        picks = dict(zip(by, counts))
        proceeds = sum(ladders[s][k][0] for s, k in picks.items())
        gain = sum(ladders[s][k][1] for s, k in picks.items())
        fees = sum(fee(s, ladders[s][k][0]) for s, k in picks.items())
        owed = sellplan.extra_tax(gain, already)
        if proceeds - fees - owed + 1e-9 >= need:
            feasible.setdefault(sum(k > 0 for k in counts), []).append((proceeds, owed + fees))
    best = [min(cost for proceeds, cost in rows if proceeds <= min(p for p, _ in rows) + top)
            for rows in feasible.values()]
    return round(min(best), 6) if best else None


@pytest.mark.parametrize("seed", range(25))
def test_the_search_matches_trying_every_combination(seed):
    rng = random.Random(seed)
    lots = []
    for symbol in "ABC"[:rng.randint(1, 3)]:
        price = rng.choice([24.13, 41.2, 98.5, 161.9])
        for _ in range(rng.randint(1, 3)):
            bought = rng.choice(["2023-05-01", "2025-02-10", "2026-01-15", "2026-09-30"])
            lots.append(lot(symbol, bought, rng.randint(1, 6), price * rng.uniform(.7, 1.3), price))
    total = sum(l.value for l in lots)
    need = total * rng.uniform(.1, .8)
    realised = [(date(2026, 3, 1), rng.choice([0., -40., 60.]))]

    def fee(symbol, value):
        return max(1.25, .0005 * value) if value > 0 else 0.

    expected = _brute(lots, need, fee, realised)
    found = sellplan.best_plan(sellplan.cheapest(lots, need, TODAY, fee=fee, realised=realised))

    if expected is None:
        assert found is None
    else:
        assert found.net + 1e-9 >= need and found.cost == pytest.approx(expected, abs=1e-6)
