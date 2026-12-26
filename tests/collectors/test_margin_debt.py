"""FINRA margin debt: the workbook is parsed, dated and asked for again only when a release is due."""

from io import BytesIO
from unittest.mock import MagicMock, patch

import openpyxl
import pandas as pd
import pytest

from macro_portfolio_dashboard.collectors import margin_debt


@pytest.mark.parametrize(
    "age_months,day,expected_tier",
    [
        (0, 5, "fresh"),
        (1, 5, "fresh"),
        (1, 25, "fresh"),  # one-month lag is the normal caught-up state, checkpoint or not
        (1, 21, "fresh"),
        (1, 20, "fresh"),
        (2, 5, "fresh"),
        (2, 21, "refresh_due_soon"),  # exactly MARGIN_REFRESH_WINDOW_DAY, inclusive per `>=`
        (2, 25, "refresh_due_soon"),
        (2, 20, "fresh"),  # one day before the checkpoint
        (3, 5, "stale"),
        (3, 25, "stale"),
    ],
)
def test_data_freshness_tiers(age_months, day, expected_tier):
    today = pd.Timestamp(year=2026, month=7, day=day)
    latest_month = today.replace(day=1) - pd.DateOffset(months=age_months)
    history = pd.DataFrame({"month": [latest_month]})
    tier, _ = margin_debt.data_freshness(history, today)
    assert tier == expected_tier


def test_margin_demands_refresh_missing_file(tmp_path):
    assert margin_debt.demands_refresh(tmp_path / "nope.csv") is True


def test_margin_demands_refresh_false_when_the_cached_month_is_current(tmp_path):
    """The normal one-month FINRA lag: nothing new to find, so the daily gate is the schedule."""
    path = tmp_path / "m.csv"
    pd.DataFrame({"month": [pd.Timestamp("2026-06-01")]}).to_csv(path, index=False)
    assert margin_debt.demands_refresh(path, today=pd.Timestamp("2026-07-05")) is False


def test_margin_demands_refresh_when_the_release_checkpoint_has_passed(tmp_path):
    """Past the third week with the release still missing: worth a try every tick, refreshed
    today or not, which is exactly what the journal's daily gate would otherwise prevent.
    """
    path = tmp_path / "m.csv"
    pd.DataFrame({"month": [pd.Timestamp("2026-05-01")]}).to_csv(path, index=False)
    assert margin_debt.demands_refresh(path, today=pd.Timestamp("2026-07-26")) is True


def test_margin_does_not_demand_hourly_refreshes_for_a_stale_cache(tmp_path):
    """"stale" means the scraper looks broken; hitting FINRA every hour wouldn't fix that, so
    it falls back to the journal's daily gate.
    """
    path = tmp_path / "m.csv"
    pd.DataFrame({"month": [pd.Timestamp("2025-01-01")]}).to_csv(path, index=False)
    assert margin_debt.demands_refresh(path, today=pd.Timestamp("2026-07-26")) is False


def test_margin_demands_refresh_when_the_cache_is_unreadable(tmp_path):
    """A cache truncated by a kill mid-write must ask for a refetch, not raise out of the gate
    and take the whole tick - signal, alert and report - down with it.
    """
    path = tmp_path / "m.csv"
    path.write_text("")
    assert margin_debt.demands_refresh(path, today=pd.Timestamp("2026-07-26")) is True


def test_parse_xlsx():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Customer Margin Balances"
    ws.append(
        [
            "Year-Month",
            "Debit Balances in Customers' Securities Margin Accounts",
            "Free Credit Balances in Customers' Cash Accounts",
            "Free Credit Balances in Customers' Securities Margin Accounts",
        ]
    )
    ws.append(["2026-05", 1000, 500, 200])
    ws.append(["2026-06", 1100, 520, 210])
    buf = BytesIO()
    wb.save(buf)
    df = margin_debt._parse_xlsx(buf.getvalue())
    assert list(df.columns) == ["month", "debit_balances", "free_credit_cash", "free_credit_margin"]
    assert df["debit_balances"].tolist() == [1000, 1100]


def test_finra_margin_data_comes_from_its_official_workbook_and_nothing_else_is_accepted():
    workbook, page = MagicMock(content=b"PKworkbook"), MagicMock(content=b"<html>challenge</html>")
    with patch.object(margin_debt.requests, "get", return_value=workbook):
        assert margin_debt._fetch_xlsx_bytes() == b"PKworkbook"
    with patch.object(margin_debt.requests, "get", return_value=page), pytest.raises(ValueError, match="non-workbook"):
        margin_debt._fetch_xlsx_bytes()
