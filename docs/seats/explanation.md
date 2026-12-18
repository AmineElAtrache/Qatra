# Seat · Explanation

The app, Telegram, and WhatsApp use `ask_qatra` in
`backend/app/services/explain.py`. It selects English, French, Arabic or
Latin-script Darija from the question. The API accepts `en`, `fr`, `ar` and
`darija` as explicit language overrides. Telegram can supply a language code.
Each reply contains the four translations, and `answer` equals the selected one.

## Stored evidence

- The app loads the owner's latest recommendation and the plot's latest
  satellite analysis summary. Without a recommendation, the API returns
  `from_recommendation_id: null` and can still explain a saved comparison.
- Run `alembic upgrade head` from `backend` before starting a standalone API.
  Compose runs this on startup. Migration `0004_satellite_analysis` adds
  a nullable JSON column to `plots`. Existing plots start without comparisons.
- `POST /api/v1/plots/{public_id}/satellite-analysis` saves the report status,
  temporal comparison and missing-data reasons. A later unsuccessful report
  replaces the previous result. Editing the polygon clears the comparison.
  Recommendation history stays unchanged.
- Messaging webhooks use the existing shared offline snapshot at
  `backend/artifacts/last_stored_state.json` by default. Saving a recommendation
  or asking about a saved recommendation updates that snapshot. An analysis
  refreshes the snapshot only when its plot matches. This snapshot does not
  identify an individual sender's plot.

## Grounding rules

`grounding.py` translates known validator, weather and satellite reason codes.
Unknown codes and free text are never quoted. Missing inputs stay unknown.
A validation hold suppresses all irrigation doses, including legacy nested values.
Satellite, missing-data and spray replies use templates. A stored spray block
is attributed to wind only when the record includes `wind_blocks_spray`.
It does not prevent a separate explanation of a validated irrigation dose.

`LLM_config` selects `gemini`, `grok` or `local` (Ollama). For greetings and
general conversation the provider receives the question and a description of
what Ask can help with. Recognized standalone name introductions stay local.
For eligible irrigation questions the provider receives the question and
available field names such as `[DOSE]` and `[ETC]`. The backend inserts the
saved values, units and translated labels locally. Missing, repeated or unknown
fields and generated measurements trigger a local fallback. The `source`
field identifies the provider, a local `template` or a `fallback` for the
selected language. Other languages use the local replies.
Gemini uses `API_KEY_gemini`; Grok uses `GROK_API`.

For a question such as “Comment le NDVI et le NDMI ont-ils évolué ?”, Ask
reads `temporal_comparison.ndvi_change` and `temporal_comparison.ndmi_change`
independently. It preserves the stored signs and zeroes. A single valid reading
can be shown separately. The recommendation's `ndwi` field contains Gao NDMI.
Ask never subtracts observations, estimates missing values, fetches imagery,
or infers crop stress from an index. FAO and INRA reference summaries are
qualitative and localized. Ask runs without Ollama.

## Verification

From `backend`, run `python -m pytest -q tests/test_ask_qatra.py tests/test_explanation_grounding.py tests/test_backend_access.py`.
The tests use stored fixtures and an in-memory database.
