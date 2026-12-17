"""Coordinate one authorized plot session without replaying transcripts or stale measurements."""

import asyncio
from typing import Any

from agent_ai_ask.core.models import AskResult, Intent
from agent_ai_ask.core.routing import IntentRouter

from app.services import explain
from app.services.ask.memory import recall

_FOLLOW_UP = {"why", "tell me more", "explain", "pourquoi", "explique", "explique-moi",
              "لماذا", "علاش", "3lach", "3lash"}


class AskOrchestrator:
    """Remember user messages separately from evidence. Each call needs fresh plot evidence."""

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
        self.name: str | None = None
        self.questions: list[str] = []

    def remember(self, question: str, topic: Intent | None, language: str) -> None:
        intro = IntentRouter.detect_introduction(IntentRouter.clean_question(question))
        if intro:
            self.name = intro[1]
        self.questions.append(question)
        if topic not in (None, Intent.GREETING, Intent.INTRODUCTION, Intent.CONVERSATION):
            self.last_topic = topic
        self.last_language = language
        self.turns += 1

    async def ask(
        self, question: str, language: str | None = None, payload: dict[str, Any] | None = None,
        *, recommendation_id: int | None = None,
    ) -> AskResult:
        original = question.strip()
        question = IntentRouter.clean_question(original)
        if not question:
            raise ValueError("Empty question")
        topic = IntentRouter.classify(question)
        lang = language or self.default_language
        if self.last_topic and question.casefold().strip(" !?.،,؟") in _FOLLOW_UP:
            topic = self.last_topic
        if question.casefold().strip(" !?.،,؟") in {"ndvi", "ndmi", "ndwi"}:
            lang = lang or self.last_language

        reply = recall(question, lang, self.name, self.questions)
        if reply is None:
            # Do not forward names, history or old measurements to the model.
            reply = await explain.ask_qatra(question, last_payload=payload or {}, language=lang, intent=topic)
            if self.name and topic in (Intent.GREETING, Intent.CONVERSATION):
                for code in ("en", "fr", "darija", "ar"):
                    reply[code] = f"{self.name}، {reply[code]}" if code == "ar" else f"{self.name}, {reply[code]}"
                reply["answer"] = reply[reply["language"]]
        else:
            topic = None
        self.remember(original, topic, reply["language"])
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
