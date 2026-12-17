import asyncio
from unittest.mock import AsyncMock

from app.services.ask import orchestrator
from app.services import explain


def test_followup_reads_fresh_evidence_and_never_sends_history(monkeypatch):
    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    model = AsyncMock(return_value="How can I help?")
    monkeypatch.setattr(explain, "_llm_rephrase", model)
    session = orchestrator.AskOrchestrator("A", 7)
    first = asyncio.run(session.ask("NDVI?", payload={"ndvi": 0.26}))
    assert "0.26" in first.answer
    second = asyncio.run(session.ask("Pourquoi ?", payload={"ndvi": 0.54}))
    assert second.language == "fr" and "0.54" in second.answer and "0.26" not in second.answer
    result = asyncio.run(session.ask("can u help me ?"))
    assert result.source == "gemini"
    assert model.await_args.args[0] == "can u help me ?"
    assert "0.26" not in str(model.await_args) and "0.54" not in str(model.await_args)


def test_pasted_followup_keeps_irrigation_and_refreshes_dose(monkeypatch):
    monkeypatch.setattr(explain.settings, "llm_config", "")
    session = orchestrator.AskOrchestrator("A", 7)
    payload = {"status": "show_dose", "gross_irrigation_mm": 2.35}
    asyncio.run(session.ask("- Pourquoi cette dose aujourd’hui ?", payload=payload))
    payload["gross_irrigation_mm"] = 3.45
    reply = asyncio.run(session.ask("- Pourquoi ?", payload=payload))
    assert reply.language == "fr" and "3.45" in reply.answer and "2.35" not in reply.answer


def test_greeting_with_introduction_stays_local_in_all_languages(monkeypatch):
    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    model = AsyncMock()
    monkeypatch.setattr(explain, "_llm_rephrase", model)
    session = orchestrator.AskOrchestrator("A", 7)
    reply = asyncio.run(session.ask("- Hi, my name is Zakaria"))
    model.assert_not_awaited()
    assert all("Zakaria" in reply.raw_response[lang] for lang in ("en", "fr", "darija", "ar"))


def test_darija_watering_respects_stored_decision(monkeypatch):
    monkeypatch.setattr(explain.settings, "llm_config", "")
    session = orchestrator.AskOrchestrator("A", 7)
    payload = {"status": "show_dose", "gross_irrigation_mm": 2.35}
    for question in ("Wach n9der ns9i lyoum ?", "Nsqi?", "ns9iw?", "nsqiw?"):
        reply = asyncio.run(session.ask(question, payload=payload))
        assert reply.language == "darija" and "2.35" in reply.answer
    payload["status"] = "needs_check"
    reply = asyncio.run(session.ask("Wach n9der ns9i lyoum ?", payload=payload))
    assert "Ma kaynach doza" in reply.answer and "2.35" not in reply.answer


def test_local_memory_survives_small_talk_without_sending_history(monkeypatch):
    monkeypatch.setattr(explain.settings, "llm_config", "gemini")
    model = AsyncMock(return_value="How can I help?")
    monkeypatch.setattr(explain, "_llm_rephrase", model)
    session = orchestrator.AskOrchestrator("A", 7)

    def ask(question):
        return asyncio.run(session.ask(question, payload={"ndvi": 0.38}))

    ask("Hi, my name is Zakaria")
    ask("NDVI?")
    assert "Zakaria" in ask("Can you help me?").answer
    for question, language in [("What's my name?", "en"), ("Comment je m’appelle ?", "fr"),
                               ("ما اسمي؟", "ar"), ("Chno smiti?", "darija")]:
        reply = ask(question)
        assert reply.language == language and "Zakaria" in reply.answer
    assert "0.38" in ask("Pourquoi ?").answer
    model.assert_awaited_once()
    assert "Zakaria" not in str(model.await_args) and "NDVI" not in str(model.await_args)
    ask("Je m'appelle Leila")
    assert "Leila" in ask("What is my name?").answer
    session.clear_context()
    assert "Leila" not in ask("What is my name?").answer


def test_batch_is_bounded_and_does_not_mutate_session(monkeypatch):
    peak = active = 0

    async def answer(question, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return {"answer": question, "language": "en", "source": "template", "note": ""}

    monkeypatch.setattr(explain, "ask_qatra", answer)
    session = orchestrator.AskOrchestrator("A", 3, max_concurrency=2)
    results = asyncio.run(session.ask_batch(["a", "b", "c", ""]))
    assert [r.answer for r in results[:3]] == ["a", "b", "c"]
    assert results[-1].source == "error" and session.turns == 0 and peak == 2
