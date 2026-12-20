"""pushes.decide(): which message a reading calls for, and what the owner knows once it is delivered."""
from datetime import date

import pytest

from macro_portfolio_dashboard.signals.base import SubSignal
from macro_portfolio_dashboard.signals.readings import assess
from macro_portfolio_dashboard.telegram_bot.pushes import Seen, decide

TODAY = date(2026, 11, 16)


def _read(vix=15., dip=False, passing=0):
    """VIX at `vix`, SPY at −6% or flat, then `passing` of Fed, margin, EPS marked as passing."""
    subs = [SubSignal("vix", vix, "x", "", passes=vix >= 22), SubSignal("market_dip", -.06 if dip else 0., "x", "", passes=dip)]
    subs += [SubSignal(name, 0., "x", "", passes=i < passing) for i, name in enumerate(("fed_rate", "margin_debt", "sector"))]
    return assess(subs)


def test_a_quiet_reading_sends_nothing():
    assert decide(Seen(), _read(passing=1), TODAY) == ("", Seen())


def test_crossing_a_line_states_both_readings_against_their_lines():
    heading, after = decide(Seen(), _read(vix=25.), TODAY)
    assert heading == "<b>Past the line</b> · VIX 25.0 (line 22) · SPY +0.0% vs 3-mo high (line −5%)\n\n"
    assert after == Seen(alerting=True)


def test_vix_past_30_is_its_own_push_once_a_day():
    heading, after = decide(Seen(alerting=True), _read(vix=31.), TODAY)
    assert heading == "<b>VIX 31.0</b> (line 30)\n\n" and after.high_fear_date == TODAY
    calmer = decide(after, _read(vix=25.), TODAY)[1]
    assert decide(calmer, _read(vix=31.), TODAY)[0] == ""  # flapping around 30 the same day


def test_unknown_evidence_does_not_clear_a_watch():
    seen = Seen(alerting=True, high_fear=True)
    heading, after = decide(seen, assess([], ["vix", "market_dip"]), TODAY)
    assert heading == "" and after == seen
    stale = assess([SubSignal("market_dip", -.07, "flat", "", metrics={"stale": True})])
    assert decide(Seen(alerting=True), stale, TODAY) == ("", Seen(alerting=True))


def test_a_watch_clears_on_known_readings_inside_the_lines():
    heading, after = decide(Seen(alerting=True), _read(), TODAY)
    assert heading.startswith("<b>Back inside the line</b> · VIX 15.0") and not after.alerting


@pytest.mark.parametrize("reading, crosses", [
    (dict(vix=25.), True),
    (dict(dip=True), True),
    (dict(passing=3), False),  # Fed, margin and earnings never push
])
def test_only_vix_or_the_spy_drawdown_pushes(reading, crosses):
    heading, after = decide(Seen(), _read(**reading), TODAY)
    assert after.alerting is crosses and (heading != "") is crosses
