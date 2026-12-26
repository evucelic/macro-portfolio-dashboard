"""The daily close, events and reviews: literal inputs in, Telegram HTML out."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd

from macro_portfolio_dashboard.signals.base import SubSignal
from macro_portfolio_dashboard.signals.readings import assess
from macro_portfolio_dashboard.telegram_bot import digest, transport

ZAGREB = ZoneInfo("Europe/Zagreb")
TODAY = date(2026, 12, 18)


def at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZAGREB)


def home(**overrides):
    base = {
        "portfolio": {"total": 24310., "day": .0076, "day_eur": 182., "week": .014, "ytd": .112, "priced": "2026-12-18"},
        "buy": {"basis": "usual deposit", "amount": 500., "chosen": {"orders": [{"symbol": "VUAA", "quantity": 4}], "spent": 480.}},
        "moves": [], "tax": {"next_free": None}, "goals": [], "issues": [],
    }
    return base | overrides


def test_refresh_failures_lists_each_collector_and_escapes_it():
    block = transport.refresh_failures([("fed_rate", "HTTPError: <503>")])
    assert "Refresh failed" in block and "fed_rate" in block and "&lt;503&gt;" in block


def test_the_close_is_due_once_after_half_past_ten():
    assert not digest.close_due(at(TODAY, 22, 29), None)
    assert digest.close_due(at(TODAY, 22, 30), "2026-12-17")
    assert not digest.close_due(at(TODAY, 23, 0), "2026-12-18")


def test_reviews_come_on_sunday_and_the_first_evening_once_each():
    sunday = date(2026, 11, 1)  # a Sunday that is also the 1st
    assert digest.reviews_due(at(sunday, 19), {}) == []
    assert digest.reviews_due(at(sunday, 20), {}) == ["week", "month"]
    assert digest.reviews_due(at(sunday, 21), {"week": "2026-11-01"}) == ["month"]


def test_cash_on_the_account_is_an_event_with_its_plan():
    found = digest.events(home(buy={"basis": "cash", "amount": 1043., "chosen": {
        "orders": [{"symbol": "VUAA", "quantity": 3}, {"symbol": "AVWS", "quantity": 1}], "spent": 1012.}}), TODAY)
    assert [(e.key, e.view) for e in found] == [("cash", "home")]
    assert found[0].text == "Cash €1,043 · plan 3 VUAA, 1 AVWS €1,012"


def test_the_usual_deposit_plan_alone_is_not_an_event():
    assert digest.events(home(), TODAY) == []


def test_a_move_is_news_for_three_days_and_carries_its_headline():
    move = {"name": "VUAA", "t": "2026-12-16", "z": -2.44, "r": -.028, "headlines": [{"title": "Fed signals fewer cuts", "url": ""}]}
    found = digest.events(home(moves=[move, move | {"t": "2026-12-14"}]), TODAY)
    assert [e.key for e in found] == ["move:VUAA:2026-12-16"]
    assert found[0].text == "VUAA −2.8% on 16 Dec (−2.4σ) · Fed signals fewer cuts"


def test_a_lot_turning_tax_free_is_announced_a_week_ahead():
    soon = home(tax={"next_free": {"day": "2026-12-24", "symbol": "VUAA", "gain": 412.}})
    later = home(tax={"next_free": {"day": "2026-12-28", "symbol": "VUAA", "gain": 412.}})
    assert [e.text for e in digest.events(soon, TODAY)] == ["VUAA tax-free from 24 Dec · +€412 gain"]
    assert digest.events(later, TODAY) == []


def test_a_funded_goal_whose_bad_case_falls_short_and_a_near_sale_are_events():
    goal = {"name": "Car", "amount": 10000., "claimed": 10000., "funded": 1., "p10_euros": -1500.,
            "sell_day": "2027-01-10", "to_sell": 6000.}
    found = digest.events(home(goals=[goal]), TODAY)
    assert [(e.key, e.text, e.view) for e in found] == [
        ("short:Car", "Car bad case €8,500 of €10,000", "goals"),
        ("sell:Car:2027-01-10", "Car sale 10 Jan · €6,000 of shares", "goals")]


def test_the_close_lists_the_day_then_new_events_then_warnings():
    vix = SubSignal("vix", 15.8, "calm", "")
    spy = SubSignal("market_dip", -.01, "flat", "", metrics={"index_changes": {
        "SPY": {"changes": [.006, .01, -.01]}, "EURO50": {"changes": [-.002, 0, 0]}}})
    event = digest.Event("cash", "Cash €1,043", "home")
    text = digest.close(home(issues=["EUR/USD refresh failed"]), assess([vix, spy]), [event], TODAY)
    assert text.split("\n") == [
        "<b>€24,310</b> +€182 (+0.8%) · week +1.4% · YTD +11.2%",
        "S&P 500 +0.6% · Euro50 −0.2% · VIX 15.8",
        "",
        "Cash €1,043",
        "⚠️ EUR/USD refresh failed"]


def test_the_close_names_the_price_date_when_it_is_not_today():
    p = home()["portfolio"] | {"priced": "2026-12-17"}
    assert "· prices 17 Dec" in digest.close(home(portfolio=p), None, [], TODAY)


def _review(period, cutoff, holdings=None):
    days = pd.bdate_range("2025-12-01", "2026-11-30").drop(pd.Timestamp("2026-11-26"))  # Thanksgiving
    spy = pd.Series(100., index=days)
    spy[pd.Timestamp("2025-12-31")] = 80.   # year base
    spy[pd.Timestamp("2026-10-30")] = 90.   # October's last close
    spy[pd.Timestamp("2026-11-20")] = 95.   # the previous week's last close
    spy[pd.Timestamp("2026-11-27")] = 104.5
    market = SubSignal("market_dip", -.05, "flat", "", history=pd.DataFrame({"SPY": spy}))
    return digest.review(assess([market]), holdings, 24310., period, cutoff)


def test_the_week_review_measures_each_column_from_a_fixed_start():
    days = pd.bdate_range("2026-11-16", "2026-11-27")
    holdings = pd.Series(100., index=days)
    holdings[pd.Timestamp("2026-11-27")] = 102.
    text = _review("week", date(2026, 11, 29), holdings)
    assert text.startswith("<b>Week</b> · 23 Nov–27 Nov 2026 · €24,310")
    assert "Current mix  +2.0%      —      —" in text   # holdings start mid-November: no month or year base
    assert "S&amp;P 500     +10.0% +16.1% +30.6%" in text   # from Fri 20 Nov, 30 Oct and 31 Dec closes


def test_the_month_review_stops_at_the_month_end():
    text = _review("month", date(2026, 10, 31))
    assert text.startswith("<b>October 2026</b>")
    assert "S&amp;P 500 −10.0% +12.5%  —" in text  # no close from 12 months earlier
