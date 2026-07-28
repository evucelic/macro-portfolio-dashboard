"""Thresholds, tickers, sources and file paths."""

import os
from pathlib import Path

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"

VIX_CSV = DATA_DIR / "vixdata.csv"
FEDWATCH_CSV = DATA_DIR / "fedwatch.csv"
MARGIN_DEBT_CSV = DATA_DIR / "margindebt.csv"
SECTORS_CSV = DATA_DIR / "sectors.csv"
MARKET_CSV = DATA_DIR / "market.csv"

VIX_TICKER = "^VIX"
VIX_INTERVAL = "1h"
VIX_LOOKBACK_DAYS = 729   # Yahoo caps 1h intraday history at ~730 days

VIX_STRONG = 30.0
VIX_SOFT = 22.0
VIX_OPTIMISTIC = 10.0
VIX_WINDOW_START_HOUR_CT = 2   # VIX starts moving ~2am Central
VIX_WINDOW_END_HOUR_CT = 20    # ...and is done moving by ~8pm Central

FEDWATCH_URL = "https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html"

FETCH_JITTER_SEC = (2.0, 12.0)
SCRAPE_RETRIES = 3
SCRAPE_BACKOFF_SEC = 5.0
FEDWATCH_PAGE_LOAD_TIMEOUT_SEC = 120
USER_AGENTS = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
)

MARGIN_STATS_URL = "https://www.finra.org/rules-guidance/key-topics/margin-accounts/margin-statistics"
MARGIN_XLSX_URL = "https://www.finra.org/sites/default/files/2021-03/margin-statistics.xlsx"
MARGIN_SHEET_NAME = "Customer Margin Balances"
MARGIN_DELEVERAGE_MONTHS = 1    # min consecutive months of decrease = deleveraging
MARGIN_REFRESH_WINDOW_DAY = 21  # FINRA publishes in the third week
CF_BYPASS_HOST = os.environ.get("CF_BYPASS_HOST", "localhost")
CF_BYPASS_PORT = 8000
CF_BYPASS_URL = f"http://{CF_BYPASS_HOST}:{CF_BYPASS_PORT}"
CF_BYPASS_TIMEOUT_SEC = 180

INDEX_TICKERS = {"SPY": "SPY", "NASDAQ": "^IXIC", "DOW": "^DJI"}
MARKET_PRIMARY_INDEX = "SPY"
MARKET_INTERVAL = "1h"
MARKET_LOOKBACK_DAYS = 90
MARKET_WEEKLY_LOOKBACK_DAYS = 5
MARKET_MONTHLY_LOOKBACK_DAYS = 21
MARKET_DIP_THRESHOLD = -0.005
MARKET_GROWTH_THRESHOLD = 0.0055

SECTOR_TOP_N = 5
SECTOR_GROWTH_QUORUM = 3      # how many of those need expected growth
SECTOR_TOP_CONSTITUENTS = 8   # companies per industry

TICK_INTERVAL_SEC = 3600
DAILY_REPORT_HOUR_CT = 20
