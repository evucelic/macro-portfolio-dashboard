"""Industry earnings estimates: weighted by company, with the coverage behind them."""

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from macro_portfolio_dashboard.collectors import sectors
from macro_portfolio_dashboard.signals import sector_signal


def test_industry_market_caps_arithmetic(monkeypatch):
    class FakeSector:
        def __init__(self, key):
            self.overview = {"market_cap": 1000.0}
            self.industries = pd.DataFrame({"name": ["Ind A"], "market weight": [0.5]}, index=["ind-a"])

    monkeypatch.setattr(sectors.yf, "Sector", FakeSector)
    monkeypatch.setattr(sectors, "SECTOR_INDUSTY_MAPPING_LC", {"tech": "Technology"})
    df = sectors._industry_market_caps()
    assert df.iloc[0]["market_cap"] == 500.0


def test_industry_earnings_growth_weighted_average(monkeypatch):
    top_df = pd.DataFrame({"market weight": [0.6, 0.4]}, index=["AAA", "BBB"])

    class FakeIndustry:
        def __init__(self, key):
            self.top_companies = top_df

    class FakeTicker:
        def __init__(self, symbol):
            growth = 0.1 if symbol == "AAA" else 0.2
            self.earnings_estimate = pd.DataFrame({"growth": [growth]}, index=["+1y"])

    monkeypatch.setattr(sectors.yf, "Industry", FakeIndustry)
    monkeypatch.setattr(sectors.yf, "Ticker", FakeTicker)
    result = sectors._industry_earnings_data("some-key")["earnings_growth_estimate_1y"]
    assert result == pytest.approx(0.6 * 0.1 + 0.4 * 0.2)


def test_industry_earnings_growth_skips_missing_growth_column(monkeypatch):
    top_df = pd.DataFrame({"market weight": [0.5, 0.5]}, index=["AAA", "BBB"])

    class FakeIndustry:
        def __init__(self, key):
            self.top_companies = top_df

    class FakeTicker:
        def __init__(self, symbol):
            if symbol == "AAA":
                self.earnings_estimate = pd.DataFrame({"other_col": [1]}, index=["+1y"])
            else:
                self.earnings_estimate = pd.DataFrame({"growth": [0.3]}, index=["+1y"])

    monkeypatch.setattr(sectors.yf, "Industry", FakeIndustry)
    monkeypatch.setattr(sectors.yf, "Ticker", FakeTicker)
    assert sectors._industry_earnings_data("k")["earnings_growth_estimate_1y"] == 0.3


def test_industry_earnings_growth_no_top_companies(monkeypatch):
    class FakeIndustry:
        def __init__(self, key):
            self.top_companies = None

    monkeypatch.setattr(sectors.yf, "Industry", FakeIndustry)
    result = sectors._industry_earnings_data("k")["earnings_growth_estimate_1y"]
    assert result != result  # NaN


def test_update_sector_data_fetch_exception_leaves_cache_untouched(tmp_path):
    path = tmp_path / "sectors.csv"
    with patch("macro_portfolio_dashboard.collectors.sectors._industry_market_caps", side_effect=RuntimeError("boom")):
        error = sectors.update_sector_data(path)
    assert not path.exists()
    assert error is not None
    assert "boom" in error


def test_update_sector_data_writes_industries_and_their_companies(tmp_path):
    path, members = tmp_path / "sectors.csv", tmp_path / "companies.csv"
    n = sectors.EARNINGS_INDUSTRIES
    ranking = pd.DataFrame({"industry": [f"X{i}" for i in range(n)], "key": [f"x{i}" for i in range(n)], "market_cap": [1.] * n})
    company = {"symbol": "AAA", "name": "A Inc", "weight": .5, "growth_1y": .1}
    with patch.object(sectors, "_industry_market_caps", return_value=ranking), \
         patch.object(sectors, "_industry_earnings_data", side_effect=lambda key: {
             "earnings_growth_estimate_1y": .1, "sampled_companies": 8, "covered_companies": 8, "sampled_weight": .8,
             "covered_weight": .8, "estimate_coverage": 1., "companies": [company]}):
        error = sectors.update_sector_data(path, members)
    assert error is None
    assert len(pd.read_csv(path)) == n and "companies" not in pd.read_csv(path).columns
    assert path.with_name("sectors_history.csv").exists()
    written = sectors.companies(members)
    assert len(written) == n and set(written["industry_key"]) == set(ranking["key"])


def test_a_company_carries_its_revisions_and_the_industry_its_weighted_trend(monkeypatch):
    top_df = pd.DataFrame({"market weight": [0.75, 0.25], "name": ["Aa", "Bb"]}, index=["AAA", "BBB"])

    class FakeIndustry:
        def __init__(self, key):
            self.top_companies = top_df

    class FakeTicker:
        def __init__(self, symbol):
            now, then = (2.2, 2.0) if symbol == "AAA" else (1.0, 1.0)
            self.earnings_estimate = pd.DataFrame({"growth": [.05, .1], "avg": [1.9, now], "numberOfAnalysts": [30, 28]}, index=["0y", "+1y"])
            self.eps_trend = pd.DataFrame({"90daysAgo": [then], "30daysAgo": [now]}, index=["+1y"])
            self.eps_revisions = pd.DataFrame({"upLast30days": [5], "downLast30days": [1]}, index=["+1y"])

    monkeypatch.setattr(sectors.yf, "Industry", FakeIndustry)
    monkeypatch.setattr(sectors.yf, "Ticker", FakeTicker)
    result = sectors._industry_earnings_data("k")
    first = result["companies"][0]
    assert first["name"] == "Aa" and first["up_30d"] == 5 and first["down_30d"] == 1 and first["analysts"] == 28
    assert result["revision_90d"] == pytest.approx(.75 * .1)
    assert result["earnings_growth_estimate_0y"] == pytest.approx(.05)


def test_earnings_metadata_discloses_missing_heavy_constituent():
    industry = MagicMock()
    industry.top_companies = pd.DataFrame({"market weight": [.8, .2]}, index=["AAA", "BBB"])
    def ticker(symbol):
        result = MagicMock()
        result.earnings_estimate = pd.DataFrame() if symbol == "AAA" else pd.DataFrame({"growth": [.3], "numberOfAnalysts": [12]}, index=["+1y"])
        return result
    with patch.object(sectors.yf, "Industry", return_value=industry), patch.object(sectors.yf, "Ticker", side_effect=ticker):
        data = sectors._industry_earnings_data("industry")
    assert data["earnings_growth_estimate_1y"] == .3
    assert data["estimate_coverage"] == pytest.approx(.2)
    assert data["covered_companies"] == 1
    assert data["analysts_min"] == 12


def test_insufficient_earnings_coverage_cannot_produce_a_green_quorum():
    data = pd.DataFrame({"industry": list("ABCDE"), "market_cap": [1e12]*5,
                         "earnings_growth_estimate_1y": [.3]*5, "estimate_coverage": [.2]*5})
    with patch.object(sector_signal, "sector_performance", return_value=data):
        with pytest.raises(ValueError, match="coverage"):
            sector_signal.score()
