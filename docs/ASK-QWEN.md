# Explanation handoff · Ask Qatra

This implements section 4 of the final-week plan. Qwen is experimental and opt-in.
The current provider defaults are unchanged. No database or HTTP schema migration.

## Configuration and demonstration

From the repository root on Windows with backend dependencies installed, use a fresh PowerShell session.

```powershell
Set-Location backend
$env:PYTHONPATH='.;app/agent-ai-ask/src'
$env:LLM_config='local'
$env:OLLAMA_MODEL='qwen3:8b'
$env:OLLAMA_BASE_URL='http://127.0.0.1:11434'
..\.venv\Scripts\python.exe -X utf8 -m scripts.benchmark_qwen
```

Run once offline, then on the demo host with Ollama serving the approved tag
(`ollama pull qwen3:8b` if needed). For an API container on Docker Desktop
use `http://host.docker.internal:11434` and pass the same model and provider
settings to the API. Keep the endpoint private. Record hardware including GPU/RAM,
digest, quantization, latency, language quality, mode and citations before enabling.
A successful live run should show `llm` with a relevant section. A template
result alone does not verify the model. Set `LLM_config` to an empty string
to disable generation.

The script uses synthetic citrus plot `fixture-citrus`, owner 7, recommendation 42,
drip, ETc 3.15 mm, effective rain 1.5 mm, displayed dose 4.7 mm and spraying
blocked by wind. Inputs exercise rendering only. They are not field measurements
or recomputed agronomy examples.

For the API demonstration run the HTTP test below. Its separate SQLite fixture
has two owners, MA-001 (2.75 mm), PRIVATE (91.23 mm), and a partial comparison
from 2026-11-01 to 2026-11-10. It simulates the model and verifies a 404 for
the other owner before generation, plus attribution in history.

```http
POST /api/v1/plots/MA-001/ask
Content-Type: application/json

{"language":"fr","question":"Irrigation et pluie utile ?"}
```

With owner authentication, read `answer.answer` and `from_recommendation_id`
as before. The simulated success returns `generation_mode="llm"` and
`sources[0].id="fao/02_water_balance.md#effective-rain"`. Display the title
and section as a local summary. The optional URL can be null. A rejected draft
returns `generation_mode="template"`, `answer.source="fallback"` and no
citations. A deterministic route skips the provider entirely.

## Scope and review

- BM25 indexes level-two sections of the existing FAO and INRA Markdown notes,
  excluding README files. File size and modification time invalidate the cache.
  A small agricultural vocabulary and score threshold limit matches to three.
  Exact supported headings map to localized explanations. New headings require
  review. The notes are project summaries. The current files lack primary links.
  The revised FAO notes in #16 can supply a document-level FAO link.
- Qwen selects a localized sentence and matching section from constrained choices.
  Only the renderer supplies measurements, warnings and eligibility. The server
  checks the exact pair and rejects extra fields. No free-form advisory text.
  Thinking off, temperature 0.1, 4096 context tokens, 180 output tokens,
  existing 30-second deadline and two concurrent requests per event loop.
- Unsupported chat, missing evidence, blocked doses and satellite questions stay
  deterministic. Qwen mode skips model-based conversation history. Keyword
  screening is incomplete and cannot enforce ownership. Authorization stays in
  the API. Never put credentials into questions. Generic provider behavior remains
  unchanged for other tags.
- French and Arabic spot checks covered ETc versus dose, rain, zero, missing
  weather and spraying restrictions. The comparison now explicitly distinguishes
  crop demand from gross irrigation. Darija Latin spelling and phrasing need
  fluent review. Backend, Agronomy and Interface review remain pending.

## Verification

```powershell
..\.venv\Scripts\python.exe -m pytest -q -k 'ask or explain or explanation or backend_access or qwen'
..\.venv\Scripts\python.exe -m pytest -q tests/test_backend_access.py::test_ask_qwen_authorized_evidence_only
$env:QATRA_EVAL_REPORT='../docs/ASK-QWEN-EVALUATION.md'
..\.venv\Scripts\python.exe -m pytest -q tests/test_qwen_evaluation.py
```

227 targeted tests passed with one Starlette deprecation warning. The 43
retrieval and evaluation tests also passed against a temporary copy of #16's
notes. [35 synthetic scenarios](ASK-QWEN-EVALUATION.md) include injected
provider errors and four holdouts. Automated checks found no ownership leak,
invented measurement or overridden restriction in the tested paths. Human
review and live quality evaluation remain open.

On Windows, Intel64 Family 6 Model 140, the local tags endpoint was unavailable.
Real HTTP fallback took 2069.7 ms (French), 2044.9 ms (Arabic), 2082.5 ms
(Darija). All three returned template answers without citations. Model digest,
quantization and inference latency could not be measured.
