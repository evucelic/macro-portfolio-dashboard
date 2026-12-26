"""Telegram Bot API, send only: the bot reads no messages, so nothing a stranger types reaches it."""

from __future__ import annotations

import html
import logging
import os
import threading
import time

import requests
from dotenv import load_dotenv

from macro_portfolio_dashboard.logs import redact_strings

load_dotenv()

log = logging.getLogger(__name__)


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def minus(text: str) -> str:
    """Typographic minus for signed figures."""
    return text.replace("-", "−")


def refresh_failures(failed: list[tuple[str, str]]) -> str:
    lines = "\n".join(f"• {esc(name)}: {esc(str(error).splitlines()[0][:160])}" for name, error in failed)
    return f"⚠️ <b>Refresh failed</b>\n{lines}"


def chat_id() -> str:
    return os.environ["TELEGRAM_CHAT_ID"]


def _api() -> str:
    return f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}"


_delivery_lock = threading.Lock()
_last_delivery_at = 0.0


def _post(method: str, *, json: dict) -> bool:
    """One Bot API call, paced a second apart, retried once on a short 429."""
    global _last_delivery_at
    with _delivery_lock:
        # Every message leaves through here, so quoted error text never carries a credential.
        json = redact_strings(json)
        for attempt in range(2):
            pause = 1.05 - (time.monotonic() - _last_delivery_at)
            if pause > 0:
                time.sleep(pause)
            try:
                response = requests.post(f"{_api()}/{method}", json=json, timeout=10)
                _last_delivery_at = time.monotonic()
                body = response.json()
                if response.status_code == 429 and attempt == 0:
                    delay = int(body.get("parameters", {}).get("retry_after", 2))
                    if delay > 60:
                        log.warning("Telegram asked for a long cooldown; leaving %s for a later attempt", method)
                        return False
                    time.sleep(max(1, delay))
                    continue
                if response.status_code >= 400 or body.get("ok") is not True:
                    log.warning("Telegram %s rejected (%s): %s", method, response.status_code, str(body.get("description", ""))[:240])
                    return False
                return True
            except (requests.exceptions.RequestException, ValueError) as exc:
                log.error("Telegram %s failed (%s: %s)", method, type(exc).__name__, exc)
                return False
        return False


def send(text: str, keyboard: dict | None = None, *, silent: bool = False) -> bool:
    """One message; Telegram's 4096-character cap is far above anything the bot writes."""
    payload = {"chat_id": chat_id(), "text": text[:4096], "parse_mode": "HTML", "disable_notification": silent,
               "link_preview_options": {"is_disabled": True}}
    if keyboard:
        payload["reply_markup"] = keyboard
    return bool(_post("sendMessage", json=payload))


def notice(text: str) -> None:
    send(text, silent=True)


def notify_started() -> None:
    notice("🟢 Runner started")


def notify_stopped() -> None:
    notice("🔴 Runner stopped")


def clear_commands() -> None:
    """No slash commands: the chat's menu button opens the dashboard instead."""
    _post("deleteMyCommands", json={})
