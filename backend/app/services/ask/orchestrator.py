"""Coordinate one authorized plot session without replaying transcripts or stale measurements."""

import asyncio
from collections import deque
from typing import Any

from agent_ai_ask.core.models import AskResult, Intent
from agent_ai_ask.core.routing import IntentRouter

from app.services import explain
from app.services.ask import telemetry, qwen
from app.services.ask.dialogue import WINDOW, decode, exchange, redact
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
        self.history = deque(maxlen=WINDOW)

    def remember(self, question: str, topic: Intent | None, language: str, answer: dict) -> None:
        intro = IntentRouter.detect_introduction(IntentRouter.clean_question(question))
        if intro:
            self.name = intro[1]
        self.questions.append(question)
        self.history.append(exchange(question, topic, answer, self.name))
        if topic not in (None, Intent.GREETING, Intent.INTRODUCTION, Intent.CONVERSATION):
            self.last_topic = topic
        self.last_language = language
        self.turns += 1

    async def ask(
        self, question: str, language: str | None = None, payload: dict[str, Any] | None = None,
        *, recommendation_id: int | None = None, profile: dict | None = None,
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

        provider = explain.settings.llm_config.strip().lower()
        model_lookup = False
        context = {"name_available": bool(self.name), "recent_turns": list(self.history),
                   "last_plot_topic": self.last_topic}
        reply = recall(question, lang, self.name, self.questions) if not self.history and not qwen.enabled() else None
        if self.history and not qwen.enabled() and topic in (Intent.CONVERSATION, Intent.GREETING):
            detected = IntentRouter.detect_language(question, lang)
            decision = None
            if provider:
                raw = await explain._llm_rephrase(
                    redact(question, self.name), detected, "", conversation=True, context=context,
                )
                decision = decode(raw, self.name, lang, provider)
                if raw and decision is None:
                    telemetry.reject("dialogue_validation")
            if isinstance(decision, tuple):
                topic, lang = decision
                model_lookup = True
            elif decision:
                reply = decision
            else:
                # Keep offline recall available without a second ungrounded model call.
                reply = recall(question, lang, self.name, self.questions)
                if reply is None:
                    texts = explain._GREETING if topic == Intent.GREETING else explain._HELP
                    reply = {**texts, "language": detected, "answer": texts[detected], "note": "Conversation"}
                reply["source"] = "fallback" if provider else "template"
        if reply is None:
            drafting = bool(self.history) and topic == Intent.IRRIGATION
            reply = await explain.ask_qatra(
                redact(question, self.name) if drafting else question,
                last_payload=payload or {}, language=lang, intent=topic,
                context=context if drafting else None,
                profile={**(profile or {}), "recommendation_id": recommendation_id},
            )
        # Persist attribution with the reply. A model may select a lookup even
        # when the final wording comes entirely from the local renderer.
        if model_lookup or reply["source"] != "template":
            models = {"gemini": explain.settings.gemini_model.removeprefix("models/"),
                      "grok": explain.settings.grok_model, "local": explain.settings.ollama_model}
            if provider in models:
                reply["provider"] = provider
                reply["model"] = models[provider]
        reply["model_lookup"] = model_lookup
        if topic not in (Intent.INTRODUCTION, Intent.GREETING, Intent.CONVERSATION):
            available = bool(payload) and (
                topic in (Intent.SATELLITE, Intent.MISSING) or bool(payload.keys() - {"satellite_analysis"})
            )
            reply["evidence"] = "stored" if available else "unavailable"
        self.remember(original, topic, reply["language"], reply)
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
