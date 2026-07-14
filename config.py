"""Thresholds, tickers, sources and file paths."""

from pathlib import Path

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"

VIX_CSV = DATA_DIR / "vixdata.csv"
FEDWATCH_CSV = DATA_DIR / "fedwatch.csv"
MARGIN_DEBT_CSV = DATA_DIR / "margindebt.csv"
SECTORS_CSV = DATA_DIR / "sectors.csv"

VIX_TICKER = "^VIX"
VIX_INTERVAL = "1h"
VIX_LOOKBACK_DAYS = 729   # Yahoo caps 1h intraday history at ~730 days

SECTOR_ETFS = {
    "Technology": "XLK",
    "Financials": "XLF",
    "Energy": "XLE",
    "Health Care": "XLV",
    "Industrials": "XLI",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Utilities": "XLU",
    "Materials": "XLB",
    "Real Estate": "XLRE",
    "Communication Services": "XLC",
}

VIX_STRONG = 30.0
VIX_SOFT = 22.0
VIX_OPTIMISTIC = 10.0

FEDWATCH_URL = "https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html"
FEDWATCH_HORIZON_MONTHS = 12
FED_EASE_BPS = -25.0
FED_HIKE_BPS = 12.5
FRED_TARGET_RANGE_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFEDTARU,DFEDTARL"

FETCH_JITTER_SEC = (2.0, 12.0)
SCRAPE_RETRIES = 3
SCRAPE_BACKOFF_SEC = 5.0
USER_AGENTS = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
)

MARGIN_DELEVERAGE_MONTHS = 1   # min consecutive months of decrease = deleveraging

SIGNAL_WEIGHTS = {
    "vix": 1.0,
    "fed_rate": 1.0,
    "margin_debt": 1.0,
    "sector": 1.0,
}
