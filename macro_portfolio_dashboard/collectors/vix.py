"""The VIX from two sources: Yahoo's hourly bars, and FRED's daily closes from 1990.

The hourly cache drives the fear rule but covers about two years; the long one only says how unusual today is.
"""

import logging
import math
from pathlib import Path
import random
import time

import numpy as np
import pandas as pd
import yfinance as yf

from macro_portfolio_dashboard.collectors.cache import write_csv
from macro_portfolio_dashboard.collectors.fred import fetch_series_with_retries
from macro_portfolio_dashboard.config import (
    FETCH_JITTER_SEC, LIVE_CACHE_TTL_SEC, VIX_CSV, VIX_HISTORY_CSV, VIX_HISTORY_SERIES, VIX_INTERVAL, VIX_LOOKBACK_DAYS,
    VIX_TICKER, YAHOO_TIMEOUT_SEC,
)

log = logging.getLogger(__name__)

_RECENT_WINDOW = "5d" # 5 days to have some leeway with failing to fetch
_MAX_PLAUSIBLE = 200.0  # the record close is under 90; anything near this is a broken download


def _download_close(period: str) -> pd.Series | None:
    """VIX closes for `period` as a UTC-indexed Series, or None if empty."""
    time.sleep(random.uniform(*FETCH_JITTER_SEC))   # jitter so hourly pulls aren't periodic
    data = yf.download(
        VIX_TICKER,
        period=period,
        interval=VIX_INTERVAL,
        auto_adjust=False,
        progress=False,
        multi_level_index=False,
        threads=False, timeout=YAHOO_TIMEOUT_SEC,
    )
    if data is None or data.empty:
        return None
    close = data["Close"].dropna()
    close.name = "Close"
    close.index = pd.to_datetime(close.index, utc=True)
    if "High" in data:
        close.attrs["highs"] = {pd.Timestamp(i).isoformat(): float(v) for i, v in data.High.dropna().items()}
    return close if not close.empty else None


def refresh_vix_cache(filepath: Path = VIX_CSV) -> bool:
    """Fetch recent VIX and merge into the cache (full history on first run)."""
    filepath = Path(filepath)
    first_run = not filepath.exists()

    old = None if first_run else pd.read_csv(filepath, index_col=0)
    needs_highs = old is not None and "High" not in old
    new = _download_close(f"{VIX_LOOKBACK_DAYS}d" if first_run or needs_highs else _RECENT_WINDOW)
    if new is None:
        log.warning("VIX download returned no data; cache unchanged.")
        return False

    highs = new.attrs.get("highs", {})
    new = new.to_frame(name="Close")
    new.attrs.clear()
    if highs:
        high = pd.Series(highs, dtype=float)
        high.index = pd.to_datetime(high.index, utc=True)
        new["High"] = high.reindex(new.index)
    if first_run:
        filepath.parent.mkdir(parents=True, exist_ok=True)
    else:
        old.index = pd.to_datetime(old.index, utc=True)
        new = pd.concat([old, new])
        new = new[~new.index.duplicated(keep="last")].sort_index()

    # Keep the provider-supported intraday window bounded on disk.
    cutoff = new.index[-1] - pd.Timedelta(days=VIX_LOOKBACK_DAYS)
    new = new.loc[new.index >= cutoff]
    write_csv(new, filepath, index=True)
    log.info("VIX cache updated: %d rows, latest %s = %.2f", len(new), new.index[-1], new.Close.iloc[-1])
    return True


def load_latest_cached_vix(filepath: Path = VIX_CSV) -> float | None:
    """Most recent cached VIX close, without fetching; None if absent or invalid."""
    filepath = Path(filepath)
    if not filepath.exists():
        return None

    df = pd.read_csv(filepath, index_col=0)
    if df.empty or "Close" not in df.columns:
        return None
    value = float(df["Close"].iloc[-1])
    return value if math.isfinite(value) and value > 0 else None


def vix_change_pct(filepath: Path = VIX_CSV) -> float | None:
    """Latest VIX close's % change vs the prior trading day's close, or None if too little history."""
    filepath = Path(filepath)
    if not filepath.exists():
        return None

    df = pd.read_csv(filepath, index_col=0)
    if df.empty or "Close" not in df.columns:
        return None
    df.index = pd.to_datetime(df.index, utc=True).tz_convert("America/New_York")
    daily = df["Close"].groupby(df.index.date).last().dropna()
    if len(daily) < 2:
        return None
    return daily.iloc[-1] / daily.iloc[-2] - 1


def _vix_session_is_current(filepath: Path, now: pd.Timestamp) -> bool:
    from macro_portfolio_dashboard.schedule.market_hours import _NYSE
    local = now.tz_convert("America/Chicago")
    schedule = _NYSE.schedule(start_date=(now-pd.Timedelta(days=14)).date(), end_date=local.date())
    dates = schedule.index
    # VIX opens before equities. Allow one hour for the first hourly observation.
    if local.hour < 3:
        dates = dates[dates.date < local.date()]
    if len(dates) == 0:
        return False
    try:
        history = daily_history(filepath)
        observed = history.date.iloc[-1].date()
        return dates[-1].date() <= observed <= local.date()
    except (OSError, ValueError, KeyError, IndexError):
        return False


def get_latest_vix(filepath: Path = VIX_CSV, now: pd.Timestamp | None = None) -> float:
    filepath = Path(filepath)
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
    recent = filepath.exists() and time.time() - filepath.stat().st_mtime < LIVE_CACHE_TTL_SEC
    source_current = _vix_session_is_current(filepath, now)
    if not recent or not source_current:
        refresh_vix_cache(filepath)
    vix = load_latest_cached_vix(filepath)
    if vix is None:
        raise RuntimeError(f"Unable to load VIX: download failed and no usable cache exists at {filepath}")
    if not _vix_session_is_current(filepath, now):
        raise RuntimeError("VIX observation predates the expected session")
    return vix


def daily_history(filepath: Path | str = VIX_CSV) -> pd.DataFrame:
    """Daily last observations for charting and fear context, without fetching."""
    frame = pd.read_csv(filepath, index_col=0)
    frame.index = pd.to_datetime(frame.index, utc=True).tz_convert("America/New_York")
    series = frame["Close"].groupby(frame.index.date).last().dropna()
    result = pd.DataFrame({"date": pd.to_datetime(series.index), "vix": series.to_numpy()})
    result.attrs["observed_at"] = frame.index[-1].tz_convert("UTC").isoformat()
    if "High" in frame:
        result["high"] = frame.High.groupby(frame.index.date).max().reindex(series.index).to_numpy()
    return result


def _validate(frame: pd.DataFrame) -> pd.DataFrame:
    if not {"date", "vix"}.issubset(frame.columns) or frame.empty:
        raise ValueError("VIX history is empty or malformed")
    frame = frame[["date", "vix"]].copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="raise")
    frame["vix"] = pd.to_numeric(frame["vix"], errors="raise")
    values = frame.vix.to_numpy(dtype=float)
    if frame.date.isna().any() or not np.isfinite(values).all() or (values <= 0).any() or (values > _MAX_PLAUSIBLE).any():
        raise ValueError("VIX history needs dates and positive, plausible closes")
    return frame.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)


def vix_long_history(filepath: Path | str = VIX_HISTORY_CSV) -> pd.DataFrame:
    """Daily closes (date, vix), ascending. Raises when the file is absent or invalid."""
    return _validate(pd.read_csv(filepath, parse_dates=["date"]))


def update_vix_history(filepath: Path | str = VIX_HISTORY_CSV) -> str | None:
    frame, error = fetch_series_with_retries(VIX_HISTORY_SERIES, "VIX daily history")
    if frame is None:
        return error or "VIX history download failed"
    try:
        new = _validate(frame.rename(columns={"value": "vix"}))
        today = pd.Timestamp.now(tz="America/New_York").tz_localize(None).normalize()
        if new.date.max() > today:
            raise ValueError("download contains a future observation")
        path = Path(filepath)
        try:
            old = vix_long_history(path)
        except (OSError, ValueError):
            old = None
        if old is not None and new.date.max() < old.date.max():
            raise ValueError("download ends before the existing observation")
        merged = new if old is None else pd.concat([old, new]).drop_duplicates("date", keep="last").sort_values("date")
        write_csv(merged, path)
    except (ValueError, KeyError, TypeError) as exc:
        return f"Invalid VIX history snapshot: {exc}"
    return None


def with_long_history(recent: pd.DataFrame, filepath: Path | str = VIX_HISTORY_CSV) -> pd.DataFrame:
    """Prepend older daily closes to the hourly cache's daily rows; the recent rows always win."""
    try:
        older = vix_long_history(filepath)
    except (OSError, ValueError, KeyError):
        return recent
    older = older[older.date < recent.date.min()]
    if older.empty:
        return recent
    combined = pd.concat([older, recent], ignore_index=True)
    combined.attrs.update(recent.attrs)
    return combined


if __name__ == "__main__":
    from macro_portfolio_dashboard import logs

    logs.configure()
    refresh_vix_cache()
