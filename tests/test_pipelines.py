import pytest
"""End-to-end tests across the collector -> cache -> signal seam, network faked."""

from unittest.mock import MagicMock, patch

import pandas as pd

from macro_portfolio_dashboard.collectors import sectors, vix, yield_curve
from macro_portfolio_dashboard.signals import market_signal, sector_signal, vix_signal, yield_curve_signal

_TRADING_DAYS = 60
_CURVE = 0.85
_TWO_YEAR = 4.90
_FED_FUNDS = 4.33


def _observation_dates():
    return pd.bdate_range("2026-06-01", periods=_TRADING_DAYS)


def _fred_csv(series_id, value):
    rows = "".join(f"{day.date()},{value}\n" for day in _observation_dates())
    return f"observation_date,{series_id}\n{rows}"


def _fake_fred_get(url, params=None, timeout=None):
    served = {
        "T10Y3M": _fred_csv("T10Y3M", _CURVE),
        "DGS2": _fred_csv("DGS2", _TWO_YEAR),
        "DFF": _fred_csv("DFF", _FED_FUNDS),
    }
    response = MagicMock()
    response.text = served[params["id"]]
    return response


def _write_pre_schema_cache(path):
    rows = "".join(f"{day.date()},{_CURVE}\n" for day in _observation_dates())
    path.write_text(f"date,spread\n{rows}")


def _refresh(path):
    with patch("macro_portfolio_dashboard.collectors.fred.requests.get", side_effect=_fake_fred_get), patch(
        "macro_portfolio_dashboard.collectors.yield_curve.time.sleep"
    ):
        return yield_curve.update_yield_curve_data(path)


def _score_against(path):
    with patch(
        "macro_portfolio_dashboard.signals.yield_curve_signal.yield_curve_history",
        side_effect=lambda: yield_curve.yield_curve_history(path),
    ):
        return yield_curve_signal.score()


def test_a_curve_without_the_policy_legs_scores_without_them(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    _write_pre_schema_cache(path)

    signal = _score_against(path)

    assert signal.metrics["policy_spread"] is None


def test_refreshing_a_pre_schema_cache_adds_the_policy_column(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    _write_pre_schema_cache(path)

    assert _refresh(path) is None

    signal = _score_against(path)

    assert signal.metrics["policy_spread"] == pytest.approx(_TWO_YEAR - _FED_FUNDS)


def test_a_refreshed_cache_no_longer_demands_a_refresh(tmp_path):
    """Once the column is there the schema rule goes quiet, leaving the journal's daily gate."""
    path = tmp_path / "yieldcurve.csv"
    _write_pre_schema_cache(path)
    _refresh(path)

    assert yield_curve.demands_refresh(path) is False


def _vix_bars(closes, start="2026-01-01 14:00"):
    index = pd.date_range(start, periods=len(closes), freq="D", tz="UTC")
    return pd.Series(closes, index=index, name="Close")


def test_a_vix_download_reaches_the_signal_through_the_cache(tmp_path):
    path = tmp_path / "vix.csv"
    with patch("macro_portfolio_dashboard.collectors.vix._download_close", return_value=_vix_bars([18.0, 33.0])):
        vix.refresh_vix_cache(path)
        with patch(
            "macro_portfolio_dashboard.signals.vix_signal.get_latest_vix", new=lambda: vix.get_latest_vix(path, now=pd.Timestamp("2026-01-02 20:00Z"))
        ), patch("macro_portfolio_dashboard.signals.vix_signal.vix_change_pct", new=lambda: vix.vix_change_pct(path)):
            signal = vix_signal.score()

    assert signal.score == 33.0
    assert signal.state == "strong"
    assert signal.metrics["change"] == pytest.approx(33 / 18 - 1)


def test_a_market_download_reaches_the_signal_through_the_cache(tmp_path):
    from macro_portfolio_dashboard.collectors import entry
    path = tmp_path / "marketdaily.csv"
    index = pd.bdate_range("2025-01-01", periods=250)
    closes = [100.] * 249 + [90.]
    frame = pd.DataFrame({"SPY": closes, "^IXIC": closes, "^DJI": closes}, index=index)
    raw = pd.concat({"Close": frame}, axis=1)
    with patch.object(entry.yf, "download", return_value=raw), patch.object(entry.time, "sleep"):
        assert entry.refresh_entry_history(path)
    with patch.object(market_signal, "get_entry_history", return_value=entry.entry_history(path)):
        signal = market_signal.score()
    assert signal.passes
    assert abs(signal.metrics["drawdown"] + .1) < 1e-12


def test_a_sector_fetch_reaches_the_signal_through_the_cache(tmp_path):
    path = tmp_path / "sectors.csv"
    keys = [chr(ord("a") + i) for i in range(sectors.EARNINGS_INDUSTRIES)]
    ranked = pd.DataFrame({"key": keys, "industry": [k.upper() for k in keys],
                           "market_cap": [float(len(keys) - i) * 1e12 for i in range(len(keys))]})
    # the checklist reads the five largest; the rest are shown, not counted
    growth = {"a": 0.2, "b": 0.1, "c": 0.05, "d": -0.1, "e": -0.2} | {k: 0.3 for k in keys[5:]}
    with patch("macro_portfolio_dashboard.collectors.sectors._industry_market_caps", return_value=ranked), patch(
        "macro_portfolio_dashboard.collectors.sectors._industry_earnings_data",
        new=lambda key: {"earnings_growth_estimate_1y": growth[key], "estimate_coverage": 1., "sampled_companies": 8, "covered_companies": 8, "sampled_weight": .8, "covered_weight": .8}
    ):
        assert sectors.update_sector_data(path, tmp_path / "companies.csv") is None

    with patch(
        "macro_portfolio_dashboard.signals.sector_signal.sector_performance", new=lambda: sectors.sector_performance(path)
    ):
        signal = sector_signal.score()

    assert signal.state == "growing"
    assert signal.passes is True
    assert (signal.metrics["growing"], signal.metrics["sample_size"]) == (3, 5)
