"""Thresholds, tickers, sources and file paths."""

import os
from datetime import timedelta
from pathlib import Path

# data/ is a mounted volume, so it isn't inside the package
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

VIX_CSV = DATA_DIR / "vixdata.csv"
VIX_HISTORY_CSV = DATA_DIR / "vixhistory.csv"  # daily, from 1990
FEDWATCH_CSV = DATA_DIR / "fedwatch.csv"
MARGIN_DEBT_CSV = DATA_DIR / "margindebt.csv"
SECTORS_CSV = DATA_DIR / "sectors.csv"
MARKET_CSV = DATA_DIR / "market.csv"
MARKET_DAILY_CSV = DATA_DIR / "marketdaily.csv"
CREDIT_CSV = DATA_DIR / "creditbaa.csv"
YIELD_CURVE_CSV = DATA_DIR / "yieldcurve.csv"
VALUATIONS_CSV = DATA_DIR / "valuations.csv"
CHROMEDRIVER_LOG = DATA_DIR / "chromedriver.log"  # last Selenium session only
REFRESH_JOURNAL_JSON = DATA_DIR / "buysignal.schedule.journal.json"

VIX_TICKER = "^VIX"
VIX_INTERVAL = "1h"
VIX_LOOKBACK_DAYS = 729   # Yahoo caps 1h intraday history at ~730 days
VIX_HISTORY_SERIES = "VIXCLS"

# VIX: higher means more fear
VIX_STRONG = 30.0
VIX_SOFT = 22.0
VIX_OPTIMISTIC = 10.0
VIX_WINDOW_START_HOUR_CT = 2   # VIX starts moving ~2am Central
VIX_WINDOW_END_HOUR_CT = 20    # ...and is done moving by ~8pm Central

FEDWATCH_TOOL_URL = "https://cmegroup-tools.quikstrike.net/User/QuikStrikeTools.aspx?viewitemid=IntegratedFedWatchTool"
FEDWATCH_MAX_AGE_HOURS = 48
FEDWATCH_HISTORY_CSV = DATA_DIR / "fedwatch_history.csv"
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
OPTIONAL_INDEX_TICKERS = {"EURO50": "^STOXX50E"}
MARKET_PRIMARY_INDEX = "SPY"
MARKET_INTERVAL = "1h"
MARKET_LOOKBACK_DAYS = 90
MARKET_WEEKLY_LOOKBACK_DAYS = 5
MARKET_MONTHLY_LOOKBACK_DAYS = 21
MARKET_DIP_THRESHOLD = -0.05        # 5% below the recent high
MARKET_DRAWDOWN_SESSIONS = 63       # sessions the high is taken from
MARKET_VOLATILITY_SESSIONS = 20
MARKET_SELLOFF_SESSIONS = 5
MARKET_TREND_SESSIONS = 200
MARKET_TREND_SLOPE_SESSIONS = 20
MARKET_BOOTSTRAP_PERIOD = "max"
MARKET_DAILY_PERIOD = "5y"
MARKET_GROWTH_THRESHOLD = 0.0055

SECTOR_TOP_N = 5
SECTOR_GROWTH_QUORUM = 3      # how many of those need expected growth
SECTOR_MIN_ESTIMATE_COVERAGE = 0.60  # share of the industry's weight that needs an estimate
SECTOR_MAX_CACHE_AGE_HOURS = 96
SECTOR_TOP_CONSTITUENTS = 8   # companies per industry

FRED_GRAPH_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
YIELD_CURVE_SERIES = "T10Y3M"
YIELD_CURVE_STEEP = 1.0            # the curve counts as supportive from this average (pp)
YIELD_CURVE_DEEP_INVERSION = -1.0  # two averages in a row at or below this count as inverted
TWO_YEAR_SERIES = "DGS2"
FED_FUNDS_SERIES = "DFF"
# averaged over 3-week blocks: matches monthly averages 92% of the time since 1982, without waiting for the month to end
YIELD_CURVE_BUCKET_DAYS = 21
# blocks in a row below fed funds before it counts, one is too noisy (406 crossings since 1982, 7 real episodes)
POLICY_SPREAD_NEG_BUCKETS = 2

CREDIT_SERIES = "BAA10Y"
CREDIT_CHANGE_SESSIONS = (5, 21)
CREDIT_STRESS_PERCENTILE = 0.80    # stressed from this share of its own past
CREDIT_STRESS_WINDOW = 2520        # about 10 years of sessions
CREDIT_STRESS_MIN_OBS = 1260       # about 5 years
CREDIT_MAX_OBSERVATION_AGE_DAYS = 7  # days, for weekends and holidays

OPPORTUNITY_SEGMENTS = {
    "sp500": {
        "label": "MSCI USA",
        "msci_code": "984000",
        "etf": "VUAA",
    },
    "world_small": {
        "label": "World Small Cap",
        "msci_code": "106230",
    },
    "world_small_value": {
        "label": "World SC Value",
        "msci_code": "139549",
        "etf": "AVWS",
    },
    "europe": {
        "label": "Europe",
        "msci_code": "990500",
        "etf": "VWCG",
    },
}
MSCI_INDEX_URL = "https://www.msci.com/indexes/index/{code}"
MSCI_PAGE_LOAD_TIMEOUT_SEC = 60
MSCI_RENDER_WAIT_SEC = 15
SMALL_CAP_DISCOUNT_BANDS = (0.10, 0.20, 0.30)
SMALL_CAP_EASING_OBS = 1
VALUATION_Z_MIN_OBS = 12

# two ticks, so a short outage doesn't cost the day
REFRESH_RETRY_BACKOFF = timedelta(hours=2)
TICK_INTERVAL_SEC = 3600
DAILY_REPORT_HOUR_CT = 20

# limits for a small server
LIVE_CACHE_TTL_SEC = int(os.environ.get("LIVE_CACHE_TTL_SEC", "300"))
YAHOO_TIMEOUT_SEC = 20
TELEGRAM_CHARTS = os.environ.get("TELEGRAM_CHARTS", "1") != "0"
TELEGRAM_CHART_DPI = int(os.environ.get("TELEGRAM_CHART_DPI", "150"))
CHART_CACHE_MAX_BYTES = int(os.environ.get("CHART_CACHE_MAX_MB", "8")) * 1024 * 1024
CHROME_VERBOSE_LOG = os.environ.get("CHROME_VERBOSE_LOG", "0") == "1"
