"""Only the owner's Telegram Mini App launch may read or change the dashboard; there is no other way in.

Check per core.telegram.org/bots/webapps: key = HMAC_SHA256(key="WebAppData", msg=bot_token);
hash = HMAC_SHA256(key, sorted "key=value" lines without `hash`). The web process holds only that derived
key: it can verify launches but cannot drive the bot.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import time
from urllib.parse import parse_qsl

from macro_portfolio_dashboard import config

READ_AGE = 6 * 3600       # a launch older than this must reopen the app
WRITE_AGE = 3600
MAX_INIT_DATA = 4096
KEY_FILE = config.DATA_DIR / "web" / "webapp.key"


class Denied(Exception):
    pass


def webapp_key(bot_token: str) -> bytes:
    return hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()


def write_key(bot_token: str, path: Path = KEY_FILE) -> None:
    """The bot leaves the derived key where the web container can read it, owner-only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    temp = path.with_suffix(".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(webapp_key(bot_token).hex())
    os.replace(temp, path)


def read_key(path: Path = KEY_FILE) -> bytes | None:
    explicit = os.environ.get("DASHBOARD_WEBAPP_KEY", "")
    try:
        text = explicit or path.read_text().strip()
        key = bytes.fromhex(text)
    except (OSError, ValueError):
        return None
    return key if len(key) == 32 else None


def check_init_data(init_data: str, key: bytes, owner_id: int, max_age: int, now: float | None = None) -> dict:
    """The Telegram user in `init_data` if it is signed for this bot, recent and the owner's; else Denied."""
    if not init_data or not key or not owner_id:
        raise Denied("missing")
    if len(init_data) > MAX_INIT_DATA:
        raise Denied("oversized")
    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise Denied("duplicate field")
    fields = dict(pairs)
    received = fields.pop("hash", None)
    if not received:
        raise Denied("unsigned")
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    expected = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        raise Denied("bad signature")
    try:
        signed_at = int(fields.get("auth_date", "0"))
        user = json.loads(fields.get("user", "{}"))
        user_id = int(user.get("id", 0))
    except (ValueError, TypeError, AttributeError):
        raise Denied("malformed") from None
    now = time.time() if now is None else now
    if not -60 <= now - signed_at <= max_age:
        raise Denied("expired")
    if user_id != int(owner_id):
        raise Denied("not the owner")
    return user
