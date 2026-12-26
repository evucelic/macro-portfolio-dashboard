"""The day's few macro headlines and the line that sums up Wall Street's close, read once for the daily message.

Economy desks publish a handful of stories a day, so their choice is the filter. Reuters comes through Google
News and carries everything, so it supplies the closing line and rate decisions, and otherwise only confirms.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import logging
import re
from urllib.parse import quote

import requests

from macro_portfolio_dashboard.collectors.headlines import parse_feed
from macro_portfolio_dashboard.config import USER_AGENT

log = logging.getLogger(__name__)
TIMEOUT = 20
LIMIT = 4


def _reuters(query: str) -> str:
    return "https://news.google.com/rss/search?q=" + quote(f"site:reuters.com ({query}) when:4d") + "&hl=en-US&gl=US&ceid=US:en"


# In order of preference when two desks tell the same story.
DESKS = [
    ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
    ("CNBC", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
    ("NYT", "https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml"),
    ("WSJ", "https://feeds.content.dowjones.io/public/rss/socialeconomyfeed"),
    ("FT", "https://www.ft.com/global-economy?format=rss"),
]
REUTERS_MACRO = _reuters("intitle:Fed OR intitle:ECB OR intitle:BOJ OR intitle:inflation OR intitle:payrolls OR intitle:jobless "
                         "OR intitle:GDP OR intitle:tariffs OR intitle:trade OR intitle:economy OR intitle:oil")
REUTERS_CLOSE = _reuters('intitle:"Wall St" OR intitle:"Wall Street" OR intitle:stocks OR intitle:Nasdaq OR intitle:"S&P 500"')

_BANK = r"(?:Federal Reserve|Fed|ECB|European Central Bank|Bank of Japan|Bank of England|BOJ|BoJ|BOE|BoE)"
_ACT = r"(?:raises?|hikes?|cuts?|holds?|leaves?|keeps?|lifts?|lowers?|follows)"
_DECIDED = re.compile(rf"^{_BANK} (?:\w+ )?{_ACT}\b")
_BANKS = {"Federal Reserve": "Fed", "European Central Bank": "ECB", "Bank of Japan": "BOJ", "BoJ": "BOJ", "Japan": "BOJ",
          "Bank of England": "BoE", "BOE": "BoE", "Euro zone": "ECB"}
# In the order the message lists them; one headline each, two banks for rate decisions.
TOPICS = [(name, re.compile(pattern)) for name, pattern in [
    ("decision", rf"\b{_BANK}\b[^,;]{{0,30}}\b{_ACT}\b[^,;]{{0,40}}\brates?\b|^(?:Japan|Euro zone) (?:raises|hikes|cuts|holds) rates\b"),
    ("inflation", r"\b(?:[Ii]nflation|[Cc]onsumer [Pp]rices|CPI|PCE|[Ww]holesale [Pp]rices|[Pp]roducer [Pp]rices|[Pp]rice [Ii]ncreases)\b"),
    ("jobs", r"\b(?:[Pp]ayrolls?|[Jj]obless|[Uu]nemployment [Rr]ate|[Jj]obs [Rr]eport|(?:loses|adds|added|lost) [\d,]+ jobs|[Ll]abor [Mm]arket)\b"),
    ("growth", r"\b(?:GDP|[Rr]etail [Ss]ales|[Cc]onsumer (?:[Cc]onfidence|[Mm]ood|[Ss]entiment|[Ss]pending)|[Rr]ecession|[Bb]usiness [Ss]urveys?|PMI"
               r"|[Ii]ndustrial [Pp]roduction|(?:[Hh]ome|[Hh]ousing) (?:[Ss]ales|[Ss]tarts)|[Bb]udget [Dd]eficit)\b"),
    ("trade", r"\b(?:[Tt]ariffs?|[Tt]rade (?:[Ww]ar|[Tt]ruce|[Dd]eal|[Bb]lacklist)|(?:[Ee]xport|[Cc]hip) (?:[Cc]urbs|[Cc]ontrols?|[Ee]xports?|[Bb]ills?))\b"),
    ("oil", r"\b(?:[Oo]il (?:[Pp]rices?|settles?|jumps|falls|drops|rises|slips|climbs|slides)|OPEC\+?)\b"),
]]
# Questions, opinion, previews and forecasts: nothing has happened yet.
_NOT_NEWS = re.compile(
    r"\?|^(?:what|how|why|here|when|where|do|is|will|could|the closely|takeaways|view|instant view|commentary|column|exclusive"
    r"|analysis|explainer|factbox|opinion|watch|firstft|morning bid|trading day|mapping)\b"
    r"|\b(?:to (?:raise|hike|cut|hold|fall|rise)|poised|braces?|ahead of|week ahead|awaits?|expected to|to expect|likely|set to|forecasts?"
    r"|outlook|may|might|could|wants?|demands?|says?|sees|tells|urges?|estimated|poll|survey|as it happened|podcast|strategists?"
    r"|economists)\b", re.I)
_ELSEWHERE = re.compile(
    r"\b(?:India\w*|Canad\w+|Singapore\w*|Thai\w*|Mexic\w+|Brazil\w*|Turk\w+|Korea\w*|Australia\w*|New Zealand|Swiss|Switzerland"
    r"|Vietnam\w*|Indonesia\w*|Argentin\w+|Russia\w*|UK|U\.K\.|Brit\w+|German\w*|France|French|Ital\w+|Spain|Spanish|Tokyo"
    r"|Denmark|Swed\w+|Norw\w+|Poland|Polish|Hungar\w+|Czech|Israel\w*|Egypt\w*|Nigeria\w*|South Africa\w*|Philippin\w+"
    r"|Malaysia\w*|Pakistan\w*|Chile\w*|Colombia\w*|Peru\w*|Taiwan\w*|Ukrain\w+|Venezuel\w+)\b")
_INDEX = r"(?:Wall St(?:reet)?|US stocks|Stocks|S&P 500|Nasdaq|Dow)"
_ENDED = re.compile(rf"^{_INDEX}\b.*\b(?:ends?|closes?)\b")
_MOVED = re.compile(rf"^{_INDEX}\b.*\b(?:falls?|gains?|rises?|tumbles?|surges?|soars?|rally|rallies|jumps?|drops?|sinks?|slides?|slips?"
                    r"|rebounds?|plunges?|higher|lower|mixed|flat)\b")
_NOT_THE_CLOSE = re.compile(r"\?|\bfutures?\b|\bWeek Ahead\b|\bset (?:to|for)\b|\b(?:may|could|might)\b", re.I)
_COMMON = set("the and for with from after over its are but not than more new still down first".split())


def _words(title: str) -> set[str]:
    found = re.findall(r"[a-z]{3,}|\d+(?:\.\d+)?%?", re.sub(r"[’']s\b", "", title.lower()))
    return {re.sub(r"(?:ing|ed|es|s)$", "", word) for word in found if word not in _COMMON}


def _topic(title: str) -> str | None:
    """What the headline is about: the topic it names first."""
    if _NOT_NEWS.search(title) or not 25 <= len(title) <= 110:
        return None
    named = [(match.start(), name) for name, pattern in TOPICS if (match := pattern.search(title))]
    if not named:
        return None
    topic = "decision" if any(name == "decision" for _, name in named) else min(named)[1]
    return None if topic != "decision" and _ELSEWHERE.search(title) else topic


def _bank(title: str) -> str:
    """The bank a decision is about: the first one named."""
    name = re.search(rf"{_BANK}|^Japan|^Euro zone", title).group()
    return _BANKS.get(name, name)


def pick(items: list[dict], confirming: list[dict] = (), limit: int = LIMIT) -> list[dict]:
    """The top story of each topic: told by the most desks, then by the preferred desk, then the latest."""
    known = [(item, _topic(item["title"]), _words(item["title"])) for item in [*items, *confirming]]
    desks = list(dict.fromkeys(item["source"] for item in items))
    ranked = {name: [] for name, _ in TOPICS}
    for i, (item, topic, words) in enumerate(known):
        desk = desks.index(item["source"]) if i < len(items) else len(desks)
        if topic is None or desk == len(desks) and not (topic == "decision" and _DECIDED.search(item["title"])):
            continue
        told_by = {other["source"] for other, same, theirs in known if same == topic and len(words & theirs) >= 2}
        ranked[topic].append((-len(told_by), desk, -item["published_at"].timestamp(), item))
    chosen = []
    for topic, stories in ranked.items():
        stories = [story[-1] for story in sorted(stories, key=lambda story: story[:3])]
        if topic == "decision":
            by_bank = {}
            for item in sorted(stories, key=lambda item: item["source"] not in desks):
                by_bank.setdefault(_bank(item["title"]), item)
            chosen += list(by_bank.values())[:2]
        else:
            chosen += stories[:1]
    return chosen[:limit]


def closing(items: list[dict]) -> dict | None:
    """The latest headline saying how Wall Street ended, else how it moved."""
    items = [item for item in items if not _NOT_THE_CLOSE.search(item["title"])]
    for pattern in (_ENDED, _MOVED):
        found = [item for item in items if pattern.search(item["title"])]
        if found:
            return max(found, key=lambda item: item["published_at"])
    return None


def _read(source: str, url: str, start: datetime, end: datetime) -> list[dict]:
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    response.raise_for_status()
    items = []
    for item in parse_feed(response.content):
        if item["published_at"] and start <= item["published_at"] < end:
            # Google News puts the publisher after the title.
            title = re.sub(r" - Reuters$", "", item["title"]).rstrip(".")
            items.append({"title": title, "url": item["url"], "source": source, "published_at": item["published_at"]})
    return items


def read(since: datetime, closed: datetime, now: datetime) -> dict:
    """{"closing", "stories", "failed"}: stories published since `since`, the closing line since the market `closed`."""
    wanted = [(source, url, since) for source, url in DESKS]
    wanted += [("Reuters", REUTERS_MACRO, since), ("Reuters close", REUTERS_CLOSE, closed)]
    failed = []

    def fetch(entry):
        source, url, start = entry
        try:
            return _read(source, url, start, now)
        except Exception as exc:
            log.warning("Stories from %s failed (%s)", source, type(exc).__name__)
            failed.append(source)
            return []

    with ThreadPoolExecutor(max_workers=4) as pool:
        *desks, reuters, close = pool.map(fetch, wanted)
    return {"closing": closing(close), "stories": pick([item for desk in desks for item in desk], reuters), "failed": failed}
