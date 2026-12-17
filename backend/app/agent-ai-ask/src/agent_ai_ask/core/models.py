"""Data models and constants for agent-ai-ask."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


LANGUAGES = ("en", "fr", "ar", "darija")

class Intent(str, Enum):
    SATELLITE = "satellite"
    MISSING = "missing"
    DISEASE = "disease"
    SPRAY = "spray"
    IRRIGATION = "irrigation"
    SUMMARY = "summary"
    CONVERSATION = "conversation"
    INTRODUCTION = "introduction"
    GREETING = "greeting"


@dataclass
class ConversationContext:
    history: list[dict[str, str]] = field(default_factory=list)
    plot_id: str | None = None
    language: str | None = None
    last_payload: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class AskResult:
    answer: str
    language: str
    source: str
    note: str
    from_recommendation_id: int | None = None
    raw_response: dict[str, Any] | None = None
