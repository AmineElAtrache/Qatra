"""HTTP execution, parallelization, and reflection patterns for agent-ai-ask."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote

import httpx

from ..core.models import AskResult

logger = logging.getLogger(__name__)


async def ask_qatra_async(
    api_url: str,
    token: str,
    plot_id: str,
    question: str,
    language: str | None,
    client: httpx.AsyncClient | None = None,
    *,
    use_context: bool = True,
) -> AskResult:
    """Ask the existing backend about an owned plot and return its response."""
    url = f"{api_url.rstrip('/')}/api/v1/plots/{quote(plot_id, safe='')}/ask"
    body: dict[str, str | bool] = {"question": question}
    if not use_context:
        body["use_context"] = False
    if language:
        body["language"] = language

    headers = {"Authorization": f"Bearer {token}"}
    if client is None:
        async with httpx.AsyncClient(timeout=30.0) as new_client:
            response = await new_client.post(url, headers=headers, json=body)
    else:
        response = await client.post(url, headers=headers, json=body)

    response.raise_for_status()
    result = response.json()

    if not isinstance(result, dict):
        raise ValueError("Ask Qatra API returned an invalid response")
    answer = result.get("answer")
    if not isinstance(answer, dict) or not isinstance(answer.get("answer"), str):
        raise ValueError("Ask Qatra API response does not contain an answer")

    return AskResult(
        answer=answer["answer"],
        language=answer.get("language", language or "en"),
        source=answer.get("source", "unknown"),
        note=answer.get("note", ""),
        from_recommendation_id=result.get("from_recommendation_id"),
        raw_response=result,
    )


def ask_qatra(
    api_url: str,
    token: str,
    plot_id: str,
    question: str,
    language: str | None = None,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Synchronous wrapper for backward compatibility."""
    url = f"{api_url.rstrip('/')}/api/v1/plots/{quote(plot_id, safe='')}/ask"
    body: dict[str, str] = {"question": question}
    if language:
        body["language"] = language

    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, headers={"Authorization": f"Bearer {token}"}, json=body)
        response.raise_for_status()
        result = response.json()

    if not isinstance(result, dict):
        raise ValueError("Ask Qatra API returned an invalid response")
    answer = result.get("answer")
    if not isinstance(answer, dict) or not isinstance(answer.get("answer"), str):
        raise ValueError("Ask Qatra API response does not contain an answer")
    return result


class ParallelExecutor:
    """Parallelization: Executes multiple questions across plots concurrently."""

    def __init__(self, max_concurrency: int = 5):
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be positive")
        self.max_concurrency = max_concurrency
        self.semaphore = asyncio.Semaphore(max_concurrency)

    async def execute_batch(
        self,
        questions: list[tuple[str, str, str, str, str | None]],
        client: httpx.AsyncClient | None = None,
    ) -> list[AskResult | BaseException]:
        async def ask_one(api_url: str, token: str, plot_id: str, question: str, language: str | None) -> AskResult:
            async with self.semaphore:
                return await ask_qatra_async(api_url, token, plot_id, question, language, client, use_context=False)

        tasks = [ask_one(*q) for q in questions]
        return await asyncio.gather(*tasks, return_exceptions=True)


class ReflectionHandler:
    """Reflection Pattern: Retries with self-correction on failures."""

    def __init__(self, max_retries: int = 3, base_delay: float = 1.0, *, retry_fallback: bool = True):
        if max_retries < 1 or base_delay < 0:
            raise ValueError("Invalid retry settings")
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.retry_fallback = retry_fallback

    async def execute_with_reflection(
        self,
        operation,
        *args,
        **kwargs
    ) -> AskResult:
        last_error: BaseException | None = None
        for attempt in range(self.max_retries):
            try:
                result = await operation(*args, **kwargs)
                if self.retry_fallback and result.source == "fallback" and attempt < self.max_retries - 1:
                    logger.warning("LLM fallback on attempt %d, retrying...", attempt + 1)
                    await asyncio.sleep(self.base_delay * (2 ** attempt))
                    continue
                return result
            except httpx.HTTPStatusError as exc:
                last_error = exc
                if exc.response.status_code >= 500 and attempt + 1 < self.max_retries:
                    logger.warning("Server error %d on attempt %d, retrying...", exc.response.status_code, attempt + 1)
                    await asyncio.sleep(self.base_delay * (2 ** attempt))
                    continue
                raise
            except httpx.HTTPError as exc:
                if attempt + 1 >= self.max_retries:
                    raise
                last_error = exc
                logger.warning("Network error on attempt %d: %s, retrying...", attempt + 1, type(exc).__name__)
                await asyncio.sleep(self.base_delay * (2 ** attempt))
            except ValueError as exc:
                last_error = exc
                if "invalid response" in str(exc).lower() and attempt < self.max_retries - 1:
                    logger.warning("Invalid response on attempt %d, retrying...", attempt + 1)
                    await asyncio.sleep(self.base_delay * (2 ** attempt))
                    continue
                raise
        if last_error:
            raise last_error
        raise RuntimeError("ReflectionHandler exhausted retries without error")
