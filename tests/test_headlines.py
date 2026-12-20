"""Headlines: every feed format parses, a seen item is never rewritten, one broken source never stops the rest."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from macro_portfolio_dashboard.collectors import headlines as h

F = Path(__file__).parent / "fixtures" / "headlines"
NOW = datetime(2026, 12, 16, 8, tzinfo=timezone.utc)


@pytest.mark.parametrize("name", [p.name for p in F.glob("*") if p.suffix in (".xml", ".atom", ".rdf")])
def test_every_feed_format_parses_with_utc_times(name):
    items = h.parse_feed((F / name).read_bytes())
    assert items and all(i["title"] and (i["published_at"] is None or i["published_at"].tzinfo == timezone.utc) for i in items)


def test_the_fomc_statement_is_dated_at_two_pm_new_york_and_marked_always():
    item = next(i for i in h.parse_feed((F / "fed_press_monetary.xml").read_bytes()) if "FOMC" in i["title"])
    assert item["published_at"] == datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)
    assert h.classify(item["title"])[:2] == ("fed_decision", 1)


@pytest.mark.parametrize("title, category", [
    ("ECB selects design for new euro banknotes", "other"), ("ECB keeps deposit rate at 2%", "ecb"),
    ("Feds charge man with fraud", "other"), ("Minutes of the Federal Open Market Committee, Oct 28-29", "fed_minutes"),
    ("Lehman Brothers files for Chapter 11 bankruptcy", "stress"), ("Nvidia beats on quarterly revenue", "megacap_earnings"),
])
def test_taxonomy(title, category):
    assert h.classify(title)[0] == category


def test_wikipedia_pages_of_every_era_give_business_items():
    def page(name):
        return json.loads((F / name).read_text())["query"]["pages"][0]["revisions"][0]["slots"]["main"]["content"]
    assert any("Lehman" in t for t in h.wikipedia_business(page("wikipedia_2008_September_15.json")))
    assert any("lowest level" in t for t in h.wikipedia_business(page("wikipedia_2012_June_1.json")))
    assert h.wikipedia_business(page("wikipedia_2026_December_14.json"))


def test_fed_json_dates_are_new_york_time():
    first = h.parse_fed_json((F / "fed_ne_press.json").read_bytes())[0]
    assert first["published_at"] == datetime(2026, 12, 11, 16, 0, tzinfo=timezone.utc)


class Reply:
    def __init__(self, status=200, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise OSError(f"HTTP {self.status_code}")


class Session:
    def __init__(self, replies):
        self.replies, self.seen = replies, []

    def get(self, url, headers=None, timeout=None):
        self.seen.append(headers)
        return self.replies[url]


def test_first_seen_never_changes_and_a_broken_source_is_recorded(tmp_path, monkeypatch):
    feed = (F / "fed_press_monetary.xml").read_bytes()
    good = ("fed", "https://good/feed", "fed", "US", 30)
    bad = ("bad", "https://bad/feed", "other", "US", 30)
    session = Session({"https://good/feed": Reply(200, feed, {"ETag": "x1"}), "https://bad/feed": Reply(503)})
    monkeypatch.setattr(h, "requests", session)
    db_path = tmp_path / "h.sqlite3"

    first = h.collect(NOW, db_path, [good, bad])
    session.replies["https://good/feed"] = Reply(304)
    later = NOW + timedelta(hours=1)
    again = h.collect(later, db_path, [good, bad])

    assert first["fed"] == 4 and "503" in first["bad"] and again["fed"] == 0
    assert session.seen[-2]["If-None-Match"] == "x1"
    rows = h.between(NOW - timedelta(days=30), later, db_path, max_tier=4)
    assert rows and {r["first_seen"] for r in rows} == {NOW.isoformat()}


def test_a_source_is_not_polled_before_its_interval(tmp_path, monkeypatch):
    session = Session({"https://good/feed": Reply(200, (F / "ecb_press.xml").read_bytes())})
    monkeypatch.setattr(h, "requests", session)
    source = ("ecb", "https://good/feed", "ecb", "EU", 60)
    h.collect(NOW, tmp_path / "h.sqlite3", [source])
    h.collect(NOW + timedelta(minutes=10), tmp_path / "h.sqlite3", [source])
    assert len(session.seen) == 1
