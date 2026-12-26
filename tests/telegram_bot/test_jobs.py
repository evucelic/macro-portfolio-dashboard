"""send_digests: what goes out when, with which sound, and what is remembered only once delivered."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from macro_portfolio_dashboard.telegram_bot import jobs

ZAGREB = ZoneInfo("Europe/Zagreb")
CASH = {"basis": "cash", "amount": 350., "chosen": {"orders": [{"symbol": "VUAA", "quantity": 2}], "spent": 335., "fees": 2.9}}


class Api:
    def __init__(self, home):
        self.payload = home

    def forget(self):
        pass

    def home(self, params):
        return self.payload

    def account(self):
        return None


@pytest.fixture
def bot(monkeypatch, tmp_path):
    """A bot with an empty account payload and a transport that records (text, silent)."""
    api, sent = Api({"portfolio": {"total": 16700.}}), []
    monkeypatch.setattr(jobs, "_api", api)
    monkeypatch.setattr(jobs, "_alerts_checked", None)
    monkeypatch.setattr(jobs, "DIGEST_FILE", tmp_path / "digest.json")
    monkeypatch.setattr(jobs, "_daily", lambda local: "the daily")
    monkeypatch.setattr(jobs.transport, "send", lambda text, keyboard=None, silent=False: sent.append((text, silent)) or True)
    return api, sent


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=ZAGREB)


def test_the_daily_follows_every_us_session_once_and_silently(bot):
    _, sent = bot
    for moment in (at(24, 7, 30), at(24, 7, 35), at(25, 7, 30), at(26, 7, 30), at(28, 7, 30)):
        jobs.send_digests(moment)
    # The 24th covers the 23rd and Christmas morning the 24th; the 26th and Monday the 28th follow closed days.
    assert sent == [("the daily", True), ("the daily", True)]


def test_an_undelivered_or_empty_daily_is_tried_again(bot, monkeypatch):
    _, sent = bot
    monkeypatch.setattr(jobs, "_daily", lambda local: None)
    jobs.send_digests(at(24, 7, 30))
    monkeypatch.setattr(jobs, "_daily", lambda local: "the daily")
    send = jobs.transport.send
    monkeypatch.setattr(jobs.transport, "send", lambda *args, **kwargs: False)
    jobs.send_digests(at(24, 7, 35))
    monkeypatch.setattr(jobs.transport, "send", send)
    jobs.send_digests(at(24, 7, 40))
    assert sent == [("the daily", True)]


def test_cash_is_announced_with_a_sound_once_until_it_is_spent(bot):
    api, sent = bot
    api.payload = {"portfolio": {"total": 17050.}, "buy": CASH}
    jobs.send_digests(at(21, 13))
    jobs.send_digests(at(21, 14))
    assert sent == [("<b>Cash €350</b>\nPlan 2 VUAA for €335, fees €2.90", False)]
    api.payload = {"portfolio": None}   # one unreadable account must not make it news again
    jobs.send_digests(at(21, 15))
    api.payload = {"portfolio": {"total": 17050.}, "buy": CASH}
    jobs.send_digests(at(21, 16))
    assert len(sent) == 1
    api.payload = {"portfolio": {"total": 17050.}}
    jobs.send_digests(at(22, 13))
    api.payload = {"portfolio": {"total": 17400.}, "buy": CASH}
    jobs.send_digests(at(23, 13))
    assert len(sent) == 2
