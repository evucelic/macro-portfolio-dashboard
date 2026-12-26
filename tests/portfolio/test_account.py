"""The account as stored from IBKR statements, the listings it defines, and when it is read again."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from macro_portfolio_dashboard.collectors import ibkr
from macro_portfolio_dashboard.portfolio import instruments
from macro_portfolio_dashboard.portfolio.store import PortfolioStore

STATEMENT = ibkr.parse((Path(__file__).parents[1] / "fixtures" / "flex_statement.xml").read_bytes())
NOW = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    yield PortfolioStore(tmp_path / "portfolio.sqlite3")
    instruments.set_current(None)  # the listings in use are process-wide


def later(statement, **changes):
    return replace(statement, from_date=date(2026, 11, 18), to_date=date(2026, 11, 18), trades=(), nav=(), deposits=(), **changes)


def test_a_new_statement_replaces_holdings_and_cash(store):
    store.save_statement(STATEMENT, NOW)
    sold_avws = later(STATEMENT, positions=tuple(p for p in STATEMENT.positions if p.symbol != "AVWS"), cash={"EUR": Decimal(4000)})

    store.save_statement(sold_avws, NOW)

    assert set(store.holdings()) == {"VUAA", "VWCG"}
    assert store.cash() == {"EUR": Decimal(4000)}


def test_trades_and_daily_values_outlive_the_statement_that_brought_them(store):
    store.save_statement(STATEMENT, NOW)

    store.save_statement(later(STATEMENT), NOW)

    assert len(store.trades()) == len(STATEMENT.trades)
    assert len(store.nav()) == len(STATEMENT.nav)
    assert sum(amount for _, amount in store.deposits()) == 7600


def test_an_older_statement_never_rolls_the_holdings_back(store):
    store.save_statement(later(STATEMENT), NOW)

    with pytest.raises(ValueError, match="older"):
        store.save_statement(STATEMENT, NOW)
    assert store.account()["statement_to"] == "2026-11-18"


def test_holdings_carry_ibkr_cost_basis_in_the_listing_currency(store):
    store.save_statement(STATEMENT, NOW)

    vuaa = store.holdings()["VUAA"]

    assert (vuaa["quantity"], vuaa["cost"], vuaa["currency"]) == (Decimal(18), Decimal("2003.94"), "USD")


def test_held_listings_become_the_instruments_in_use(store):
    iwda = replace(STATEMENT.positions[0], symbol="IWDA", exchange="AEB", currency="EUR", isin="IE00B4L5Y983")
    store.save_statement(replace(STATEMENT, positions=(*STATEMENT.positions, iwda)), NOW)

    assert {i.symbol for i in instruments.all()} == {"VUAA", "VWCG", "AVWS", "IWDA"}
    assert instruments.resolve("IWDA").yahoo == "IWDA.AS" and instruments.resolve("IWDA").exchange == "XAMS"
    assert instruments.resolve("VUAA").yahoo == "VUAA.L"


def on_xetra(quantity, value, cost, symbol="VUAA"):
    """The fixture's London VUAA (18 shares, $2,184.30, €0.92 a dollar), bought in euros on Xetra."""
    return replace(STATEMENT.positions[0], symbol=symbol, exchange="IBIS2", currency="EUR", fx_rate=Decimal(1),
                   quantity=Decimal(quantity), value=Decimal(value), cost=Decimal(cost))


@pytest.mark.parametrize("ticker", ["VUAA", "VUAG"])
def test_a_second_listing_of_a_fund_adds_to_the_holding_already_stored(store, ticker):
    store.save_statement(STATEMENT, NOW)

    store.save_statement(later(STATEMENT, positions=(*STATEMENT.positions, on_xetra(100, 11040, 9200, ticker))), NOW)

    vuaa = store.positions()["VUAA"]
    assert set(store.positions()) == {"VUAA", "VWCG", "AVWS"}
    assert (vuaa["quantity"], vuaa["currency"], vuaa["exchange"]) == ("118", "USD", "LSEETF")
    assert float(vuaa["value"]) == pytest.approx(2184.30 + 11040 / .92)
    assert float(vuaa["cost"]) == pytest.approx(2003.94 + 9200 / .92)


def test_prices_cached_for_the_old_listing_go_when_only_the_new_one_is_held(store):
    store.save_statement(STATEMENT, NOW)
    for key in ("VUAA", "VUAA:daily", "VWCG"):
        store.save_quote(key, {"price": 1})

    store.save_statement(later(STATEMENT, positions=(on_xetra(18, 2009, 1843), *STATEMENT.positions[1:])), NOW)

    assert store.holdings()["VUAA"]["currency"] == "EUR" and instruments.resolve("VUAA").yahoo == "VUAA.DE"
    assert store.quote("VUAA") is None and store.quote("VUAA:daily") is None and store.quote("VWCG")


def test_targets_name_held_listings_or_cash_and_total_100(store):
    store.save_statement(STATEMENT, NOW)

    assert store.set_targets({"VUAA": "55", "VWCG": "20", "AVWS": "20", "cash": "5"}) == {
        "VUAA": .55, "VWCG": .2, "AVWS": .2, "CASH": .05}
    with pytest.raises(ValueError, match="total 100"):
        store.set_targets({"VUAA": "60"})
    with pytest.raises(ValueError, match="not a Yahoo symbol"):
        store.set_targets({"no such thing": "100"})


def test_a_new_listing_joins_the_target_by_its_yahoo_symbol_and_folds_in_once_held(store):
    store.save_statement(STATEMENT, NOW)

    assert store.set_targets({"VUAA": "50", "vwce.de": "50"}) == {"VUAA": .5, "VWCE.DE": .5}
    iwda = replace(STATEMENT.positions[0], symbol="VWCE", exchange="IBIS", currency="EUR", isin="IE00BK5BQT80")
    store.save_statement(replace(STATEMENT, positions=(*STATEMENT.positions, iwda)), NOW)

    assert store.targets() == {"VUAA": .5, "VWCE": .5}


def test_a_sync_stores_the_downloaded_statement(store, monkeypatch):
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "t" * 24)
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "42")
    raw = (Path(__file__).parents[1] / "fixtures" / "flex_statement.xml").read_bytes()

    assert ibkr.update(store, now=NOW, fetch=lambda token, query: raw) is None

    assert store.account()["statement_to"] == "2026-11-17"


def test_ibkr_is_read_again_until_the_statement_covers_the_last_weekday(store):
    monday_noon = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)
    assert ibkr.demands_refresh(store, now=monday_noon)  # nothing stored yet

    store.save_statement(replace(STATEMENT, to_date=date(2026, 11, 12)), monday_noon)  # through Thursday
    assert not ibkr.demands_refresh(store, now=monday_noon)  # just read: wait before asking again
    assert ibkr.demands_refresh(store, now=datetime(2026, 11, 16, 16, tzinfo=timezone.utc))

    store.save_statement(replace(STATEMENT, to_date=date(2026, 11, 13)), monday_noon)  # through Friday
    assert not ibkr.demands_refresh(store, now=datetime(2026, 11, 16, 23, tzinfo=timezone.utc))


def test_the_sync_exists_only_once_ibkr_is_configured(monkeypatch):
    from macro_portfolio_dashboard.schedule import runner
    monkeypatch.delenv("IBKR_FLEX_TOKEN", raising=False)
    assert "ibkr" not in {c.name for c in runner._macro_collectors()}

    monkeypatch.setenv("IBKR_FLEX_TOKEN", "t" * 24)
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "42")
    assert "ibkr" in {c.name for c in runner._macro_collectors()}


def test_token_expiry_is_counted_from_the_date_chosen_when_it_was_made(monkeypatch):
    monkeypatch.setenv("IBKR_FLEX_TOKEN_EXPIRES", "2026-12-01")
    assert ibkr.token_days_left(date(2026, 11, 18)) == 13

    monkeypatch.delenv("IBKR_FLEX_TOKEN_EXPIRES")
    assert ibkr.token_days_left(date(2026, 11, 18)) is None


def test_history_older_than_a_year_is_read_window_by_window_until_the_account_starts(store, monkeypatch):
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "t" * 24)
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "42")
    funded = replace(STATEMENT, nav=STATEMENT.nav[1:])  # the year opens with money already in the account
    store.save_statement(funded, NOW)
    old_buy = replace(STATEMENT.trades[0], trade_id="1", trade_date=date(2025, 3, 3))
    older = {date(2025, 11, 17): replace(STATEMENT, from_date=date(2024, 11, 18), to_date=date(2025, 11, 17), positions=(),
                                         cash={}, trades=(old_buy,), nav=((date(2025, 3, 3), Decimal(0), Decimal(900)),),
                                         deposits=((date(2025, 3, 3), Decimal(900)),)),
             date(2024, 11, 17): replace(STATEMENT, from_date=date(2023, 11, 19), to_date=date(2024, 11, 17), positions=(),
                                         cash={}, trades=(), nav=(), deposits=())}
    asked = []
    monkeypatch.setattr(ibkr, "parse", lambda period: older[period[1]])

    while ibkr.history_due(store):
        ibkr.backfill(store, fetch=lambda token, query, period: asked.append(period) or period)

    assert asked == [(date(2024, 11, 18), date(2025, 11, 17)), (date(2023, 11, 19), date(2024, 11, 17))]
    assert store.trades()[0]["trade_date"] == "2025-03-03" and store.deposits()[0] == (date(2025, 3, 3), 900.)
    assert set(store.holdings()) == {"VUAA", "VWCG", "AVWS"}  # holdings come only from the latest statement


def test_a_statement_starting_from_nothing_needs_no_older_history(store):
    store.save_statement(STATEMENT, NOW)  # its first daily value is 0

    assert not ibkr.history_due(store)


def test_a_period_ibkr_did_not_honour_is_refused(store, monkeypatch):
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "t" * 24)
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "42")
    store.save_statement(replace(STATEMENT, nav=STATEMENT.nav[1:]), NOW)
    monkeypatch.setattr(ibkr, "parse", lambda payload: STATEMENT)  # the default year again

    with pytest.raises(ValueError, match="instead of"):
        ibkr.backfill(store, fetch=lambda token, query, period: b"")
    assert ibkr.history_due(store)


def test_an_account_stored_before_the_history_read_existed_still_reads_older_years(store, monkeypatch):
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "t" * 24)
    monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "42")
    store.save_statement(replace(STATEMENT, nav=STATEMENT.nav[1:]), NOW)
    with store.connection() as db:
        db.execute("DELETE FROM account WHERE key='history_from'")
    first_day = store.nav()[0][0]
    asked = []
    monkeypatch.setattr(ibkr, "parse", lambda payload: replace(STATEMENT, from_date=date(2024, 11, 17), to_date=asked[-1][1], positions=(), cash={}, trades=(), nav=(), deposits=()))

    assert ibkr.history_due(store)
    ibkr.backfill(store, fetch=lambda token, query, period: asked.append(period) or b"")

    assert asked[0][1] == first_day - timedelta(days=1)
    assert not ibkr.history_due(store)


def test_holdings_and_cash_that_miss_ibkrs_total_are_flagged(store):
    from macro_portfolio_dashboard.portfolio import account as acct
    from tests.accounts import make_account
    store.save_statement(STATEMENT, NOW)
    account = make_account(store)
    assert acct.reconcile(account) is None
    account.nav[-1] = (account.nav[-1][0], account.nav[-1][1], account.nav[-1][2] + 400)
    assert "differ from IBKR's total" in acct.reconcile(account)
