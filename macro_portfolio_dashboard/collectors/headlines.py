"""Headlines from central banks, data agencies and market desks, kept with when we first saw them.

Feeds are RSS, Atom or RDF. A row is never rewritten: first_seen is what a chart may use without hindsight.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
import logging
import re
import sqlite3
import xml.etree.ElementTree as ET

import requests

from macro_portfolio_dashboard import config

log = logging.getLogger(__name__)
DB = config.DATA_DIR / "headlines.sqlite3"
TIMEOUT = 20
TAXONOMY = 1

# id, url, default category, region, minutes between polls
SOURCES = [
    ("fed_monetary", "https://www.federalreserve.gov/feeds/press_monetary.xml", "fed", "US", 30),
    ("fed_speeches", "https://www.federalreserve.gov/feeds/speeches.xml", "fed_speech", "US", 120),
    ("ecb_press", "https://www.ecb.europa.eu/rss/press.html", "other", "EU", 60),
    ("ecb_blog", "https://www.ecb.europa.eu/rss/blog.html", "ecb_research", "EU", 360),
    ("boj", "https://www.boj.or.jp/en/rss/whatsnew.xml", "other", "JP", 120),
    ("bis_press", "https://www.bis.org/doclist/all_pressrels.rss", "other", "global", 360),
    ("bls", "https://www.bls.gov/feed/bls_latest.rss", "us_data", "US", 30),
    ("factset", "https://insight.factset.com/rss.xml", "earnings", "US", 360),
    ("liberty_street", "https://libertystreeteconomics.newyorkfed.org/feed/", "research", "US", 360),
    ("calculated_risk", "https://calculatedrisk.substack.com/feed", "us_data", "US", 360),
    ("ap_money", "https://feeds.abcnews.com/abcnews/moneyheadlines", "markets", "US", 30),
    ("marketwatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories", "markets", "US", 30),
    ("ft_markets", "https://www.ft.com/markets?format=rss", "markets", "global", 30),
    ("ft_economy", "https://www.ft.com/global-economy?format=rss", "macro", "global", 60),
    ("bloomberg", "https://feeds.bloomberg.com/markets/news.rss", "markets", "global", 30),
]

# category, tier (1 always marked, 2 on its own region's chart, 3 only on a notable move, 4 never), region, pattern
RULES = [
    ("fed_decision", 1, "US", r"\bFOMC statement\b|\bFed(eral Reserve)?\b.{0,40}\b(cuts?|raises?|hikes?|holds?|keeps?|leaves?)\b.{0,30}\brates?\b|\brate (cut|hike|decision)\b.{0,30}\bFed\b|\bFOMC\b"),
    ("us_cpi", 1, "US", r"\bConsumer Price Index\b|\bCPI\b|\binflation (rate|report|data)\b"),
    ("us_jobs", 1, "US", r"\bEmployment Situation\b|\bnonfarm payrolls?\b|\bjobs report\b|\bpayrolls?\b|\bunemployment rate\b"),
    ("fed_minutes", 2, "US", r"\bminutes of the Federal Open Market Committee\b|\bFOMC minutes\b|\bFed minutes\b"),
    ("ecb", 2, "EU", r"\bmonetary policy decisions\b|\b(ECB|European Central Bank|Lagarde)\b.{0,60}\b(rates?|monetary policy|deposit|hikes?|cuts?|holds?|inflation)\b"),
    ("boj", 2, "JP", r"\b(BoJ|Bank of Japan|Ueda)\b.{0,60}\b(rates?|policy|hikes?|raises?|holds?|keeps?|tankan|bond (buying|purchases))\b|\b(Statement on Monetary Policy|tankan)\b|\byen\b"),
    ("china", 2, "EM", r"\b(China|Chinese|Beijing)\b.{0,50}\b(stimulus|economy|growth|GDP|exports?|imports?|tariffs?|deflation|property|yuan|bonds?|yields?|stocks?|markets?|PMI|factory|retail sales)\b|\bPBOC\b|\byuan\b"),
    ("oil", 2, "global", r"\boil\b|\bOPEC\b|\bcrude\b|\bBrent\b"),
    ("megacap_earnings", 2, "US", r"\b(Nvidia|Apple|Microsoft|Alphabet|Google|Amazon|Meta|Tesla|Broadcom)\b.{0,60}\b(earnings|results|revenue|profit|forecast|guidance|quarter)\b"),
    ("earnings", 3, "US", r"\bearnings (season|growth|estimates?)\b|\bS&P 500\b.{0,40}\bearnings\b"),
    ("tariffs_policy", 3, "global", r"\btariffs?\b|\btrade war\b|\bsanctions?\b|\bshutdown\b|\bdebt ceiling\b"),
    ("stress", 1, "global", r"\bbank (failure|run|collapse)\b|\bbankrupt\w*\b|\bdefault(s|ed)?\b|\bcontagion\b|\bcrash\w*\b|\bsell-?off\b"),
    ("geopolitics", 3, "global", r"\bwar\b|\binvasion\b|\bmissile\b|\bceasefire\b|\battack\b"),
    ("elections", 3, "global", r"\belections?\b|\bvote\b|\bprime minister\b|\bpresident-elect\b"),
    ("markets", 3, "global", r"\bstocks?\b|\bS&P 500\b|\bNasdaq\b|\bDow\b|\bSTOXX\b|\bNikkei\b|\bTreasur(y|ies)\b|\byields?\b"),
]
_RULES = [(c, t, r, re.compile(p, re.IGNORECASE)) for c, t, r, p in RULES]
_SOURCE_TIER = {"fed": 3, "ecb": 3, "boj": 3, "fed_speech": 4, "ecb_research": 4, "research": 4, "us_data": 3,
                "earnings": 3, "markets": 3, "macro": 3, "other": 4}


# evergreen pages and data dumps that feeds re-post: never news
_NOISE = re.compile(r"\bLatest Numbers\b|\bComprehensive Data Set\b|\btracker\b|\bAccounts \(|\bCurrent Account Balances\b|"
                    r"\b(Research|Working) Paper\b|\bLatest .{0,30} News and Analysis\b", re.I)


def classify(title: str, summary: str = "", source_category: str = "other", source_region: str = "global"):
    """(category, tier, region): the first rule matching the title, else the summary, else the source's own."""
    if _NOISE.search(title or ""):
        return "other", 4, source_region
    for text, lowest in ((title, 1), (summary, 2)):
        for category, tier, region, pattern in _RULES:
            # a summary can suggest a topic but never makes an item always-marked
            if pattern.search(text or ""):
                return category, max(tier, lowest), region
    return source_category, _SOURCE_TIER.get(source_category, 4), source_region


def connect(path=None) -> sqlite3.Connection:
    db = sqlite3.connect(path or DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS items (
            key TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL, summary TEXT, url TEXT,
            published_at TEXT, precision TEXT, first_seen TEXT NOT NULL, category TEXT, tier INTEGER, region TEXT,
            taxonomy INTEGER);
        CREATE INDEX IF NOT EXISTS items_published ON items(published_at);
        CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY, polled_at TEXT, ok INTEGER, error TEXT, newest TEXT,
            etag TEXT, modified TEXT);
    """)
    return db


def _text(node, *names):
    for name in names:
        for child in node:
            if child.tag.rsplit("}", 1)[-1] == name:
                if name == "link" and child.get("href"):
                    return child.get("href")
                if child.text and child.text.strip():
                    return child.text.strip()
    return ""


def _when(value: str):
    """(UTC datetime, precision) from RFC 822 or ISO 8601; None when unreadable."""
    value = (value or "").strip()
    if not value:
        return None, None
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None, None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    precision = "day" if len(value) == 10 or (moment.hour == moment.minute == moment.second == 0 and "00:00:00" not in value) else "minute"
    return moment.astimezone(timezone.utc), precision


def _clean(text: str, limit: int = 500) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def parse_feed(content: bytes) -> list[dict]:
    """Items of an RSS 2.0, RDF/RSS 1.0 or Atom document."""
    root = ET.fromstring(content.lstrip(b"\xef\xbb\xbf").strip())
    items = [n for n in root.iter() if n.tag.rsplit("}", 1)[-1] in ("item", "entry")]
    result = []
    for node in items:
        title = _clean(_text(node, "title"), 300)
        if not title:
            continue
        published, precision = _when(_text(node, "pubDate", "published", "date", "updated", "issued"))
        result.append({"title": title, "summary": _clean(_text(node, "description", "summary", "content", "encoded")),
                       "url": _text(node, "link", "guid", "id"), "published_at": published, "precision": precision})
    return result


def _key(source: str, item: dict) -> str:
    url = re.sub(r"[?#].*$", "", (item.get("url") or "").strip().lower()).rstrip("/")
    return url or f"{source}|{item['title'].lower()}|{item['published_at'] and item['published_at'].date()}"


def store(db, source: str, items: list[dict], now: datetime, category="other", region="global") -> int:
    """Insert unseen items; returns how many were new. A seen item keeps its first row untouched."""
    rows = []
    for item in items:
        cat, tier, reg = classify(item["title"], item.get("summary", ""), category, region)
        published = item.get("published_at")
        rows.append((_key(source, item), source, item["title"], item.get("summary", ""), item.get("url", ""),
                     published.isoformat() if published else None, item.get("precision"), now.isoformat(),
                     cat, tier, reg, TAXONOMY))
    before = db.total_changes
    with db:
        # named columns: older databases have one more
        db.executemany("""INSERT OR IGNORE INTO items (key, source, title, summary, url, published_at, precision, first_seen,
            category, tier, region, taxonomy) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    return db.total_changes - before


def poll(db, source, now: datetime, session=None) -> int:
    sid, url, category, region, minutes = source
    status = db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    if status and status["polled_at"] and now - datetime.fromisoformat(status["polled_at"]) < timedelta(minutes=minutes):
        return 0
    headers = {"User-Agent": config.USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}
    if status and status["etag"]:
        headers["If-None-Match"] = status["etag"]
    if status and status["modified"]:
        headers["If-Modified-Since"] = status["modified"]
    new, error, etag, modified = 0, None, status["etag"] if status else None, status["modified"] if status else None
    try:
        response = (session or requests).get(url, headers=headers, timeout=TIMEOUT)
        if response.status_code != 304:
            response.raise_for_status()
            new = store(db, sid, parse_feed(response.content), now, category, region)
            etag, modified = response.headers.get("ETag"), response.headers.get("Last-Modified")
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:120]}"
    newest = db.execute("SELECT MAX(published_at) FROM items WHERE source=?", (sid,)).fetchone()[0]
    with db:
        db.execute("INSERT OR REPLACE INTO sources VALUES (?,?,?,?,?,?,?)",
                   (sid, now.isoformat(), int(error is None), error, newest, etag, modified))
    return new


def collect(now: datetime | None = None, path=None, sources=SOURCES) -> dict:
    """Poll every source that is due; one failing source never stops the rest. {source: new items or error}."""
    now = now or datetime.now(timezone.utc)
    db = connect(path)
    result = {}
    try:
        for source in sources:
            result[source[0]] = poll(db, source, now)
            failed = db.execute("SELECT error FROM sources WHERE id=?", (source[0],)).fetchone()
            if failed and failed[0]:
                result[source[0]] = failed[0]
    finally:
        db.close()
    return result


def between(start: datetime, end: datetime, path=None, max_tier: int = 3) -> list[dict]:
    """Items published in [start, end) at or below `max_tier`, oldest first, timestamps as aware datetimes."""
    db = connect(path)
    try:
        rows = db.execute("SELECT * FROM items WHERE published_at >= ? AND published_at < ? ORDER BY published_at",
                          (start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat())).fetchall()
    finally:
        db.close()
    defaults = {source[0]: (source[2], source[3]) for source in SOURCES}
    result = []
    for row in rows:
        item = dict(row)
        # classify again so a rule change applies to everything already stored
        category, region = defaults.get(item["source"], ("other", "global"))
        item["category"], item["tier"], item["region"] = classify(item["title"], item.get("summary") or "", category, region)
        if item["tier"] <= max_tier:
            result.append({**item, "published_at": datetime.fromisoformat(item["published_at"])})
    return result
