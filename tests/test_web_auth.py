"""Only the owner's freshly signed Mini App launch data reads the dashboard; the web side holds a derived key only."""
import hashlib
import hmac
import json
import os
from urllib.parse import urlencode

import pytest

from macro_portfolio_dashboard.web import auth

TOKEN = "123456:TEST-not-a-real-token"
KEY = auth.webapp_key(TOKEN)
OWNER = 4242
NOW = 1_800_000_000


def signed(user_id=OWNER, signed_at=NOW, token=TOKEN, extra=None):
    fields = {"auth_date": str(signed_at), "query_id": "AAH", "user": json.dumps({"id": user_id, "first_name": "O"}),
              "signature": "abc", **(extra or {})}
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_the_owners_fresh_launch_data_is_accepted():
    assert auth.check_init_data(signed(), KEY, OWNER, auth.READ_AGE, NOW + 60)["id"] == OWNER


@pytest.mark.parametrize("data, age", [
    (signed(token="999:other-bot"), auth.READ_AGE),
    (signed(user_id=1), auth.READ_AGE),
    (signed(signed_at=NOW - 2 * 3600), auth.WRITE_AGE),
    (signed(signed_at=NOW - 7 * 3600), auth.READ_AGE),
    (signed(signed_at=NOW + 600), auth.READ_AGE),
    (signed().replace("hash=", "hush="), auth.READ_AGE),
    (signed() + "&user=%7B%22id%22%3A4242%7D", auth.READ_AGE),
    (signed().replace("first_name%22%3A+%22O", "first_name%22%3A+%22X"), auth.READ_AGE),
    (signed(extra={"pad": "x" * 5000}), auth.READ_AGE),
    ("", auth.READ_AGE),
])
def test_anything_else_is_denied(data, age):
    with pytest.raises(auth.Denied):
        auth.check_init_data(data, KEY, OWNER, age, NOW)


def test_the_bot_leaves_only_the_derived_key_owner_readable(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHBOARD_WEBAPP_KEY", raising=False)
    path = tmp_path / "web" / "webapp.key"
    auth.write_key(TOKEN, path)
    assert auth.read_key(path) == KEY
    assert TOKEN not in path.read_text()
    if os.name == "posix":   # Windows has no such permission bits
        assert path.stat().st_mode & 0o077 == 0 and path.parent.stat().st_mode & 0o077 == 0
