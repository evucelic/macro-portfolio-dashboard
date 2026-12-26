"""Daily index history: drawdown geometry, reconciliation after revisions, and recovery from partial or failed downloads."""

import json
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from macro_portfolio_dashboard.collectors import entry
from macro_portfolio_dashboard.signals import market_signal
from macro_portfolio_dashboard.signals.readings import assess


def at(moment):
    """Run a test as if it were `moment`."""
    return patch.object(entry, "_utc_now", lambda: pd.Timestamp(moment))


without_pauses = patch.object(entry.time, "sleep", lambda seconds: None)


def prices(values):
    values = np.array(values, dtype=float)
    return pd.DataFrame({name: values.copy() for name in ("SPY", "NASDAQ", "DOW")},
                        index=pd.bdate_range("2024-01-02", periods=len(values), name="date"))


def score(values):
    with patch.object(market_signal, "get_entry_history", return_value=prices(values)):
        return market_signal.score()


def test_drawdown_remains_active_on_a_rebound_day():
    signal = score([100.] * 218 + [92., 93.])
    assert signal.passes
    assert signal.score == pytest.approx(-.07)
    assert signal.metrics["daily"] > 0


def test_a_red_day_does_not_qualify_without_a_five_percent_drawdown():
    signal = score([100.] * 219 + [99.])
    assert not signal.passes
    assert signal.score == pytest.approx(-.01)


def test_new_high_is_zero_drawdown():
    assert score([100.] * 219 + [102.]).score == 0


def test_last_occurrence_of_a_tied_high_is_the_peak_date():
    frame = prices([100.] * 219 + [94.])
    facts = market_signal.analyze_history(frame)
    assert facts["peak_date"] == str(frame.index[-2].date())


def test_peak_outside_the_lookback_is_excluded():
    signal = score([200.] * 150 + [100.] * 69 + [96.])
    assert not signal.passes
    assert signal.metrics["peak"] == 100


def test_drawdown_has_no_silent_short_history_fallback():
    with pytest.raises(ValueError, match="64 sessions"):
        score([100.] * 63)


@pytest.mark.parametrize("values, state", [
    (np.linspace(80, 120, 240), "uptrend"),
    (np.linspace(120, 80, 240), "downtrend"),
    (np.r_[np.linspace(80, 120, 239), 90], "under_pressure"),
    (np.r_[np.linspace(120, 80, 239), 115], "recovering"),
])
def test_trend_is_described_in_the_index_facts(values, state):
    assert score(values).metrics["trend"] == state


def test_short_trend_history_does_not_remove_valid_drawdown():
    signal = score([100.] * 63 + [94.])
    assert signal.passes
    assert signal.metrics["trend"] == "unknown"


def test_cached_daily_data_is_valid_over_a_weekend():
    frame = prices([100.] * 100)
    frame.index = pd.bdate_range(end="2026-07-24", periods=100)
    entry._validate_recency(frame, pd.Timestamp("2026-07-26 12:00Z"))


def test_old_session_is_rejected_when_trading_has_started():
    frame = prices([100.] * 100)
    frame.index = pd.bdate_range(end="2026-07-24", periods=100)
    with pytest.raises(ValueError, match="expected session 2026-07-27"):
        entry._validate_recency(frame, pd.Timestamp("2026-07-27 15:00Z"))


def test_previous_session_is_valid_before_open():
    frame = prices([100.] * 100)
    frame.index = pd.bdate_range(end="2026-07-24", periods=100)
    entry._validate_recency(frame, pd.Timestamp("2026-07-27 12:00Z"))


def test_failed_download_does_not_replace_adjusted_history(tmp_path):
    path = tmp_path / "daily.csv"
    path.write_text("last good cache")
    with patch.object(entry.yf, "download", return_value=pd.DataFrame()), patch.object(entry.time, "sleep"):
        assert entry.refresh_entry_history(path) is False
    assert path.read_text() == "last good cache"


def test_adjusted_download_is_normalized_and_published(tmp_path):
    path = tmp_path / "daily.csv"
    frame = prices([100.] * 250)
    frame = frame.rename(columns={"NASDAQ": "^IXIC", "DOW": "^DJI"})
    raw = pd.concat({"Close": frame}, axis=1)
    with patch.object(entry.yf, "download", return_value=raw) as download, patch.object(entry.time, "sleep"):
        assert entry.refresh_entry_history(path)
    assert download.call_args.kwargs["auto_adjust"] is True
    assert download.call_args.kwargs["interval"] == "1d"
    assert len(entry.entry_history(path)) == 250
    assert download.call_args.kwargs["threads"] is False


def test_closed_market_cached_read_does_not_download(tmp_path):
    path = tmp_path / "daily.csv"
    frame = prices([100.] * 100)
    frame.index = pd.bdate_range(end="2026-07-24", periods=100)
    frame.to_csv(path)
    with patch.object(entry, "refresh_entry_history") as refresh:
        result = entry.get_entry_history(False, path, now=pd.Timestamp("2026-07-26 12:00Z"))
    refresh.assert_not_called()
    assert len(result) == 100


def frame(values):
    return pd.DataFrame({name: values for name in ("SPY", "NASDAQ", "DOW")}, index=pd.bdate_range(end="2026-10-30", periods=len(values)))


def test_incremental_prices_rebase_the_retained_prefix_after_a_dividend():
    old = frame(np.linspace(80, 100, 250))
    new = old.tail(5).copy() * .98
    # Today's price move is not an adjustment anchor.
    new.iloc[-1] = old.iloc[-1] * 1.05
    merged = entry._merge_series(old.SPY, new.SPY)
    assert len(merged) == 250
    assert merged.iloc[0] == pytest.approx(old.SPY.iloc[0] * .98)
    assert merged.iloc[-1] == pytest.approx(old.SPY.iloc[-1] * 1.05)


def test_nonuniform_price_revision_requires_full_download():
    old = frame(np.linspace(80, 100, 250))
    new = old.tail(5).copy()
    new.iloc[0] *= .98
    with pytest.raises(ValueError, match="Nonuniform"):
        entry._merge_series(old.SPY, new.SPY)


@at("2026-10-30 21:00Z")
def test_recent_valid_daily_history_skips_a_repeat_network_request(tmp_path):
    path = tmp_path / "daily.csv"
    frame(np.linspace(80, 100, 250)).to_csv(path)
    with patch.object(entry, "refresh_entry_history") as refresh:
        entry.get_entry_history(True, path, now=pd.Timestamp("2026-11-01 12:00Z"))
    refresh.assert_not_called()


@at("2026-10-30 21:00Z")
def test_daily_full_reconciliation_is_followed_by_a_small_request(tmp_path):
    path = tmp_path / "daily.csv"
    original = frame(np.linspace(80, 100, 250)).rename(columns={"NASDAQ": "^IXIC", "DOW": "^DJI"})
    raw = pd.concat({"Close": original}, axis=1)
    with patch.object(entry.yf, "download", side_effect=[raw, raw.tail(5)]) as download, patch.object(entry.time, "sleep"):
        assert entry.refresh_entry_history(path)
        assert entry.refresh_entry_history(path)
    assert [c.kwargs["period"] for c in download.call_args_list] == [entry.MARKET_BOOTSTRAP_PERIOD, "5d"]
    assert len(entry.entry_history(path)) == 250


@at("2026-11-03 21:00Z")
def test_optional_european_calendar_does_not_invalidate_us_observations(tmp_path):
    dates = pd.bdate_range(end='2026-11-03', periods=250)
    frame = pd.DataFrame({name: np.linspace(80, 100, 250) for name in ('SPY','^IXIC','^DJI','^STOXX50E')}, index=dates)
    frame.loc[dates[-4], ['SPY','^IXIC','^DJI']] = np.nan
    raw = pd.concat({'Close': frame}, axis=1)
    with patch.object(entry.yf, 'download', return_value=raw), patch.object(entry.time, 'sleep'):
        assert entry.refresh_entry_history(tmp_path / 'prices.csv')
    saved = entry.entry_history(tmp_path / 'prices.csv')
    assert 'EURO50' in saved
    assert pd.isna(saved.loc[dates[-4], 'SPY'])


def test_invalid_optional_prices_do_not_disable_us_data():
    dates = pd.bdate_range(end='2026-11-03', periods=250)
    frame = pd.DataFrame({name: np.linspace(80, 100, 250) for name in ('SPY','NASDAQ','DOW','EURO50')}, index=dates)
    frame.loc[dates[-1], 'EURO50'] = -1
    result = entry._normalize(frame)
    assert 'EURO50' not in result and 'SPY' in result


@at("2026-11-03 21:00Z")
def test_existing_cache_acquires_european_history_once_without_repeated_full_downloads(tmp_path):
    path = tmp_path / 'prices.csv'
    dates = pd.bdate_range(end='2026-11-03', periods=250)
    old = pd.DataFrame({name: np.linspace(80,100,250) for name in ('SPY','NASDAQ','DOW')}, index=dates)
    old.to_csv(path)
    path.with_suffix('.meta.json').write_text(json.dumps({'full_refresh_date': pd.Timestamp.now(tz='America/New_York').date().isoformat(), 'bootstrap_scope': entry.MARKET_BOOTSTRAP_PERIOD}))
    new = old.rename(columns={'NASDAQ':'^IXIC','DOW':'^DJI'}).assign(**{'^STOXX50E': np.linspace(4000,5000,250)})
    raw = pd.concat({'Close':new}, axis=1)
    with patch.object(entry.yf, 'download', return_value=raw) as download, patch.object(entry.time, 'sleep'):
        assert entry.refresh_entry_history(path)
        assert entry.refresh_entry_history(path)
    assert [c.kwargs['period'] for c in download.call_args_list] == [entry.MARKET_DAILY_PERIOD, '5d']
    assert len(entry.entry_history(path).EURO50.dropna()) == 250


NOW = pd.Timestamp('2026-11-05 02:02Z')  # Nov 4, 20:02 Chicago; user's end-of-day case


def history(end='2026-11-03'):
    dates = pd.bdate_range(end=end, periods=250)
    return pd.DataFrame({name: np.r_[np.full(249,100.),93.] for name in ('SPY','NASDAQ','DOW')},index=dates)


def save(path, frame):
    frame.to_csv(path)
    path.with_suffix('.meta.json').write_text(json.dumps({
        'full_refresh_date':'2026-11-04', 'bootstrap_scope':entry.MARKET_BOOTSTRAP_PERIOD,
        'optional_indexes':list(entry.OPTIONAL_INDEX_TICKERS), 'last_success':'2026-11-04T12:00:00Z',
    }))


def provider(frame):
    return pd.concat({'Close':frame.rename(columns={'NASDAQ':'^IXIC','DOW':'^DJI'})},axis=1)


@at(NOW)
@without_pauses
def test_missing_close_is_repaired_with_a_single_symbol_request(tmp_path):
    path=tmp_path/'daily.csv'
    old=history(); save(path,old)
    fresh=pd.concat([old.tail(5),pd.DataFrame({'SPY':[94.],'NASDAQ':[95.],'DOW':[96.]},index=pd.to_datetime(['2026-11-04']))])
    batch=fresh.copy(); batch.loc[pd.Timestamp('2026-11-04'),'SPY']=np.nan
    def download(tickers, **kwargs):
        return provider(fresh[['SPY']] if tickers==['SPY'] else batch)
    with patch.object(entry.yf,'download',side_effect=download) as request:
        result=entry.get_entry_history(True,path,now=NOW)
    assert not result.attrs['stale']
    assert result.SPY.dropna().index[-1] == pd.Timestamp('2026-11-04')
    assert [c.args[0] for c in request.call_args_list] == [['SPY','^IXIC','^DJI','^STOXX50E'],['SPY']]


@at(NOW)
@without_pauses
def test_nasdaq_outage_does_not_hide_fresh_spy_or_erase_nasdaq_cache(tmp_path):
    path=tmp_path/'daily.csv'; old=history(); save(path,old)
    fresh=pd.concat([old.tail(5),pd.DataFrame({'SPY':[94.],'NASDAQ':[np.nan],'DOW':[96.]},index=pd.to_datetime(['2026-11-04']))])
    fresh.NASDAQ=np.nan
    def download(tickers, **kwargs):
        return pd.DataFrame() if tickers==['^IXIC'] else provider(fresh)
    with patch.object(entry.yf,'download',side_effect=download):
        result=entry.get_entry_history(True,path,now=NOW)
    with patch.object(market_signal,'get_entry_history',return_value=result):
        signal=market_signal.score()
    assert signal.passes and not signal.metrics['stale']
    assert signal.metrics['index_changes']['NASDAQ']['date']=='2026-11-03'
    assert result.NASDAQ.dropna().iloc[-1] == 93.
    assert signal.metrics['index_facts']['NASDAQ']['price'] == 93.


@at(NOW)
@without_pauses
def test_total_provider_failure_keeps_cached_numbers_and_does_not_pass_stale_gate(tmp_path):
    path=tmp_path/'daily.csv'; old=history(); save(path,old)
    original=path.read_bytes(); modified=path.stat().st_mtime_ns
    with patch.object(entry.yf,'download',side_effect=TimeoutError('provider unavailable')):
        result=entry.get_entry_history(True,path,now=NOW)
    assert path.read_bytes()==original and path.stat().st_mtime_ns==modified
    assert result.attrs['stale'] and result.attrs['refresh_failed']
    assert result.attrs['retrieved_at']=='2026-11-04T12:00:00Z'
    with patch.object(market_signal,'get_entry_history',return_value=result):
        signal=market_signal.score()
    assert signal.score==pytest.approx(-.07) and not signal.passes
    assert assess([signal]).state=='incomplete'
    assert signal.metrics['stale']


@at(NOW)
@without_pauses
def test_retry_cooldown_prevents_multiple_full_attempts_during_outage(tmp_path):
    path=tmp_path/'daily.csv'; save(path,history())
    with patch.object(entry.yf,'download',side_effect=TimeoutError('offline')) as request:
        entry.get_entry_history(True,path,now=NOW)
        first=request.call_count
        entry.get_entry_history(True,path,now=NOW+pd.Timedelta(seconds=10))
        assert request.call_count==first
        entry.get_entry_history(True,path,now=NOW+pd.Timedelta(seconds=61))
        assert request.call_count>first


def test_single_bad_peer_value_does_not_reject_valid_spy():
    frame=history('2026-11-04'); frame.loc[frame.index[-1],'NASDAQ']=float('inf')
    result=entry._normalize(frame)
    assert result.SPY.iloc[-1]==93. and pd.isna(result.NASDAQ.iloc[-1])
