import asyncio

import httpx

from app.services.ask import providers, telemetry


def test_usage_across_calls_without_estimates():
    with telemetry.observe() as stats:
        for provider, body in [
            ("gemini", {"usageMetadata": {"totalTokenCount": 82}}),
            ("grok", {"usage": {"total_tokens": 25}}),
            ("local", {"prompt_eval_count": 20, "eval_count": 7}),
            ("local", {"eval_count": 3}),
            ("gemini", {"usageMetadata": {"totalTokenCount": -10}}),
        ]:
            telemetry.attempt(False)
            telemetry.usage(provider, body)
        assert (stats.total_tokens, stats.reported, stats.attempts) == (134, 3, 5)
    telemetry.reject("unrelated")
    assert stats.reason is None


def test_retry_and_rejected_answer_still_count_tokens(monkeypatch):
    monkeypatch.setattr(providers.settings, "llm_config", "gemini")
    monkeypatch.setattr(providers.settings, "api_key_gemini", "test")
    statuses = iter([503, 200])

    async def post(self, url, **kwargs):
        return httpx.Response(next(statuses), request=httpx.Request("POST", url), json={
            "usageMetadata": {"totalTokenCount": 48},
            "candidates": [{"content": {"parts": [{"text": "Use 99 mm"}]}}],
        })

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with telemetry.observe() as stats:
        assert asyncio.run(providers._llm_rephrase("Why?", "en", "[DOSE]")) is None
        assert (stats.attempts, stats.retries, stats.reported) == (2, 1, 1)
        assert stats.total_tokens == 48 and stats.reason == "measurement"
