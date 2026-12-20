"""Tests for telegram_bot/transport.py: the wire, and what it does when the wire is down."""

import pytest
import requests

from macro_portfolio_dashboard.telegram_bot import transport


@pytest.fixture(autouse=True)
def credentials(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:test-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.setattr(transport.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(transport, "_last_delivery_at", 0)


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {"ok": True}

    def json(self):
        return self._body


@pytest.fixture
def posted(monkeypatch):
    calls = []
    monkeypatch.setattr(transport.requests, "post", lambda url, json=None, timeout=None: calls.append((url, json)) or _Resp())
    return calls


def test_send_posts_html_to_the_configured_chat(posted):
    assert transport.send("<b>hi</b>", {"inline_keyboard": []}) is True
    (url, payload), = posted
    assert url.endswith("/bot123456:test-token/sendMessage")
    assert payload["chat_id"] == "12345" and payload["parse_mode"] == "HTML" and payload["text"] == "<b>hi</b>"
    assert payload["disable_notification"] is False and payload["reply_markup"] == {"inline_keyboard": []}


def test_start_and_stop_notices_are_silent(posted):
    transport.notify_started()
    transport.notify_stopped()
    assert [(p["text"], p["disable_notification"]) for _, p in posted] == [("🟢 Runner started", True), ("🔴 Runner stopped", True)]


def test_a_request_error_is_logged_and_reported_as_undelivered(monkeypatch, caplog):
    def boom(*args, **kwargs):
        raise requests.exceptions.ConnectionError("down")
    monkeypatch.setattr(transport.requests, "post", boom)
    assert transport.send("x") is False
    assert "sendMessage failed" in caplog.text


def test_a_rejected_message_is_undelivered(monkeypatch):
    monkeypatch.setattr(transport.requests, "post", lambda *a, **k: _Resp(400, {"ok": False, "description": "Bad Request"}))
    assert transport.send("x") is False


def test_a_short_rate_limit_is_waited_out_once(monkeypatch):
    replies = [_Resp(429, {"ok": False, "parameters": {"retry_after": 3}}), _Resp()]
    monkeypatch.setattr(transport.requests, "post", lambda *a, **k: replies.pop(0))
    assert transport.send("x") is True and replies == []


def test_a_long_rate_limit_leaves_the_message_for_later(monkeypatch):
    monkeypatch.setattr(transport.requests, "post", lambda *a, **k: _Resp(429, {"ok": False, "parameters": {"retry_after": 600}}))
    assert transport.send("x") is False


def test_quoted_error_text_never_carries_the_token(posted):
    transport.send("failed calling https://api.telegram.org/bot123456:test-token/getMe")
    assert "test-token" not in posted[0][1]["text"]
