"""FRED through its API, and the yield curve cache built from three of its series."""

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
import requests

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.collectors import fred, yield_curve


def _obs(*rows):
    return [{"realtime_start": "2026-08-21", "realtime_end": "2026-08-21", "date": d, "value": v} for d, v in rows]


_FRED_OBS = _obs(("2026-08-18", "0.85"), ("2026-08-19", "."),   # market holiday: FRED's blank
                 ("2026-08-20", "0.82"), ("2026-08-21", "0.86"))
_FRED_SERIES_OBS = {
    "T10Y3M": _FRED_OBS,
    "DGS2": _obs(("2026-08-18", "3.90"), ("2026-08-20", "3.88"), ("2026-08-21", "3.92")),
    # Fed funds publishes a business day behind, so its last observation is missing here.
    "DFF": _obs(("2026-08-18", "4.33"), ("2026-08-20", "4.33")),
}


def _mock_fred_response(observations=_FRED_OBS):
    resp = MagicMock()
    resp.json.return_value = {"count": len(observations), "observations": observations}
    return resp


def _mock_fred_get(url, params=None, timeout=None, headers=None):
    """requests.get stand-in serving each FRED series id its own observations."""
    return _mock_fred_response(_FRED_SERIES_OBS[params["series_id"]])


def test_fred_fetch_series_parses_and_drops_holiday_blanks():
    with patch("macro_portfolio_dashboard.collectors.fred.requests.get", return_value=_mock_fred_response()):
        df = fred.fetch_series("T10Y3M")
    assert list(df.columns) == ["date", "value"]
    assert len(df) == 3
    assert df["value"].iloc[-1] == pytest.approx(0.86)
    assert df["date"].is_monotonic_increasing


def test_fred_asks_the_api_with_the_key_and_the_project_agent(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "k" * 32)
    with patch("macro_portfolio_dashboard.collectors.fred.requests.get", return_value=_mock_fred_response()) as get:
        fred.fetch_series("T10Y3M")
    assert get.call_args.args == (config.FRED_API_URL,)
    assert get.call_args.kwargs["params"] == {"series_id": "T10Y3M", "api_key": "k" * 32, "file_type": "json"}
    assert get.call_args.kwargs["headers"]["User-Agent"] == config.USER_AGENT


def test_fred_without_a_key_fails_before_any_request(monkeypatch):
    monkeypatch.delenv("FRED_API_KEY")
    with patch("macro_portfolio_dashboard.collectors.fred.requests.get") as get, pytest.raises(RuntimeError, match="FRED_API_KEY"):
        fred.fetch_series("T10Y3M")
    get.assert_not_called()


@pytest.mark.parametrize("failure", ["http", "connection"])
def test_fred_errors_never_carry_the_key(monkeypatch, failure):
    key = "s3cr3tk3y" + "0" * 23
    monkeypatch.setenv("FRED_API_KEY", key)
    url = f"{config.FRED_API_URL}?series_id=BAA10Y&api_key={key}&file_type=json"
    if failure == "http":
        reply = MagicMock(status_code=400)
        reply.json.return_value = {"error_code": 400, "error_message": "Bad Request.  The value for variable api_key is not registered."}
        error = requests.HTTPError(f"400 Client Error: Bad Request for url: {url}", response=reply)
    else:
        error = requests.ConnectionError(f"HTTPSConnectionPool(host='api.stlouisfed.org', port=443): Max retries exceeded with url: {url}")
    with patch("macro_portfolio_dashboard.collectors.fred.requests.get", side_effect=error):
        with pytest.raises(RuntimeError) as raised:
            fred.fetch_series("BAA10Y")
    assert key not in str(raised.value) and raised.value.__cause__ is None and raised.value.__suppress_context__
    assert ("HTTP 400" in str(raised.value) and "not registered" in str(raised.value)) if failure == "http" else "ConnectionError" in str(raised.value)


def test_update_yield_curve_data_writes_cache(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    with patch("macro_portfolio_dashboard.collectors.fred.requests.get", side_effect=_mock_fred_get), patch(
        "macro_portfolio_dashboard.collectors.yield_curve.time.sleep"
    ):
        error = yield_curve.update_yield_curve_data(path)
    assert error is None
    history = yield_curve.yield_curve_history(path)
    assert len(history) == 3
    assert history["spread"].iloc[-1] == pytest.approx(0.86)
    assert pd.isna(history["policy_spread"].iloc[-1])
    assert history["policy_spread"].dropna().iloc[-1] == pytest.approx(3.88 - 4.33)


def _failing_policy_leg(series_id, label):
    """fetch_series_with_retries stand-in: the curve fetches fine, the 2y leg is down."""
    if series_id == "T10Y3M":
        return pd.DataFrame({"date": [pd.Timestamp("2026-08-21")], "value": [0.86]}), None
    return None, "HTTPError: 503"


def test_update_yield_curve_data_caches_curve_when_policy_legs_fail(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    with patch(
        "macro_portfolio_dashboard.collectors.yield_curve.fetch_series_with_retries", side_effect=_failing_policy_leg
    ), patch("macro_portfolio_dashboard.collectors.yield_curve.time.sleep"):
        error = yield_curve.update_yield_curve_data(path)

    assert error == "policy spread: HTTPError: 503"
    history = yield_curve.yield_curve_history(path)
    assert history["spread"].iloc[-1] == pytest.approx(0.86)
    assert "policy_spread" not in history.columns


def test_update_yield_curve_data_keeps_cached_policy_spread_when_legs_return_nothing(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    path.write_text("date,spread,policy_spread\n2026-08-21,0.80,-0.41\n")
    empty = pd.DataFrame({"date": pd.to_datetime([]), "value": []})

    def legs(series_id, label):
        if series_id == "T10Y3M":
            return pd.DataFrame({"date": [pd.Timestamp("2026-08-21")], "value": [0.86]}), None
        return empty, None

    with patch("macro_portfolio_dashboard.collectors.yield_curve.fetch_series_with_retries", side_effect=legs), patch(
        "macro_portfolio_dashboard.collectors.yield_curve.time.sleep"
    ):
        yield_curve.update_yield_curve_data(path)

    history = yield_curve.yield_curve_history(path)
    assert history["policy_spread"].iloc[-1] == pytest.approx(-0.41)


def test_update_yield_curve_data_survives_a_truncated_cache(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    path.write_text("")

    with patch(
        "macro_portfolio_dashboard.collectors.yield_curve.fetch_series_with_retries", side_effect=_failing_policy_leg
    ), patch("macro_portfolio_dashboard.collectors.yield_curve.time.sleep"):
        error = yield_curve.update_yield_curve_data(path)

    assert error == "policy spread: HTTPError: 503"
    assert yield_curve.yield_curve_history(path)["spread"].iloc[-1] == pytest.approx(0.86)


def test_update_yield_curve_data_keeps_cached_policy_spread_when_legs_fail(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    path.write_text("date,spread,policy_spread\n2026-08-21,0.80,-0.41\n")

    with patch(
        "macro_portfolio_dashboard.collectors.yield_curve.fetch_series_with_retries", side_effect=_failing_policy_leg
    ), patch("macro_portfolio_dashboard.collectors.yield_curve.time.sleep"):
        yield_curve.update_yield_curve_data(path)

    history = yield_curve.yield_curve_history(path)
    assert history["spread"].iloc[-1] == pytest.approx(0.86)
    assert history["policy_spread"].iloc[-1] == pytest.approx(-0.41)


def test_update_yield_curve_data_failure_leaves_cache_untouched(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    with patch(
        "macro_portfolio_dashboard.collectors.yield_curve.fetch_series_with_retries", return_value=(None, "ConnectionError: boom")
    ), patch("macro_portfolio_dashboard.collectors.yield_curve.time.sleep"):
        error = yield_curve.update_yield_curve_data(path)
    assert not path.exists()
    assert error == "ConnectionError: boom"


def test_yield_curve_demands_refresh_missing_file(tmp_path):
    assert yield_curve.demands_refresh(tmp_path / "nope.csv") is True


def test_yield_curve_does_not_demand_refresh_when_the_cache_has_every_column(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    path.write_text("date,spread,policy_spread\n2026-08-21,0.86,-0.41\n")
    assert yield_curve.demands_refresh(path) is False


def test_yield_curve_demands_refresh_when_the_cache_is_truncated(tmp_path):
    path = tmp_path / "yieldcurve.csv"
    path.write_text("")
    assert yield_curve.demands_refresh(path) is True
