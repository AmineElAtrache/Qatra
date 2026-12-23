import asyncio
import json
from unittest.mock import AsyncMock

import httpx

from app.services import notification


def test_demo_account_notification_uses_allowlisted_chat_and_darija(monkeypatch):
    send = AsyncMock(return_value={"channel": "telegram", "delivered": True, "status_code": 200})
    monkeypatch.setattr(notification, "_telegram_send", send)
    monkeypatch.setattr(notification.settings, "notification_channel", "telegram")
    monkeypatch.setattr(notification.settings, "telegram_bot_token", "test-token")
    monkeypatch.setattr(notification.settings, "telegram_chat_id", "demo-chat")
    monkeypatch.setattr(notification.settings, "telegram_demo_account_email", "farmer@example.com")
    monkeypatch.setattr(notification.settings, "telegram_language", "darija")

    result = asyncio.run(
        notification.notify_farmer(
            channel=None,
            telegram_chat_id=None,
            recipient_email="FARMER@example.com",
            text="French message",
            localized_texts={"darija": "Darija message"},
        )
    )

    send.assert_awaited_once_with("demo-chat", "Darija message")
    assert result["delivered"] is True
    assert result["text"] == "Darija message"


def test_demo_chat_is_not_used_for_other_accounts(monkeypatch):
    send = AsyncMock()
    monkeypatch.setattr(notification, "_telegram_send", send)
    monkeypatch.setattr(notification.settings, "notification_channel", "telegram")
    monkeypatch.setattr(notification.settings, "telegram_bot_token", "test-token")
    monkeypatch.setattr(notification.settings, "telegram_chat_id", "demo-chat")
    monkeypatch.setattr(notification.settings, "telegram_demo_account_email", "farmer@example.com")

    result = asyncio.run(
        notification.notify_farmer(
            channel=None,
            telegram_chat_id=None,
            recipient_email="another-farmer@example.com",
            text="Private message",
        )
    )

    send.assert_not_awaited()
    assert result["delivered"] is False
    assert result["error"] == "telegram_chat_id_missing"
    assert notification.delivery_status(result) == "failed"


def test_linked_farmer_uses_personal_chat_even_with_web_default(monkeypatch):
    send = AsyncMock(return_value={"channel": "telegram", "delivered": True})
    monkeypatch.setattr(notification, "_telegram_send", send)
    monkeypatch.setattr(notification.settings, "notification_channel", "web")
    monkeypatch.setattr(notification.settings, "telegram_bot_token", "test-token")

    result = asyncio.run(
        notification.notify_farmer(
            channel=None,
            telegram_chat_id="private-chat",
            recipient_email="another-farmer@example.com",
            text="Recommendation",
        )
    )

    send.assert_awaited_once_with("private-chat", "Recommendation")
    assert result["delivered"] is True


def test_missing_bot_token_is_reported_without_web_fallback(monkeypatch):
    monkeypatch.setattr(notification.settings, "notification_channel", "telegram")
    monkeypatch.setattr(notification.settings, "telegram_bot_token", "")
    monkeypatch.setattr(notification.settings, "telegram_chat_id", "demo-chat")
    monkeypatch.setattr(notification.settings, "telegram_demo_account_email", "farmer@example.com")

    result = asyncio.run(
        notification.notify_farmer(
            channel=None,
            telegram_chat_id=None,
            recipient_email="farmer@example.com",
            text="Recommendation",
        )
    )

    assert result["channel"] == "telegram"
    assert result["error"] == "telegram_bot_token_missing"
    assert notification.delivery_status(result) == "failed"


def test_telegram_sender_uses_bot_api_and_checks_response(monkeypatch):
    seen = []

    def handle(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True, "result": {}})

    transport = httpx.MockTransport(handle)
    async_client = httpx.AsyncClient

    def client_factory(*, timeout):
        return async_client(transport=transport, timeout=timeout)

    monkeypatch.setattr(notification.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(notification.settings, "telegram_bot_token", "test-token")

    result = asyncio.run(notification._telegram_send("demo-chat", "Darija message"))

    assert result == {"channel": "telegram", "delivered": True, "status_code": 200}
    assert seen == [("/bottest-token/sendMessage", {"chat_id": "demo-chat", "text": "Darija message"})]
