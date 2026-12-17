import httpx
import pytest

from agent_ai_ask import (
    ask_qatra,
    main,
    Orchestrator,
    IntentRouter,
    ConversationChain,
    ParallelExecutor,
    ReflectionHandler,
    AskResult,
    Intent,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_ask_qatra_posts_to_plot_route_with_auth_and_language(monkeypatch):
    seen = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers["Authorization"]
        seen["body"] = request.read().decode()
        return httpx.Response(
            200,
            json={
                "answer": {
                    "answer": "Dose enregistrée.",
                    "language": "fr",
                    "source": "template",
                },
                "from_recommendation_id": 12,
            },
        )

    real_client = httpx.Client
    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(
        "agent_ai_ask.client.execution.httpx.Client",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )

    result = ask_qatra(
        "http://localhost:8000/",
        "test-token",
        "Plot/1",
        "Quel est le résultat ?",
        "fr",
    )

    assert seen["method"] == "POST"
    assert seen["url"] == "http://localhost:8000/api/v1/plots/Plot%2F1/ask"
    assert seen["authorization"] == "Bearer test-token"
    assert '"language":"fr"' in seen["body"]
    assert result["answer"]["answer"] == "Dose enregistrée."


def test_cli_prints_answer_and_logs_fallback_to_stderr(monkeypatch, capsys):
    monkeypatch.setattr(
        "agent_ai_ask.client.execution.ask_qatra",
        lambda *args: {
            "answer": {
                "answer": "Stored irrigation values.",
                "source": "fallback",
            }
        },
    )

    result = main([
        "--token", "test-token",
        "--plot-id", "MA-001",
        "Summarize", "my", "plot",
    ])
    output = capsys.readouterr()

    assert result == 0
    assert output.out.strip() == "Stored irrigation values."
    assert "local fallback was used" in output.err


def test_cli_requires_token_or_environment_variable(monkeypatch):
    monkeypatch.delenv("QATRA_ACCESS_TOKEN", raising=False)

    try:
        main(["--plot-id", "MA-001", "How much water?"])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("CLI must require an access token")


class TestIntentRouter:
    def test_detect_language_english(self):
        assert IntentRouter.detect_language("How much water today?") == "en"
        assert IntentRouter.detect_language("What is the irrigation dose?") == "en"

    def test_detect_language_french(self):
        assert IntentRouter.detect_language("Combien d'eau pour aujourd'hui?") == "fr"
        assert IntentRouter.detect_language("Quelle est la dose d'irrigation?") == "fr"

    def test_detect_language_arabic(self):
        assert IntentRouter.detect_language("كم من الماء اليوم؟") == "ar"

    def test_detect_language_darija(self):
        assert IntentRouter.detect_language("Chno lma lhad lnhar?") == "darija"
        assert IntentRouter.detect_language("Wach kayn s9i?") == "darija"

    def test_detect_language_override(self):
        assert IntentRouter.detect_language("any question", "fr") == "fr"
        assert IntentRouter.detect_language("any question", "en-US") == "en"

    def test_detect_greeting(self):
        assert IntentRouter.detect_greeting("hi") == "en"
        assert IntentRouter.detect_greeting("bonjour") == "fr"
        assert IntentRouter.detect_greeting("سلام") == "ar"
        assert IntentRouter.detect_greeting("salam") == "darija"
        assert IntentRouter.detect_greeting("hello there") is None

    def test_detect_introduction(self):
        result = IntentRouter.detect_introduction("my name is John")
        assert result == ("en", "John")
        result = IntentRouter.detect_introduction("je m'appelle Marie")
        assert result == ("fr", "Marie")
        result = IntentRouter.detect_introduction("smiti Ahmed")
        assert result == ("darija", "Ahmed")
        assert IntentRouter.detect_introduction("hello") is None

    def test_classify_intent(self):
        assert IntentRouter.classify("What is the NDVI?") == Intent.SATELLITE
        assert IntentRouter.classify("Missing data?") == Intent.MISSING
        assert IntentRouter.classify("Disease risk?") == Intent.DISEASE
        assert IntentRouter.classify("Can I spray today?") == Intent.SPRAY
        assert IntentRouter.classify("How much water?") == Intent.IRRIGATION
        assert IntentRouter.classify("Summarize my plot") == Intent.SUMMARY
        assert IntentRouter.classify("Hello!") == Intent.GREETING
        assert IntentRouter.classify("My name is John") == Intent.INTRODUCTION
        assert IntentRouter.classify("Random question") == Intent.CONVERSATION


class TestConversationChain:
    def test_add_turn_and_context(self):
        chain = ConversationChain()
        result1 = AskResult("Answer 1", "en", "template", "note")
        result2 = AskResult("Answer 2", "en", "template", "note")

        chain.add_turn("Question 1", result1)
        chain.add_turn("Question 2", result2)

        context = chain.get_context_prompt()
        assert "Question 1" in context
        assert "Answer 1" in context
        assert "Question 2" in context
        assert "Answer 2" in context

    def test_max_history(self):
        chain = ConversationChain(max_history=2)
        for i in range(5):
            chain.add_turn(f"Q{i}", AskResult(f"A{i}", "en", "template", "note"))

        context = chain.get_context_prompt()
        # Only last 2 turns (Q3, Q4) should be kept
        assert "Q3" in context
        assert "Q4" in context
        assert "Q0" not in context
        assert "Q1" not in context

    def test_clear(self):
        chain = ConversationChain()
        chain.add_turn("Q", AskResult("A", "en", "template", "note"))
        chain.clear()
        assert chain.get_context_prompt() == ""


class TestParallelExecutor:
    @pytest.mark.anyio
    async def test_execute_batch(self, monkeypatch):
        async def mock_ask(*args, **kwargs):
            return AskResult("Batch answer", "en", "template", "note")

        monkeypatch.setattr("agent_ai_ask.client.execution.ask_qatra_async", mock_ask)

        executor = ParallelExecutor(max_concurrency=2)
        # Use a mock client that won't actually make requests
        client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))

        questions = [
            ("http://api", "token", "plot1", "Q1", "en"),
            ("http://api", "token", "plot2", "Q2", "en"),
            ("http://api", "token", "plot3", "Q3", "en"),
        ]

        results = await executor.execute_batch(questions, client)
        await client.aclose()

        assert len(results) == 3
        for r in results:
            assert isinstance(r, AskResult)
            assert r.answer == "Batch answer"


class TestReflectionHandler:
    @pytest.mark.anyio
    async def test_success_first_try(self):
        handler = ReflectionHandler(max_retries=3)

        async def success():
            return AskResult("OK", "en", "template", "note")

        result = await handler.execute_with_reflection(success)
        assert result.answer == "OK"

    @pytest.mark.anyio
    async def test_retry_on_fallback(self, monkeypatch):
        handler = ReflectionHandler(max_retries=3, base_delay=0.01)
        call_count = 0

        async def fallback_then_success():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return AskResult("Fallback", "en", "fallback", "note")
            return AskResult("Success", "en", "gemini", "note")

        result = await handler.execute_with_reflection(fallback_then_success)
        assert result.answer == "Success"
        assert call_count == 2

    @pytest.mark.anyio
    async def test_retry_on_server_error(self, monkeypatch):
        handler = ReflectionHandler(max_retries=3, base_delay=0.01)
        call_count = 0

        async def server_error_then_success():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise httpx.HTTPStatusError("Server Error", request=None, response=httpx.Response(500))
            return AskResult("Success", "en", "template", "note")

        result = await handler.execute_with_reflection(server_error_then_success)
        assert result.answer == "Success"
        assert call_count == 2

    @pytest.mark.anyio
    async def test_max_retries_exceeded(self):
        handler = ReflectionHandler(max_retries=2, base_delay=0.01)

        async def always_fail():
            raise httpx.HTTPStatusError("Server Error", request=None, response=httpx.Response(500))

        with pytest.raises(httpx.HTTPStatusError):
            await handler.execute_with_reflection(always_fail)


class TestOrchestrator:
    @pytest.mark.anyio
    async def test_ask_greeting(self, monkeypatch):
        # Greetings are handled locally, not via API
        async with Orchestrator("http://api", "token", "plot1") as orch:
            result = await orch.ask("hi")
            assert "Hi!" in result.answer
            assert result.source == "template"

    @pytest.mark.anyio
    async def test_ask_introduction(self, monkeypatch):
        # Introduction is handled locally
        async with Orchestrator("http://api", "token", "plot1") as orch:
            result = await orch.ask("my name is John")
            assert "John" in result.answer
            assert result.source == "template"

    @pytest.mark.anyio
    async def test_ask_with_context_chaining(self, monkeypatch):
        call_count = 0

        async def mock_ask(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            question = args[3] if len(args) > 3 else kwargs.get("question", "")
            assert "Previous conversation" not in question
            return AskResult(f"Answer to: {question}", "en", "template", "note")

        monkeypatch.setattr("agent_ai_ask.client.orchestrator.ask_qatra_async", mock_ask)

        async with Orchestrator("http://api", "token", "plot1") as orch:
            await orch.ask("What is the irrigation dose?")
            await orch.ask("And the satellite data?")

            assert call_count == 2

    @pytest.mark.anyio
    async def test_ask_batch(self, monkeypatch):
        async def mock_ask(*args, **kwargs):
            question = args[3] if len(args) > 3 else kwargs.get("question", "")
            return AskResult(f"Batch answer: {question}", "en", "template", "note")

        monkeypatch.setattr("agent_ai_ask.client.execution.ask_qatra_async", mock_ask)

        async with Orchestrator("http://api", "token", "plot1") as orch:
            results = await orch.ask_batch(["Q1", "Q2", "Q3"])

            assert len(results) == 3
            for i, r in enumerate(results, 1):
                assert f"Q{i}" in r.answer


def test_cli_interactive_mode_help(monkeypatch, capsys):
    """Test that interactive mode can be invoked (exits immediately on EOF)."""
    import os
    null_dev = "NUL" if os.name == "nt" else "/dev/null"
    monkeypatch.setattr("sys.stdin", open(null_dev))
    try:
        result = main(["--token", "test", "--plot-id", "MA-001", "--interactive"])
    except SystemExit as exc:
        result = exc.code
    assert result == 0


def test_cli_batch_mode(monkeypatch, capsys):
    """Test batch mode with multiple questions."""
    async def mock_ask_batch(self, questions, language=None):
        return [AskResult(f"Answer to {q}", "en", "template", "note") for q in questions]

    monkeypatch.setattr(Orchestrator, "ask_batch", mock_ask_batch)

    result = main(["--token", "test", "--plot-id", "MA-001", "--batch", "Q1", "Q2"])
    output = capsys.readouterr()

    assert result == 0
    assert "Answer to Q1" in output.out
    assert "Answer to Q2" in output.out
