# Assumptions (MVP)

- First crop: citrus in Morocco.
- Dose comes from FAO-56 code, never from the language model.
- Disease label for v1 is `fungal_risk` (not mildiou / oïdium).
- Wind at or above 15 km/h, or unknown wind, sets `spray_blocked = true`.
- Optical satellite older than 10 days or under 70 % valid pixels → `needs_check`.
- Missing NDVI stays `null`; radar (Sentinel-1) is a confidence flag, not a fake NDVI.
- Mapping: Leaflet + OpenStreetMap (no Mapbox token).
- Satellite: Copernicus Data Space first; Earth Engine only if eligible.
- LLM: Ollama local; offline sentence templates if the model is down.
- Speech: Piper or Web Speech; always send text with audio.
- Notifications: web push / in-app, or Telegram Bot (not WhatsApp Cloud API for MVP cost).
- A zero is a measurement, a missing value is not. Rain 0 mm gives a dose;
  rain unknown gives no dose and `needs_check` (`missing_rain`,
  `dose_not_computable`). Negative or non-finite inputs are reported as
  `invalid_*`, never clamped.
- `show_dose` requires a dose the engine actually computed, in addition to
  fresh weather and imagery.
- Season totals keep the estimated need (`etc_mm`), the advised water
  (`water_advised_mm`) and reported applied water (`water_applied_mm`) apart.
  Gaps are counted (`days_*`), never added as zero.
- Reading NDVI/NDMI changes: see `docs/agronomy-interpretation.md`.
