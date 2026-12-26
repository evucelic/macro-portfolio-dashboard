"""What the bot does for the dashboard, which runs in its own container: keep the caches it reads warm,
collect headlines, give it the key to check launches with, put it on the chat's menu button, and send the
morning message, the alerts and the reviews, each with a button to the tab it concerns.

Off unless DASHBOARD_URL is set.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
import threading
from zoneinfo import ZoneInfo

import pandas as pd

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.collectors import agenda, headlines, stories
from macro_portfolio_dashboard.portfolio import account as acct
from macro_portfolio_dashboard.schedule import market_hours
from macro_portfolio_dashboard.signals import readings
from macro_portfolio_dashboard.telegram_bot import digest, transport
from macro_portfolio_dashboard.web import account as web_account, api as web_api, auth, watch

log = logging.getLogger(__name__)
DIGEST_FILE = config.DATA_DIR / "web" / "digest.json"
HEADLINE_EVERY = 10 * 60
WARM_EVERY = 15 * 60
DIGEST_EVERY = 5 * 60

_stop = threading.Event()
_api: web_api.Api | None = None
_alerts_checked: str | None = None   # local hour of the last look at the account


def url() -> str:
    return os.environ.get("DASHBOARD_URL", "").rstrip("/")


def enabled() -> bool:
    return bool(url())


def local_zone() -> ZoneInfo:
    return ZoneInfo(os.environ.get("TELEGRAM_TIMEZONE", "Europe/Zagreb"))


def open_button(view: str = "home") -> dict | None:
    """Telegram signs a fresh launch for each tap, so the button never meets the six-hour limit."""
    if not enabled():
        return None
    return {"inline_keyboard": [[{"text": "Open", "web_app": {"url": url() + "/" + ("" if view == "home" else "?view=" + view)}}]]}


def _load_state() -> dict:
    try:
        return json.loads(DIGEST_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    DIGEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = DIGEST_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(state))
    os.replace(temp, DIGEST_FILE)


def _funds(account) -> digest.Funds | None:
    if account is None or not account.positions:
        return None
    return digest.Funds(acct.euro_closes(account), {s: float(h["quantity"]) for s, h in account.holdings.items()},
                        frozenset(s for s, h in account.holdings.items() if h.get("currency") == "USD"), account.eurusd_history)


def _market_series(store) -> dict:
    """{row label: closes}, downloaded now: the cached ones can predate the US close."""
    watch.refresh(store, symbols=[symbol for _, symbol, _ in digest.MARKETS if symbol], ttl=0)
    return {label: watch.load(store, symbol)[0] if symbol else watch.fx(store, "USD") for label, symbol, _ in digest.MARKETS}


def _fed_history() -> pd.DataFrame | None:
    try:
        return pd.read_csv(config.FEDWATCH_HISTORY_CSV)
    except (OSError, ValueError):
        return None


def _daily(local: datetime) -> str | None:
    """The message about yesterday's US session, with the news since the message before it."""
    today, session = local.date(), local.date() - timedelta(days=1)
    before = market_hours.previous_session(session)
    since = datetime.combine(before + timedelta(days=1), digest.DAILY_FROM, local.tzinfo)
    closed = market_hours.session_close(session)
    return digest.daily(session, today, _market_series(_api._store()), digest.fed_odds(_fed_history(), today),
                        stories.read(since, closed, local), agenda.upcoming(today), _api.home({}).get("issues") or [])


def _send_alerts(state: dict, today) -> None:
    """What is new on the account since the last look, in one message."""
    home = _api.home({})
    if home.get("portfolio") is None:   # an unreadable account must not count as every condition having ended
        return
    found = digest.events(home, today)
    announced = set(state.get("events") or [])
    new = [event for event in found if event.key not in announced]
    moved = digest.move(home, state.get("move") or {}, today)
    if moved:
        new.insert(0, digest.move_event(moved, home["portfolio"]["day_eur"], _funds(_api.account())))
    if new and not transport.send("\n\n".join(event.text for event in new), open_button(new[0].view)):
        return
    keys = sorted(event.key for event in found)
    if moved or keys != state.get("events"):
        state.update(events=keys, **({"move": moved} if moved else {}))
        _save_state(state)


def send_digests(now: datetime | None = None) -> None:
    """Whatever is due; state is kept only for what was delivered."""
    global _alerts_checked
    if _api is None:
        return
    local = (now or datetime.now(timezone.utc)).astimezone(local_zone())
    today, hour = local.date(), local.strftime("%Y-%m-%dT%H")
    state = _load_state()
    want_daily = digest.daily_due(local, state.get("daily"))
    want_alerts = local.hour in digest.ALERT_HOURS and _alerts_checked != hour
    periods = digest.reviews_due(local, state.get("reviews") or {})
    if not (want_daily or want_alerts or periods):
        return
    _api.forget()
    if want_daily:
        text = _daily(local) if market_hours.is_session_day(today - timedelta(days=1)) else ""
        if text == "" or text and transport.send(text, open_button("markets"), silent=True):
            state["daily"] = today.isoformat()
            _save_state(state)
    if want_alerts:
        _send_alerts(state, today)
        _alerts_checked = hour
    for period in periods:
        account = _api.account()
        funds = _funds(account)
        holdings = _api._mix_closes(account) if funds else None
        cutoff = today if period == "week" else today - timedelta(days=1)
        text = digest.review(readings.compute_signal(allow_refresh=False), holdings,
                             (_api.home({}).get("portfolio") or {}).get("total"), period, cutoff, funds)
        if text is None or transport.send(text, open_button("portfolio" if funds else "markets")):
            state["reviews"] = {**(state.get("reviews") or {}), period: today.isoformat()}
            _save_state(state)


def _loop(every: int, job, name: str) -> None:
    def run():
        while not _stop.is_set():
            try:
                job()
            except Exception:
                log.exception("%s failed", name)
            _stop.wait(every)
    threading.Thread(target=run, name=name, daemon=True).start()


def start(store, account) -> None:
    """`store()` is the bot's portfolio store; `account(store)` its full account read, which refreshes the caches."""
    global _api
    if not enabled():
        log.info("Dashboard off: DASHBOARD_URL not set")
        return
    auth.write_key(os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    transport.clear_commands()
    transport._post("setChatMenuButton", json={"chat_id": transport.chat_id(),
                                                "menu_button": {"type": "web_app", "text": "Dashboard", "web_app": {"url": url() + "/"}}})

    def warm():
        read = account(store())
        web_account.write_status(list(read.notes))
        watch.refresh(store())

    _api = web_api.Api(store, account, headlines=lambda a, b: headlines.between(a, b), fed=web_account.fed,
                       checklist=lambda: readings.compute_signal(allow_refresh=False))
    _loop(HEADLINE_EVERY, headlines.collect, "headlines")
    _loop(WARM_EVERY, warm, "dashboard-warm")
    _loop(DIGEST_EVERY, send_digests, "digests")


def stop() -> None:
    _stop.set()
