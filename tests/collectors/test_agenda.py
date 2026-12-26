"""Agenda: dates from the three calendars' own markup, and what a broken one does to the rest."""
from datetime import date

from macro_portfolio_dashboard.collectors import agenda

DECEMBER = b"""<b>December 2026</b><td><div>04
<br/><br/><span><a href="x" target="_NEW">Employment Situation</a><br/>(08:30)<br/></span></div></td>
<td><div>10
<br/><br/><span><a href="x">Initial Claims</a><br/>(08:30)<br/><a href="x">Consumer Price Index</a><br/>(08:30)</span></div></td>
<td><div>23
<br/><br/><span><a href="x">Personal Income and the PCE Deflator</a><br/>(08:30)</span></div></td>"""
JANUARY = b"""<b>January 2027</b><td><div>07
<br/><span><a href="x">Weekly Economic Index</a><br/>(11:30)</span></div></td>"""
FED = b"""\xef\xbb\xbf{"events": [{"title": "FOMC Minutes", "month": "2026-12", "days": "30"},
 {"title": "FOMC Minutes", "month": "2026-11", "days": "18"}, {"title": "Beige Book", "month": "2027-01", "days": "13"}]}"""
ECB = b"""<dl><dt>\n03/02/2027 </dt><dd>Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)</dd>
<dt>04/02/2027</dt><dd>Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</dd>
<dt>24/02/2027</dt><dd>Governing Council of the ECB: non-monetary policy meeting (virtual)</dd></dl>"""


def serve(monkeypatch, **pages):
    served = {"i-dec26": DECEMBER, "i-jan27": JANUARY, "federalreserve": FED, "ecb.europa": ECB} | pages
    monkeypatch.setattr(agenda, "_get", lambda url: next(page for part, page in served.items() if part in url))


def test_each_event_shows_its_next_date_soonest_first(monkeypatch):
    serve(monkeypatch)
    assert agenda.upcoming(date(2026, 12, 10)) == (
        [(date(2026, 12, 10), "US CPI"), (date(2026, 12, 23), "US PCE"), (date(2026, 12, 30), "Fed minutes")], [])
    assert agenda.upcoming(date(2026, 12, 26))[0] == [(date(2026, 12, 30), "Fed minutes"), (date(2027, 2, 4), "ECB")]


def test_a_calendar_that_changed_its_page_is_named_and_the_others_still_show(monkeypatch):
    serve(monkeypatch, **{"i-jan27": b"<html>moved</html>"})
    dates, failed = agenda.upcoming(date(2026, 12, 26))
    assert failed == ["US data"] and [event for _, event in dates] == ["Fed minutes", "ECB"]
