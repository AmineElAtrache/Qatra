from urllib.parse import parse_qs, urlparse
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.domain.models import Farmer
from app.main import app
from app.api.v1 import telegram


def test_unconfigured_webhook_never_accepts_an_update(monkeypatch):
    monkeypatch.setattr(telegram.settings, "telegram_webhook_secret", "")
    with TestClient(app) as client:
        assert client.post("/api/v1/telegram/webhook", json={}).status_code == 403


def test_polling_only_processes_private_link_commands(monkeypatch):
    import asyncio
    from app.workers import telegram as poller

    handler = AsyncMock()
    monkeypatch.setattr(poller, "handle_update", handler)
    msg = {"chat": {"id": 10, "type": "private"}, "from": {"id": 10}, "text": "/start abc"}
    for change in [{"text": "hello"}, {"from": {"id": 11}}, {"chat": {"type": "group", "id": 10}}]:
        asyncio.run(poller.process_update({"message": {**msg, **change}}))
    handler.assert_not_awaited()
    asyncio.run(poller.process_update({"message": msg}))
    handler.assert_awaited_once()


def test_telegram_webhook_uses_unified_ask_handler(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)

    def override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    calls = []

    async def fake_ask_qatra(question, payload=None, language=None):
        calls.append((question, payload, language))
        return {"answer": "Stored-state response"}

    monkeypatch.setattr(telegram.settings, "telegram_webhook_secret", "test-secret")
    monkeypatch.setattr(telegram, "ask_qatra", fake_ask_qatra)
    try:
        with TestClient(app, headers={"X-Telegram-Bot-Api-Secret-Token": "test-secret"}) as client:
            response = client.post(
                "/api/v1/telegram/webhook",
                json={
                    "message": {
                        "text": "How much water?",
                        "chat": {"id": 123, "type": "private"},
                        "from": {"id": 123, "language_code": "fr"},
                    }
                },
            )
        assert response.status_code == 200
        assert calls == [("How much water?", None, "fr")]
        assert response.json()["answer"] == {"answer": "Stored-state response"}
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_farmer_can_link_telegram_and_enable_personal_notifications(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as db:
        farmer = Farmer(
            email="farmer@example.test",
            password_hash="unused",
            role="farmer",
        )
        db.add(farmer)
        other = Farmer(
            email="other@example.test",
            password_hash="unused",
            role="farmer",
        )
        db.add(other)
        db.commit()
        db.refresh(farmer)
        db.refresh(other)
        farmer_id, other_id = farmer.id, other.id

    def override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    send = AsyncMock(return_value={"delivered": True})
    monkeypatch.setattr(telegram.settings, "telegram_bot_token", "test-token")
    monkeypatch.setattr(telegram.settings, "telegram_bot_username", "Qatra_Eniad_bot")
    monkeypatch.setattr(telegram.settings, "telegram_webhook_secret", "test-secret")
    monkeypatch.setattr(telegram, "_telegram_send", send)
    token = create_access_token(str(farmer_id))

    with TestClient(app, headers={"X-Telegram-Bot-Api-Secret-Token": "test-secret"}) as client:
        status = client.get(
            "/api/v1/telegram/link",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status.status_code == 200
        assert status.json() == {"connected": False, "notifications_enabled": False}

        created = client.post(
            "/api/v1/telegram/link",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert created.status_code == 200
        url = urlparse(created.json()["url"])
        link_token = parse_qs(url.query)["start"][0]

        linked = client.post(
            "/api/v1/telegram/webhook",
            json={
                "message": {
                    "text": f"/start {link_token}",
                    "chat": {"id": 12345, "type": "private"},
                    "from": {"id": 12345, "language_code": "en"},
                }
            },
        )
        assert linked.status_code == 200
        assert linked.json() == {"ok": True}

        status = client.get(
            "/api/v1/telegram/link",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status.json() == {"connected": True, "notifications_enabled": True}
        send.assert_awaited_once()
        assert send.await_args.args[0] == "12345"

        replay = client.post(
            "/api/v1/telegram/webhook",
            json={
                "message": {
                    "text": f"/start {link_token}",
                    "chat": {"id": 12345, "type": "private"},
                    "from": {"id": 12345},
                }
            },
        )
        assert replay.status_code == 200
        assert send.await_count == 2
        assert "invalid or expired" in send.await_args.args[1]

        other_token = create_access_token(str(other_id))
        other_link = client.post(
            "/api/v1/telegram/link",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        other_start_token = parse_qs(urlparse(other_link.json()["url"]).query)["start"][0]
        conflict = client.post(
            "/api/v1/telegram/webhook",
            json={
                "message": {
                    "text": f"/start {other_start_token}",
                    "chat": {"id": 12345, "type": "private"},
                    "from": {"id": 12345},
                }
            },
        )
        assert conflict.status_code == 200
        assert send.await_count == 3
        assert "already linked" in send.await_args.args[1]

        other_status = client.get(
            "/api/v1/telegram/link",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert other_status.json() == {"connected": False, "notifications_enabled": False}

        disconnected = client.delete(
            "/api/v1/telegram/link",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert disconnected.json() == {"connected": False, "notifications_enabled": False}
        status = client.get(
            "/api/v1/telegram/link",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status.json() == {"connected": False, "notifications_enabled": False}

    app.dependency_overrides.clear()
    engine.dispose()


def test_advisors_cannot_create_telegram_links(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as db:
        advisor = Farmer(
            email="advisor@example.test",
            password_hash="unused",
            role="advisor",
        )
        db.add(advisor)
        db.commit()
        db.refresh(advisor)
        advisor_id = advisor.id

    def override_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(telegram.settings, "telegram_bot_token", "test-token")
    token = create_access_token(str(advisor_id))
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/telegram/link",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 403
    app.dependency_overrides.clear()
    engine.dispose()
