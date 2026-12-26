"""Goals: read from one line of text, then funded in priority order from the after-tax value."""
from datetime import date

import pytest

from macro_portfolio_dashboard.portfolio import goals

TODAY = date(2026, 12, 16)


@pytest.mark.parametrize("text, start, end", [
    ("Car 10000 by 2027-06", TODAY, date(2027, 6, 30)),
    ("Trip 3000 summer 2027", date(2027, 6, 1), date(2027, 8, 31)),
    ("Ski 800 winter 2027", date(2027, 12, 1), date(2028, 2, 29)),
    ("Laptop 1500 june 2027", date(2027, 6, 1), date(2027, 6, 30)),
    ("Flat deposit 20,000 during 2028", date(2028, 1, 1), date(2028, 12, 31)),
    ("Cushion 20000", None, None),
])
def test_windows(text, start, end):
    goal = goals.parse(text, TODAY)

    assert (goal.start, goal.end) == (start, end)


def test_flags_and_sell_day():
    goal = goals.parse("Car 10000 by 2027-06 sell 2027-03 hard can shrink 10% can slip 6m", TODAY)

    assert goal.name == "Car" and goal.amount == 10000 and goal.hard
    assert goal.shrink == pytest.approx(.1) and goal.slip_months == 6
    assert goal.sell_day == date(2027, 3, 1)


def test_the_sell_day_defaults_to_the_window_start():
    assert goals.parse("Trip 3000 summer 2027", TODAY).sell_day == date(2027, 6, 1)


@pytest.mark.parametrize("text", ["Car", "Car 10000 by 2025-01", "Car 10000 someday", "Car 10000 2027-13",
                                  "Car 10000 by 2027-06 sell 2027-09"])
def test_unreadable_goals_are_refused(text):
    with pytest.raises(ValueError):
        goals.parse(text, TODAY)


def test_the_earliest_sale_claims_first_whatever_the_order_given():
    car, trip = goals.parse("Car 10000 by 2027-09 sell 2027-09", TODAY), goals.parse("Trip 3000 summer 2027", TODAY)
    open_ended = goals.parse("Bike 500", TODAY)

    rows = goals.funding([open_ended, car, trip], 11500, TODAY)

    assert [r["goal"].name for r in rows] == ["Trip", "Car", "Bike"]
    assert [r["claimed"] for r in rows] == [3000, 8500, 0] and rows[1]["funded"] == pytest.approx(.85)


def test_the_store_keeps_goals_in_claim_order(tmp_path):
    from macro_portfolio_dashboard.portfolio.store import PortfolioStore
    store = PortfolioStore(tmp_path / "p.sqlite3")
    store.save_goal(goals.parse("Car 10000 by 2027-06 hard", TODAY))
    store.save_goal(goals.parse("Trip 3000 summer 2027", TODAY))
    store.save_goal(goals.parse("Bike 500", TODAY), first=True)
    assert [g.name for g in store.goals()] == ["Bike", "Car", "Trip"] and store.goals()[1].hard
    store.order_goals(["trip", "Nope"])
    assert [g.name for g in store.goals()] == ["Trip", "Bike", "Car"]
    assert store.remove_goal("car") and not store.remove_goal("car")
    assert [g.name for g in store.goals()] == ["Trip", "Bike"]
