"""What the bot decides each tick: the evening refresh and checklist log, line pushes and refresh failures.

It takes no commands; the dashboard is where everything is read.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.analysis import checklist_log
from macro_portfolio_dashboard.broker import sync as broker_sync
from macro_portfolio_dashboard.portfolio import account as acct, plan as portfolio_plan, quotes as personal_quotes
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.schedule import market_hours, runner
from macro_portfolio_dashboard.signals import readings
from macro_portfolio_dashboard.signals.readings import Readings, compute_signal
from macro_portfolio_dashboard.telegram_bot import pushes, render, transport

log = logging.getLogger(__name__)


@dataclass
class _State:
    last_result: Readings | None = None
    seen: pushes.Seen = pushes.Seen()    # what the pushes have told the owner so far
    last_report_date: date | None = None


_state = _State()
_lock = threading.Lock()
_portfolio_store = None
_portfolio_lock = threading.Lock()


def _utc_now():
    return datetime.now(timezone.utc)


def _get_portfolio_store():
    global _portfolio_store
    with _portfolio_lock:
        if _portfolio_store is None:
            _portfolio_store = PortfolioStore()
        return _portfolio_store


def _decide(seen, result, now):
    heading, after = pushes.decide(seen, result, now.astimezone(market_hours.CT).date())
    return pushes.confirm(seen, heading, after, now, timedelta(seconds=config.PUSH_CONFIRM_SEC))


def _etf_closes(now: datetime) -> dict:
    """{symbol: (daily close, its date, trading currency)} for the owned listings, freshly downloaded."""
    return personal_quotes.session_closes(_get_portfolio_store(), now=now)


def _log_session(result: Readings, now: datetime) -> None:
    """Append today's checklist to the log on an NYSE session day; never fails the tick."""
    # The refresh is due from 20:00 CT, and its Central date is the session's even after midnight in New York.
    session = now.astimezone(market_hours.CT).date()
    if not market_hours.is_session_day(session):
        return
    try:
        try:
            closes = _etf_closes(now)
        except Exception:
            log.exception("ETF closes unavailable for the checklist log")
            closes = {}
        checklist_log.append(checklist_log.row(result, session.isoformat(), now, closes))
    except Exception:
        log.exception("Checklist log not written")


def report_due(now_ct: datetime, last_report_date: date | None, report_hour: int) -> bool:
    """Whether the evening refresh and log are due: the report hour, and not already run this CT date."""
    return 0 <= report_hour <= now_ct.hour and last_report_date != now_ct.date()


def report_result(result: Readings | None, error: Exception | None, cached: Readings | None, compute) -> Readings | None:
    """The evening reading: this tick's result, a fresh compute after an idle tick, or the cache after a failed one."""
    if result is not None:
        return result
    if error is None:
        return compute()
    return cached


def _push_button() -> dict | None:
    from macro_portfolio_dashboard.web import jobs
    return jobs.open_button("markets")


def handle_tick(result: Readings | None, error: Exception | None, now: datetime | None = None) -> None:
    """Called by runner.run_forever() after every tick attempt."""
    now = now.astimezone(timezone.utc) if now else _utc_now()
    with _lock:
        if result is not None:
            _state.last_result = result
        due = report_due(now.astimezone(market_hours.CT), _state.last_report_date, config.DAILY_REPORT_HOUR_CT)
        cached = _state.last_result
    now_et = now.astimezone(market_hours.ET)
    if due:
        # Re-scrape once a day; failures are journaled and sent below.
        runner.refresh_macro(force=True, now=now_et)
        reported = report_result(None, error, cached, compute_signal)
        if reported is not None:
            with _lock:
                _state.last_report_date = now.astimezone(market_hours.CT).date()
                _state.last_result = reported
            _log_session(reported, now)
            result = reported

    # Marked reported only once delivered, so an outage delays the notice instead of losing it.
    journal = runner.macro_journal()
    for name, failure in journal.unreported_failures(now_et):
        if transport.send(render.refresh_failures([(name, failure)]), silent=True):
            journal.mark_reported(name, now_et)

    if result is None:
        return
    with _lock:
        seen = _state.seen
    heading, after = _decide(seen, result, now)
    if not heading or transport.send(heading.strip(), _push_button()):
        with _lock:
            _state.seen = after


def _read_account(store) -> list[str]:
    """Read IBKR now if the stored statement is behind; the failure, if any, as a note."""
    if not broker_sync.configured() or not broker_sync.demands_refresh(store):
        return []
    with readings.SIGNAL_LOCK:
        failed = runner.refresh_macro(force=True, only=(broker_sync.NAME,))
    return [f"IBKR read failed ({error.splitlines()[0][:120]}); showing the statement through "
            f"{store.account().get('statement_to', 'none')}" for _, error in failed]


def _account(store, notes) -> acct.Account:
    """A full account read that refreshes every price cache the dashboard reads."""
    left = broker_sync.token_days_left(_utc_now().date())
    if left is not None and left <= broker_sync.TOKEN_WARNING_DAYS:
        notes.append(f"IBKR token expires in {left} days: generate a new one and update IBKR_FLEX_TOKEN")
    with ThreadPoolExecutor(max_workers=5) as pool:
        pending = {name: pool.submit(getattr(personal_quotes, name), store)
                   for name in ("all_quotes", "eurusd", "daily_closes", "eurusd_history", "benchmarks")}
    quotes = pending["all_quotes"].result()
    eurusd, _, fx_stale = pending["eurusd"].result()
    if fx_stale:
        notes.append("EUR/USD refresh failed; using the last rate")
    positions = store.positions()
    try:
        closes, stale = pending["daily_closes"].result()
        if stale:
            notes.append("daily prices from an older copy: " + ", ".join(stale))
    except Exception:
        log.exception("Daily closes unavailable")
        closes = {}
    history, history_stale = pending["eurusd_history"].result()
    if history_stale:
        notes.append("EUR/USD history from an older copy" if history is not None else "EUR/USD history unavailable")
    benchmarks, bench_stale = pending["benchmarks"].result()
    if bench_stale:
        notes.append("benchmark prices from an older copy or missing: " + ", ".join(bench_stale))
    return acct.Account(
        positions=positions, holdings=store.holdings(), cash=store.cash(), nav=store.nav(), deposits=store.deposits(),
        trades=store.trades(), meta=store.account(), targets=store.targets(), prices=portfolio_plan.prices(quotes, positions),
        quotes=quotes, eurusd=eurusd, closes=closes, eurusd_history=history, benchmarks=benchmarks,
        history_complete=store.history_complete(), today=_utc_now().date(), notes=notes,
    )


def start() -> None:
    try:
        from macro_portfolio_dashboard.web import jobs as dashboard
        dashboard.start(_get_portfolio_store, lambda store: _account(store, _read_account(store)))
    except Exception:
        log.exception("Dashboard jobs could not start")


def stop() -> None:
    from macro_portfolio_dashboard.web import jobs as dashboard
    dashboard.stop()
