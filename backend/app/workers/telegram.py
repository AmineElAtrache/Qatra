"""Single polling consumer for private account-link requests on IP deployments."""
import asyncio
import logging

import httpx

from app.api.v1.telegram import handle_update
from app.core.config import settings
from app.core.database import SessionLocal

log = logging.getLogger("qatra.telegram")


async def process_update(update: dict) -> None:
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    text = message.get("text") or ""
    if chat.get("type") != "private" or not text.startswith("/start "):
        return
    if not isinstance(chat.get("id"), int) or chat["id"] != (message.get("from") or {}).get("id"):
        return
    with SessionLocal() as db:
        await handle_update(update, db)


async def poll() -> None:
    if not settings.telegram_bot_token or settings.telegram_webhook_secret:
        raise RuntimeError("Configure a bot token and disable webhook mode before polling")
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/getUpdates"
    offset = None
    healthy = False
    async with httpx.AsyncClient(timeout=45) as client:
        while True:
            try:
                body = {"timeout": 30, "allowed_updates": ["message"]}
                if offset is not None:
                    body["offset"] = offset
                response = await client.post(url, json=body)
                response.raise_for_status()
                updates = response.json()["result"]
                if not healthy:
                    log.info("Telegram polling connected")
                    healthy = True
                for update in updates:
                    await process_update(update)
                    offset = update["update_id"] + 1
            except Exception as exc:
                # Neither secrets in request URLs nor messages belong in logs.
                healthy = False
                log.warning("Polling failed (%s), retrying", type(exc).__name__)
                await asyncio.sleep(15)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(poll())

