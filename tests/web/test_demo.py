"""The public demo: plain files over an invented market and account, with nothing missing."""
from datetime import datetime, timedelta, timezone
import json
import subprocess
import sys

import pytest

from macro_portfolio_dashboard import config
from macro_portfolio_dashboard.portfolio.store import PortfolioStore
from macro_portfolio_dashboard.web import demo, invented, watch

BUILD = """
import socket, sys
from pathlib import Path
from macro_portfolio_dashboard import config
config.DATA_DIR = Path(sys.argv[1])
for name, path in list(vars(config).items()):
    if name.endswith("_CSV"):
        setattr(config, name, config.DATA_DIR / path.name)
def refuse(self, address):
    raise AssertionError(f"the demo needs no network: {address}")
socket.socket.connect = refuse
from macro_portfolio_dashboard.web import demo
demo.build(Path(sys.argv[2]))
"""


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    # an interpreter of its own: the collectors take their file paths from config when they are imported
    data, site = tmp_path_factory.mktemp("data"), tmp_path_factory.mktemp("built") / "site"
    done = subprocess.run([sys.executable, "-c", BUILD, str(data), str(site)], cwd=config.ROOT, capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr[-2000:]
    return data, site


def reply(site, request):
    return json.loads((site / "api" / demo.file_name(request)).read_text())


def test_nothing_is_missing(built):
    """A new data source needs an invented counterpart, or the demo shows it as missing."""
    data, site = built
    store = PortfolioStore(data / "portfolio.sqlite3")
    wanted = [*(watch.key(s) for s in watch.wanted(None)), *(watch.fx_key(c) for c in watch.FX), "EURUSD:fx"]
    assert [key for key in wanted if not store.quote(key)] == []
    markets, home = reply(site, "markets"), reply(site, "home")
    assert [r["id"] for r in markets["readings"] if r.get("missing")] == []
    assert not markets.get("issues") and not home.get("issues")
    assert markets["earnings"]["industries"] and not markets["earnings"]["stale"] and markets["news"]
    assert reply(site, "goals") and reply(site, "portfolio?range=MAX")
    charts = [json.loads(f.read_text()) for f in (site / "api").glob("series_*")]
    assert len(charts) > 100 and [c["id"] for c in charts if c.get("missing")] == []
    assert reply(site, "series?id=y:^GSPC&range=1M")["points"]


def test_the_page_skips_telegram(built):
    page = (built[1] / "index.html").read_text()
    assert "<html data-demo " in page and "telegram.org" not in page and (built[1] / "static/app.js").exists()


def test_the_news_says_it_is_an_example(built):
    assert all(item["title"].startswith("Example: ") and not item["url"] for item in reply(built[1], "markets")["news"])


def test_the_invented_accounts_books_balance(built):
    store = PortfolioStore(built[0] / "portfolio.sqlite3")
    held = dict.fromkeys(demo.TARGETS, 0)
    for trade in store.trades():
        held[trade["symbol"]] += int(trade["quantity"])
    assert {s: int(p["quantity"]) for s, p in store.positions().items()} == {s: n for s, n in held.items() if n}
    paid = sum(amount for _, amount in store.deposits())
    spent = sum(float(t["quantity"]) * float(t["price"]) * float(t["fx_rate"]) + float(t["commission"]) for t in store.trades())
    assert float(store.cash()["EUR"]) == pytest.approx(paid - spent, abs=.5) and paid - spent >= 0
    assert store.nav()[0][2] == 0 and store.history_complete()


def test_a_day_once_drawn_never_changes():
    later = invented.through(datetime.now(timezone.utc))
    earlier = later - timedelta(days=40)
    for symbol in ("^GSPC", "VUAA", "SXR8.DE", "^VIX", "^TNX"):
        before, after = invented.closes(symbol, earlier), invented.closes(symbol, later)
        assert len(after) > len(before) and after[: len(before)].equals(before), symbol


def test_it_never_writes_over_the_bots_data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "portfolio.sqlite3").write_text("real")
    with pytest.raises(SystemExit):
        demo.build(tmp_path / "site")
    assert (tmp_path / "portfolio.sqlite3").read_text() == "real"
