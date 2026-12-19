"""What the bot does for the dashboard, which runs in its own container: keep the caches it reads warm,
collect headlines, give it the key to check launches with, put it on the chat's menu button and keep a pinned glance.

Off unless DASHBOARD_URL is set. No commands: the menu button opens the app.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
import threading

from buysignal import config
from buysignal.collectors import headlines
from buysignal.signals import buy_signal
from buysignal.telegram_bot import transport
from buysignal.telegram_bot.render import esc
from buysignal.web import account as web_account, api as web_api, auth, watch

log = logging.getLogger(__name__)
GLANCE_FILE = config.DATA_DIR / "web" / "glance.json"
HEADLINE_EVERY = 10 * 60
WARM_EVERY = 15 * 60
GLANCE_EVERY = 60 * 60

_stop = threading.Event()
_api: web_api.Api | None = None


def url() -> str:
    return os.environ.get("DASHBOARD_URL", "").rstrip("/")


def enabled() -> bool:
    return bool(url())


def open_button(text: str = "Open") -> dict:
    return {"inline_keyboard": [[{"text": text, "web_app": {"url": url() + "/"}}]]}


def glance_text(g: dict, news: list[dict]) -> str:
    def pct(v):
        return "—" if v is None else f"{'▲' if v >= 0 else '▼'}{abs(v) * 100:.1f}%"
    lines = []
    if g.get("total") is not None:
        lines.append(f"<b>€{g['total']:,.0f}</b> · week {pct(g.get('week'))} · YTD {pct(g.get('ytd'))}")
    if g.get("checklist"):
        lines.append(f"Checklist {esc(g['checklist'])}")
    if g.get("goal"):
        lines.append(f"{esc(g['goal']['name'])} {g['goal']['funded'] * 100:.0f}% funded")
    if g.get("next_free"):
        nf = g["next_free"]
        lines.append(f"Tax-free next: {nf['day']} · {esc(nf['symbol'])} €{nf['gain']:,.0f} gain")
    if g.get("move"):
        m = g["move"]
        lines.append(f"{esc(m['name'])} {m['r'] * 100:+.1f}% on {m['t']} ({m['z']:+.1f}σ)")
    for item in news[:2]:
        lines.append("• " + esc(item["title"][:110]))
    stamp = datetime.now(timezone.utc).strftime("%d %b %H:%M UTC")
    return "\n".join(lines or ["Dashboard"]) + f"\n<i>{stamp}</i>"


def recent_news(hours: int = 48) -> list[dict]:
    now = datetime.now(timezone.utc)
    try:
        items = headlines.between(now - timedelta(hours=hours), now + timedelta(minutes=5), max_tier=1)
    except Exception:
        return []
    return list(reversed(items))


def update_glance() -> None:
    """Edit the pinned glance message; send and pin a new one if it is gone."""
    if _api is None:
        return
    _api.forget()
    text = glance_text(_api.glance(), recent_news())
    state = {}
    try:
        state = json.loads(GLANCE_FILE.read_text())
    except (OSError, ValueError):
        pass
    payload = {"chat_id": transport.chat_id(), "text": text, "parse_mode": "HTML", "reply_markup": open_button(),
               "disable_web_page_preview": True}
    if state.get("message_id"):
        result = transport._post("editMessageText", json={**payload, "message_id": state["message_id"]}, return_result=True)
        if result and not (isinstance(result, dict) and result.get("missing")):
            return
    result = transport._post("sendMessage", json={**payload, "disable_notification": True}, return_result=True)
    if isinstance(result, dict) and result.get("message_id"):
        transport._post("pinChatMessage", json={"chat_id": transport.chat_id(), "message_id": result["message_id"],
                                                "disable_notification": True})
        GLANCE_FILE.write_text(json.dumps({"message_id": result["message_id"]}))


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
    transport._post("setChatMenuButton", json={"chat_id": transport.chat_id(),
                                                "menu_button": {"type": "web_app", "text": "Dashboard", "web_app": {"url": url() + "/"}}})

    def warm():
        read = account(store())
        web_account.write_status(list(read.notes))
        watch.refresh(store())

    _api = web_api.Api(store, account, headlines=lambda a, b: headlines.between(a, b), fed=web_account.fed,
                       checklist=lambda: buy_signal.compute_signal(allow_refresh=False))
    _loop(HEADLINE_EVERY, headlines.collect, "headlines")
    _loop(WARM_EVERY, warm, "dashboard-warm")
    if os.environ.get("GLANCE_ENABLED", "1") != "0":
        _loop(GLANCE_EVERY, update_glance, "glance")


def stop() -> None:
    _stop.set()
