"""Explanation seat — Ask Qatra interactive assistant (web + WhatsApp)."""

import asyncio
import re
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services.explain import ask_qatra

MODEL_DRAFT = "For this plot, [DOSE] takes into account [ETC], [RAIN] and [METHOD]."
RENDERED = (
    "For this plot, the gross irrigation dose (4.7 mm) takes into account crop water demand "
    "(ETc 3.15 mm), effective rain (1.5 mm) and the irrigation method (drip)."
)


@pytest.fixture(autouse=True)
def disable_grok_by_default(monkeypatch):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "grok_api", "")
    monkeypatch.setattr(explain.settings, "llm_config", "")


def _payload() -> dict:
    return {
        "status": "show_dose",
        "display_dose": 4.7,
        "etc_mm": 3.15,
        "effective_rain_mm": 1.5,
        "gross_irrigation_mm": 4.7,
        "irrigation_method": "drip",
        "crop": "citrus",
        "fungal_risk": "medium",
        "spray_blocked": False,
        "wind_kmh": 9,
    }


def test_ask_qatra_returns_three_languages():
    out = asyncio.run(ask_qatra("Besoin irrigation ?", _payload()))
    assert set(out) >= {"en", "fr", "ar", "darija", "answer", "note", "language"}
    assert "3.15" in out["fr"] or "3,15" in out["fr"]
    assert "4.7" in out["fr"] or "4,7" in out["fr"]


@pytest.mark.parametrize("question", [
    "anaylze inforamtion u have about this",
    "Analyze the information you have about this",
    "Give me an overview of my plot",
])
def test_plot_analysis_requests_summarize_saved_results(question):
    result = asyncio.run(ask_qatra(question, _payload()))

    assert result["source"] == "template"
    assert "4.7" in result["answer"]
    assert "Fungal risk is moderate" in result["answer"]
    assert "does not block spraying" in result["answer"]
    assert "Would you like to" not in result["answer"]


@pytest.mark.parametrize("question", ["hi", "can u help me ?", "what can you do?"])
def test_conversation_uses_model_without_plot_facts(monkeypatch, question):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    model = AsyncMock(return_value="Sure! What would you like help with?")
    monkeypatch.setattr(explain, "_llm_rephrase", model)
    result = asyncio.run(ask_qatra(question, {**_payload(), "spray_blocked": True}))
    assert result["source"] == "gemini" and result["answer"] == model.return_value
    assert model.await_args.kwargs["conversation"]
    assert "4.7" not in str(model.await_args)
    model.return_value = None
    fallback = asyncio.run(ask_qatra(question, _payload()))
    assert fallback["source"] == "fallback"
    assert "4.7" not in fallback["answer"] and fallback["answer"] != result["answer"]


@pytest.mark.parametrize("question, language", [
    ("my name is zakaria", "en"), ("Je m’appelle Zakaria", "fr"),
    ("اسمي زكريا", "ar"), ("smiti Zakaria", "darija"),
])
def test_standalone_introduction_stays_local(monkeypatch, question, language):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    model = AsyncMock()
    monkeypatch.setattr(explain, "_llm_rephrase", model)
    result = asyncio.run(ask_qatra(question, _payload()))
    assert result["source"] == "template" and result["language"] == language
    assert ("زكريا" if language == "ar" else "Zakaria") in result["answer"]
    assert "mm" not in result["answer"]
    model.assert_not_awaited()


def test_model_cannot_rewrite_a_validation_hold_or_spray_block(monkeypatch):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    model = AsyncMock()
    monkeypatch.setattr(explain, "_llm_rephrase", model)
    state = {**_payload(), "status": "needs_check", "spray_blocked": True}
    for question in ("Pourquoi cette dose aujourd'hui ?", "Est-ce que je peux traiter ?", "NDVI?", "Missing data?"):
        result = asyncio.run(ask_qatra(question, state))
        assert result["source"] == "template" and "4.7" not in result["answer"]
    model.assert_not_awaited()


def test_ask_qatra_irrigation_question():
    out = asyncio.run(ask_qatra("How much water today?", _payload()))
    assert out["language"] == "en"
    assert "3.15" in out["answer"] or "3,15" in out["answer"]
    assert "4.7" in out["answer"] or "4,7" in out["answer"]


def test_ask_qatra_risk_question():
    out = asyncio.run(ask_qatra("Risque fongique ?", _payload()))
    assert "medium" in out["answer"].lower() or "modéré" in out["answer"].lower()


def test_ask_qatra_spray_question():
    out = asyncio.run(ask_qatra("Spray blocked?", _payload()))
    assert "does not block spraying" in out["answer"]


def test_ask_qatra_needs_check_payload():
    out = asyncio.run(ask_qatra("Que faire ?", {"status": "needs_check"}))
    assert set(out) >= {"en", "fr", "ar", "darija"}
    assert "3.15" not in out["fr"]
    assert " mm" not in out["answer"]


def test_ask_qatra_grounds_in_knowledge_folder():
    out = asyncio.run(ask_qatra("Irrigation rules FAO", _payload()))
    assert "Référence (FAO):" in out["answer"]


def test_ask_qatra_localizes_from_question():
    french = asyncio.run(ask_qatra("Quel besoin en eau ?", _payload()))
    arabic = asyncio.run(ask_qatra("ما كمية ماء الري؟", _payload()))
    assert french["language"] == "fr"
    assert french["answer"].startswith("Valeurs d'irrigation")
    assert arabic["language"] == "ar"
    assert arabic["answer"].startswith("قيم الري")


def test_ask_qatra_honors_explicit_language():
    out = asyncio.run(ask_qatra("How much water?", _payload(), language="fr"))
    assert out["language"] == "fr"
    assert out["answer"].startswith("Valeurs d'irrigation")


def test_ask_qatra_omits_missing_metrics():
    payload = {"status": "show_dose"}
    out = asyncio.run(ask_qatra("How much water today?", payload))
    assert "None" not in out["answer"]
    assert re.search(r"\d+(?:\.\d+)?\s*mm", out["answer"]) is None


def test_ask_qatra_answers_risk_without_inventing_irrigation_amount():
    state = {"status": "needs_check", "fungal_risk": "high"}
    out = asyncio.run(ask_qatra("Is there a disease risk?", state))
    assert "Fungal risk is high" in out["answer"]
    assert re.search(r"\d+(?:\.\d+)?\s*mm", out["answer"]) is None


def test_ask_qatra_reads_nested_state_without_estimating():
    state = {
        "crop_type": "Olive",
        "irrigation_recommendation": {
            "action": "IRRIGATE",
            "water_volume_mm": 4.5,
        },
    }
    out = asyncio.run(ask_qatra("How much water?", state))
    assert "4.5 mm" in out["answer"]
    assert re.findall(r"(?<![\w.])\d+(?:\.\d+)? mm", out["answer"]) == ["4.5 mm"]


def test_ask_qatra_reads_last_stored_json_state(tmp_path, monkeypatch):
    from app.services import explain

    state_path = tmp_path / "last_stored_state.json"
    state_path.write_text(
        '{"status":"show_dose","display_dose":4.7,"gross_irrigation_mm":4.7}'
    )
    monkeypatch.setattr(explain.settings, "last_stored_state_path", str(state_path))
    out = asyncio.run(ask_qatra("How much water today?"))
    assert "4.7 mm" in out["answer"]


def test_state_round_trip(tmp_path, monkeypatch):
    from app.services import explain

    state_path = tmp_path / "last_stored_state.json"
    monkeypatch.setattr(explain.settings, "last_stored_state_path", str(state_path))
    payload = _payload()
    explain.save_last_stored_state(payload)
    assert explain.load_last_stored_state() == payload


@pytest.mark.parametrize("first,second,expected,calls", [
    (503, 200, "gemini", 2),
    ("timeout", 200, "gemini", 2),
    (503, 503, "fallback", 2),
    (403, 200, "fallback", 1),
    (429, 200, "fallback", 1),
])
def test_retry_only_transient_model_failures(monkeypatch, first, second, expected, calls):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    monkeypatch.setattr(explain.settings, "api_key_gemini", "test-key")
    monkeypatch.setattr("app.services.ask.providers.asyncio.sleep", AsyncMock())
    attempts = []

    async def post(self, url, **kwargs):
        status = (first, second)[len(attempts)]
        attempts.append(status)
        if status == "timeout":
            raise httpx.ReadTimeout("temporary outage")
        return httpx.Response(
            status, request=httpx.Request("POST", url),
            json={"candidates": [{"content": {"parts": [{"text": "How can I help?"}]}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    result = asyncio.run(ask_qatra("hi", {}))
    assert result["source"] == expected
    assert len(attempts) == calls


def test_gemini_four_rejects_truncated_drafts(monkeypatch):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    monkeypatch.setattr(explain.settings, "api_key_gemini", "test-key")
    monkeypatch.setattr(explain.settings, "gemini_model", "models/gemini-4-hydrogen")

    async def post(self, url, headers, json):
        config = json["generationConfig"]
        assert config["thinkingConfig"]["thinkingLevel"] == "LOW"
        assert config["maxOutputTokens"] > 512
        return httpx.Response(
            200, request=httpx.Request("POST", url),
            json={"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "cut off"}]}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    result = asyncio.run(ask_qatra("hi", {}))
    assert result["source"] == "fallback" and "cut off" not in result["answer"]


def test_ask_qatra_uses_grok_to_rephrase_grounded_answer(monkeypatch):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "grok_api", "test-key")
    monkeypatch.setattr(explain.settings, "llm_config", "grok")
    requests = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            requests.append((url, headers, json))
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": MODEL_DRAFT}}
                    ]
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(explain.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    result = asyncio.run(ask_qatra("How much water today?", _payload()))

    assert result["answer"] == RENDERED
    assert result["source"] == "grok"
    assert requests[0][1]["Authorization"] == "Bearer test-key"
    assert "Grounded answer:" in requests[0][2]["messages"][1]["content"]


@pytest.mark.parametrize("reply", [
    "Apply 99 mm today.", "Apply 99mm.", "Amount: 99.", "Dose ١٢مم", "Apply −4.7 mm.", "Apply 4.7e2 mm.",
    MODEL_DRAFT + " Add 99.", MODEL_DRAFT + " [DOSE]", MODEL_DRAFT + " [WIND]",
    MODEL_DRAFT.replace("[DOSE]", "four mm"), MODEL_DRAFT.replace("[RAIN]", ""),
    MODEL_DRAFT.replace("[DOSE]", "the net dose [DOSE]"),
])
def test_ask_qatra_rejects_grok_invented_numbers(monkeypatch, reply):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "grok_api", "test-key")
    monkeypatch.setattr(explain.settings, "llm_config", "grok")

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, **kwargs):
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": reply}}]},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(explain.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    result = asyncio.run(ask_qatra("How much water today?", _payload()))

    assert result["answer"] != reply
    assert result["source"] == "fallback"
    assert "4.7" in result["answer"]


def test_rephrase_numbers_keep_dates_and_darija_separate_from_measurements():
    from app.services.explain import _numbers

    evidence = _numbers("S9i 4.7 mm. 2026-12-17. NDMI −0.06.")
    assert _numbers("٤٫٧مم") <= evidence
    assert _numbers("4,7mm.") <= evidence
    for unsupported in ("9 mm", "17 mm", "2026 mm", "0.06"):
        assert not _numbers(unsupported) <= evidence


@pytest.mark.parametrize("model", ["gemini-2.5-flash", "models/gemini-2.5-flash"])
def test_ask_qatra_uses_gemini_provider(monkeypatch, model):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "api_key_gemini", "test-key")
    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    monkeypatch.setattr(explain.settings, "gemini_model", model)
    requests = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            requests.append((url, headers, json))
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "Pour cette parcelle, [DOSE] tient compte de [ETC], de [RAIN] et de [METHOD]."}
                                ]
                            }
                        }
                    ]
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(explain.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    result = asyncio.run(ask_qatra("Pourquoi cette dose aujourd'hui ?", {**_payload(), "spray_blocked": True}))

    assert "la dose brute d’irrigation (4.7 mm)" in result["answer"]
    assert "la méthode d’irrigation (goutte-à-goutte)" in result["answer"]
    assert result["language"] == "fr" and result["source"] == "gemini"
    prompt = requests[0][2]["contents"][0]["parts"][0]["text"]
    assert "[DOSE]" in prompt and "[ETC]" in prompt
    assert all(value not in prompt for value in ("4.7", "3.15", "1.5", "pulvérisation", "goutte-à-goutte"))
    assert requests[0][1]["x-goog-api-key"] == "test-key"
    assert requests[0][0].endswith("/v1beta/models/gemini-2.5-flash:generateContent")
    assert requests[0][2]["contents"][0]["role"] == "user"


def test_ask_qatra_uses_local_ollama_provider(monkeypatch):
    from app.services import explain

    monkeypatch.setattr(explain.settings, "llm_config", "local")
    requests = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            requests.append((url, json))
            return httpx.Response(
                200,
                json={"message": {"content": MODEL_DRAFT}},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(explain.httpx, "AsyncClient", lambda **kwargs: FakeClient())
    result = asyncio.run(ask_qatra("How much water today?", _payload()))

    assert result["answer"] == RENDERED
    assert result["source"] == "local"
    assert requests[0][0].endswith("/api/chat")
    assert requests[0][1]["stream"] is False


def test_model_requests_are_concurrency_bounded(monkeypatch):
    from app.core.config import settings
    from app.services.ask import providers

    monkeypatch.setattr(settings, "llm_config", "local")
    active = 0
    maximum_active = 0

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            nonlocal active, maximum_active
            active += 1
            maximum_active = max(maximum_active, active)
            await asyncio.sleep(0.01)
            active -= 1
            return httpx.Response(
                200,
                json={"message": {"content": MODEL_DRAFT}},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(providers.httpx, "AsyncClient", lambda **kwargs: FakeClient())

    async def request_batch():
        return await asyncio.gather(*[
            providers._llm_rephrase("Question?", "en", "[DOSE]") for _ in range(5)
        ])

    answers = asyncio.run(request_batch())

    assert maximum_active == providers._MODEL_MAX_CONCURRENCY
    assert answers == [MODEL_DRAFT] * 5


def test_model_timeout_returns_grounded_template_fallback(monkeypatch):
    from app.core.config import settings
    from app.services.ask import providers

    monkeypatch.setattr(settings, "llm_config", "local")
    monkeypatch.setattr(providers, "_MODEL_REQUEST_TIMEOUT_SECONDS", 0.01)

    class SlowClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            await asyncio.sleep(0.05)
            return httpx.Response(
                200,
                json={"message": {"content": MODEL_DRAFT}},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(providers.httpx, "AsyncClient", lambda **kwargs: SlowClient())

    result = asyncio.run(ask_qatra("How much water today?", _payload()))

    assert result["source"] == "fallback"
    assert result["answer"] == result["en"]
