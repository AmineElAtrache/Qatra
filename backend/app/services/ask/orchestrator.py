"""Coordinate one authorized plot session without replaying transcripts or stale measurements."""

import asyncio
from collections import OrderedDict
from time import monotonic
from typing import Any

from agent_ai_ask.core.models import AskResult, Intent
from agent_ai_ask.core.routing import IntentRouter

from app.services import explain

_FOLLOW_UP = {"why", "tell me more", "explain", "pourquoi", "explique", "explique-moi",
              "لماذا", "علاش", "3lach", "3lash"}
_MAX_SESSIONS = 512
_TTL_SECONDS = 1800


class AskOrchestrator:
    """Remember only the previous topic and language. Each call needs fresh plot evidence."""

    def __init__(self, plot_id: str, farmer_id: int, language: str | None = None, max_concurrency: int = 5):
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be positive")
        self.plot_id = plot_id
        self.farmer_id = farmer_id
        self.default_language = language
        self.max_concurrency = max_concurrency
        self.clear_context()

    def clear_context(self) -> None:
        self.last_topic: Intent | None = None
        self.last_language: str | None = None
        self.turns = 0
        self.last_used = monotonic()

    async def ask(
        self, question: str, language: str | None = None, payload: dict[str, Any] | None = None,
        *, recommendation_id: int | None = None,
    ) -> AskResult:
        question = IntentRouter.clean_question(question)
        if not question:
            raise ValueError("Empty question")
        topic = IntentRouter.classify(question)
        lang = language or self.default_language
        if self.last_topic and question.casefold().strip(" !?.،,؟") in _FOLLOW_UP:
            topic = self.last_topic
        if question.casefold().strip(" !?.،,؟") in {"ndvi", "ndmi", "ndwi"}:
            lang = lang or self.last_language

        # An empty mapping prevents cross-plot fallback to the offline snapshot.
        reply = await explain.ask_qatra(question, last_payload=payload or {}, language=lang, intent=topic)
        self.last_topic = topic if topic not in (Intent.GREETING, Intent.INTRODUCTION) else None
        self.last_language = reply["language"]
        self.turns += 1
        self.last_used = monotonic()
        return AskResult(
            answer=reply["answer"], language=reply["language"], source=reply["source"],
            note=reply["note"], from_recommendation_id=recommendation_id, raw_response=reply,
        )

    async def ask_batch(
        self, questions: list[str], language: str | None = None, payload: dict[str, Any] | None = None,
    ) -> list[AskResult]:
        """Independent batch items must not race to change the interactive context."""
        limit = asyncio.Semaphore(self.max_concurrency)

        async def one(question: str) -> AskResult:
            async with limit:
                session = AskOrchestrator(self.plot_id, self.farmer_id, self.default_language)
                try:
                    return await session.ask(question, language, payload)
                except Exception:
                    return AskResult("Request failed.", language or "en", "error", "Batch item failed")

        return await asyncio.gather(*(one(question) for question in questions))

    def get_context_summary(self) -> dict[str, Any]:
        return {"plot_id": self.plot_id, "farmer_id": self.farmer_id,
                "language": self.last_language, "turns_count": self.turns}


_sessions: OrderedDict[tuple[int, str], AskOrchestrator] = OrderedDict()


def get_or_create_orchestrator(farmer_id: int, plot_id: str) -> AskOrchestrator:
    key = farmer_id, plot_id
    session = _sessions.pop(key, None)
    if session is None or monotonic() - session.last_used >= _TTL_SECONDS:
        session = AskOrchestrator(plot_id, farmer_id)
    _sessions[key] = session
    if len(_sessions) > _MAX_SESSIONS:
        _sessions.popitem(last=False)
    return session


def clear_orchestrator(farmer_id: int, plot_id: str) -> None:
    session = _sessions.pop((farmer_id, plot_id), None)
    if session:
        session.clear_context()
