# Qatra

## Final delivery — team handoff (17 December 2026)

**Start here:** [full final-week tasks, model specification, acceptance criteria and daily schedule](docs/FINAL-WEEK-TASKS-AND-MODELS.md).
Each seat owns its checklist below. Open a focused PR against `mvp`, have
another seat review it, and attach test results and reproduction steps.
Checkboxes represent remaining work, not completed features.

### Current implementation

- Public accueil, login/registration, farmer and advisor workspaces.
- Parcel creation and owner-scoped editing APIs; deterministic irrigation
  calculations, stored history, validation warnings and season summaries.
- The routine dose is a simplified daily ETc-minus-rain estimate; it does not
  use measured soil state or recorded applied irrigation. Daily m³ is derived
  from the displayed dose and plot area, not metered water use.
- Satellite observations, analysis workspace, authenticated map layers and
  optional per-analysis explanations in French, Arabic or English. Live
  availability depends on credentials, project permissions and image quality.
- Ask Qatra uses Gemini by default when its private API key is configured;
  deterministic grounded answers remain the fallback. Qwen generation and
  BM25 integration are remaining work.
- In-app notifications and optional, demo-account-only Telegram delivery are
  wired; activation requires local Bot API credentials. Full multi-user
  messaging and server-generated voice notes are not final-release commitments.

### Run the latest `mvp` after pulling

In an existing checkout:

```powershell
git switch mvp
git pull --ff-only origin mvp
```

From the repository root, copy the safe template only if the machine does not
already have a local `.env`:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up --build -d
docker compose exec api python -m app.workers.seed_ma001
docker compose ps
```

Open [the web app](http://localhost:3000); the labelled sample is at
[/demo](http://localhost:3000/demo). The local seed accounts are
`farmer@example.com` and `advisor@example.com`, both with password `demo-demo`;
these are development-only credentials. Live satellite access and cloud-model
answers need that machine's own credentials. Without them, the app still runs
with missing-data explanations and deterministic Ask Qatra templates. Never
commit or send `.env`.

Run automated checks separately:

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -e .\app\agent-ai-ask
.\.venv\Scripts\python.exe -m pytest -q
Set-Location ..\web
npm ci
npm test
npm run build
```

Use Python 3.12 and Node 22.18 or newer for these checks. Full setup notes,
optional services and shutdown behavior are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#run-locally).

### Remaining — Backend (your seat)

- [x] Fix local CORS for localhost/127.0.0.1 on ports 3000/3001; six regression cases cover accepted local origins and rejected unrelated sites (`backend/tests/test_cors.py`).
- [x] Run parcel edit, geometry, ownership, advisor and stale-analysis regression checks (`backend/tests/test_backend_access.py`).
- [ ] Verify clean-database migrations, repeatable startup and credential mounts.
- [x] Add backward-compatible Ask generation-mode metadata matching the existing web types; keep retrieved sources optional until RAG is integrated.
- [x] Bound model calls to two concurrent requests per API event loop and a 30-second overall deadline; preserve template fallback.
- [x] Cover per-plot and cross-user Ask isolation in backend regression tests.
- [ ] Verify Ollama connectivity from Docker and clean-database migrations on the demo environment.
- [ ] Integrate remaining reviewed seat work, collect final checks and record the release commit.

### Remaining — Satellite

- [ ] Resolve and verify Earth Engine account/project access on the demo machine.
- [ ] Demonstrate real parcel NDVI/NDMI, image dates and quality metadata.
- [ ] Verify compatible two-date comparisons and authorized overlays in the workspace.
- [ ] Test missing/cloudy/stale imagery and invalid or stale layer requests.
- [ ] Give Explanation reviewed report examples and interpretation limits.

### Remaining — Agronomy

- [x] Audit missing rainfall, ET0, zero values and dose-display eligibility together; missing rain blocks the dose, 0 mm does not (PR #11, `backend/tests/test_agronomy_final.py`).
- [x] Verify formulas, units, efficiency, repeatability and seasonal completeness: ETc 3.15 mm, FAO-56 Example 18 ET0 ≈ 3.9 mm/day, replay and season counters (`backend/tests/test_engine.py`, `backend/tests/test_agronomy_final.py`).
- [x] Test missing/stale inputs, unknown stage/method and spraying restrictions (PR #11, `backend/tests/test_agronomy_final.py`).
- [x] Review satellite-change wording and AI answers for scientific correctness: wording guide (`docs/agronomy-interpretation.md`), FAO/INRA reference pages aligned with the engine and locked by `backend/tests/test_agronomy_knowledge.py`.
- [x] Distinguish estimated need/advised water from actual measured consumption (`etc_mm`, `water_advised_mm`, `water_applied_mm`; PR #11).

### Remaining — Explanation / AI

- [ ] Benchmark and integrate pretrained `qwen3:8b` through Ollama into Ask Qatra.
- [ ] Add BM25 retrieval over reviewed FAO/INRA Markdown with source IDs.
- [ ] Ground prompts only in authorized stored facts, quality states and passages.
- [ ] Validate output/source IDs and retain templates for offline/timeout/rejection.
- [ ] Evaluate at least 30 reviewed multilingual cases, including unsafe/unsupported requests.
- [ ] Record latency, model version, reviewer results and fallback behavior.

### Remaining — Interface

- [x] Finish end-to-end parcel editing and explicit recalculation after saving (PR #12; re-verified on `mvp` at 390 px: edit → outdated banner → Recalculer → banner gone).
- [ ] Verify satellite workspace dates, comparisons, quality states and all available layers. Only the unavailable states were verified (no Earth Engine in the test environment); live dates, comparisons and layers still need the demo machine.
- [x] Surface API failures and stale analysis; do not silently show empty results. Server unreachable → honest message and "Réessayer" on farmer, Ask and satellite pages, no false "Aucune parcelle"; stale analysis already rejected (409).
- [x] Connect AI answer/source/fallback metadata once the API shape is agreed (PR #12, #13): language selector, generation mode shown, sources listed when returned.
- [x] Verify languages, mobile layout, loading/empty states, history dates and advisor flow: Playwright at 390 × 844 on farmer, Ask, satellite, advisor; no horizontal overflow, no unlabelled control, empty states for a new account, dated history, assigned advisor sees the plot, Arabic text right-to-left. Not yet checked on a physical phone.

### Model scope for this release

| Component | Final-week scope | Owner |
| --- | --- | --- |
| Qwen3-8B / Ollama | Pretrained inference, authorized context, evaluated explanations | Explanation + Backend |
| BM25 | Retrieve relevant FAO/INRA notes; no embedding model needed | Explanation |
| FAO-56 | Existing deterministic calculations remain authoritative | Agronomy |
| NDVI/NDMI | Real observations and changes; no automatic stress diagnosis | Satellite |
| CatBoost / Prithvi | Deferred experiments, not release dependencies | Satellite + Agronomy later |

No fine-tuning is required this week. It is a form of training and needs its
own examples and evaluation. If Qwen quality or latency is unacceptable by
Day 4, release the working template path and label model generation experimental.

### Before merging the final release

- [ ] Farmer: register, draw, edit, calculate, inspect history and ask a question.
- [ ] Advisor: assigned parcel visible; other farmers' private parcels inaccessible.
- [ ] Show successful calculation and honest `needs_check`; label fixtures as examples.
- [ ] Show real satellite data or a clear provider/quality reason for missing data.
- [ ] Stop Ollama and demonstrate Ask fallback without breaking calculations.
- [ ] Backend suite, frontend production build and CI checks pass.
- [ ] Test installation on a second machine using its owner's credentials.
- [ ] Publish the release commit, known limitations and demo instructions.

Run checks from the appropriate directory:

```text
cd backend
python -m pytest -q
```

```text
cd web
npm ci
npm run build
```

Follow the [Earth Engine startup guide](docs/satellite-earth-engine.md) for live
imagery. Credentials, `.env` and local databases do not transfer through Git.
`make up` preserves the GEE override when configured; bare `docker compose up`
does not automatically select the specially named GEE override file.

### Telegram notifications

Set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, and
`TELEGRAM_LANGUAGE=darija` in the ignored local `.env`; keep the bot token
private. Telegram must be configured to deliver updates to the publicly
reachable HTTPS endpoint `/api/v1/telegram/webhook`; a laptop's `localhost`
URL is not reachable by Telegram. Run the latest database migration, sign in
as a farmer, and choose
**Créer le lien de connexion** in the farmer workspace. Open the short-lived
link, press **Start** in the bot, then refresh the connection status. This
links that private Telegram account to the signed-in farmer and opts them in
to their own recommendation alerts. Disconnecting Telegram removes that link
and opts the farmer out.

The old `TELEGRAM_CHAT_ID` plus `TELEGRAM_DEMO_ACCOUNT_EMAIL` route remains as
a shared-chat fallback for the configured demo farmer. Linking another
farmer's private Telegram account does not send their parcel alerts to the
demo chat. `NOTIFICATION_CHANNEL=telegram` can remain set for the demo route;
linked private chats receive Telegram notifications individually. Never commit
`.env` or paste bot tokens into GitHub.

The remaining sections describe the original product vision and project
background; they must not be read as proof that every planned feature exists.
The [architecture snapshot](docs/ARCHITECTURE.md) is historical and must be
updated by the final-release owner after checking the integrated code.

Documentation de soutenance, en français : [docs/Qatra-Documentation.pdf](docs/Qatra-Documentation.pdf).

Qatra is a precision-agriculture decision platform for citrus plots in Morocco.

A farmer draws a plot. Each day the system produces three outputs for that plot:

1. **Irrigation.** How much water the crop still needs, from a water-balance calculation.
2. **Canopy.** A Sentinel-2 reading (NDVI and NDWI), with the image date and a quality flag. If clouds hide the plot, a Sentinel-1 scene is recorded and confidence goes down.
3. **Spray window.** A weather-based disease-risk alert, a spray volume from the plot area, and a block when the wind is too strong.

The farmer reads this on a phone website and via Telegram or a web notification, as text and as a Darija voice note. An advisor sees the same plots on a dashboard: vigor, who to visit, and the season’s water total.

The planned language-model integration will explain numbers that code has
already computed. Current answers use deterministic multilingual templates.
The dose, the index, and the spray rate stay in the agronomic code.

Five people build it, at the same level. Module M352, Advanced AI Engineering.

## Users

**Farmer.** Registers, draws a plot, enters the citrus stage, irrigation method, last watering, and an optional spray product. Reads today’s card. Asks a question on the site or on Telegram. The opted-in demo account receives a Telegram message after every recommendation run.

**Advisor.** A cooperative or ORMVA adviser follows many plots: a vigor map, a visit list, and a season water total.

## Technologies

| Piece | Choice | Cost / note |
| --- | --- | --- |
| Mapping | Leaflet + OpenStreetMap | Free. Map display and plot boundary drawing. Replaces Mapbox. |
| Satellite imagery | Sentinel-1 / Sentinel-2 via Copernicus Data Space | Free under conditions. Google Earth Engine remains an option for eligible non-commercial research. |
| Conversational API | Gemini by default (`LLM_config=gemini`) | Requires the private `API_KEY_gemini`; Qatra retains deterministic grounded fallback answers. |
| Speech | Piper or Web Speech API | Free locally. Test voice quality before choosing for Darija. |
| Notifications | Built-in web notifications, or a Telegram Bot | Free alternative to WhatsApp Cloud API, which can incur costs. |
| Web | Next.js, TypeScript, Leaflet | One site for the phone and the laptop. |
| API | Python, FastAPI | Orchestrator, water balance, validator, explanation. All routes live under `/api/v1`. |
| Database | PostgreSQL + PostGIS | Farmers, plot polygons, area, weather, satellite indices, recommendations. |
| Queue | Redis | The daily job. |
| Auth | JWT, bcrypt | Register and login. Farmer and advisor roles. Rate limit on the public auth routes. |
| Weather | Open-Meteo | Temperature, humidity, wind, rain, solar radiation. The basic forecast needs no key. |
| Evapotranspiration | FAO-56 Penman-Monteith | Reference evapotranspiration (ET0) from the weather inputs. |
| Crop water use | FAO-56 crop coefficient | `ETc = Kc × ET0`. Kc depends on the citrus stage. |
| Radar fallback | Sentinel-1 | Used when valid optical pixels are under 70 percent. NDVI stays empty. |
| Water productivity | FAO WaPOR | Later layer for evapotranspiration over Morocco. |
| Documents | FAO-56, INRA, public ministry bulletins | Pages the explanation can quote. They do not replace the formula. |
| Retrieval | Small FAO and INRA folder | Ask Qatra answers from the validated result plus those pages. |
| Containers | Docker Compose | API, PostGIS, and Redis on one command. |
| Tests and deploy | GitHub Actions | The daily-workflow test on every pull request. |
| Metrics | Prometheus and Grafana | API metrics at `/metrics`; Grafana at `http://localhost:3001`. Set `GRAFANA_ADMIN_PASSWORD` in `.env` before starting the stack. |

Deep learning is a later stress model, after field labels exist. The first dose is the reviewed water-balance engine. Sensors are out of this build.

## Architecture

```mermaid
flowchart TB
  web[Leaflet web app]
  advisor[Advisor pages]
  tgUser[Telegram or web notify]
  api[FastAPI /api/v1]
  orch[Daily orchestrator]
  sat[Agent Satellite]
  meteo[Agent Meteo]
  agro[Agent Agronome]
  explain[Agent Explication]
  notif[Agent Interface]
  db[(PostGIS)]
  redis[(Redis)]
  cds[Copernicus Data Space]
  om[Open-Meteo]
  tg[Telegram Bot]
  llm[Gemini, Grok, or local Ollama]
  web --> api
  advisor --> api
  tgUser --> tg
  tg --> api
  api --> orch
  orch --> sat
  orch --> meteo
  orch --> agro
  agro --> explain
  explain --> notif
  sat --> cds
  meteo --> om
  explain --> llm
  notif --> tg
  orch --> db
  orch --> redis
```

One FastAPI service. The page and notifications both talk to that API. Redis queues the daily job. PostgreSQL with PostGIS stores farmers, polygons, weather, indices, and recommendations.

If Copernicus access is late, the satellite client reads one downloaded scene, and the live path says the image is missing. The rest of the pipeline still runs.

## Agents

```mermaid
flowchart LR
  orch[Orchestrator]
  meteo[Agent Meteo]
  sat[Agent Satellite]
  agro[Agent Agronome]
  valid[Validator]
  explain[Agent Explication]
  notif[Agent Interface]
  orch --> meteo --> agro
  orch --> sat --> agro
  agro --> valid --> explain --> notif
```

**Orchestrator.** Loads the plot, sees which inputs exist, calls weather, satellite, and agronomy, then the validator and the explanation, and stores the row. Built by the Backend seat.

**Agent Météo.** Pulls temperature, humidity, wind, rain, and solar radiation from Open-Meteo, each with a timestamp. Built by the Agronomy seat.

**Agent Satellite.** Fetches Sentinel-2 for the polygon, masks clouds, computes NDVI and NDWI, and writes the scene date plus the valid-pixel share. When valid pixels are under 70 percent, it fetches a Sentinel-1 scene, sets `radar_fallback` to true, and leaves the optical index empty. It renders a PNG vigor overlay. A daily worker refreshes active plots. Built by the Satellite seat.

**Agent Agronome.** Computes ET0 with Penman-Monteith. Crop water use is `ETc = Kc × ET0`. The root-zone balance then applies useful rain, water already given, and drip or surface efficiency. The same agent raises `fungal_risk` from temperature, humidity, and rain, computes a spray volume from plot area and the rate per 100 L, and blocks that spray when wind is above 15 km/h. The rule and the factors are stored with the alert. Until an agronomist names the citrus disease, the label stays `fungal_risk`. Mildiou and oïdium are vine and vegetable diseases, so they are not the citrus labels. Built by the Agronomy seat.

**Validator.** Stands in front of anything the farmer can see. `show_dose` requires a known stage, a known irrigation method, ET0 newer than 48 hours, and a satellite scene no older than 10 days. Otherwise the status is `needs_check`. Spray text is withheld when the wind rule fails. The computed millimetres stay stored either way. Built by the Backend seat.

**Agent Explication.** Writes Darija, French, Arabic and English from validated JSON and local FAO and INRA references. Ask Qatra on the web and Telegram uses the same stored results. The selected provider can answer greetings and help requests and phrase irrigation explanations. Qatra supplies the values and units locally. Satellite, missing-data and spraying replies use templates.

For native development, run `python -m pip install -r requirements.txt -e ./app/agent-ai-ask` from `backend`. See the [agent setup and extension guide](backend/app/agent-ai-ask/README.md).

**Agent Interface.** Sends the Telegram text and, when Piper or Web Speech returns audio, a Darija voice note. The web card is the same text. Built by the Interface seat.

## Daily workflow

```mermaid
flowchart TD
  cron[Daily job]
  wx[Fetch weather]
  sat[Fetch satellite and indices]
  et[Penman-Monteith and water balance]
  spray[Disease risk and wind check]
  valid[Validator]
  text[Explanation in three languages]
  voice[Darija voice note]
  save[Store recommendation]
  push[Web card and Telegram]
  cron --> wx --> et
  cron --> sat --> et
  et --> spray --> valid --> text --> voice --> save --> push
```

1. The worker loads each active plot.
2. Weather and satellite write their observations. Every value keeps its source, time, units, and quality. A missing image stays null.
3. Agronomy computes ET0, ETc, the deficit, the gross irrigation, the risk alert, and the spray decision.
4. The validator sets `show_dose` or `needs_check`, and allows or blocks the spray.
5. Explication writes the three texts. Interface adds the voice note.
6. The row is stored. The web card updates. The opted-in demo account receives a Telegram instruction after every run. An inbound Telegram question uses the same Ask Qatra path.

`POST /plots/{id}/recommendation` runs the same pipeline for one plot, so a demo does not wait for midnight.

### Water balance

`ETc = Kc × ET0`

ETc and ET0 are millimetres per day. Kc comes from a citrus table in code. Each value has a source comment. `docs/assumptions.md` records the table, the effective-rain fraction, the drip and surface efficiency, the 10-day satellite rule, and the 15 km/h wind rule.

Root-zone update:

- Add irrigation already recorded.
- Add effective rain, a fraction of forecast rain. Soil, intensity, and timing decide that fraction. The whole forecast is not removed from today’s demand.
- Subtract ETc.
- Convert the net deficit to a gross amount with the efficiency of drip or surface irrigation.

Sample day, locked by a test: ET0 = 4.2 mm, Kc = 0.75, ETc = 3.15 mm.

Tests:

- That sample day equals 3.15 mm.
- The same inputs replay to the same output.
- Missing NDVI forces `needs_check`.
- A scene older than 10 days forces `needs_check`.
- Wind at 16 km/h sets `spray_blocked` to true.
- Units stay in millimetres. Wind stays in km/h.

A stress score sits beside the dose. Version one computes it from the NDVI change, the deficit, and the growth stage, and lists those factors in `reasons`.

### What the farmer does

1. Draws a polygon in Morocco and enters citrus, drip or surface, growth stage, last irrigation date, and a phone number if they want Telegram.
2. The orchestrator loads the profile.
3. Weather stores ET0 inputs, past rain, and forecast rain, with the request time.
4. Satellite stores NDVI, NDWI, scene date, and valid-pixel percent, or a missing flag with a reason.
5. The engine computes the balance and the spray decision.
6. The validator returns the status.
7. The explanation writes Darija, French, and Arabic.
8. The farmer sees the card and can ask a question. The advisor map updates from the stored row.

Example when the satellite scene is too old:

> Besoin à vérifier. La météo du jour est disponible. La dernière image satellite est trop ancienne. La dose précise n’est pas affichée tant que l’humidité du sol n’est pas confirmée.

## Shared contract

`docs/contract.json` is published on day 2. Everyone codes against this file. A field name changes only when the five agree.

```json
{
  "plot_id": "MA-001",
  "crop": "citrus",
  "stage": "fruit_growth",
  "area_ha": 1.2,
  "irrigation_method": "drip",
  "phone_opt_in": true,
  "date": "2026-10-15",
  "et0_mm_day": 4.2,
  "et0_open_meteo_mm_day": 4.1,
  "et0_source": "penman_monteith",
  "kc": 0.75,
  "etc_mm": 3.15,
  "rain_forecast_mm": 3.0,
  "effective_rain_mm": 1.5,
  "deficit_mm": 1.65,
  "gross_irrigation_mm": 1.83,
  "ndvi": 0.68,
  "ndwi": 0.2,
  "ndvi_observed_at": "2026-10-11",
  "valid_pixel_pct": 86,
  "radar_fallback": false,
  "wind_kmh": 9,
  "spray_blocked": false,
  "spray_volume_l": 240,
  "disease_risk": "low",
  "status": "show_dose",
  "reasons": ["fruit_growth", "rain_reduces_need"],
  "engine_version": "0.1.0",
  "text_fr": "",
  "text_ary": "",
  "text_ar": ""
}
```

`status` is `show_dose` or `needs_check`. `ndvi` is null when there is no usable optical scene. Every number in `text_fr`, `text_ary`, and `text_ar` already exists in the object.

## API and stored data

| Method | Path | Role |
| --- | --- | --- |
| POST | `/api/v1/auth/register` | Create an account, return a JWT |
| POST | `/api/v1/auth/login` | Return a JWT |
| POST | `/api/v1/plots` | Create a plot from a GeoJSON polygon |
| GET | `/api/v1/plots` | List the caller’s plots |
| POST | `/api/v1/plots/{id}/recommendation` | Run the pipeline and store one row |
| GET | `/api/v1/plots/{id}/recommendations` | Recommendation history |
| POST | `/api/v1/plots/{id}/ask` | Answer from the latest row |
| GET | `/api/v1/advisor/plots` | Linked plots: status, stage, deficit, satellite age, season total |
| POST | `/api/v1/telegram/webhook` | inbound Telegram events, routed to Ask Qatra |

Farmers read their own plots. Advisors read plots linked to them.

| Table | What it stores |
| --- | --- |
| `farmers` | Account, role, phone, notification opt-in |
| `plots` | Polygon, area, crop, stage, irrigation method, advisor link |
| `weather_observations` | Open-Meteo inputs, computed ET0, source, time |
| `satellite_observations` | NDVI, NDWI, scene date, valid-pixel share, radar flag, overlay path |
| `irrigation_events` | Dates and known volumes |
| `recommendations` | The contract JSON, engine version, input timestamps |
| `messages` | Recommendation id, language, text, audio path, send time |

A recommendation stores the engine version and the time of each input so the same inputs can be replayed.

## Screens and notifications

Farmer site:

- Map of Morocco and the farmer’s plots.
- Plot form: crop, stage, irrigation method, last watering, phone opt-in.
- Result card: status, reasons, ETc, forecast time, image time, spray decision, three languages.
- Vigor PNG on the card.
- Ask Qatra.

Advisor site:

- Map of followed plots colored by status.
- Visit list: sensitive stage first (flowering, fruit growth), then highest deficit, with the satellite age.
- Season balance: rain, water advised, estimated crop need.

Telegram / web notifications:

- Opt-in on the form.
- Outbound text is the deterministic, multilingual explanation after every opted-in demo recommendation run.
- A Darija voice note is attached when synthesis returns audio. The text is always included.
- Inbound text is answered by Ask Qatra for that phone’s plot.

## Repository

How the team works in parallel: **[SEATS.md](SEATS.md)** · **[CONTRIBUTING.md](CONTRIBUTING.md)** · seat briefs in `docs/seats/`.

```text
qatra/
  SEATS.md
  CONTRIBUTING.md
  docker-compose.yml
  .env.example
  Makefile
  .github/workflows/global.yml
  docs/
    contract.json          # shared JSON — change only via PR
    assumptions.md
    samples/ma001.geojson
    seats/{backend,satellite,agronomy,interface,explanation}.md
  backend/
    Dockerfile
    requirements.txt
    alembic/
    knowledge/{fao,inra}/
    app/main.py
    app/core/{config,database,security}.py
    app/api/v1/{auth,plots,recommendations,ask,advisor,telegram}.py
    app/domain/models/
    app/services/
      orchestrator.py      # Backend
      validator.py         # Backend
      weather_service.py   # Agronomy
      agronomy_service.py  # Agronomy
      satellite_service.py # Satellite
      explain.py           # Explanation
      notification.py      # Interface
    tests/test_engine.py   # ETc = 3.15 locked
  web/                     # Interface — Next.js + Leaflet + OSM
```

```bash
cp .env.example .env
# Choose a provider: gemini, grok, or local (Ollama).
# LLM_config=local
# Set the matching API key for Gemini or Grok:
# API_KEY_gemini=your-gemini-api-key
# GROK_API=your-xai-api-key
# Optional model overrides:
# GEMINI_MODEL=gemini-2.5-flash
# GROK_MODEL=grok-3-mini
docker compose up --build
# API  http://localhost:8000/docs
# Web  http://localhost:3000
```

`Makefile` shortcuts: `make up`, `make down`, `make api-test`, `make seed`.

## Seats

Five seats, same level. Seats can move in week 1. After that they stay fixed.

```mermaid
flowchart LR
  backend[Backend]
  satDev[Satellite]
  agroDev[Agronomy]
  uiDev[Interface]
  aiDev[Explanation]
  demo[One citrus plot]
  backend --> demo
  satDev --> demo
  agroDev --> demo
  uiDev --> demo
  aiDev --> demo
```

**Backend.** JWT and registration, PostGIS and migrations, Farmer, Plot, and Recommendation models, the REST API, roles, rate limiting, the orchestrator, the validator, and Docker Compose.

**Satellite.** Copernicus Data Space, NDVI and NDWI, cloud masking, Sentinel-1 fallback, PNG overlays, and the daily imagery fetch. Missing data stay null.

**Agronomy.** Open-Meteo, Penman-Monteith ET0, ETc and the root-zone balance, disease-risk rules, spray volume per plot, the 15 km/h wind block, and the engine tests.

**Interface.** Leaflet drawing, the farmer dashboard, the advisor pages, French, Darija, and Arabic in the UI, the Telegram webhook, and Darija speech via Piper or Web Speech.

**Explanation.** The explanation prompt, the FAO and INRA folder, Ask Qatra, the offline template, the integration test of the daily workflow, and the GitHub Actions workflow. Prometheus and Grafana come after that test is green.

How the five work:

- One repository. One branch per person. A teammate reviews each pull request.
- The JSON contract is published on day 2.
- A recommendation stores the engine version and the time of each input.
- Monday: 30 minutes. The group sets the week’s goal.
- Friday: each person demos on plot `MA-001`.
- A blocker older than one day is reported the same day.

The demo is done when one citrus plot in Morocco can be drawn on a phone, with live weather, a satellite date or an honest missing image, a dose or `needs_check`, a spray decision, an explanation in French and Darija, that same plot on the advisor map, and a Telegram message to one test phone.

## Six weeks

**Week 1 — contract.** Backend brings up Compose with PostGIS and Redis, the sample plot, and `docs/contract.json`. Satellite reads one Copernicus Data Space scene for that coordinate, or records why access is still pending. Agronomy returns ET0 from a fixed weather sample and passes ETc = 3.15. Interface shows a Leaflet map of Morocco. Explanation returns French and Darija for the fake JSON, with no extra numbers.

**Week 2 — accounts and live inputs.** Backend ships register, login, and plot create with a polygon. Agronomy stores Open-Meteo weather and the Penman-Monteith result in the contract fields. Satellite writes NDVI, NDWI, date, and valid-pixel share. Interface draws a polygon and posts it. Explanation explains a real agronomy JSON in three languages.

**Week 3 — one plot end to end.** Backend runs weather, satellite, agronomy, and the validator on `MA-001`. Validator cases: missing image, image older than 10 days, wind at 16 km/h. Interface shows the card with forecast time and image time as two facts. Satellite adds the PNG overlay.

**Week 4 — farmer product.** The farmer path works from the map to the card. Agronomy adds `fungal_risk` and the spray volume from area. Explanation ships Ask Qatra. Interface sends one Telegram text to a test number. Satellite survives a failed Copernicus Data Space call without crashing the API.

**Week 5 — advisor and notifications.** Advisor map, visit list, and season total. Daily worker over the demo plots. Darija voice note attached to the Telegram message. Sentinel-1 path when the optical scene is too cloudy. Inbound Telegram question answered by Ask Qatra.

**Week 6 — defense.** Farmer and advisor roles enforced. Integration test of the daily workflow in GitHub Actions. Prometheus and Grafana on the API and the worker. Full demo: a dose, a `needs_check`, a blocked spray, the advisor page, and Telegram text plus voice. Each person explains their module in two minutes. The result is a decision aid. The farmer still checks the soil before changing a real irrigation turn.

If Copernicus Data Space access is still closed in week 5, the daily job still runs on weather and the crop profile, the card says the image is missing, and the satellite function is shown on one downloaded scene.

## Done

- Compose starts the API, PostGIS, and Redis.
- A farmer can register, draw a citrus plot, and open a recommendation.
- Engine and validator tests pass: 3.15 mm, replay, missing satellite, old satellite, wind above 15 km/h.
- The card shows French, Darija, and Arabic, including from the offline template when the model is off.
- The advisor page lists the demo plots and a season total.
- A test phone receives the Telegram text and the Darija voice note, and a reply comes back through Ask Qatra.
