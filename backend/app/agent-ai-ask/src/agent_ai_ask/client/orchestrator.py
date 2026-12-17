"""Orchestrator coordinating the complete ask flow for agent-ai-ask."""

from __future__ import annotations

from urllib.parse import quote

import httpx

from ..core.memory import ConversationChain
from ..core.messages import GREETING, INTRODUCTION
from ..core.models import AskResult, Intent
from ..core.routing import IntentRouter
from .execution import ParallelExecutor, ReflectionHandler, ask_qatra_async


class Orchestrator:
    """Orchestrator-Worker Pattern: Coordinates the complete ask flow."""

    def __init__(
        self,
        api_url: str,
        token: str,
        plot_id: str,
        language: str | None = None,
        max_retries: int = 3,
        max_concurrency: int = 5,
    ):
        self.api_url = api_url
        self.token = token
        self.plot_id = plot_id
        self.default_language = language
        self.router = IntentRouter()
        self.chain = ConversationChain()
        self.parallel = ParallelExecutor(max_concurrency)
        # The backend already retries transient provider failures. A valid
        # fallback must not generate another round of model requests.
        self.reflection = ReflectionHandler(max_retries, retry_fallback=False)
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=30.0)
        return self

    async def __aexit__(self, *args):
        if self._client:
            await self._client.aclose()
            self._client = None

    async def ask(self, question: str, language: str | None = None) -> AskResult:
        intent = self.router.classify(question)
        requested = language or self.default_language
        lang = self.router.detect_language(question, requested) if requested else None

        if intent == Intent.INTRODUCTION:
            intro = self.router.detect_introduction(question)
            if intro:
                detected_lang, name = intro
                lang = lang or detected_lang
                response = {key: text.format(name=name) for key, text in INTRODUCTION.items()}
                return AskResult(
                    answer=response[lang],
                    language=lang,
                    source="template",
                    note="Local introduction",
                )

        if intent == Intent.GREETING:
            greeting_lang = self.router.detect_greeting(question)
            lang = lang or greeting_lang or "en"
            response = GREETING
            return AskResult(
                answer=response[lang],
                language=lang,
                source="template",
                note="Local greeting",
            )

        # The server resolves follow-ups. Never resend earlier answers as evidence.
        async def do_ask():
            return await ask_qatra_async(
                self.api_url,
                self.token,
                self.plot_id,
                question,
                lang,
                self._client,
            )

        result = await self.reflection.execute_with_reflection(do_ask)
        self.chain.add_turn(question, result)
        self.chain.context.language = result.language
        return result

    async def ask_batch(self, questions: list[str], language: str | None = None) -> list[AskResult]:
        lang = language or self.default_language
        batch = [(self.api_url, self.token, self.plot_id, q, lang) for q in questions]
        client = self._client
        if client is None:
            async with httpx.AsyncClient(timeout=30.0) as temp_client:
                results = await self.parallel.execute_batch(batch, temp_client)
        else:
            results = await self.parallel.execute_batch(batch, client)

        processed: list[AskResult] = []
        for q, r in zip(questions, results):
            if isinstance(r, BaseException):
                processed.append(AskResult(
                    answer="Request failed.",
                    language=lang or "en",
                    source="error",
                    note=type(r).__name__,
                ))
            else:
                self.chain.add_turn(q, r)
                processed.append(r)
        return processed

    async def clear_context(self) -> None:
        """Reset the authenticated server session and the local transcript."""
        url = f"{self.api_url.rstrip('/')}/api/v1/plots/{quote(self.plot_id, safe='')}/ask/clear"
        headers = {"Authorization": f"Bearer {self.token}"}
        if self._client is None:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(url, headers=headers)
        else:
            response = await self._client.post(url, headers=headers)
        response.raise_for_status()
        self.chain.clear()
