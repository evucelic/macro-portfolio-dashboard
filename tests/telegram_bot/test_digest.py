"""The morning message, alerts and reviews: literal inputs in, Telegram HTML out."""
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


def test_the_daily_is_due_once_in_the_morning_and_not_after_a_later_restart():
    assert not digest.daily_due(at(TODAY, 7, 29), None)
    assert digest.daily_due(at(TODAY, 7, 30), "2026-12-17")
    assert not digest.daily_due(at(TODAY, 8, 0), "2026-12-18")
    assert not digest.daily_due(at(TODAY, 18, 0), "2026-12-17")


def test_reviews_come_on_sunday_and_the_first_evening_once_each():
    sunday = date(2026, 11, 1)  # a Sunday that is also the 1st
    assert digest.reviews_due(at(sunday, 19), {}) == []
    assert digest.reviews_due(at(sunday, 20), {}) == ["week", "month"]
    assert digest.reviews_due(at(sunday, 21), {"week": "2026-11-01"}) == ["month"]


def test_cash_on_the_account_is_an_event_with_its_plan():
    found = digest.events(home(buy={"basis": "cash", "amount": 1043., "chosen": {
        "orders": [{"symbol": "VUAA", "quantity": 3}, {"symbol": "AVWS", "quantity": 1}], "spent": 1012., "fees": 3.03}}), TODAY)
    assert [(e.key, e.view) for e in found] == [("cash", "home")]
    assert found[0].text == "<b>Cash €1,043</b>\nPlan 3 VUAA, 1 AVWS · €1,012 · fees €3.03"


def test_the_usual_deposit_plan_alone_is_not_an_event():
    assert digest.events(home(), TODAY) == []


def moved(priced, day, z):
    return home(portfolio={"priced": priced, "day": day, "day_z": z, "day_eur": 16700 * day})


def test_an_unusual_day_is_announced_once_and_then_only_a_bigger_one_for_a_week():
    first = digest.move(moved("2026-12-17", -.021, -2.4), {}, TODAY)
    assert first == {"t": "2026-12-17", "r": -.021}
    assert digest.move(moved("2026-12-17", -.021, -2.4), first, TODAY) is None
    assert digest.move(moved("2026-12-21", .019, 2.1), first, date(2026, 12, 22)) is None
    assert digest.move(moved("2026-12-21", .032, 3.0), first, date(2026, 12, 22)) == {"t": "2026-12-21", "r": .032}
    assert digest.move(moved("2026-12-24", .019, 2.1), first, date(2026, 12, 25)) == {"t": "2026-12-24", "r": .019}


def test_an_ordinary_an_unfinished_and_an_old_day_are_not_moves():
    assert digest.move(moved("2026-12-17", -.01, -1.9), {}, TODAY) is None
    assert digest.move(moved("2026-12-18", -.03, -3.1), {}, TODAY) is None   # today's bar is still open
    assert digest.move(moved("2026-12-11", -.03, -3.1), {}, TODAY) is None
    assert digest.move(home(portfolio=None), {}, TODAY) is None


def funds():
    days = pd.to_datetime(["2026-11-20", "2026-11-23", "2026-11-27"])
    return digest.Funds({"VUAA": pd.Series([100., 101., 104.], index=days), "VWCG": pd.Series([60., 61., 59.], index=days)},
                        {"VUAA": 10., "VWCG": 5.}, frozenset({"VUAA"}), pd.Series([1.10, 1.09, 1.045], index=days))


def test_each_fund_is_measured_in_euros_with_the_dollars_part_apart():
    made, dollar = funds().change(pd.Timestamp("2026-11-23"), pd.Timestamp("2026-11-27"))
    assert made == {"VUAA": 40., "VWCG": -5.}
    assert round(dollar, 2) == 52.   # 10 × 104 × (1 − 1.045 / 1.10): the dollar rose 5%, the market itself fell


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


def closes(*values, end="2026-12-17"):
    return pd.Series(values, index=pd.bdate_range(end=end, periods=len(values)))


def test_the_daily_puts_the_close_then_markets_odds_stories_and_dates():
    # Thursday the 17th: the week is measured from Friday the 11th.
    series = {"S&P 500": closes(7300., 7373., 7350., 7340., 7446.7), "US 10y": closes(4.98, 5.0, 5.01, 5.02, 5.06),
              "VIX": closes(20.1, 19., 18., 18.4, 17.5), "EUR/USD": closes(1.07, 1.07, 1.07, 1.07, 1.0593),
              "Brent": closes(90., 91., 92., 93., end="2026-12-16")}
    news = {"closing": {"title": "Stocks surge as tech powers rally", "url": "https://example.test/a?b=1&c=2"},
            "stories": [{"title": "ECB raises rates & more", "url": "javascript:x", "source": "CNBC"}], "failed": ["WSJ"]}
    text = digest.daily(date(2026, 12, 17), TODAY, series, ["Fed 27 Jan: hold 15%, hike 85%"], news,
                        ([(TODAY, "US jobs"), (date(2026, 12, 30), "Fed minutes")], ["ECB"]), ["IBKR token expires in 9 days"])
    assert text.split("\n") == [
        "<b>Thu 17 Dec</b>",
        '<a href="https://example.test/a?b=1&amp;c=2">Stocks surge as tech powers rally</a>',
        "",
        "<pre>         Last   Day  Week",
        "S&amp;P 500 7,447 +1.5% +2.0%",
        "US 10y  5.06%  +4bp  +8bp",
        "VIX      17.5  −0.9  −2.6",
        "EUR/USD 1.059 −1.0% −1.0%",
        "Brent    93.0 +1.1% +3.3%</pre>",
        "no Nasdaq 100 · no Euro50 · Brent to 16 Dec · no Gold",
        "",
        "Fed 27 Jan: hold 15%, hike 85%",
        "",
        "• ECB raises rates &amp; more · CNBC",
        "",
        "Next: US jobs today · Fed minutes 30 Dec",
        "",
        "⚠️ IBKR token expires in 9 days",
        "⚠️ No dates: ECB failed"]


def odds(at, meeting, horizon, cut, hold, hike):
    return {"fetched_at": at, "meeting_date": meeting, "horizon": horizon, "prob_ease": cut, "prob_no_change": hold, "prob_hike": hike}


def test_fed_odds_compare_a_meeting_with_itself_a_week_before():
    history = pd.DataFrame([
        odds("2026-12-10T21:00:00+00:00", "2027-01-27", "nearest", 0., .40, .60),
        odds("2026-12-10T21:00:00+00:00", "2027-05-05", "six_month", .1, .20, .70),
        odds("2026-12-16T21:00:00+00:00", "2027-01-27", "nearest", 0., .30, .70),
        odds("2026-12-17T21:00:00+00:00", "2027-01-27", "nearest", .01, .15, .84),
        odds("2026-12-17T21:00:00+00:00", "2027-06-09", "six_month", 0., .02, .98)])   # a new meeting: nothing to compare
    assert digest.fed_odds(history, TODAY) == ["Fed 27 Jan: hold 15%, hike 84% · week ago 40%, 60%", "Fed 9 Jun: hike 98%"]
    assert digest.fed_odds(history, date(2026, 12, 21))[-1] == "Fed 9 Jun: hike 98% · odds of 17 Dec"
    assert digest.fed_odds(None, TODAY) == []


def _review(period, cutoff, holdings=None, held=None):
    days = pd.bdate_range("2025-12-01", "2026-11-30").drop(pd.Timestamp("2026-11-26"))  # Thanksgiving
    spy = pd.Series(100., index=days)
    spy[pd.Timestamp("2025-12-31")] = 80.   # year base
    spy[pd.Timestamp("2026-10-30")] = 90.   # October's last close
    spy[pd.Timestamp("2026-11-20")] = 95.   # the previous week's last close
    spy[pd.Timestamp("2026-11-27")] = 104.5
    market = SubSignal("market_dip", -.05, "flat", "", history=pd.DataFrame({"SPY": spy}))
    return digest.review(assess([market]), holdings, 24310., period, cutoff, held)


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


def test_the_week_review_opens_with_what_each_fund_made():
    lines = _review("week", date(2026, 11, 29), held=funds()).split("\n")
    assert lines[1:3] == ["<b>+€35</b> · VUAA +€40 · VWCG −€5", "of which dollar +€52"]


def test_the_euros_of_a_review_stop_on_the_same_day_as_its_percentages():
    mix = pd.Series([1300., 1310., 1330.], index=pd.to_datetime(["2026-11-20", "2026-11-23", "2026-11-26"]))
    lines = _review("week", date(2026, 11, 29), mix, funds()).split("\n")
    assert lines[1] == "<b>+€15</b> · VUAA +€10 · VWCG +€5"   # closes of the 23rd; the funds' 27th is after the mix's last day
