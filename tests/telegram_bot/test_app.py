"""Tests for telegram_bot/app.py: whether a line was crossed, whether the evening refresh is due,
and what reached the transport."""

from datetime import date, datetime, timedelta, timezone

import pytest

from macro_portfolio_dashboard.schedule.journal import RefreshJournal
from macro_portfolio_dashboard.signals.base import SubSignal
from macro_portfolio_dashboard.signals.readings import assess
from macro_portfolio_dashboard.telegram_bot import app

@pytest.fixture(autouse=True)
def reset_state(monkeypatch, tmp_path):
    """Reset the module-level state, disable the daily report by default, and keep the refresh
    journal on tmp_path so no test reads or writes the real one.
    """
    app._state = app._State()
    monkeypatch.setattr(app.config, "DAILY_REPORT_HOUR_CT", -1)
    monkeypatch.setattr(app.config, "PUSH_CONFIRM_SEC", 0)
    journal = RefreshJournal(tmp_path / "refresh_journal.json")
    monkeypatch.setattr(app.runner, "macro_journal", lambda: journal)
    monkeypatch.setattr(app.runner, "refresh_macro", lambda **kwargs: [])
    yield journal


@pytest.fixture
def sent(monkeypatch):
    """Everything the app hands to the transport, in order, all of it delivered."""
    messages = []
    monkeypatch.setattr(app.transport, "send", lambda text, *args, **kwargs: messages.append(text) or True)
    return messages


@pytest.fixture
def undeliverable(monkeypatch):
    """A transport that swallows everything, the way it does when Telegram is unreachable."""
    attempts = []
    monkeypatch.setattr(app.transport, "send", lambda text, *args, **kwargs: attempts.append(text) and False)
    return attempts


def _ct(hour, day=24):
    return datetime(2026, 7, day, hour, 0, tzinfo=app.market_hours.CT)


def _never_computes():
    raise AssertionError("compute_signal() must not run for this case")


# handle_tick: alert edge-triggering


def test_handle_tick_alert_edge_triggering(monkeypatch, sent, make_subsignal, make_readings):
    monkeypatch.setattr(app.market_hours, "market_session", lambda: app.market_hours.REGULAR)

    not_alerting = make_readings([make_subsignal("vix", "none", "x", passes=False)])
    alerting = make_readings([make_subsignal("vix", "soft", "x", passes=True)])

    app.handle_tick(not_alerting, None)
    assert len(sent) == 0

    app.handle_tick(alerting, None)
    assert len(sent) == 1
    assert "Past the line" in sent[0]

    app.handle_tick(alerting, None)
    assert len(sent) == 1  # no repeat while sustained

    app.handle_tick(not_alerting, None)
    assert len(sent) == 2
    assert "Back inside the line" in sent[-1]


def _fear(state, score):
    return assess([SubSignal("vix", score, state, "", passes=state != "none")])


def test_high_fear_gets_its_own_push_once_a_day(monkeypatch, sent):
    monkeypatch.setattr(app.market_hours, "market_session", lambda: app.market_hours.REGULAR)
    morning = datetime(2026, 3, 9, 15, 0, tzinfo=timezone.utc)
    elevated, high, calm = _fear("soft", 25.), _fear("strong", 32.), _fear("none", 15.)

    app.handle_tick(elevated, None, morning)
    assert len(sent) == 1 and "Past the line</b> · VIX 25.0 (line 22)" in sent[0]
    app.handle_tick(high, None, morning + timedelta(hours=1))
    assert len(sent) == 2 and sent[1].startswith("<b>VIX 32.0</b> (line 30)")
    app.handle_tick(high, None, morning + timedelta(hours=2))
    app.handle_tick(elevated, None, morning + timedelta(hours=3))
    app.handle_tick(high, None, morning + timedelta(hours=4))
    assert len(sent) == 2  # sustained, or flapping around the line the same day: nothing more
    app.handle_tick(elevated, None, morning + timedelta(days=1))
    app.handle_tick(high, None, morning + timedelta(days=1, hours=1))
    assert len(sent) == 3 and "(line 30)" in sent[2]
    app.handle_tick(calm, None, morning + timedelta(days=1, hours=2))
    assert len(sent) == 4 and "Back inside the line" in sent[3]


def test_a_jump_straight_past_30_sends_one_push_with_the_reading(monkeypatch, sent):
    monkeypatch.setattr(app.market_hours, "market_session", lambda: app.market_hours.REGULAR)
    now = datetime(2026, 3, 9, 15, 0, tzinfo=timezone.utc)
    app.handle_tick(_fear("none", 15.), None, now)
    app.handle_tick(_fear("strong", 34.), None, now + timedelta(hours=1))
    app.handle_tick(_fear("strong", 36.), None, now + timedelta(hours=2))
    assert len(sent) == 1 and "Past the line</b> · VIX 34.0" in sent[0]


def test_an_unknown_vix_neither_sets_nor_clears_high_fear(monkeypatch, sent):
    monkeypatch.setattr(app.market_hours, "market_session", lambda: app.market_hours.REGULAR)
    now = datetime(2026, 3, 9, 15, 0, tzinfo=timezone.utc)
    app.handle_tick(_fear("strong", 34.), None, now)
    app.handle_tick(assess([]), None, now + timedelta(hours=1))
    assert app._state.seen.high_fear is True


def test_an_undelivered_push_is_sent_on_the_next_tick(monkeypatch):
    now = datetime(2026, 3, 9, 15, 0, tzinfo=timezone.utc)
    attempts = []
    monkeypatch.setattr(app.transport, "send", lambda text, *args, **kwargs: attempts.append(text) and False)
    app.handle_tick(_fear("soft", 25.), None, now)
    delivered = []
    monkeypatch.setattr(app.transport, "send", lambda text, *args, **kwargs: delivered.append(text) or True)
    app.handle_tick(_fear("soft", 25.), None, now + timedelta(hours=1))
    assert len(attempts) == 1 and len(delivered) == 1 and "Past the line" in delivered[0]


def test_the_evening_slot_logs_the_session_and_sends_nothing(monkeypatch, sent, checklist_log_path):
    from macro_portfolio_dashboard.signals import checklist_log
    monkeypatch.setattr(app.config, "DAILY_REPORT_HOUR_CT", 20)
    monkeypatch.setattr(app, "_etf_closes", lambda now: {"VWCG": (60.5, "2026-07-24", "EUR")})
    result = _fear("none", 15.)
    monkeypatch.setattr(app, "compute_signal", lambda: result)
    app.handle_tick(result, None, now=_ct(20))
    app.handle_tick(result, None, now=_ct(21))
    assert sent == []
    rows = checklist_log.read(checklist_log_path)
    assert len(rows) == 1 and rows[0]["session"] == "2026-07-24"
    assert rows[0]["etfs"] == {"VWCG": {"close": 60.5, "observed": "2026-07-24", "currency": "EUR"}}
    app.handle_tick(result, None, now=_ct(20, day=25))  # Saturday: nothing is sent or logged
    assert sent == [] and len(checklist_log.read(checklist_log_path)) == 1


# evening refresh: when it is due, and which reading it uses


@pytest.mark.parametrize("now, last_report, due", [
    (_ct(20), None, True),                        # the report hour, nothing sent today
    (_ct(19), None, False),                       # an hour early
    (_ct(21), None, True),                        # late or retried after the hour
    (_ct(20), date(2026, 7, 24), False),          # already sent today
    (_ct(20, day=25), date(2026, 7, 24), True),   # the next day
])
def test_the_daily_report_is_due_once_per_day_from_the_report_hour(now, last_report, due):
    assert app.report_due(now, last_report_date=last_report, report_hour=20) is due


def test_report_shows_this_ticks_result_when_the_tick_produced_one(make_readings):
    ticked = make_readings([])
    cached = make_readings([])

    chosen = app.report_result(ticked, None, cached, compute=_never_computes)

    assert chosen is ticked


def test_report_computes_fresh_when_an_idle_tick_produced_nothing(make_readings):
    fresh = make_readings([])
    cached = make_readings([])

    chosen = app.report_result(None, None, cached, compute=lambda: fresh)

    assert chosen is fresh


def test_report_falls_back_to_the_cache_when_the_tick_failed(make_readings):
    cached = make_readings([])

    chosen = app.report_result(None, RuntimeError("boom"), cached, compute=_never_computes)

    assert chosen is cached


def test_report_has_nothing_to_show_when_the_tick_failed_with_no_cache():
    assert app.report_result(None, RuntimeError("boom"), None, compute=_never_computes) is None


# handle_tick: evening refresh


def test_the_evening_refresh_runs_once_a_day_and_sends_nothing(monkeypatch, sent, make_subsignal, make_readings):
    monkeypatch.setattr(app.config, "DAILY_REPORT_HOUR_CT", 20)
    refreshes = []
    monkeypatch.setattr(app.runner, "refresh_macro", lambda **kwargs: refreshes.append(kwargs["force"]) or [])
    result = make_readings([make_subsignal("vix", "none", "x", passes=False)])
    monkeypatch.setattr(app, "compute_signal", lambda: result)

    app.handle_tick(result, None, now=_ct(20))
    app.handle_tick(result, None, now=_ct(21))

    assert refreshes == [True] and sent == []


def test_handle_tick_force_refreshes_and_recomputes_in_the_evening_slot(
    monkeypatch, sent, make_subsignal, make_readings
):
    """The tick's result was computed before any refresh, so the log must not reuse it."""
    monkeypatch.setattr(app.config, "DAILY_REPORT_HOUR_CT", 20)
    calls = []
    monkeypatch.setattr(app.runner, "refresh_macro", lambda **kwargs: calls.append(("refresh", kwargs["force"])) or [])
    fresh = make_readings([make_subsignal("vix", "none", "fresh-detail", passes=False)])
    monkeypatch.setattr(app, "compute_signal", lambda: calls.append(("compute",)) or fresh)
    stale = make_readings([make_subsignal("vix", "none", "stale-detail", passes=False)])

    app.handle_tick(stale, None, now=_ct(20))

    assert calls == [("refresh", True), ("compute",)]
    assert app._state.last_result is fresh
    assert sent == []


def test_handle_tick_sends_the_evening_refresh_failures_in_the_same_tick(
    monkeypatch, sent, reset_state, make_subsignal, make_readings
):
    monkeypatch.setattr(app.config, "DAILY_REPORT_HOUR_CT", 20)
    now = _ct(20)
    monkeypatch.setattr(
        app.runner,
        "refresh_macro",
        lambda **kwargs: reset_state.record("fed_rate", ok=False, error="tab crashed", now=kwargs["now"]) or [],
    )
    result = make_readings([make_subsignal("vix", "none", "x", passes=False)])
    monkeypatch.setattr(app, "compute_signal", lambda: result)

    app.handle_tick(result, None, now=now)

    assert any("tab crashed" in s for s in sent)


# handle_tick: refresh-failure pushes


def test_handle_tick_pushes_a_refresh_failure_once_a_day(sent, reset_state):
    now = datetime.now(timezone.utc)
    reset_state.record("fed_rate", ok=False, error="SessionNotCreated", now=now.astimezone(app.market_hours.ET))

    app.handle_tick(None, None, now)
    app.handle_tick(None, None, now)

    assert len(sent) == 1
    assert "Refresh failed" in sent[0]
    assert "fed_rate" in sent[0]
    assert "SessionNotCreated" in sent[0]


def test_handle_tick_keeps_a_failure_pending_when_the_push_could_not_be_delivered(
    undeliverable, reset_state
):
    """Telegram being down is exactly when collectors tend to be failing too: an attempted
    push that never arrived must not count as the day's notification.
    """
    now = datetime.now(timezone.utc)
    reset_state.record("fed_rate", ok=False, error="boom", now=now.astimezone(app.market_hours.ET))

    app.handle_tick(None, None, now)

    assert len(undeliverable) == 1
    assert reset_state.unreported_failures(now.astimezone(app.market_hours.ET)) == [("fed_rate", "boom")]


def test_handle_tick_pushes_nothing_when_every_collector_succeeded(sent, reset_state):
    now = datetime.now(timezone.utc)
    reset_state.record("fed_rate", ok=True, error=None, now=now.astimezone(app.market_hours.ET))

    app.handle_tick(None, None, now)

    assert sent == []


def test_watch_activation_retries_when_report_delivery_failed(monkeypatch, make_readings, make_subsignal):
    result = make_readings([make_subsignal("market_dip", "dip", passes=True)])
    monkeypatch.setattr(app.transport, "send", lambda text, *args, **kwargs: False)
    app.handle_tick(result, None)
    assert app._state.seen.alerting is False
    monkeypatch.setattr(app.transport, "send", lambda text, *args, **kwargs: True)
    app.handle_tick(result, None)
    assert app._state.seen.alerting is True


def test_a_late_evening_slot_logs_under_its_own_session(monkeypatch, sent, checklist_log_path, make_subsignal, make_readings):
    # 23:00 CT on a Friday is already Saturday in New York; the row still belongs to Friday.
    from macro_portfolio_dashboard.signals import checklist_log
    monkeypatch.setattr(app.config, "DAILY_REPORT_HOUR_CT", 20)
    result = make_readings([make_subsignal("vix", "none", "x")])
    monkeypatch.setattr(app, "compute_signal", lambda: result)
    app.handle_tick(result, None, now=_ct(23))
    assert [row["session"] for row in checklist_log.read(checklist_log_path)] == ["2026-07-24"]


def test_a_push_waits_until_the_change_has_held_for_two_hours(monkeypatch, sent):
    monkeypatch.setattr(app.config, "PUSH_CONFIRM_SEC", 2 * 3600)
    now = datetime(2026, 3, 9, 15, 0, tzinfo=timezone.utc)
    calm, elevated = _fear("none", 15.), _fear("soft", 25.)
    app.handle_tick(calm, None, now)
    app.handle_tick(elevated, None, now + timedelta(hours=1))
    app.handle_tick(calm, None, now + timedelta(hours=2))  # reverted: the pending change is dropped
    app.handle_tick(elevated, None, now + timedelta(hours=3))
    app.handle_tick(elevated, None, now + timedelta(hours=4))
    assert sent == []
    app.handle_tick(elevated, None, now + timedelta(hours=5))
    assert len(sent) == 1 and sent[0].startswith("<b>Past the line</b>")


def test_a_push_opens_the_markets_tab_when_the_dashboard_is_on(monkeypatch):
    monkeypatch.setenv("DASHBOARD_URL", "https://example.test/secret")
    calls = []
    monkeypatch.setattr(app.transport, "send", lambda text, keyboard=None, **kwargs: calls.append((text, keyboard)) or True)
    app.handle_tick(_fear("soft", 25.), None, datetime(2026, 3, 9, 15, 0, tzinfo=timezone.utc))
    (text, keyboard), = calls
    assert text.startswith("<b>Past the line</b>")
    assert keyboard["inline_keyboard"][0][0]["web_app"]["url"] == "https://example.test/secret/?view=markets"


def test_unknown_prices_do_not_clear_an_existing_watch(sent, make_readings):
    app._state = app._State(seen=app.pushes.Seen(alerting=True))
    stale = SubSignal("market_dip", -.07, "flat", "", metrics={"stale": True})
    app.handle_tick(make_readings([stale]), None, datetime(2026, 11, 5, 2, 2, tzinfo=timezone.utc))
    assert sent == [] and app._state.seen.alerting
