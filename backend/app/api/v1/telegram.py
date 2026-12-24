"""Interface seat — Telegram webhook (free alternative to WhatsApp Cloud API)."""

import hashlib
import re
import secrets
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_farmer
from app.core.config import settings
from app.core.database import get_db
from app.domain.models import Farmer, TelegramLinkToken
from app.services.explain import ask_qatra
from app.services.notification import _telegram_send

router = APIRouter()
LINK_TOKEN_TTL_SECONDS = 600


def _is_farmer(user: Farmer) -> None:
    if user.role != "farmer":
        raise HTTPException(status_code=403, detail="Farmer role required")


@router.get("/link")
def telegram_link_status(user: Farmer = Depends(get_current_farmer)) -> dict:
    _is_farmer(user)
    connected = bool(user.telegram_chat_id)
    return {
        "connected": connected,
        "notifications_enabled": connected and user.notify_opt_in,
    }


@router.post("/link")
def create_telegram_link(
    db: Session = Depends(get_db),
    user: Farmer = Depends(get_current_farmer),
) -> dict:
    _is_farmer(user)
    username = settings.telegram_bot_username.lstrip("@")
    if (
        not settings.telegram_bot_token
        or not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username)
    ):
        raise HTTPException(status_code=503, detail="Telegram linking is not configured")

    token = secrets.token_urlsafe(32)
    db.query(TelegramLinkToken).filter(
        TelegramLinkToken.expires_at <= int(time.time())
    ).delete()
    db.query(TelegramLinkToken).filter_by(farmer_id=user.id).delete()
    db.add(
        TelegramLinkToken(
            farmer_id=user.id,
            token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
            expires_at=int(time.time()) + LINK_TOKEN_TTL_SECONDS,
        )
    )
    db.commit()
    return {
        "url": f"https://t.me/{username}?start={token}",
        "expires_in_seconds": LINK_TOKEN_TTL_SECONDS,
    }


@router.delete("/link")
def unlink_telegram(
    db: Session = Depends(get_db),
    user: Farmer = Depends(get_current_farmer),
) -> dict:
    _is_farmer(user)
    user.telegram_chat_id = None
    user.notify_opt_in = False
    db.query(TelegramLinkToken).filter_by(farmer_id=user.id).delete()
    db.commit()
    return {"connected": False, "notifications_enabled": False}


def _complete_link(db: Session, token: str, chat_id: int) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", token):
        return "This Qatra link is invalid or expired. Create a new link from your farmer dashboard."
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    link = (
        db.query(TelegramLinkToken)
        .filter_by(token_hash=token_hash)
        .with_for_update()
        .first()
    )
    if link is None:
        return "This Qatra link is invalid or expired. Create a new link from your farmer dashboard."
    if link.expires_at <= int(time.time()):
        db.delete(link)
        db.commit()
        return "This Qatra link is invalid or expired. Create a new link from your farmer dashboard."

    user = db.get(Farmer, link.farmer_id)
    if user is None or user.role != "farmer":
        db.delete(link)
        db.commit()
        return "This account cannot be linked to Telegram."

    existing = db.query(Farmer).filter_by(telegram_chat_id=str(chat_id)).first()
    if existing is not None and existing.id != user.id:
        return "This Telegram account is already linked to another Qatra account."

    user.telegram_chat_id = str(chat_id)
    user.notify_opt_in = True
    db.delete(link)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return "This Telegram account is already linked to another Qatra account."
    return "Telegram is connected to your Qatra account. Recommendation notifications are enabled."


@router.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict:
    if not settings.telegram_webhook_secret or x_telegram_bot_api_secret_token != settings.telegram_webhook_secret:
        raise HTTPException(status_code=403, detail="Bad secret")
    body = await request.json()
    return await handle_update(body, db)


async def handle_update(body: dict, db: Session) -> dict:
    message = (body.get("message") or {})
    text = message.get("text") or ""
    chat = (message.get("chat") or {})
    telegram_user = message.get("from") or {}
    chat_id = chat.get("id")
    language = telegram_user.get("language_code") if isinstance(telegram_user, dict) else None
    start_parts = text.split(maxsplit=1)
    if start_parts and start_parts[0].split("@", maxsplit=1)[0] == "/start":
        link_token = start_parts[1].strip() if len(start_parts) == 2 else ""
        sender_id = telegram_user.get("id") if isinstance(telegram_user, dict) else None
        if not isinstance(chat_id, int):
            return {"ok": True}
        if (
            chat.get("type") != "private"
            or sender_id != chat_id
        ):
            reply = "Open Qatra's private bot chat and use your personal linking link."
        elif not link_token:
            reply = "To connect Telegram, create a link from your signed-in Qatra farmer dashboard."
        else:
            reply = _complete_link(db, link_token, chat_id)
        await _telegram_send(str(chat_id), reply)
        return {"ok": True}
    # Never answer from the shared offline snapshot in a deployed bot.
    if settings.production:
        return {"ok": True}
    answer = await ask_qatra(text, language=language)
    return {"ok": True, "answer": answer}
