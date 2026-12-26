"""The hourly VIX cache, and the decades of daily closes that give it a scale without touching the fear rule."""

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from macro_portfolio_dashboard.collectors import vix
from macro_portfolio_dashboard.signals import vix_signal


def test_refresh_vix_cache_first_run(tmp_path):
    path = tmp_path / "vix.csv"
    idx = pd.date_range("2026-01-01", periods=3, freq="h", tz="UTC")
    series = pd.Series([20.0, 21.0, 22.0], index=idx, name="Close")
    with patch("macro_portfolio_dashboard.collectors.vix._download_close", return_value=series):
        assert vix.refresh_vix_cache(path) is True
    df = pd.read_csv(path, index_col=0)
    assert len(df) == 3


def test_refresh_vix_cache_keeps_the_newer_value_for_an_overlapping_timestamp(tmp_path):
    path = tmp_path / "vix.csv"
    idx1 = pd.date_range("2026-01-01", periods=2, freq="h", tz="UTC")
    pd.Series([20.0, 21.0], index=idx1, name="Close").to_csv(path)
    idx2 = pd.date_range("2026-01-01 01:00", periods=2, freq="h", tz="UTC")
    new_series = pd.Series([99.0, 23.0], index=idx2, name="Close")
    with patch("macro_portfolio_dashboard.collectors.vix._download_close", return_value=new_series):
        vix.refresh_vix_cache(path)
    df = pd.read_csv(path, index_col=0)
    assert len(df) == 3
    assert df["Close"].iloc[1] == 99.0


def test_refresh_vix_cache_no_data(tmp_path):
    path = tmp_path / "vix.csv"
    with patch("macro_portfolio_dashboard.collectors.vix._download_close", return_value=None):
        assert vix.refresh_vix_cache(path) is False
    assert not path.exists()


def test_load_latest_cached_vix_missing_file(tmp_path):
    assert vix.load_latest_cached_vix(tmp_path / "nope.csv") is None


def test_load_latest_cached_vix_missing_close_column(tmp_path):
    path = tmp_path / "vix.csv"
    pd.DataFrame({"Other": [1, 2]}).to_csv(path)
    assert vix.load_latest_cached_vix(path) is None


def test_load_latest_cached_vix_normal(tmp_path):
    path = tmp_path / "vix.csv"
    idx = pd.date_range("2026-01-01", periods=2, freq="h", tz="UTC")
    pd.Series([20.0, 25.0], index=idx, name="Close").to_csv(path)
    assert vix.load_latest_cached_vix(path) == 25.0


def test_load_latest_cached_vix_empty_file(tmp_path):
    path = tmp_path / "vix.csv"
    pd.DataFrame({"Close": []}).to_csv(path)
    assert vix.load_latest_cached_vix(path) is None


def test_get_latest_vix_raises_when_no_cache_and_download_fails(tmp_path):
    path = tmp_path / "vix.csv"
    with patch("macro_portfolio_dashboard.collectors.vix._download_close", return_value=None):
        with pytest.raises(RuntimeError):
            vix.get_latest_vix(path)


def test_vix_change_pct_needs_two_distinct_days(tmp_path):
    path = tmp_path / "vix.csv"
    idx = pd.date_range("2026-01-01", periods=2, freq="h", tz="UTC")
    pd.Series([20.0, 21.0], index=idx, name="Close").to_csv(path)
    assert vix.vix_change_pct(path) is None


def test_vix_change_pct_compares_the_last_bar_of_each_day(tmp_path):
    path = tmp_path / "vix.csv"
    idx = list(pd.date_range("2026-01-01 14:00", periods=2, freq="h", tz="UTC")) + list(
        pd.date_range("2026-01-02 14:00", periods=2, freq="h", tz="UTC")
    )
    pd.Series([99.0, 20.0, 99.0, 25.0], index=pd.DatetimeIndex(idx), name="Close").to_csv(path)
    assert vix.vix_change_pct(path) == pytest.approx(0.25)


def test_vix_change_pct_missing_file(tmp_path):
    assert vix.vix_change_pct(tmp_path / "nope.csv") is None


def test_downloaded_vix_highs_survive_cache_merge(tmp_path):
    path = tmp_path / 'vix.csv'
    index = pd.date_range('2026-11-02 15:00', periods=3, freq='h', tz='UTC')
    raw = pd.DataFrame({'Close':[20.,21.,22.], 'High':[22.,25.,24.]}, index=index)
    with patch.object(vix.yf, 'download', return_value=raw), patch.object(vix.time, 'sleep'):
        assert vix.refresh_vix_cache(path)
    daily = vix.daily_history(path)
    assert daily.vix.iloc[-1] == 22.
    assert daily.high.iloc[-1] == 25.


def test_vix_cache_age_cannot_hide_a_stale_source_session(tmp_path):
    path = tmp_path/'vix.csv'
    pd.Series([24.], index=pd.DatetimeIndex(['2026-10-30T20:00Z']), name='Close').to_csv(path)
    with patch.object(vix, 'refresh_vix_cache', return_value=False) as refresh:
        with pytest.raises(RuntimeError, match='expected session'):
            vix.get_latest_vix(path, now=pd.Timestamp('2026-11-02T15:00Z'))
    refresh.assert_called_once()


def test_vix_valid_weekend_cache_does_not_refetch(tmp_path):
    path = tmp_path/'vix.csv'
    pd.Series([24.], index=pd.DatetimeIndex(['2026-10-30T20:00Z']), name='Close').to_csv(path)
    with patch.object(vix, 'refresh_vix_cache') as refresh:
        assert vix.get_latest_vix(path, now=pd.Timestamp('2026-11-01T15:00Z')) == 24.
    refresh.assert_not_called()


@pytest.mark.parametrize('value', [float('nan'), float('inf'), 0., -1.])
def test_invalid_cached_vix_is_not_a_market_reading(tmp_path, value):
    path = tmp_path/'vix.csv'
    pd.DataFrame({'Close':[value]}).to_csv(path)
    assert vix.load_latest_cached_vix(path) is None


def test_closed_market_signal_rejects_stale_vix_without_refreshing():
    with patch.object(vix_signal, 'load_latest_cached_vix', return_value=35.), \
         patch.object(vix_signal, '_vix_session_is_current', return_value=False), \
         patch.object(vix_signal, 'get_latest_vix') as fetch:
        with pytest.raises(ValueError, match='expected session'):
            vix_signal.score(allow_refresh=False)
    fetch.assert_not_called()


def closes(values, end="2026-10-30"):
    return pd.DataFrame({"date": pd.bdate_range(end=end, periods=len(values)), "vix": values})


def test_download_extends_the_archive_and_keeps_older_local_rows(tmp_path):
    path = tmp_path / "vixhistory.csv"
    closes([15.] * 40).to_csv(path, index=False)
    new = closes([15.] * 4 + [31.]).rename(columns={"vix": "value"})
    with patch.object(vix, "fetch_series_with_retries", return_value=(new, None)):
        assert vix.update_vix_history(path) is None
    loaded = vix.vix_long_history(path)
    assert len(loaded) == 40 and loaded.vix.iloc[-1] == 31.


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 0., -3., 900.])
def test_invalid_download_keeps_the_last_good_archive(tmp_path, value):
    path = tmp_path / "vixhistory.csv"
    path.write_text("last good cache")
    new = closes([value]).rename(columns={"vix": "value"})
    with patch.object(vix, "fetch_series_with_retries", return_value=(new, None)):
        assert "Invalid VIX history" in vix.update_vix_history(path)
    assert path.read_text() == "last good cache"


def test_future_or_shorter_download_is_rejected(tmp_path):
    path = tmp_path / "vixhistory.csv"
    closes([15.] * 10).to_csv(path, index=False)
    original = path.read_text()
    future = closes([15.], end="2199-01-04").rename(columns={"vix": "value"})
    earlier = closes([15.] * 3, end="2026-10-01").rename(columns={"vix": "value"})
    for frame, reason in ((future, "future"), (earlier, "ends before")):
        with patch.object(vix, "fetch_series_with_retries", return_value=(frame, None)):
            assert reason in vix.update_vix_history(path)
        assert path.read_text() == original


def test_failed_download_reports_the_error_without_writing(tmp_path):
    path = tmp_path / "vixhistory.csv"
    with patch.object(vix, "fetch_series_with_retries", return_value=(None, "HTTPError: 503")):
        assert vix.update_vix_history(path) == "HTTPError: 503"
    assert not path.exists()


def test_recent_hourly_rows_win_and_missing_archive_is_not_an_error(tmp_path):
    recent = closes([20.] * 30)
    recent["high"] = 21.
    recent.attrs["observed_at"] = "2026-10-30T20:00:00+00:00"
    assert vix.with_long_history(recent, tmp_path / "absent.csv") is recent
    path = tmp_path / "vixhistory.csv"
    closes([12.] * 300).to_csv(path, index=False)  # overlaps the recent rows with other values
    combined = vix.with_long_history(recent, path)
    assert len(combined) == 300 and (combined.vix.tail(30) == 20.).all() and (combined.vix.head(270) == 12.).all()
    assert combined.attrs["observed_at"] == "2026-10-30T20:00:00+00:00"
    path.write_text("date,vix\nnot-a-date,x\n")
    assert vix.with_long_history(recent, path) is recent


def test_long_history_scales_the_reading_but_never_changes_the_rule():
    recent = closes([20.] * 24 + [25.])
    recent["high"] = recent.vix
    older = closes(list(np.linspace(10, 60, 2000)), end="2026-09-01")
    def score(history):
        with patch.object(vix_signal, "daily_history", return_value=recent), \
             patch.object(vix_signal, "vix_change_pct", return_value=.1), \
             patch.object(vix_signal, "with_long_history", return_value=history):
            return vix_signal.score(vix=25.)
    short, long = score(recent), score(pd.concat([older, recent], ignore_index=True))
    assert (short.passes, short.state, short.metrics["recent_peak"]) == (long.passes, long.state, long.metrics["recent_peak"])
    assert short.metrics["percentile"] is None  # 25 sessions cannot say how unusual a reading is
    assert long.metrics["since"] == str(older.date.iloc[0].date())
    assert long.metrics["percentile"] == pytest.approx(float((pd.concat([older.vix, recent.vix]) <= 25).mean()))
    assert len(long.history) == 2025
