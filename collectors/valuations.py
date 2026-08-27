from __future__ import annotations

import random
import re
import time
from pathlib import Path

import pandas as pd
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

from collectors.freshness import refreshed_today
from config import (
    FETCH_JITTER_SEC,
    MSCI_INDEX_URL,
    MSCI_PAGE_LOAD_TIMEOUT_SEC,
    MSCI_RENDER_WAIT_SEC,
    OPPORTUNITY_SEGMENTS,
    USER_AGENTS,
    VALUATIONS_CSV,
)

_METRICS = re.compile(r"P/E \| ([\d.,]+) \| P/E Fwd \| ([\d.,]+)")
_ASOF = re.compile(r"as of (\w+ \d{1,2}, \d{4})", re.IGNORECASE)


def _build_driver() -> webdriver.Chrome:
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1920,1200")
    options.add_argument(f"user-agent={random.choice(USER_AGENTS)}")

    driver = webdriver.Chrome(options=options)
    driver.set_page_load_timeout(MSCI_PAGE_LOAD_TIMEOUT_SEC)
    return driver


def _parse_metrics(body_text: str) -> tuple[float, float, str | None]:
    flat = " | ".join(line.strip() for line in body_text.splitlines() if line.strip())
    match = _METRICS.search(flat)
    if not match:
        raise ValueError("P/E metrics not found on page (challenge not solved or layout changed)")
    asof = _ASOF.search(flat)
    trailing = float(match.group(1).replace(",", ""))
    fwd = float(match.group(2).replace(",", ""))
    return trailing, fwd, asof.group(1) if asof else None


def _fetch_index_metrics(driver: webdriver.Chrome, msci_code: str) -> tuple[float, float, str | None]:
    driver.get(MSCI_INDEX_URL.format(code=msci_code))
    time.sleep(MSCI_RENDER_WAIT_SEC)
    return _parse_metrics(driver.find_element(By.TAG_NAME, "body").text)


def update_valuations_data(filepath: Path | str = VALUATIONS_CSV) -> str | None:
    filepath = Path(filepath)
    time.sleep(random.uniform(*FETCH_JITTER_SEC))

    try:
        driver = _build_driver()
    except Exception as exc:
        return f"webdriver: {type(exc).__name__}: {exc}"

    today = pd.Timestamp.now().normalize()
    rows, errors = [], []
    try:
        for segment, spec in OPPORTUNITY_SEGMENTS.items():
            try:
                trailing, fwd, asof = _fetch_index_metrics(driver, spec["msci_code"])
                rows.append(
                    {"date": today, "segment": segment, "fwd_pe": fwd, "trailing_pe": trailing, "asof": asof}
                )
            except Exception as exc:
                errors.append(f"{segment}: {type(exc).__name__}: {exc}")
    finally:
        driver.quit()

    if rows:
        new = pd.DataFrame(rows)
        if filepath.exists():
            old = pd.read_csv(filepath, parse_dates=["date"])
            new = pd.concat([old, new])
        new = new.drop_duplicates(subset=["date", "segment"], keep="last").sort_values(["date", "segment"])
        filepath.parent.mkdir(parents=True, exist_ok=True)
        new.to_csv(filepath, index=False)
        print(f"Valuations cache updated: {len(rows)} segments for {today.date()} ({len(new)} rows total).")

    return "; ".join(errors) if errors else None


def valuations_history(filepath: Path | str = VALUATIONS_CSV) -> pd.DataFrame:
    df = pd.read_csv(filepath, parse_dates=["date"])
    return df.sort_values(["date", "segment"]).reset_index(drop=True)


def should_refresh(filepath: Path | str = VALUATIONS_CSV) -> bool:
    return not refreshed_today(filepath)


if __name__ == "__main__":
    update_valuations_data()
    print(valuations_history().tail(8).to_string(index=False))
