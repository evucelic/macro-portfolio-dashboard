"""The public demo: the market and the account are invented, it needs nothing from the bot, and nothing can be changed."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
import socket
import subprocess
import sys
import threading

import pandas as pd
import pytest

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.collectors import headlines
from macro_portfolio_dashboard.portfolio import instruments
from macro_portfolio_dashboard.web import demo, invented, server, watch

NOW = datetime.now(timezone.utc)


@pytest.fixture(scope="module")
def running(tmp_path_factory):
    """The demo on its first day, with every collector's file in a folder of its own and no network."""
    folder = tmp_path_factory.mktemp("demo")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(config, "DATA_DIR", folder)
        for name, path in list(vars(config).items()):
            if name.endswith("_CSV"):
                patch.setattr(config, name, folder / path.name)
        patch.setattr(headlines, "DB", folder / "headlines.sqlite3")
        site = demo.Demo()
        assert site.reload(NOW)
        yield site
    instruments.set_current(None)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    connect = socket.socket.connect

    def local(self, address):
        assert address[0] == "127.0.0.1", address
        return connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", local)


def test_a_day_once_drawn_never_changes():
    later = invented.through(NOW)
    earlier = later - timedelta(days=40)
    for symbol in ("^GSPC", "VUAA", "SXR8.DE", "^VIX", "^TNX"):
        before, after = invented.closes(symbol, earlier), invented.closes(symbol, later)
        assert len(after) > len(before) and after[: len(before)].equals(before), symbol


def test_every_series_the_dashboard_reads_is_there(running):
    store = running._api._store()
    wanted = [*(watch.key(s) for s in watch.wanted(None)), *(watch.fx_key(c) for c in watch.FX), "EURUSD:fx"]
    assert [key for key in wanted if not store.quote(key)] == []


FRESH = """
import json, socket, sys
from pathlib import Path
from macro_portfolio_dashboard import config
config.DATA_DIR = Path(sys.argv[1])
for name, path in list(vars(config).items()):
    if name.endswith("_CSV"):
        setattr(config, name, config.DATA_DIR / path.name)
def refuse(self, address):
    raise AssertionError(f"the demo has no network: {address}")
socket.socket.connect = refuse
from macro_portfolio_dashboard.web import demo
site = demo.Demo()
site.reload()
print(json.dumps({name: site.get(name, params) for name, params in demo.VIEWS}))
"""


def test_a_fresh_demo_has_no_gaps(tmp_path):
    """A new data source needs an invented counterpart, or the demo shows it as missing."""
    # an interpreter of its own: the collectors take their file paths from config when they are imported
    done = subprocess.run([sys.executable, "-c", FRESH, str(tmp_path)], cwd=config.ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    views = json.loads(done.stdout.strip().splitlines()[-1])
    markets, home = views["markets"], views["home"]
    assert [r["id"] for r in markets["readings"] if r.get("missing")] == []
    assert not markets.get("issues") and not home.get("issues")
    assert markets["earnings"]["industries"] and not markets["earnings"]["stale"] and markets["news"]


def test_headlines_say_they_are_examples(running):
    items = headlines.between(NOW - timedelta(days=30), NOW + timedelta(minutes=1))
    assert items and all(i["title"].startswith("Example: ") and not i["url"] for i in items)


def test_the_invented_accounts_books_balance(running):
    store = running._api._store()
    held = dict.fromkeys(demo.TARGETS, 0)
    for trade in store.trades():
        held[trade["symbol"]] += int(trade["quantity"])
    assert {s: int(p["quantity"]) for s, p in store.positions().items()} == {s: n for s, n in held.items() if n}
    paid = sum(amount for _, amount in store.deposits())
    spent = sum(float(t["quantity"]) * float(t["price"]) * float(t["fx_rate"]) + float(t["commission"]) for t in store.trades())
    assert float(store.cash()["EUR"]) == pytest.approx(paid - spent, abs=.5) and paid - spent >= 0
    assert store.nav()[0][2] == 0 and store.history_complete()


def test_the_main_views_are_ready_before_the_first_visitor(running, monkeypatch):
    monkeypatch.setattr(running._api, "get", None)
    assert all(running.get(*view) for view in demo.VIEWS)


def test_the_next_day_replaces_the_account_and_its_replies(running):
    before = running.get("home", {})
    assert running.get("home", {}) is before and not running.reload(NOW)
    assert running.reload(NOW - timedelta(days=7)) and running.get("home", {}) is not before
    assert running.reload(NOW)


@pytest.fixture
def call(running):
    httpd = server._Server(("127.0.0.1", 0), server.make_handler(running, server.Settings(b"", 0, public=True)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def request(method, path, body=None):
        connection = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=20)
        connection.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read()
    yield request
    httpd.shutdown()


def test_anyone_reads_every_view_and_the_page_skips_telegram(call):
    status, page = call("GET", "/")
    assert status == 200 and b"<html data-demo " in page and b"telegram.org" not in page
    for path in ("home", "markets", "portfolio", "goals", "series?id=h:VUAA&range=1Y"):
        assert call("GET", "/api/" + path)[0] == 200, path


def test_the_calculators_answer_but_nothing_is_saved(call, running):
    store = running._api._store()
    goals, targets = store.goals(), store.targets()
    assert call("POST", "/api/calc/buy", {"amount": 1000})[0] == 200
    assert call("POST", "/api/calc/sell", {"need": 500})[0] == 200
    for path, body in (("goals/save", {"name": "x", "amount": 1}), ("goals/delete", {"name": "Trip"}), ("targets/save", {"weights": {"VUAA": 100}})):
        assert call("POST", "/api/" + path, body) == (400, b'{"error":"Nothing is saved in the demo"}')
    assert store.goals() == goals and store.targets() == targets


def test_the_owners_dashboard_stays_closed_by_default():
    assert server.Settings(b"k", 1).public is False
