"""Exercise the configured Ollama endpoint with synthetic evidence only."""
import asyncio
import json
import platform
from time import perf_counter

import httpx

from app.services.ask import qwen, telemetry
from app.services.ask.orchestrator import AskOrchestrator


async def main():
    if not qwen.enabled():
        raise SystemExit("Set LLM_config=local and OLLAMA_MODEL=qwen3:8b first.")
    tag = qwen.settings.ollama_model
    url = qwen.settings.ollama_base_url.rstrip("/")
    info = {"cpu": platform.processor(), "system": platform.system(), "tag": tag}
    try:
        async with httpx.AsyncClient(timeout=4) as client:
            tags = (await client.get(url + "/api/tags")).raise_for_status().json()["models"]
            model = next((m for m in tags if m["name"] == tag), {})
            info.update(digest=model.get("digest"), quantization=model.get("details", {}).get("quantization_level"))
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        info["tags"] = "unavailable"
    print(json.dumps(info))
    state = dict(status="show_dose", display_dose=4.7, etc_mm=3.15, effective_rain_mm=1.5,
                 irrigation_method="drip", spray_blocked=True, reasons=["wind_blocks_spray"])
    for lang, question in [("fr", "Irrigation et pluie utile ?"), ("ar", "ما هي كفاءة الري؟"),
                           ("darija", "Chno lfar9 bin ETc w doza?")]:
        started = perf_counter()
        with telemetry.observe() as stats:
            result = await AskOrchestrator("fixture-citrus", 7).ask(
                question, lang, state, recommendation_id=42, profile={"crop": "citrus"})
        print(json.dumps(dict(language=lang, ms=round((perf_counter() - started) * 1000, 1),
                              mode=result.raw_response["generation_mode"], reason=stats.reason,
                              sources=result.raw_response["sources"], answer=result.answer), ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
