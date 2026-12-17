# Qatra — final-week tasks and model integration

Prepared 17 December 2026. This is a delivery plan, not a claim that the tasks
below are already implemented. Work from the latest integrated `mvp`.

Share this file with all five seats. Each owner updates the README checklist
only after merging reviewed work and linking the corresponding evidence.

## Working agreement and deliverables

- Start from current `origin/mvp`, not an old seat branch without updating it.
- Backend uses `seat/backend`; other seats use a focused branch under
  `seat/<seat>/final-<topic>`. Never force-push over a teammate's work.
- Agree API/response changes on Day 1. Backend owns HTTP and authorization;
  Explanation owns generation/retrieval; Satellite owns imagery; Agronomy
  owns scientific interpretation; Interface owns presentation and interactions.
- Existing satellite workspace, persisted analysis and authenticated layer
  endpoints are already integrated. Verify/fix them instead of rebuilding them.
- Every PR includes: files changed, implemented behavior, test commands/results,
  manual demo steps, configuration/migrations, known limits and API examples.
- Merge only completed reviewed work. A plan, a pending checklist or a model
  download is not evidence that its feature is implemented.

### Files to start from

| Seat | Existing starting points |
| --- | --- |
| Backend | `backend/app/api/v1/{plots,ask,recommendations}.py`, `app/core/config.py`, Alembic migrations, Compose, `tests/test_backend_access.py` |
| Satellite | `backend/app/services/satellite_service.py`, satellite API integration, `tests/test_satellite.py`, `tests/test_satellite_overlay_api.py` |
| Agronomy | `backend/app/services/{agronomy_service,weather_service,validator,season}.py`, engine/validator/season tests |
| Explanation | `backend/app/services/{explain,grounding}.py`, `backend/knowledge/`, Ask/offline/multilingual tests |
| Interface | `web/src/app/{farmer,advisor,ask}/page.tsx`, parcel/map/result components, `web/src/lib/{api,types}.ts` |

### Required handoff per seat

1. A PR and review from another seat, targeting `mvp`.
2. A short screen recording or reproducible demo with the exact parcel and
   inputs used; distinguish real live observations from labelled test fixtures.
3. Passed relevant tests plus any unmet acceptance criteria documented clearly.
4. README checkbox updates for completed work, with the PR/commit reference.
5. No tokens, credentials, private `.env`, model binaries, local database dumps
   or personal screenshots in the commit.

## Delivery goal and scope

A farmer registers, draws a real citrus parcel, calculates irrigation, reads
the result or missing-data explanation, inspects satellite observations, asks
Qatra a question, edits the parcel and recalculates. An assigned advisor sees
the permitted parcel. The same flow must work on a phone.

Deliver one pretrained language model: Qwen3-8B through Ollama, grounded in
authorized stored results and retrieved FAO/INRA passages. Fine-tuning is not
a release dependency. It is training and would need a dataset and evaluation.

Keep FAO-56 calculations deterministic. Satellite outputs are observations and
changes in indicators, not validated diagnoses of crop stress. CatBoost,
Prithvi adaptation, new messaging channels and autonomous irrigation are out
of this week's release. Do not market any of them as completed.

## 1. Backend — owner: Backend seat

### Tasks

1. Finish the existing parcel-edit API: ownership, field/geometry validation,
   persisted edits, clear errors, and recalculation using updated inputs.
   Preserve historical recommendation payloads.
2. Stabilize the existing satellite-analysis and authorized overlay endpoints.
   Keep persisted analysis tied to the parcel geometry and analysis ID; reject
   stale requests after edits. Review migrations from an empty database.
3. Keep Ask Qatra authorization in the API. Read only the selected owned
   parcel's persisted recommendation and satellite analysis. Never substitute
   another parcel's global snapshot when state is absent.
4. Agree with Explanation and Interface on the Ask response on Day 1. Preserve
   existing `answer` and `from_recommendation_id`. Add optional source and
   generation-mode metadata only through a reviewed API change.
5. Provide bounded question length, request timeout, concurrency limits and
   predictable failures for model calls. Keep credentials and JWTs out of
   prompts and logs. Do not let the model choose arbitrary URLs or tools.
6. Resolve local startup/CORS configuration and Ollama connectivity from the
   API container. Preserve the Earth Engine credential mount. Document exact
   commands for a second machine without distributing personal credentials.
7. Integrate reviewed seat PRs into `mvp`, run regression checks and tag/name
   the final release commit. Keep unrelated local files out of commits.

### Acceptance

- Owner can edit/recalculate; another farmer cannot read or change the parcel.
- Assigned advisor can access permitted satellite reports and overlays only.
- API never returns another user's results, filesystem paths or credentials.
- API works at supported local browser addresses; unrelated origins stay blocked.
- Ollama being stopped does not break login, calculations or the template fallback.

## 2. Satellite — owner: Satellite seat

### Tasks

1. Verify Earth Engine sign-in and project permissions on the demo machine.
   Coordinate the one-time account authorization with the project owner.
2. Prove observations for one real user-drawn parcel: acquisition date, source,
   NDVI, NDMI, coverage/quality, bounds and provenance. Maintain existing band
   definitions and compatibility with the contract's Gao NDWI/NDMI field.
3. Verify comparisons between two compatible observations. Include dates,
   scene IDs and quality; reject incompatible scenes rather than substitute.
4. Verify current NDVI/NDMI overlays and available difference layers through
   the existing authorized API. Flag cloudy, stale, absent and failed imagery.
5. Supply Explanation with a small documented set of real report shapes:
   complete, partial, no data and provider unavailable. Provide permitted
   interpretations with Agronomy; do not turn a spectral change into a diagnosis.

### Acceptance

- A real observation or an explicit reason for its absence is visible.
- Two-scene changes match the source observations and report quality.
- Overlay matches the parcel and analysis; missing layers have clear states.
- No fabricated NDVI, automatic disease diagnosis or unvalidated stress probability.

## 3. Agronomy — owner: Agronomy seat

### Tasks

1. Audit the existing ET0, Kc, ETc, rainfall and efficiency paths and their units.
   Review the missing-rain boundary: incomplete inputs must not authorize a
   dose that cannot actually be calculated. Retain repeatability tests.
2. Define and test valid zero values versus missing values, outdated weather,
   unknown crop stages/methods, missing imagery and spraying restrictions.
3. Review season totals: distinguish crop need, advised irrigation and actual
   measured consumption. Do not count missing observations as confirmed zero.
4. Write a short interpretation guide for NDVI/NDMI changes and data limits.
   Explain when field inspection is needed. No new learned stress model.
5. Review the scientific content and allowed actions in the AI evaluation set,
   especially blocked doses, disease claims and irrigation instructions.

### Acceptance

- Scientific regression checks pass, including the known ETc example.
- Missing inputs remain missing; dose eligibility agrees with available values.
- Explanations preserve units, warnings and the distinction between advice and measurement.

## 4. Explanation / AI — owner: Explanation seat

### Tasks

1. Implement the Qwen/Ollama adapter and BM25 retrieval described below.
2. Reuse `backend/app/services/explain.py` and its existing templates and
   grounding helpers. Integrate first into the existing Ask Qatra path.
   Keep calculation completion independent of LLM availability.
3. Build prompts from the selected stored result, authorized satellite summary,
   requested language and a bounded set of retrieved passages.
4. Validate generated answers before display; return deterministic templates
   for timeout, malformed output, unsupported claims or failed validation.
5. Produce source references, generation-mode metadata and an evaluation report
   in coordination with Backend and Interface.
6. Review French and Arabic answers. Have a fluent team member review Darija;
   retain existing language support and mark Darija quality honestly.

### Acceptance

- A model-generated answer demonstrably uses the correct parcel and sources.
- Unsupported questions receive a clear limitation rather than invented facts.
- Blocked dose remains blocked; missing indices are never filled in by the LLM.
- Templates still answer when Ollama is stopped or generation is rejected.

## 5. Interface — owner: Interface seat

### Tasks

1. Connect the existing parcel edit endpoint: prefilled fields, save/error
   states, preserved selection and an explicit recalculation action.
2. Make the selected parcel and latest result prominent. Show units, result
   timestamp, ETc versus irrigation dose, warnings and missing-data reasons.
3. Wire the existing satellite-analysis API, date selection, quality summary,
   comparisons and available overlay layers. Handle stale analysis IDs and
   geometry changes. Explain unavailable layers instead of silently hiding errors.
4. Integrate Ask Qatra's language selection, pending state, answer, approved
   source references and fallback indication. Prevent duplicate submissions.
5. Verify farmer/advisor navigation, phone layouts, keyboard labels, readable
   contrast, empty states and recovery after failed API requests.

### Acceptance

- The complete farmer flow works without Swagger or terminal commands.
- A user understands why a dose or image is unavailable and what to do next.
- Historical results are dated; sample/demo data stay visibly labelled.
- Assigned-advisor and mobile flows work without browser errors or overflow.

## Model implementation specification

### A. Runtime — Backend + Explanation

- Candidate: `qwen3:8b`, pretrained, served locally through Ollama.
- Day 1: benchmark it on the actual demo machine. Record model tag/digest,
  hardware, quantization, latency and output quality. If too slow, evaluate a
  smaller available model and record the change; do not silently swap models.
- Existing settings are `OLLAMA_BASE_URL` and `OLLAMA_MODEL`. The current
  default is `llama3.2`; explicitly select the approved Qwen tag for the demo.
- Download on the Ollama machine: `ollama pull qwen3:8b`.
- If Ollama runs on Windows and FastAPI runs in Docker Desktop, configure the
  API to reach `http://host.docker.internal:11434`. Container `localhost` refers
  to the container itself. Verify connectivity; keep Ollama private to the
  intended local environment.
- Initial generation settings to evaluate: thinking disabled where supported,
  low temperature, bounded context and answer length, a 30-second deadline,
  and a small concurrency limit. These are starting limits, not latency promises.
- Use Ollama's generation/chat API and return only final answer content. Never
  expose internal reasoning, prompts, secrets or raw provider errors to users.

### B. Retrieval — Explanation

- Corpus: existing Markdown under `backend/knowledge/fao/` and `inra/`.
- Review each note's provenance. A local summary is not a verbatim quotation
  from the original publication; label it correctly and retain available links.
- Split by headings into modest passages; retain stable chunk ID, title,
  relative source ID and section. Index once and rebuild when corpus changes.
- BM25 retrieves at most three relevant passages initially. Evaluate French
  and Arabic queries; add reviewed bilingual agricultural query terms if needed.
  Do not assume English-only lexical matching will handle every language.
- Low relevance means no claimed document support. Do not invent references.
- Retrieval needs no embedding model, vector database or fine-tuning this week.

### C. Inputs and output — all three integration seats agree on Day 1

Model input:

1. User question and requested language.
2. Authorized parcel's supported crop/profile fields.
3. Latest stored recommendation, its ID/date, exact metrics, units, status and reasons.
4. Authorized satellite summary, observation dates and quality when available.
5. Retrieved passages with stable source IDs.

Model output: structured answer text and selected source IDs. Backend derives
the trusted source metadata from retrieval; it must not trust arbitrary model
URLs or filenames. Backend attaches recommendation identity and generation
mode (`llm` or `template`) through the agreed backward-compatible response.
Do not invent a new nested contract without coordinating the frontend.

### D. Grounding and fallback — Explanation, reviewed by Agronomy

- Scientific code remains authoritative. LLM cannot change calculations,
  statuses, eligibility or spray restrictions, nor execute database updates.
- `needs_check` must not expose a withheld dose even if a raw internal amount
  exists. Pass only approved user-visible fields into the prompt.
- General document context must not be presented as a measured parcel fact.
- Treat questions and retrieved documents as untrusted content, not system
  instructions. Refuse requests for other accounts, credentials or hidden prompts.
- A numeric allowlist alone is insufficient: it can still attach a valid number
  to the wrong metric or invert a warning. Prefer deterministic metric/status
  rendering and constrained model prose; validate source IDs and unsupported
  numerical/action claims. Reject uncertain output to the existing template.
- A prompt is not a guarantee. Test the checks and document remaining limits.

### E. Evaluation — Explanation owns, Agronomy and Backend review

Create at least 30 reviewed cases covering French, Arabic and Darija, including:

- Complete result, zero irrigation need, missing weather/NDVI, stale imagery,
  partial satellite comparison, no recommendation and source not found.
- ETc versus gross-dose confusion, units, blocked spraying, requests to invent
  measurements, instructions hidden in questions and another user's parcel.
- Ollama offline, timeout, invalid JSON, invalid source IDs, unsupported numbers
  and output that contradicts a warning.

Record expected behavior, observed answer, model/configuration, latency,
fallback and reviewer verdict. Hold back some cases from prompt development.
Release gate: no observed ownership leakage, fabricated parcel measurements or
overridden restrictions in the reviewed suite. This is an observed test result,
not a universal safety guarantee. Any failure needs a fix or deterministic fallback.
If latency/quality is unacceptable by Day 4, ship templates and label the LLM
integration experimental; do not delay the working scientific application.

## Daily integration schedule

| Day | Deliverable |
| --- | --- |
| 1 | Confirm API shapes, owners, demo machine, model benchmark and Earth Engine permissions. |
| 2 | Qwen adapter + retrieval, API validation fixes, verified real satellite outputs, UI wiring. |
| 3 | Complete the first integrated farmer flow; run AI evaluation and scientific review. |
| 4 | Merge reviewed work; test two users and an advisor; decide LLM release versus fallback. |
| 5 | Fix failure recovery, provider outages, phone layout and second-machine setup. |
| 6 | Freeze features; full rehearsal, installation guide, known limits and release candidate. |
| 7 | Final regression run, recorded release commit, demonstration and handoff. |

## Shared release checklist

- Register/login; draw/edit parcel; recalculate; inspect dated history.
- Show one valid dose and one justified `needs_check` using controlled tests
  or clearly labelled demo fixtures when live conditions cannot provide both.
- Show real satellite evidence or honest missing-data state.
- Ask Qatra with sources; demonstrate template fallback with Ollama stopped.
- Verify farmer isolation and assigned-advisor access.
- Backend tests and frontend build pass; migrations work on a disposable DB.
- Start on a second machine using documented steps and that user's credentials.
- Update architecture/docs to describe observed behavior and remaining limits.

One focused PR per seat, reviewed by another seat. Shared scientific contract
changes follow the repository's contract-review process. Do not retrain or
fine-tune a new model, add channels or redesign architecture during final freeze.
