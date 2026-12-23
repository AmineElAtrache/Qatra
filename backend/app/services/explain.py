"""Deterministic, multilingual Ask Qatra answers grounded in stored state and references."""

from __future__ import annotations

import json
import logging
import re
import tempfile
from pathlib import Path
from typing import Any

import httpx

from app.core.config import settings
from agent_ai_ask.core.messages import GREETING as _GREETING, INTRODUCTION as _INTRODUCTION, localized
from agent_ai_ask.core.models import LANGUAGES, Intent
from agent_ai_ask.core.routing import IntentRouter
from app.services.ask.providers import _llm_rephrase, _numbers, _valid_draft
from app.services.ask import telemetry, qwen
from app.services.ask.templates import (
    _NO_RECOMMENDATION, _REFERENCES, _dose, _irrigation_fields,
    _missing_text, _spray_text, _template, template_texts,
)
from app.services.grounding import missing_inputs, satellite_text

logger = logging.getLogger(__name__)
_HELP = localized(
    "I can help you understand the saved results for this plot. Would you like to check irrigation, spraying, missing data or satellite readings?",
    "Je peux vous expliquer les résultats enregistrés pour cette parcelle. Souhaitez-vous vérifier l’irrigation, les traitements, les données manquantes ou les relevés satellite ?",
    "يمكنني شرح النتائج المسجلة لهذه القطعة. هل تريد معرفة المزيد عن الري أو الرش أو البيانات الناقصة أو صور الأقمار الصناعية؟",
    "N9der n3awnek tfhem natayj li tsjjlo lhad lard. Bghiti tsowel 3la s9i, rrach, lma3loumat li na9sin wla tsawer dyal satellite?",
)


def knowledge_dir() -> Path:
    """Resolve the knowledge folder relative to the backend package."""
    root = Path(settings.knowledge_dir)
    return root if root.is_absolute() else Path(__file__).resolve().parents[2] / root


def list_reference_pages() -> list[Path]:
    """Return all static FAO and INRA markdown reference pages."""
    root = knowledge_dir()
    if not root.is_dir():
        return []
    return sorted(page for page in root.rglob("*.md") if page.is_file())


def load_reference() -> str:
    """Concatenate all static reference pages."""
    return "\n\n---\n\n".join(
        page.read_text(encoding="utf-8") for page in list_reference_pages()
    )


def last_stored_state_path() -> Path:
    """Resolve the local JSON state path."""
    path = Path(settings.last_stored_state_path)
    return path if path.is_absolute() else Path(__file__).resolve().parents[2] / path


def load_last_stored_state() -> dict[str, Any]:
    """Load the last recommendation snapshot, failing explicitly on invalid JSON."""
    path = last_stored_state_path()
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read stored Ask Qatra state at {path}") from exc
    if not isinstance(state, dict):
        raise ValueError(f"Stored Ask Qatra state at {path} must be a JSON object")
    return state


def save_last_stored_state(state: dict[str, Any]) -> None:
    """Atomically persist the latest recommendation for offline channel webhooks."""
    path = last_stored_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        serialized_state = json.dumps(state, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Unable to serialize Ask Qatra state for {path}") from exc
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as state_file:
            state_file.write(serialized_state + "\n")
            temporary_path = Path(state_file.name)
        temporary_path.replace(path)
    except OSError as exc:
        raise ValueError(f"Unable to save Ask Qatra state at {path}") from exc


def with_satellite_analysis(payload: dict, analysis: dict | None) -> dict:
    """Enrich Ask's copy without changing the recommendation or its replay."""
    return {**payload, "satellite_analysis": analysis} if analysis is not None else payload


def refresh_snapshot_analysis(plot_id: str, analysis: dict | None) -> None:
    """Keep the existing offline snapshot in sync only for its own plot."""
    try:
        state = load_last_stored_state()
    except ValueError:
        return
    if state.get("plot_id") == plot_id:
        state.pop("satellite_analysis", None)
        save_last_stored_state(with_satellite_analysis(state, analysis))


async def ollama_available() -> bool:
    """Check local Ollama health; answers remain deterministic even when it is healthy."""
    try:
        async with httpx.AsyncClient(timeout=1.0) as client:
            response = await client.get(f"{settings.ollama_base_url}/api/tags")
            return response.status_code == 200
    except httpx.HTTPError:
        return False


async def explain(payload: dict[str, Any]) -> dict[str, str]:
    """Return offline templates; never accept generated model content as advice."""
    await ollama_available()
    return template_texts(payload)


async def ask_qatra(
    question: str,
    last_payload: dict[str, Any] | None = None,
    language: str | None = None,
    *, intent: Intent | None = None, context: dict | None = None,
    profile: dict | None = None,
) -> dict[str, Any]:
    """Unified Ask handler for app and messaging webhooks."""
    introduction = IntentRouter.detect_introduction(question)
    if introduction:
        detected, name = introduction
        language = IntentRouter.detect_language(question, language or detected)
        texts = {lang: text.format(name=name) for lang, text in _INTRODUCTION.items()}
        return {**texts, "language": language, "answer": texts[language], "source": "template",
                "note": "Local introduction"}
    language = IntentRouter.detect_language(question, language)
    topic = intent or IntentRouter.classify(question)
    if qwen.enabled():
        if qwen.limited(question) or topic == Intent.CONVERSATION:
            return await qwen.respond(knowledge_dir(), question, language, topic, {}, _HELP, None)
        if topic == Intent.GREETING:
            return {**_GREETING, "language": language, "answer": _GREETING[language],
                    "source": "template", "note": "Greeting"}
    if topic in (Intent.GREETING, Intent.CONVERSATION):
        return await _reply(question, language, _GREETING if topic == Intent.GREETING else _HELP, conversation=True)
    if last_payload is None:
        try:
            last_payload = load_last_stored_state()
        except ValueError:
            last_payload = {}
    payload = last_payload
    if topic == "satellite":
        texts = {lang: satellite_text(payload, lang) for lang in LANGUAGES}
    elif topic == "missing":
        texts = {lang: _missing_text(payload, lang) for lang in LANGUAGES}
    elif not payload or payload.keys() == {"satellite_analysis"}:
        texts = _NO_RECOMMENDATION
    elif topic == "spray" and (spray := _spray_text(payload)):
        texts = spray
    else:
        texts = {lang: _template(payload, lang, irrigation_only=topic == "irrigation") for lang in LANGUAGES}
        if not qwen.enabled() and topic in _REFERENCES and not missing_inputs(payload, "en"):
            path, summary = _REFERENCES[topic]
            if (knowledge_dir() / path).is_file() and (topic != "irrigation" or _dose(payload) is not None):
                texts = {lang: f"{text} {summary[lang]}" for lang, text in texts.items()}
    if qwen.enabled():
        return await qwen.respond(knowledge_dir(), question, language, topic, payload, texts, profile)
    # Spray restrictions are separate from irrigation. They never enter the
    # model prompt and cannot be changed by an irrigation explanation.
    fields = _irrigation_fields(payload, language) if topic == "irrigation" else {}
    return await _reply(question, language, texts, fields=fields, context=context)


async def _reply(
    question: str, language: str, texts: dict[str, str], *, conversation: bool = False,
    fields: dict[str, str] | None = None,
    context: dict | None = None,
) -> dict[str, str]:
    source = "template"
    provider = settings.llm_config.strip().lower()
    if provider and (conversation or fields):
        evidence = " ".join(fields) if fields else texts[language]
        answer = await _llm_rephrase(question, language, evidence, conversation=conversation, context=context)
        if answer and _valid_draft(answer, fields or {}):
            answer = re.sub(r"(?<=\w)(?=\[)|(?<=\])(?=\w)", " ", answer)
            for tag, value in (fields or {}).items():
                answer = answer.replace(tag, value)
            if fields:
                answer = answer[0].upper() + answer[1:]
            texts = {**texts, language: answer}
            source = provider
        else:
            if answer:
                telemetry.reject("draft_validation")
            logger.warning("%s did not return a usable Ask Qatra response; using local fallback", provider)
            source = "fallback"
    return {
        **texts,
        "language": language,
        "answer": texts[language],
        "source": source,
        "note": "Conversation" if conversation else "Grounded in stored results and qualitative references.",
    }
