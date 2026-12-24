"""What the bot does for the dashboard, which runs in its own container: keep the caches it reads warm,
collect headlines, give it the key to check launches with, put it on the chat's menu button, and send the
daily close and the reviews, each with a button to the tab it concerns.

Off unless DASHBOARD_URL is set.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
import threading
from zoneinfo import ZoneInfo

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.collectors import headlines
from macro_portfolio_dashboard.schedule import market_hours
from macro_portfolio_dashboard.signals import readings
from macro_portfolio_dashboard.telegram_bot import digest, transport
from macro_portfolio_dashboard.web import account as web_account, api as web_api, auth, demo, watch

log = logging.getLogger(__name__)
DIGEST_FILE = config.DATA_DIR / "web" / "digest.json"
HEADLINE_EVERY = 10 * 60
WARM_EVERY = 15 * 60
DIGEST_EVERY = 5 * 60

_stop = threading.Event()
_api: web_api.Api | None = None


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


def _trading(home: dict, today) -> bool:
    priced = (home.get("portfolio") or {}).get("priced")
    return priced == today.isoformat() or market_hours.is_session_day(today)


def send_digests(now: datetime | None = None) -> None:
    """The close once per trading day, the reviews when due; state is kept only for what was delivered."""
    if _api is None:
        return
    local = (now or datetime.now(timezone.utc)).astimezone(local_zone())
    today = local.date()
    state = _load_state()
    want_close = digest.close_due(local, state.get("close"))
    periods = digest.reviews_due(local, state.get("reviews") or {})
    if not want_close and not periods:
        return
    _api.forget()
    home = _api.home({})
    result = readings.compute_signal(allow_refresh=False)
    if want_close and not _trading(home, today):
        state["close"] = today.isoformat()
        _save_state(state)
    elif want_close:
        found = digest.events(home, today)
        announced = set(state.get("events") or [])
        new = [event for event in found if event.key not in announced]
        text = digest.close(home, result, new, today)
        if transport.send(text, open_button(new[0].view if new else "home"), silent=not new):
            state.update(close=today.isoformat(), events=sorted(event.key for event in found))
            _save_state(state)
    for period in periods:
        account = _api.account()
        holdings = _api._mix_closes(account) if account is not None and account.positions else None
        cutoff = today if period == "week" else today - timedelta(days=1)
        text = digest.review(result, holdings, (home.get("portfolio") or {}).get("total"), period, cutoff)
        if text is None or transport.send(text, open_button("markets" if holdings is None else "portfolio")):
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
        demo.export(store())

    _api = web_api.Api(store, account, headlines=lambda a, b: headlines.between(a, b), fed=web_account.fed,
                       checklist=lambda: readings.compute_signal(allow_refresh=False))
    _loop(HEADLINE_EVERY, headlines.collect, "headlines")
    _loop(WARM_EVERY, warm, "dashboard-warm")
    _loop(DIGEST_EVERY, send_digests, "digests")


def stop() -> None:
    _stop.set()
