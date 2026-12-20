"""Top industries by market cap and their forward earnings growth (#4/#5), cached to CSV, with the
constituents behind each estimate (growth, analysts, 30-day revisions, 90-day trend) in a second CSV.

Industry market cap is the sector's market cap times the industry's weight in it, so about 11
sector requests cover about 145 industries. One estimate request per company covers its growth,
trend and revisions (all from Yahoo's earningsTrend module).
"""

import logging
import time
import math
from pathlib import Path

import pandas as pd
import yfinance as yf
from yfinance.const import SECTOR_INDUSTY_MAPPING_LC

from macro_portfolio_dashboard.config import (EARNINGS_INDUSTRIES, SECTOR_COMPANIES_CSV, SECTOR_MAX_CACHE_AGE_HOURS, SECTOR_MIN_ESTIMATE_COVERAGE,
                              SECTOR_TOP_CONSTITUENTS, SECTORS_CSV)
from macro_portfolio_dashboard.collectors.cache import write_csv

log = logging.getLogger(__name__)


def _industry_market_caps() -> pd.DataFrame:
    """Market cap for every industry, ranked descending."""
    rows = []
    for sector_key in SECTOR_INDUSTY_MAPPING_LC:
        sector = yf.Sector(sector_key)
        sector_cap = sector.overview["market_cap"]
        for industry_key, row in sector.industries.iterrows():
            rows.append({
                "industry": row["name"],
                "key": industry_key,
                "market_cap": sector_cap * row["market weight"],
            })
    return pd.DataFrame(rows).sort_values("market_cap", ascending=False).reset_index(drop=True)


def _cell(frame, row: str, column: str) -> float | None:
    try:
        value = float(frame.loc[row, column])
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _company(symbol: str, name: str, weight: float) -> dict:
    ticker = yf.Ticker(symbol)
    estimate = ticker.earnings_estimate
    row = {"symbol": symbol, "name": name, "weight": weight, "growth_1y": _cell(estimate, "+1y", "growth"),
           "growth_0y": _cell(estimate, "0y", "growth"), "eps_1y": _cell(estimate, "+1y", "avg"),
           "analysts": _cell(estimate, "+1y", "numberOfAnalysts")}
    try:
        trend, revisions = ticker.eps_trend, ticker.eps_revisions
    except Exception:
        trend = revisions = None
    row.update(eps_90d_ago=_cell(trend, "+1y", "90daysAgo"), eps_30d_ago=_cell(trend, "+1y", "30daysAgo"),
               up_30d=_cell(revisions, "+1y", "upLast30days"), down_30d=_cell(revisions, "+1y", "downLast30days"))
    return row


def _industry_earnings_data(industry_key: str) -> dict:
    """The industry's market-weighted +1y EPS growth over its top constituents with an estimate, and the
    constituents themselves under "companies"."""
    top = yf.Industry(industry_key).top_companies
    result = {"earnings_growth_estimate_1y": float("nan"), "earnings_growth_estimate_0y": float("nan"),
              "revision_90d": float("nan"), "sampled_companies": 0, "covered_companies": 0, "sampled_weight": 0.,
              "covered_weight": 0., "estimate_coverage": 0., "analysts_min": float("nan"), "analysts_max": float("nan"),
              "companies": []}
    if top is None or top.empty:
        return result
    top = top.loc[~top.index.duplicated()].head(SECTOR_TOP_CONSTITUENTS)
    names = top["name"] if "name" in top.columns else pd.Series(top.index, index=top.index)
    companies, covered = [], []
    sampled_weight = 0.
    for symbol, raw_weight in top["market weight"].items():
        weight = float(raw_weight)
        if not math.isfinite(weight) or weight <= 0:
            continue
        sampled_weight += weight
        try:
            row = _company(symbol, str(names.get(symbol, symbol)), weight)
        except Exception as exc:
            log.warning("EPS estimate missing for %s (%s)", symbol, type(exc).__name__)
            continue
        companies.append(row)
        if row["growth_1y"] is not None and (row["analysts"] is None or row["analysts"] > 0):
            covered.append(row)
    covered_weight = sum(r["weight"] for r in covered)
    result.update(sampled_companies=len(top), covered_companies=len(covered), sampled_weight=sampled_weight,
                  covered_weight=covered_weight, estimate_coverage=covered_weight / sampled_weight if sampled_weight else 0.,
                  companies=companies)

    def weighted(rows, value):
        total = sum(r["weight"] for r in rows)
        return sum(r["weight"] * value(r) for r in rows) / total if total else float("nan")
    if covered:
        result["earnings_growth_estimate_1y"] = weighted(covered, lambda r: r["growth_1y"])
        current = [r for r in covered if r["growth_0y"] is not None]
        result["earnings_growth_estimate_0y"] = weighted(current, lambda r: r["growth_0y"])
        revised = [r for r in covered if r["eps_1y"] and r["eps_90d_ago"] and r["eps_90d_ago"] > 0]
        result["revision_90d"] = weighted(revised, lambda r: r["eps_1y"] / r["eps_90d_ago"] - 1)
        counts = [int(r["analysts"]) for r in covered if r["analysts"] is not None]
        if counts:
            result.update(analysts_min=min(counts), analysts_max=max(counts))
    return result


def update_sector_data(filepath: Path = SECTORS_CSV, companies_path: Path = SECTOR_COMPANIES_CSV) -> str | None:
    """Refresh the cached top industries and their constituents; the error text, or None."""
    filepath, companies_path = Path(filepath), Path(companies_path)

    try:
        ranked = _industry_market_caps().head(EARNINGS_INDUSTRIES).copy()
        if len(ranked) != EARNINGS_INDUSTRIES or ranked["key"].duplicated().any():
            raise ValueError("Industry ranking is incomplete or duplicated")
        if not ranked["market_cap"].map(lambda v: math.isfinite(float(v)) and float(v) > 0).all():
            raise ValueError("Invalid industry market caps")
        found = [_industry_earnings_data(key) for key in ranked["key"]]
        members = pd.DataFrame([{"industry_key": key, **company} for key, data in zip(ranked["key"], found)
                                for company in data.pop("companies", [])])
        ranked = pd.concat([ranked, pd.DataFrame(found, index=ranked.index)], axis=1)
        valid = (ranked.estimate_coverage >= SECTOR_MIN_ESTIMATE_COVERAGE) & ranked.earnings_growth_estimate_1y.notna()
        if int(valid.sum()) < 3:
            raise ValueError("Fewer than three industries meet the estimate-coverage minimum")
        stamp = pd.Timestamp.now(tz="UTC").isoformat()
        ranked["fetched_at"] = stamp
        members["fetched_at"] = stamp
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        log.error("Sector data fetch failed (%s); cache unchanged.", error)
        return error

    filepath.parent.mkdir(parents=True, exist_ok=True)
    history_path = filepath.with_name(f"{filepath.stem}_history.csv")
    try:
        history = pd.read_csv(history_path)
    except (OSError, ValueError):
        history = pd.DataFrame()
    archived = pd.concat([history, ranked], ignore_index=True) if not history.empty else ranked
    write_csv(archived, history_path)
    write_csv(members, companies_path)
    write_csv(ranked, filepath)

    growing = int((ranked["earnings_growth_estimate_1y"] > 0).sum())
    log.info("Sector cache updated: top %d industries, %d with positive earnings growth", len(ranked), growing)
    return None


def companies(filepath: Path = SECTOR_COMPANIES_CSV) -> pd.DataFrame:
    """The constituents behind the cached industries; empty before the first refresh that wrote them."""
    try:
        return pd.read_csv(filepath)
    except (OSError, ValueError):
        return pd.DataFrame()


def sector_performance(filepath: Path = SECTORS_CSV) -> pd.DataFrame:
    """The cached top industries, largest first, with their market cap and earnings growth."""
    filepath = Path(filepath)
    if time.time() - filepath.stat().st_mtime > SECTOR_MAX_CACHE_AGE_HOURS * 3600:
        raise ValueError("Industry estimate cache exceeds 96h")
    return pd.read_csv(filepath)


def demands_refresh(filepath: Path | str = SECTORS_CSV) -> bool:
    """A missing, unreadable or expired cache is refreshed now, not at the journal's next daily turn."""
    try:
        sector_performance(filepath)
    except (OSError, ValueError):
        return True
    return False



if __name__ == "__main__":
    from macro_portfolio_dashboard import logs

    logs.configure()
    update_sector_data()
    print(sector_performance().to_string(index=False))
