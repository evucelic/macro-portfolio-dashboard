"""The next dated events a long-term holder follows: US jobs and prices, the Fed's minutes, ECB decisions."""
from __future__ import annotations

from datetime import date, timedelta
import html
import json
import logging
import re

import requests

from macro_portfolio_dashboard.config import USER_AGENT

log = logging.getLogger(__name__)
TIMEOUT = 20
AHEAD_DAYS = 45
FED_URL = "https://www.federalreserve.gov/json/calendar.json"
ECB_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
NY_FED_URL = "https://www.newyorkfed.org/research/calendars/i-{:%b%y}.html"   # a page a month, e.g. i-jan27
US_RELEASES = {"Employment Situation": "US jobs", "Consumer Price Index": "US CPI", "Personal Income and the PCE Deflator": "US PCE"}


def _get(url: str) -> bytes:
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    response.raise_for_status()
    return response.content


def _us(today: date) -> list[tuple[date, str]]:
    """This month and the next, whose releases the New York Fed fills in only around its first days."""
    found = []
    for month in (today.replace(day=1), (today.replace(day=1) + timedelta(days=32)).replace(day=1)):
        page = _get(NY_FED_URL.format(month).lower()).decode(errors="replace")
        cells = re.findall(r"<div>\s*(\d\d)\s*<br/>(.*?)</div>", page, re.S)
        if f"{month:%B %Y}" not in page or not cells:
            raise ValueError(f"no calendar for {month:%B %Y}")
        found += [(month.replace(day=int(day)), US_RELEASES[name]) for day, cell in cells
                  for name in map(html.unescape, re.findall(r">([^<>]+)</a>", cell)) if name in US_RELEASES]
    return found


def _fed(today: date) -> list[tuple[date, str]]:
    found = []
    for event in json.loads(_get(FED_URL).decode("utf-8-sig"))["events"]:
        if event.get("title") == "FOMC Minutes" and event.get("month") and event.get("days"):
            year, month = map(int, event["month"].split("-"))
            found.append((date(year, month, int(re.findall(r"\d+", event["days"])[-1])), "Fed minutes"))
    return found


def _ecb(today: date) -> list[tuple[date, str]]:
    found = []
    for day, month, year, text in re.findall(r"<dt>\s*(\d\d)/(\d\d)/(\d{4})\s*</dt>\s*<dd>(.*?)</dd>", _get(ECB_URL).decode(), re.S):
        # The decision comes on the second day.
        if re.search(r"(?<!non-)monetary policy meeting.*\(Day 2\)", html.unescape(text), re.S):
            found.append((date(int(year), int(month), int(day)), "ECB"))
    if not found:
        raise ValueError("no ECB meetings on the page")
    return found


def upcoming(today: date) -> tuple[list[tuple[date, str]], list[str]]:
    """([(day, event)] from today on, soonest first and the next one of each kind), [calendars that failed])."""
    found, failed = [], []
    for name, read in (("US data", _us), ("Fed", _fed), ("ECB", _ecb)):
        try:
            found += read(today)
        except Exception as exc:
            log.warning("%s calendar failed (%s: %s)", name, type(exc).__name__, exc)
            failed.append(name)
    first = {}
    for day, event in sorted(found):
        if today <= day <= today + timedelta(days=AHEAD_DAYS):
            first.setdefault(event, day)
    return [(day, event) for event, day in first.items()], failed
