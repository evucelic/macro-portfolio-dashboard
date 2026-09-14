import logging
from pathlib import Path
import random
import time

import pandas as pd
import yfinance as yf

from buysignal.config import FETCH_JITTER_SEC, VIX_CSV, VIX_INTERVAL, VIX_LOOKBACK_DAYS, VIX_TICKER

log = logging.getLogger(__name__)

_RECENT_WINDOW = "5d" # some room for failed fetches


def _download_close(period: str) -> pd.Series | None:
    time.sleep(random.uniform(*FETCH_JITTER_SEC))   # so the hourly requests aren't on a fixed schedule
    data = yf.download(
        VIX_TICKER,
        period=period,
        interval=VIX_INTERVAL,
        auto_adjust=False,
        progress=False,
        multi_level_index=False,
    )
    if data is None or data.empty:
        return None
    close = data["Close"].dropna()
    close.name = "Close"
    close.index = pd.to_datetime(close.index, utc=True)
    return close if not close.empty else None


def refresh_vix_cache(filepath: Path = VIX_CSV) -> bool:
    filepath = Path(filepath)
    first_run = not filepath.exists()

    new = _download_close(f"{VIX_LOOKBACK_DAYS}d" if first_run else _RECENT_WINDOW)
    if new is None:
        log.warning("VIX download returned no data; cache unchanged.")
        return False

    if first_run:
        filepath.parent.mkdir(parents=True, exist_ok=True)
    else:
        old = pd.read_csv(filepath, index_col=0)["Close"]
        old.index = pd.to_datetime(old.index, utc=True)
        new = pd.concat([old, new])
        new = new[~new.index.duplicated(keep="last")].sort_index()

    new.to_csv(filepath)
    log.info("VIX cache updated: %d rows, latest %s = %.2f", len(new), new.index[-1], new.iloc[-1])
    return True


def load_latest_cached_vix(filepath: Path = VIX_CSV) -> float | None:
    filepath = Path(filepath)
    if not filepath.exists():
        return None

    df = pd.read_csv(filepath, index_col=0)
    if df.empty or "Close" not in df.columns:
        return None
    return float(df["Close"].iloc[-1])


def vix_change_pct(filepath: Path = VIX_CSV) -> float | None:
    filepath = Path(filepath)
    if not filepath.exists():
        return None

    df = pd.read_csv(filepath, index_col=0)
    if df.empty or "Close" not in df.columns:
        return None
    df.index = pd.to_datetime(df.index, utc=True)
    daily = df["Close"].groupby(df.index.date).last().dropna()
    if len(daily) < 2:
        return None
    return daily.iloc[-1] / daily.iloc[-2] - 1


def get_latest_vix(filepath: Path = VIX_CSV) -> float:
    filepath = Path(filepath)
    first_run = not filepath.exists()
    refreshed = refresh_vix_cache(filepath)
    vix = load_latest_cached_vix(filepath)
    if vix is None:
        if first_run:
            raise RuntimeError(f"Unable to load VIX: download failed and no cache exists at {filepath}")
        if not refreshed:
            raise RuntimeError(f"Unable to load VIX from cache at {filepath}")
        raise RuntimeError(f"Unable to load VIX from cache at {filepath}")
    return vix


if __name__ == "__main__":
    from buysignal import logs

    logs.configure()
    refresh_vix_cache()
