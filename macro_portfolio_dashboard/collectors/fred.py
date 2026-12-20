"""FRED series from the official API; blank observations are dropped."""

from __future__ import annotations

import logging
import math
import os
import random
import time

import pandas as pd
import requests

from macro_portfolio_dashboard.config import FRED_API_URL, SCRAPE_BACKOFF_SEC, SCRAPE_RETRIES, USER_AGENT

log = logging.getLogger(__name__)


def _observations(series_id: str) -> list[dict]:
    key = os.environ.get("FRED_API_KEY", "")
    if not key:
        raise RuntimeError("FRED_API_KEY is not set")
    try:
        resp = requests.get(FRED_API_URL, timeout=60, headers={"User-Agent": USER_AGENT},
                            params={"series_id": series_id, "api_key": key, "file_type": "json"})
        resp.raise_for_status()
        return resp.json()["observations"]
    except requests.HTTPError as exc:
        # The request URL carries the key, so the message is rebuilt without it; FRED's own message never echoes it.
        try:
            reason = exc.response.json().get("error_message", "")
        except ValueError:
            reason = ""
        raise RuntimeError(f"FRED {series_id}: HTTP {exc.response.status_code} {reason}".rstrip()) from None
    except requests.RequestException as exc:
        raise RuntimeError(f"FRED {series_id}: {type(exc).__name__}") from None


def fetch_series(series_id: str) -> pd.DataFrame:
    """Download a FRED series' full daily history as columns (date, value), ascending."""
    df = pd.DataFrame(_observations(series_id), columns=["date", "value"])
    df["date"] = pd.to_datetime(df["date"], format="%Y-%m-%d", errors="coerce")
    df["value"] = pd.to_numeric(df["value"].replace(".", float("nan")), errors="raise")
    df = df.dropna(subset=["value"])
    if df.empty or df.date.isna().any() or not df.value.map(math.isfinite).all():
        raise ValueError(f"FRED {series_id}: invalid observations")
    if df.date.duplicated().any():
        raise ValueError(f"FRED {series_id}: duplicate observation dates")
    return df.sort_values("date").reset_index(drop=True)


def fetch_series_with_retries(series_id: str, label: str) -> tuple[pd.DataFrame | None, str | None]:
    """fetch_series with retry/backoff. Returns (data, error_message); label is for logging."""
    last_error = None
    for attempt in range(SCRAPE_RETRIES):
        try:
            return fetch_series(series_id), None
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt + 1 == SCRAPE_RETRIES:
                log.error("%s fetch failed after %d tries (%s); cache unchanged.", label, SCRAPE_RETRIES, last_error)
                return None, last_error

            delay = SCRAPE_BACKOFF_SEC * 2**attempt + random.uniform(0, 1)
            log.debug("%s attempt %d failed (%s); retry in %.0fs", label, attempt + 1, last_error, delay)
            time.sleep(delay)

    return None, last_error
