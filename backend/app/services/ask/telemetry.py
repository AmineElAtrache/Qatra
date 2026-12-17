"""Request-local provider counters. Never retain input or response bodies."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class ProviderStats:
    attempts: int = 0
    retries: int = 0
    reported: int = 0
    total_tokens: int = 0
    reason: str | None = None


_current: ContextVar[ProviderStats | None] = ContextVar("ask_stats", default=None)


@contextmanager
def observe():
    stats = ProviderStats()
    token = _current.set(stats)
    try:
        yield stats
    finally:
        _current.reset(token)


def attempt(retry: bool):
    stats = _current.get()
    if stats:
        stats.attempts += 1
        stats.retries += int(retry)


def reject(reason: str):
    stats = _current.get()
    if stats:
        stats.reason = reason


def usage(provider: str, response: dict):
    stats = _current.get()
    if not stats or not isinstance(response, dict):
        return
    if provider == "local":
        counts = [response.get(k) for k in ("prompt_eval_count", "eval_count")]
    else:
        key, total = ("usageMetadata", "totalTokenCount") if provider == "gemini" else ("usage", "total_tokens")
        metadata = response.get(key)
        if not isinstance(metadata, dict):
            return
        counts = [metadata.get(total)]
    if all(type(n) is int and n >= 0 for n in counts):
        stats.reported += 1
        stats.total_tokens += sum(counts)
