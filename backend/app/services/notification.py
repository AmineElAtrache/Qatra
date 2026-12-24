"""Interface seat — web notification or Telegram. No WhatsApp Cloud API for MVP."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)
# HTTPX request logs would include the bot token in Telegram URLs.
logging.getLogger("httpx").setLevel(logging.WARNING)


async def notify_farmer(
    *,
    channel: str | None,
    telegram_chat_id: str | None,
    text: str,
    recipient_email: str | None = None,
    localized_texts: Mapping[str, str] | None = None,
    audio_path: str | None = None,
) -> dict[str, Any]:
    demo_recipient = (
        recipient_email
        and settings.telegram_demo_account_email
        and recipient_email.casefold() == settings.telegram_demo_account_email.casefold()
        and settings.telegram_chat_id
    )
    ch = channel or (
        "telegram"
        if telegram_chat_id or demo_recipient
        else settings.notification_channel
    )
    if ch == "telegram":
        message = (localized_texts or {}).get(settings.telegram_language) or text
        chat_id = telegram_chat_id
        if (
            not chat_id
            and recipient_email
            and settings.telegram_demo_account_email
            and recipient_email.casefold() == settings.telegram_demo_account_email.casefold()
        ):
            chat_id = settings.telegram_chat_id or None
        if not settings.telegram_bot_token:
            return {
                "channel": "telegram",
                "delivered": False,
                "error": "telegram_bot_token_missing",
                "text": message,
            }
        if not chat_id:
            return {
                "channel": "telegram",
                "delivered": False,
                "error": "telegram_chat_id_missing",
                "text": message,
            }
        result = await _telegram_send(chat_id, message)
        return {**result, "text": message}
    # Default: in-app / web — caller stores message; nothing billed.
    return {"channel": "web", "delivered": False, "queued": True, "text": text, "audio": audio_path}


def delivery_status(result: Mapping[str, Any]) -> str:
    if result.get("delivered"):
        return "delivered"
    if result.get("queued"):
        return "queued"
    return "failed"


async def _telegram_send(chat_id: str, text: str) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(url, json={"chat_id": chat_id, "text": text})
    except httpx.TimeoutException:
        logger.warning("Telegram notification timed out")
        return {"channel": "telegram", "delivered": False, "error": "telegram_timeout"}
    except httpx.RequestError:
        logger.warning("Telegram notification failed due to a network error")
        return {"channel": "telegram", "delivered": False, "error": "telegram_network_error"}

    try:
        payload = response.json()
    except ValueError:
        return {
            "channel": "telegram",
            "delivered": False,
            "status_code": response.status_code,
            "error": "telegram_invalid_response",
        }
    if response.is_error or not isinstance(payload, dict) or payload.get("ok") is not True:
        return {
            "channel": "telegram",
            "delivered": False,
            "status_code": response.status_code,
            "error": "telegram_rejected",
        }
    return {"channel": "telegram", "delivered": True, "status_code": response.status_code}
