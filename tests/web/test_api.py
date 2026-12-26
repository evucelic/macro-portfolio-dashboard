"""The dashboard API over a synthetic IBKR statement: strict JSON, euros everywhere, goals and settings editable in the app."""
from datetime import date, datetime, timezone
import json

import numpy as np
import pandas as pd
import pytest

from macro_portfolio_dashboard.portfolio import goals as goal_rules, instruments
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.signals.base import SubSignal
from macro_portfolio_dashboard.signals.readings import assess
from macro_portfolio_dashboard.web import api as web_api, moves, watch
from tests.accounts import STATEMENT, make_account

TODAY = date(2026, 11, 18)
NOW = "2026-11-18T06:00:00+00:00"


def cache(store, key, series, **meta):
    store.save_quote(key, {"retrieved_at": NOW, **meta, "closes": {d.strftime("%Y-%m-%d"): float(v) for d, v in series.items()}})


def checklist():
    days = pd.bdate_range("2025-01-02", "2026-11-17")
    vix = pd.DataFrame({"date": days, "vix": np.linspace(15, 25, len(days))})
    return assess([SubSignal("vix", 25., "soft", "", passes=True, metrics={"change": .1}, history=vix),
                   SubSignal("fed_rate", .1, "hiking", "", passes=False, metrics={"blocking_horizons": ["1y"]}),
                   SubSignal("credit", 1.6, "calm", "", passes=True, advisory=True)])


def fed():
    return pd.DataFrame({"meeting_date": pd.to_datetime(["2026-12-09", "2027-06-16"]), "prob_ease": [.2, .6],
                         "prob_no_change": [.8, .35], "prob_hike": [0., .05], "horizon": ["nearest", "six_month"]}), False


@pytest.fixture
def dashboard(tmp_path):
    store = PortfolioStore(tmp_path / "portfolio.sqlite3")
    store.save_statement(STATEMENT, datetime(2026, 11, 18, 7, tzinfo=timezone.utc))
    store.set_targets({"VUAA": 55, "VWCG": 20, "AVWS": 20, "CASH": 5})
    store.save_goal(goal_rules.parse("Trip 1500 summer 2027", TODAY))
    days = pd.bdate_range("2016-01-01", "2026-11-17")
    pd.DataFrame({"date": days, "vix": 18.}).to_csv(tmp_path / "vixhistory.csv", index=False)
    rising = pd.Series(np.linspace(100, 150, len(days)), index=days)
    cache(store, watch.key("^N225"), rising * 300, currency="JPY", name="Nikkei")
    cache(store, watch.fx_key("JPY"), pd.Series(150., index=days))
    cache(store, watch.key("^TNX"), pd.Series(4.2, index=days), currency="USD")
    for symbol, _, _ in watch.COMPARISONS[:3]:
        cache(store, watch.key(symbol), rising, currency="EUR")
    calls = []

    def build(s):
        calls.append(1)
        return make_account(s)
    yield web_api.Api(lambda: store, build, data_dir=tmp_path, today=lambda: TODAY, checklist=checklist, fed=fed), calls
    instruments.set_current(None)


def valid(payload):
    return json.loads(json.dumps(payload, allow_nan=False, default=str))


@pytest.mark.parametrize("view, params", [
    ("home", {}), ("markets", {}), ("portfolio", {}), ("portfolio", {"range": "1Y"}), ("goals", {}),
    *[("series", {"id": i, "range": "1Y"}) for i in ("h:VUAA", "y:^N225", "y:^TNX", "fx:USD", "fx:JPY", "y:NOPE")],
    ("series", {"id": "", "range": "MAX"}),
])
def test_every_view_is_strict_json(dashboard, view, params):
    api, _ = dashboard
    assert valid(api.get(view, params))


def test_the_account_is_read_once_per_few_minutes(dashboard):
    api, calls = dashboard
    api.get("portfolio", {}), api.get("goals", {}), api.get("series", {"id": "h:VUAA"})
    assert len(calls) == 1


def test_prices_show_in_their_own_currency_or_in_euros_on_request(dashboard):
    api, _ = dashboard
    nikkei = api.get("series", {"id": "y:^N225", "range": "MAX"})
    in_euros = api.get("series", {"id": "y:^N225", "range": "MAX", "eur": "1"})
    tnx = api.get("series", {"id": "y:^TNX", "range": "MAX"})
    assert nikkei["kind"] == "price" and nikkei["unit"] == "JPY" and nikkei["points"][-1][1] == pytest.approx(150 * 300)
    assert in_euros["unit"] == "EUR" and in_euros["points"][-1][1] == pytest.approx(150 * 300 / 150)
    assert tnx["kind"] == "level" and tnx["points"][-1][1] == 4.2 and tnx["markers"] == []


def test_a_missing_series_says_why(dashboard):
    api, _ = dashboard
    assert api.get("series", {"id": "y:NOPE"})["reason"] == "not fetched yet" and api.get("series", {"id": "fx:XXX"})["missing"]
    assert api.get("nope", {}) is None and api.post("nope", {}) is None


def test_home_leads_with_the_account_then_a_buy_plan_goals_and_a_tape_of_plain_readings(dashboard):
    api, _ = dashboard
    home = valid(api.get("home", {}))
    assert home["portfolio"]["total"] > 0 and home["goals"][0]["name"] == "Trip" and "checklist" not in home
    tape = {r["id"]: r for r in home["tape"]}
    assert list(tape) == ["vix", "fed", "margin_debt", "market_dip", "credit", "yield_curve"]
    assert tape["vix"]["value"] == 25 and tape["vix"]["change"] > 0 and len(tape["vix"]["points"]) <= 60
    assert tape["margin_debt"]["missing"] and not any(k in r for r in tape.values() for k in ("status", "passes", "rule"))
    buy = home["buy"]
    assert buy["basis"] in ("cash", "usual deposit") and {m["symbol"] for m in buy["mix"]} >= {"VUAA"}
    assert buy["chosen"] is None or buy["chosen"]["spent"] <= buy["amount"]


def test_markets_shows_returns_in_local_currency_with_volatility_and_readings_without_verdicts(dashboard):
    api, _ = dashboard
    board = valid(api.get("markets", {}))
    groups = {g["group"]: g["rows"] for g in board["returns"]}
    nikkei = next(r for r in groups["Indices"] if r["id"] == "y:^N225")
    assert set(nikkei["cells"]) == {"d1", "w1", "m1", "m3", "ytd", "y1"} and len(nikkei["strip"]) == 22
    assert nikkei["currency"] == "JPY" and nikkei["last"] == pytest.approx(150 * 300) and nikkei["vol"] > 0
    assert {r["id"] for r in groups["Your funds"]} >= {"h:VUAA"}
    assert [f["name"] for f in board["fx"]][:2] == ["EUR/USD", "EUR/JPY"] and board["fed"]["meetings"]
    vix = next(r for r in board["readings"] if r["id"] == "vix")
    assert vix["points"][-1][1] == 25 and vix["kind"] == "line" and set(board["years"]) == set(nikkei["cells"])
    assert api.get("series", {"id": "r:vix", "range": "MAX"})["points"][0][1] == 15


def test_a_return_row_carries_period_changes_and_annualised_volatility():
    days = pd.bdate_range("2025-01-01", periods=300)
    rng = np.random.default_rng(3)
    closes = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, .01, len(days)))), index=days)
    row = web_api._heat_row("x", "X", closes, days[-1].date())
    sigma = np.log(closes).diff().dropna().iloc[-252:].std()
    week = closes.iloc[-1] / closes[closes.index <= days[-1] - pd.Timedelta(days=7)].iloc[-1]
    assert row["cells"]["w1"] == pytest.approx(week - 1) and row["vol"] == pytest.approx(sigma * np.sqrt(252))
    assert row["strip"][-1][2] == pytest.approx(np.log(closes.iloc[-1] / closes.iloc[-2]) / sigma, abs=.01)


def test_portfolio_compares_the_same_deposits_in_other_funds(dashboard):
    api, _ = dashboard
    p = api.get("portfolio", {})
    names = {c["name"] for c in p["comparisons"]}
    assert {"S&P 500", "MSCI World", "Your target mix"} <= names
    assert all(c["points"] for c in p["comparisons"]) and p["trades"] and "rows" in p["rebalance"]


def test_an_overweight_listing_gets_its_cost_and_break_even(dashboard):
    api, _ = dashboard
    api._store().set_targets({"VUAA": 10, "VWCG": 45, "AVWS": 40, "CASH": 5})
    api.forget()
    rows = {r["symbol"]: r for r in api.get("portfolio", {})["rebalance"]["rows"]}
    over = rows["VUAA"]
    assert over["shares"] >= 1 and over["cost"] == pytest.approx(over["tax"] + over["fees"])
    assert over["break_even"] == pytest.approx(over["cost"] / over["proceeds"])


def test_goals_are_added_renamed_and_removed_in_the_app_and_claim_by_sale_date(dashboard):
    api, _ = dashboard
    api.post("goals/save", {"name": "Car", "amount": 3000, "start": "2028-01-01", "end": "2028-06-30", "slip_months": 3})
    with pytest.raises(ValueError):
        api.post("goals/save", {"name": "Car", "amount": 10})
    with pytest.raises(ValueError):
        api.post("goals/save", {"name": "Old", "amount": 10, "end": "2020-01-01"})
    api.post("goals/save", {"original": "Car", "name": "Van", "amount": 4000, "start": "2028-01-01", "end": "2028-06-30"})
    goals = api.get("goals", {})["goals"]
    assert [g["name"] for g in goals] == ["Trip", "Van"] and goals[1]["amount"] == 4000
    api.post("goals/save", {"original": "Van", "name": "Van", "amount": 4000, "sell": "2027-03-01", "end": "2027-03-31"})
    assert [g["name"] for g in api.get("goals", {})["goals"]] == ["Van", "Trip"]
    api.post("goals/delete", {"name": "Van"})
    assert [g["name"] for g in api.get("goals", {})["goals"]] == ["Trip"]


def test_cash_pays_goals_first_and_the_bad_case_says_what_it_measured(dashboard):
    api, _ = dashboard
    api.post("goals/save", {"name": "Car", "amount": 3000, "start": "2028-06-01", "end": "2028-06-30"})
    trip, car = api.get("goals", {})["goals"]
    assert trip["from_cash"] == 1500 and "sale" not in trip and trip["sell_day"] == "2027-06-01"
    assert car["to_sell"] > 0 and car["from_cash"] + car["to_sell"] == pytest.approx(car["claimed"])
    risk = car["risk"]
    assert risk["sessions"] > 300 and ("insufficient" in risk or risk["p10_euros"] == pytest.approx(risk["p10"] * car["to_sell"]))


def test_the_goal_cone_widens_to_the_sell_day_percentiles():
    days = pd.bdate_range("2015-01-01", "2026-11-17")
    mix = pd.Series(np.exp(np.cumsum(np.random.default_rng(2).normal(.0003, .01, len(days)))), index=days)
    risk = web_api._risk(mix, 252, 1000., TODAY, date(2027, 11, 18))
    start, *_, end = risk["fan"]
    assert start == [TODAY.isoformat(), 0., 0., 0.] and end[0] == "2027-11-18"
    assert end[1:] == pytest.approx([risk["p10"], risk["p50"], risk["p90"]], abs=1e-4)
    assert all(a[3] - a[1] <= b[3] - b[1] + 1e-9 for a, b in zip(risk["fan"][1:], risk["fan"][2:]))


def test_settings_are_validated(dashboard):
    api, _ = dashboard
    with pytest.raises(ValueError):
        api.post("targets/save", {"weights": {"VUAA": 50}})


def test_the_calculators_are_the_bots_plans(dashboard):
    api, _ = dashboard
    assert api.post("calc/buy", {"amount": 500})["chosen"]["spent"] <= 500
    result = valid(api.post("calc/sell", {"need": 800, "until": "2027-12-31"}))
    assert result["cheapest"]["net"] >= 800 and result["cheapest"]["cost"] <= result["keep_mix"]["cost"] + 1e-9
    with pytest.raises(ValueError):
        api.post("calc/sell", {"need": 10_000_000})


def test_comparisons_replay_your_own_trades_and_leave_cash_alone():
    from types import SimpleNamespace
    days = pd.bdate_range("2026-01-05", periods=10)
    price = pd.Series([100, 102, 101, 105, 103, 99, 104, 108, 107, 110], index=days, dtype=float)
    trades = [{"trade_date": "2026-01-07", "quantity": "10", "price": "101", "fx_rate": "1"},
              {"trade_date": "2026-01-13", "quantity": "5", "price": "104", "fx_rate": "1"}]
    units = pd.Series(0., index=days)
    units[days >= "2026-01-07"] += 10
    units[days >= "2026-01-13"] += 5
    cash = 3000 - (units.diff().fillna(units) * price).cumsum()
    value = cash + units * price
    account = SimpleNamespace(nav=[(d.date(), float(c), float(v)) for d, c, v in zip(days, cash, value)], trades=trades,
                              targets={}, benchmarks={"Same fund": price, "Flat": pd.Series(1., index=days)})
    rows = {r["name"]: r for r in web_api.Api._comparisons(SimpleNamespace(), account, None, value, [])}
    assert rows["Same fund"]["vs_you"] == pytest.approx(0, abs=1e-6)
    assert rows["Same fund"]["end"] == pytest.approx(value.iloc[-1])
    spent = 10 * 101 + 5 * 104
    assert rows["Flat"]["end"] == pytest.approx(cash.iloc[-1] + spent)   # the €1,470 left in cash earns nothing on either side


def test_the_fed_trend_reads_the_snapshot_archive(dashboard, tmp_path):
    api, _ = dashboard
    pd.DataFrame({"horizon": ["six_month", "nearest", "six_month"], "prob_ease": [.4, .1, .55], "prob_hike": [.05, 0, .02],
                  "fetched_at": ["2026-11-01T08:00:00+00:00", "2026-11-01T08:00:00+00:00", "2026-11-17T08:00:00+00:00"]}
                 ).to_csv(tmp_path / "fedwatch_history.csv", index=False)
    fed = next(r for r in api.get("markets", {})["readings"] if r["id"] == "fed")
    assert fed["points"] == [["2026-11-01", .4], ["2026-11-17", .55]] and fed["change"] is None


def test_a_dollar_funds_gain_splits_into_its_market_and_the_exchange_rate(dashboard):
    api, _ = dashboard
    funds = {f["symbol"]: f for f in valid(api.get("portfolio", {}))["funds"]}
    vuaa, vwcg = funds["VUAA"], funds["VWCG"]
    assert vwcg["fx_gain"] == 0 and vuaa["currency"] == "USD" and vuaa["fx_gain"] != 0
    assert vuaa["gain"] == pytest.approx(vuaa["value"] - vuaa["cost"]) and len(vuaa["spark"]) <= 60


def test_earnings_list_every_industry_with_its_companies(dashboard, tmp_path):
    api, _ = dashboard
    pd.DataFrame({"industry": ["Semis", "Banks"], "key": ["semis", "banks"], "market_cap": [9e12, 5e12],
                  "earnings_growth_estimate_1y": [.3, -.02], "revision_90d": [.04, None], "estimate_coverage": [.9, .7],
                  "covered_companies": [7, 6], "sampled_companies": [8, 8], "fetched_at": ["2026-11-18T06:00:00+00:00"] * 2}
                 ).to_csv(tmp_path / "sectors.csv", index=False)
    pd.DataFrame({"industry_key": ["semis", "semis"], "symbol": ["NVDA", "AVGO"], "name": ["Nvidia", "Broadcom"],
                  "weight": [.4, .2], "growth_1y": [.4, .2], "eps_1y": [5.5, 8.], "eps_90d_ago": [5., 8.],
                  "up_30d": [20, 4], "down_30d": [1, 2], "analysts": [50, 30]}).to_csv(tmp_path / "sector_companies.csv", index=False)
    api.forget()
    earnings = valid(api.get("markets", {}))["earnings"]
    semis, banks = earnings["industries"]
    assert [c["symbol"] for c in semis["companies"]] == ["NVDA", "AVGO"] and semis["companies"][0]["revision"] == pytest.approx(.1)
    assert banks["companies"] == [] and banks["revision"] is None and earnings["asof"].startswith("2026-11-18")


def test_a_move_is_measured_only_against_earlier_sessions():
    rng = np.random.default_rng(0)
    quiet = list(rng.normal(0, .01, 80))
    returns = np.array([0, *quiet, .05])
    closes = pd.Series(100 * np.cumprod(1 + returns), index=pd.bdate_range("2026-01-01", periods=len(returns)))

    frame = moves.zscores(closes)

    last = frame.iloc[-1]
    assert last["sigma"] == frame["return"].iloc[-61:-1].std()
    assert last["z"] > 3 and len(moves.notable(closes, 3)) >= 1
