"""Command-line client for the Ask Qatra API with design patterns."""

from __future__ import annotations

from .client.cli import main
from .client.execution import ParallelExecutor, ReflectionHandler, ask_qatra, ask_qatra_async
from .core.models import (
    AskResult,
    ConversationContext,
    LANGUAGES,
    Intent,
)
from .client.orchestrator import Orchestrator
from .core.routing import GREETINGS, INTENT_KEYWORDS, NAME_PREFIXES, IntentRouter
from .core.memory import ConversationChain

__all__ = [
    "ask_qatra",
    "ask_qatra_async",
    "main",
    "Orchestrator",
    "IntentRouter",
    "ConversationChain",
    "ParallelExecutor",
    "ReflectionHandler",
    "Intent",
    "ConversationContext",
    "AskResult",
    "LANGUAGES",
    "GREETINGS",
    "INTENT_KEYWORDS",
    "NAME_PREFIXES",
]
