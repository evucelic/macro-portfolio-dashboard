"""The public demo: only listed market data leaves the bot, the account is invented, and nothing can be changed."""
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import os
import sqlite3
import threading

import numpy as np
import pandas as pd
import pytest

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.portfolio import instruments
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.web import demo, server, watch
from tests.accounts import STATEMENT

NOW = datetime(2026, 11, 18, 7, tzinfo=timezone.utc)
DAYS = pd.bdate_range("2024-06-03", "2026-11-17")


@pytest.fixture(autouse=True)
def restore_instruments():
    yield
    instruments.set_current(None)


@pytest.fixture
def real(tmp_path):
    """The bot's store: the owner's account beside the market data."""
    store = PortfolioStore(tmp_path / "bot" / "portfolio.sqlite3")

    def cache(key, start, end, **meta):
        closes = {d.strftime("%Y-%m-%d"): float(v) for d, v in zip(DAYS, np.linspace(start, end, len(DAYS)))}
        store.save_quote(key, {"retrieved_at": NOW.isoformat(), "last_attempt": NOW.isoformat(), **meta, "closes": closes})
    for symbol, price in (("VUAA", 100), ("VWCG", 40), ("AVWS", 20)):
        cache(symbol + ":daily", price, price * 1.3)
        store.save_quote(symbol, {"symbol": symbol, "price": price * 1.3, "retrieved_at": NOW.isoformat(), "last_attempt": NOW.isoformat()})
    cache("EURUSD:ecb", 1.05, 1.15)
    cache("EURUSD:fx", 1.05, 1.15)
    cache(watch.key("^GSPC"), 5000, 6800, currency="USD")
    cache("SECRET:daily", 1, 2)
    cache(watch.key("SECRET.DE"), 1, 2, currency="EUR")
    store.save_statement(STATEMENT, NOW)
    store.set_targets({"VUAA": 70, "SECRET.DE": 30})
    return store


@pytest.fixture
def running(real, tmp_path, monkeypatch):
    """The demo over an export of `real`, in folders of its own."""
    folder = tmp_path / "export"
    assert demo.export(real, folder)
    scratch = tmp_path / "scratch"
    monkeypatch.setattr(config, "DATA_DIR", scratch)
    monkeypatch.setattr(demo, "FILES", ())
    monkeypatch.setattr(demo.headlines, "DB", scratch / "headlines.sqlite3")
    site = demo.Demo(folder)
    assert site.reload()
    return site


def test_the_export_holds_listed_market_data_and_nothing_of_the_account(real, tmp_path):
    folder = tmp_path / "export"
    assert demo.export(real, folder)
    assert {p.name for p in folder.iterdir()} <= {demo.QUOTES, "headlines.sqlite3", *(p.name for p in demo.FILES)}
    text = (folder / demo.QUOTES).read_text()
    assert set(json.loads(text)) <= set(demo._keys()) and "VUAA:daily" in text and "SECRET" not in text


def test_the_export_is_refreshed_hourly(real, tmp_path):
    folder = tmp_path / "export"
    assert demo.export(real, folder)
    written = (folder / demo.QUOTES).stat().st_mtime
    assert not demo.export(real, folder, written + 60)
    assert demo.export(real, folder, written + demo.EXPORT_EVERY)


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


def test_the_demo_shows_the_invented_account_not_the_owners(running, real):
    home = running.get("home", {})
    assert home["portfolio"]["total"] == pytest.approx(running._api._store().nav()[-1][2], rel=.02)
    assert {t["trade_id"] for t in running._api._store().trades()}.isdisjoint(t["trade_id"] for t in real.trades())


def test_the_main_views_are_ready_before_the_first_visitor(running, monkeypatch):
    monkeypatch.setattr(running._api, "get", None)
    assert all(running.get(*view) for view in demo.VIEWS)


def test_a_newer_export_replaces_the_account_and_its_replies(running):
    before = running.get("home", {})
    assert running.get("home", {}) is before and not running.reload()
    os.utime(running._public / demo.QUOTES, (2e9, 2e9))
    assert running.reload() and running.get("home", {}) is not before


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


def test_headlines_are_copied_whole(tmp_path, monkeypatch):
    source = tmp_path / "headlines.sqlite3"
    monkeypatch.setattr(demo.headlines, "DB", source)
    demo.headlines.connect().close()
    demo._copy_headlines(tmp_path / "copy")
    assert sqlite3.connect(tmp_path / "copy").execute("SELECT count(*) FROM items").fetchone() == (0,)


def test_every_market_data_file_reaches_the_demo():
    """A new one goes into demo.FILES, or the demo shows no data for it."""
    assert set(demo.FILES) == {path for name, path in vars(config).items() if name.endswith("_CSV")}
