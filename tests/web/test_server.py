"""Only the owner's freshly signed Mini App launch reads or writes; everything else gets a fixed file set under the secret prefix."""

import hashlib
import hmac
import json
import os
import threading
from http.client import HTTPConnection
from urllib.parse import urlencode

import pytest

from macro_portfolio_dashboard.web import auth, server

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


PREFIX = "/k3y"


class FakeApi:
    def get(self, name, params):
        return {"view": name, "params": params} if name == "series" else None

    def post(self, name, body):
        if name != "calc/sell":
            return None
        if body.get("need", 0) <= 0:
            raise ValueError("need must be positive")
        return {"ok": body["need"]}


@pytest.fixture
def site(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<!doctype html><title>Readings</title>")
    (tmp_path / "secret.py").write_text("x")
    httpd = server._Server(("127.0.0.1", 0), server.make_handler(FakeApi(), server.Settings(KEY, OWNER, PREFIX), tmp_path))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    now = int(auth.time.time())

    def call(method, path, body=None, headers=None):
        connection = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
        connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.read(), dict(response.getheaders())
    yield call, now
    httpd.shutdown()


def test_only_the_prefix_serves_and_only_known_files(site):
    call, _ = site
    assert call("GET", "/")[0] == 404 and call("GET", "/api/series")[0] == 404
    assert call("GET", PREFIX)[2]["Location"] == PREFIX + "/"
    status, body, headers = call("GET", PREFIX + "/")
    assert status == 200 and b"Readings" in body and "frame-ancestors" in headers["Content-Security-Policy"]
    assert headers["Server"] == "-"
    assert call("GET", PREFIX + "/static/secret.py")[0] == 404
    assert call("GET", PREFIX + "/static/../index.html")[0] == 404
    assert call("PUT", PREFIX + "/")[0] == 405
    assert call("GET", "/health")[1] == b"ok"


def test_data_needs_the_owners_launch_data(site):
    call, now = site
    assert call("GET", PREFIX + "/api/series?range=1Y")[0] == 401
    assert call("GET", PREFIX + "/api/series", headers={"Authorization": "tma " + signed(user_id=7, signed_at=now)})[0] == 401
    status, body, headers = call("GET", PREFIX + "/api/series?range=1Y", headers={"Authorization": "tma " + signed(signed_at=now)})
    assert status == 200 and json.loads(body)["params"] == {"range": "1Y"} and headers["Cache-Control"] == "no-store"
    old = call("GET", PREFIX + "/api/series", headers={"Authorization": "tma " + signed(signed_at=now - 7 * 3600)})
    assert old[0] == 401 and json.loads(old[1]) == {"error": "expired"}


def test_writes_need_launch_data_under_an_hour_old_and_a_small_json_body(site):
    call, now = site
    url = PREFIX + "/api/calc/sell"
    old = {"Authorization": "tma " + signed(signed_at=now - 2 * 3600), "Content-Type": "application/json"}
    fresh = {"Authorization": "tma " + signed(signed_at=now), "Content-Type": "application/json"}
    assert call("POST", url, {"need": 100}, old)[0] == 401
    assert json.loads(call("POST", url, {"need": 100}, fresh)[1]) == {"ok": 100}
    assert call("POST", url, {"need": 100}, {**fresh, "Content-Type": "text/plain"})[0] == 415
    assert call("POST", url, {"need": -1}, fresh)[0] == 400
    assert call("POST", url, {"pad": "x" * 9000}, fresh)[0] == 413
    assert call("POST", PREFIX + "/api/nope", {"need": 1}, fresh)[0] == 404


def test_repeated_bad_signatures_lock_that_address_out(site):
    call, now = site
    forged = {"Authorization": "tma " + signed(user_id=7, signed_at=now), "X-Forwarded-For": "203.0.113.9"}
    statuses = [call("GET", PREFIX + "/api/series", headers=forged)[0] for _ in range(server.FAILS_ALLOWED + 1)]
    assert statuses[:server.FAILS_ALLOWED] == [401] * server.FAILS_ALLOWED and statuses[-1] == 429
    assert call("GET", PREFIX + "/api/series", headers={"Authorization": "tma " + signed(signed_at=now)})[0] == 200
