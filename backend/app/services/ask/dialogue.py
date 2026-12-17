"""Model-facing dialogue, separated from plot evidence and provider transport."""

import json
import re

from agent_ai_ask.core.models import LANGUAGES, Intent
from agent_ai_ask.core.routing import IntentRouter

from app.services.ask.providers import measurement_free

LOOKUPS = {i.value: i for i in (Intent.IRRIGATION, Intent.SATELLITE, Intent.SPRAY,
                                 Intent.DISEASE, Intent.MISSING, Intent.SUMMARY)}
WINDOW = 12


def redact(text: str, name: str | None) -> str:
    if name:
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "[NAME]", text, flags=re.I)
    # Preserve Darija words such as s9i and 3lach, mask numeric literals.
    return re.sub(r"(?<!\w)(?![2379][a-zA-Z]{3})[+−-]?\d+(?:[.,٫]\d+)?", "[value]", text)


def exchange(question: str, topic: Intent | None, answer: dict, name: str | None) -> dict:
    if IntentRouter.detect_introduction(IntentRouter.clean_question(question)):
        return {"user": "Introduced themselves as [NAME]", "assistant": "Acknowledged introduction"}
    # The assistant's stored agronomic prose, even without digits, could contain
    # outdated advice. Represent that response by its topic only.
    if answer.get("note") in ("Dialogue", "Conversation"):
        response = redact(answer["answer"], name)
    elif topic:
        response = f"Discussed {topic.value}"
    else:
        response = "General conversation"
    return {"user": redact(question, name)[:600], "assistant": response[:600]}


def decode(raw: str | None, name: str | None, override: str | None, provider: str):
    """Accept a known lookup or a complete, measurement-free multilingual response."""
    try:
        data = json.loads(raw or "")
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("language") not in LANGUAGES:
        return None
    language = override or data["language"]
    intent = data.get("intent")
    if not isinstance(intent, str):
        return None
    if intent in LOOKUPS:
        return LOOKUPS[intent], language
    if intent != "chat":
        return None
    texts = {}
    for code in LANGUAGES:
        text = data.get(code)
        if not isinstance(text, str) or not text.strip() or len(text) > 800:
            return None
        prose = text.replace("[NAME]", "") if name else text
        if "[" in prose or "]" in prose or not measurement_free(prose, code):
            return None
        texts[code] = text.strip().replace("[NAME]", name or "")
    return {**texts, "language": language, "answer": texts[language],
            "source": provider, "note": "Dialogue"}
