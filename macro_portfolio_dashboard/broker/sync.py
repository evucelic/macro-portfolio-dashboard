from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os

from macro_portfolio_dashboard.broker import flex

NAME = "ibkr"
HISTORY = "ibkr_history"
RETRY_HOURS = 3  # ask again after this if the last weekday is missing
OLDEST = date(2000, 1, 1)  # no history before this


def configured() -> bool:
    return bool(os.environ.get("IBKR_FLEX_TOKEN") and os.environ.get("IBKR_FLEX_QUERY_ID"))


def _store(store):
    if store is not None:
        return store
    from macro_portfolio_dashboard.portfolio.store import PortfolioStore
    return PortfolioStore()


def update(store=None, *, now: datetime | None = None, fetch=flex.fetch) -> str | None:
    now = now or datetime.now(timezone.utc)
    payload = fetch(os.environ["IBKR_FLEX_TOKEN"], os.environ["IBKR_FLEX_QUERY_ID"])
    statement = flex.parse(payload)
    _store(store).save_statement(statement, now)
    return None


def backfill(store=None, *, fetch=flex.fetch) -> str | None:
    store = _store(store)
    start = store.history_from()
    if not start or store.history_complete():
        return None
    last = start - timedelta(days=1)
    first = max(OLDEST, last - timedelta(days=364))
    payload = fetch(os.environ["IBKR_FLEX_TOKEN"], os.environ["IBKR_FLEX_QUERY_ID"], period=(first, last))
    statement = flex.parse(payload)
    if statement.to_date > last:
        raise ValueError(f"IBKR sent {statement.from_date}..{statement.to_date} instead of {first}..{last}")
    store.save_history(statement)
    return None


def history_due(store=None) -> bool:
    store = _store(store)
    start = store.history_from()
    return bool(start) and start > OLDEST and not store.history_complete()


def last_weekday(today: date) -> date:
    day = today - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def demands_refresh(store=None, *, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    account = _store(store).account()
    if not account.get("statement_to"):
        return True
    if date.fromisoformat(account["statement_to"]) >= last_weekday(now.date()):
        return False
    synced = datetime.fromisoformat(account["synced_at"]) if account.get("synced_at") else None
    return synced is None or now - synced >= timedelta(hours=RETRY_HOURS)


TOKEN_WARNING_DAYS = 14


def token_days_left(today: date) -> int | None:
    """IBKR doesn't report when the token expires, so it comes from .env."""
    value = os.environ.get("IBKR_FLEX_TOKEN_EXPIRES", "").strip()
    try:
        return (date.fromisoformat(value) - today).days if value else None
    except ValueError:
        return None
