"""Stories: which real headlines make the daily message, and which one sums up the close."""
from datetime import datetime, timedelta, timezone

import pytest

from macro_portfolio_dashboard.collectors import stories

NOW = datetime(2026, 12, 18, 6, 30, tzinfo=timezone.utc)


def item(title, source="CNBC", hours=10):
    return {"title": title, "source": source, "url": "https://example.test/" + str(len(title)), "published_at": NOW - timedelta(hours=hours)}


@pytest.mark.parametrize("title, topic", [
    ("European Central Bank follows Fed with rate hike after surprise UK hold", "decision"),
    ("Japan raises rates to fresh 31-year high as core inflation surges to highest in a year", "decision"),
    ("Core inflation accelerated to a three-year high, Fed’s preferred measure shows", "inflation"),
    ("November Home Sales Plunge to Lowest Point Since 2010 Amid Inflation and High Mortgage Rates", "growth"),
    ("U.S. and China Extend Trade Truce to July", "trade"),
    ("Bank of England to raise rates in February and then pause in a central scenario", None),   # a forecast
    ("The closely watched CPI inflation report will be released Thursday", None),                # a preview
    ("Do High Interest Rates Actually Bring Down Prices? Inflation and the Fed", None),
    ("India’s retail inflation jumps to 6.17% in November, undershooting forecasts", None),      # not a market held
    ("State Unemployment Benefits Systems Are Hit in Cyberattack", None),
])
def test_a_headline_is_about_what_it_names_first_and_only_if_it_happened(title, topic):
    assert stories._topic(title) == topic


def test_one_story_per_topic_and_one_per_bank_in_a_fixed_order():
    chosen = stories.pick([
        item("U.S. Housing Starts Fall More Than Expected", "WSJ"),
        item("Japan raises rates to fresh 31-year high as core inflation surges to highest in a year"),
        item("U.S. Jobless Claims Were Unchanged Last Week", "WSJ"),
        item("European Central Bank follows Fed with rate hike after surprise UK hold"),
        item("Third-Quarter U.S. GDP Grew in Third Estimate", "WSJ", hours=3),
    ], [item("ECB raises rates and opens door to further hike as inflation rises", "Reuters", hours=1)])
    assert [story["title"][:20] for story in chosen] == [
        "Japan raises rates t", "European Central Ban", "U.S. Jobless Claims ", "Third-Quarter U.S. G"]


def test_reuters_alone_adds_a_rate_decision_and_nothing_else():
    chosen = stories.pick([], [item("Fed raises rates by a quarter point, flags more hikes", "Reuters"),
                               item("WTO panel to examine additional US tariffs on Brazilian goods", "Reuters"),
                               item("S&P 500 finishes near flat after Fed raises rates, flags more hikes", "Reuters")])
    assert [story["title"] for story in chosen] == ["Fed raises rates by a quarter point, flags more hikes"]


def test_the_close_prefers_how_the_day_ended_over_a_later_move():
    found = stories.closing([
        item("Wall St Week Ahead Investors eye Fed minutes to close out volatile US stocks year", hours=1),
        item("US stock futures set to open higher as Nasdaq gains", hours=1),
        item("Wall Street gains, oil dips after US inflation report", hours=2),
        item("Wall St ends higher on Nvidia but trade choppy after US inflation data", hours=5)])
    assert found["title"].startswith("Wall St ends higher on Nvidia")
    assert stories.closing([item("Wall Street gains, oil dips after US inflation report")])["title"].startswith("Wall Street gains")
    assert stories.closing([item("Nvidia stock slides as CEO returns")]) is None
