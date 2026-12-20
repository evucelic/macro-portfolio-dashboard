"""ECB euro reference rates (published about 16:00 CET each TARGET business day), from the ECB data API."""
from __future__ import annotations

from io import StringIO

import pandas as pd
import requests

from macro_portfolio_dashboard.config import USER_AGENT

URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.{currency}.EUR.SP00.A"


def reference_rates(currency: str = "USD", start: str = "2015-01-01", timeout: int = 30) -> pd.Series:
    """Units of `currency` per euro by day, ascending; raises on a malformed or implausible reply."""
    response = requests.get(URL.format(currency=currency), timeout=timeout, headers={"User-Agent": USER_AGENT},
                            params={"format": "csvdata", "startPeriod": start, "detail": "dataonly"})
    response.raise_for_status()
    frame = pd.read_csv(StringIO(response.text))
    if not {"TIME_PERIOD", "OBS_VALUE"}.issubset(frame.columns):
        raise ValueError("ECB reply without TIME_PERIOD/OBS_VALUE")
    rates = pd.Series(pd.to_numeric(frame.OBS_VALUE, errors="coerce").values,
                      index=pd.to_datetime(frame.TIME_PERIOD, errors="coerce")).dropna()
    rates = rates[rates.index.notna()]
    if rates.empty or (rates <= 0).any() or rates.index.duplicated().any():
        raise ValueError("ECB reply with missing, non-positive or duplicate rates")
    if currency == "USD" and not ((rates > .5) & (rates < 2.5)).all():
        raise ValueError("Implausible USD/EUR reference rate")
    return rates.sort_index()
