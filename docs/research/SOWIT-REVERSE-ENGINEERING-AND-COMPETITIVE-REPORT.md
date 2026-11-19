# SOWIT reverse-engineering and competitive report

**Prepared 11 November 2026 · Subject:** public Sowit website, one Android package, and the publicly reachable IoT API contract described during the investigation. **Comparator:** the implemented Qatra MVP on `mvp`.

## Executive summary

SOWIT is a commercial farm-management and irrigation ecosystem combining mobile and web software, agronomist support, satellite and weather information, and a broad set of field devices. Static inspection of the supplied SOWIT Android package confirms a substantial Android product with farm and plot workflows, irrigation and agronomy modules, an IoT dashboard, and Sentinel Hub integration. The captured package also contains an IoT API host and an IP literal. The IP did not answer during the check reported by the user; the hostname `agsens.sowit.app:8000` did.

The reachable API is documented as **IoT Dashboard API 2.0**, served by FastAPI/Uvicorn. Its device-data endpoints require `client_name` and an issued `token`. Public access routes request a code by email, verify that code, and then reveal the token to an authorized client. No usable token was recovered from the APK, and no sensor data was accessed. Dashboard routes use a `token` header; admin routes require an `api_key`. These credentials are access controls and are not present in the report.

Compared with Qatra, SOWIT has a clear product and deployment advantage: a deployed commercial service, named mobile application, field hardware, operational IoT API, and a human agronomist implementation model. Qatra's current distinction is narrower: transparent, deterministic plot-level irrigation guidance for Moroccan citrus, a dose validator, and farmer/advisor workflows in French, Arabic, and Darija, without requiring installed sensors. Neither public marketing statements nor package names prove comparative agronomic accuracy. A field pilot with measured irrigation volumes would be needed to establish outcomes.

## Scope and evidence standard

The investigation used REA to preserve evidence from the supplied package and controlled public-page browser captures. It did not install or execute the Android application. Website captures were bounded, headless Chromium observations of the public homepage and technology page; form submission, login, and hidden dashboard access were not attempted. The API details in the section below reflect the user's recorded live checks and the published OpenAPI contract they observed. No authenticated IoT calls were made.

Evidence in this report is separated into:

- **Observed package evidence:** values and names in the inspected APK/DEX/resources. A string literal shows that a value is packaged; by itself it does not prove that a screen used it or a request was sent.
- **Observed public-site evidence:** accessible text on two captured pages on 5 November 2026. Marketing copy is attributed to SOWIT.
- **User-reported live API evidence:** endpoint behavior and schema details supplied by the owner after contacting the public hostname. Treat these as a snapshot; endpoints may change.
- **Unknown:** behavior that would require method-body decompilation, authenticated access, live device data, or broader product use.

## Android application examined

| Property | Observation |
| --- | --- |
| Package | `fr.sowit.core` |
| Version | `4.0.8`, version code 98 |
| Android build | min SDK 32, target/compile SDK 36; Kotlin metadata 2.2.21; Android Gradle Plugin 9.0.1; JVM 17 |
| Application style | Kotlin Android; XML fragments/data binding; Compose libraries also packaged; Hilt, Room, WorkManager, and OkHttp named in package contents |
| Maps/charts | Mapbox GL and Google Maps; AAChartView/Highcharts assets |
| Other integrations named | Firebase messaging, analytics, crash reporting, performance, remote config, in-app messaging; Facebook login and Play in-app update/review |
| Package layout | An outer `SOWIT.apk` container holds `base.apk`, an `armeabi-v7a` split, and an `xxhdpi` split. No arm64 split appeared in the supplied container. |
| Integrity reference | Outer file SHA-256 `c5022061b855b6fc785c084dfda4289c4b2384f271a489358f157409c670d224` |

Product/module names recovered from class descriptors, layouts, and resources include account and phone verification; farms, plots, drawing/walking plot boundaries, varieties, rootstocks, soil type and seasons; Sowater, Fertisat, Sodry, Skowt and Monitor+; IoT dashboards, weather stations, Kontelec, LevelSens, drainage; advice PDFs in French and Arabic; and a chatbot dialog. These names support a module inventory, not confirmation that every feature is enabled for every account.

### Satellite and weather clues

DEX string-pool and type-name evidence identifies a Sentinel Hub client, Sentinel-2 L2A collection, OAuth/catalog/process path names, and an `OpenMeteoApi`. Names in the package include `SentinelHubRepositoryImpl`, `getAvailableImagesByDate`, and `processPlotNDVI`. An embedded evalscript string computes NDVI from B08 and B04. A metric named NDWI uses B08 and B12. Those are static observations from packaged strings; no request was captured, and the app was not run. The product's runtime flow, processing parameters, credentials, and interpretation rules remain unknown.

### Service hosts found in the package

The package contains these base URL strings:

- `https://users-app-prod.azurewebsites.net/api/`
- `https://swapi-produ.azurewebsites.net/swapi-v1/`
- `https://dst-api-prod.azurewebsites.net/api/mobile/`
- `http://agsens.sowit.app:8000`
- `http://20.199.116.209:8000/`
- `http://api.open-meteo.com/v1/`
- `https://sowit.fr/cgu`

For the Azure/Sowit service hosts, the APK scan established only that the strings are present. It did not reconstruct their routes, request headers, response models, or live behavior. The IoT API host details below are separately based on the user's live, unauthenticated contract inspection.

## IoT Dashboard API findings

### Reachability and identity

The literal IP `http://20.199.116.209:8000/` timed out from the checking environment and returned no API contract. The app also contains the hostname `http://agsens.sowit.app:8000/`; that hostname responded. Its root JSON identifies the service as **IoT Dashboard API 2.0**, reports it operational, and links to `/docs`. The service is described as FastAPI/Uvicorn.

This establishes the documented service interface observed at that host, not the origin infrastructure, ownership of the IP, or app-internal use of a specific route.

### Authentication and endpoint contract

| Route | Required access fields | Purpose/constraints observed |
| --- | --- | --- |
| `GET /get_data` | `client_name`, `token` | Device readings; time range limited to three months. Optional farm, plot, device, start-time and end-time filters. |
| `GET /daily_oneweather` | `client_name`, `token` | OneWeather daily data. |
| `GET /client/get_devices` | `client_name`, `token` | Devices available to a client. |
| `GET /client/request-access` | `email` | Request an access code. |
| `GET /client/access` | `code` | Verify the emailed code. |
| `GET /client/reveal-token` | Issued/verified client session | Reveal the client token after the access flow. |
| `/get_dash/`, `/save_dash/`, `/dashboard_data` | Header named `token` | Dashboard operations. Exact method and payload details should be checked in the current OpenAPI schema before building a client. |
| Admin routes | Header/credential named `api_key` | Administrative access. Not investigated or used. |

The API contract requires a client-issued credential. The inspected APK did not contain a usable IoT token. Anonymous requests therefore do not establish access to device readings. No token, API key, email code, or sensor payload was obtained or included here. The documented client access flow is the appropriate route for an authorized account holder.

## Public Sowit website

REA captured the public homepage (`https://sowit.co/`) and technology page (`https://sowit.co/technology/`) on 5 November 2026. Both captures completed in headless Chromium 156.0.8078.80. The capture selected accessibility text; screenshots and network response bodies were not requested.

The homepage positions SOWIT around data-driven irrigation and lists OneWeather Ultra (weather station), OneSensor (capacitive probe), Konteau (flowmeter), LevelSens (piezometer), Kontelec (energy counter), and fruit/trunk dendrometers. Its selected OneWeather panel describes precipitation, temperature, humidity, wind, and mobile/web alerts. The site describes a delivery process involving agronomist diagnosis, solution design, installation, and training. The homepage states “up to 30% savings and 2x productivity”; this capture did not include the evidence behind that marketing claim, so it should be attributed to SOWIT and not treated as an independently verified outcome.

The technology page describes a mobile app using IoT and satellite data, plot-specific weather forecasts, irrigation management, agronomist alerts/recommendations, and sharing maps through messaging apps. Dashboard tab labels mention real-time data visualization, customizable dashboards, automated alerts, historical analysis, user management, and white-labeling. Only the real-time visualization panel's body was exposed in the capture. The Google Play link on the homepage identifies app ID `fr.sowit.core`.

## Competitive comparison

The comparison focuses on Qatra's implemented MVP, as documented in [`ARCHITECTURE.md`](../ARCHITECTURE.md), rather than the broader product vision.

| Alternative | What it is / evidence in this project | Relative position to Qatra |
| --- | --- | --- |
| **SOWIT / SOWATER** | Commercial farm platform; Sowit public pages, package, and IoT API evidence described above. | Closest product competitor. Broader hardware, live integrations, dashboard and agronomist service. Qatra emphasizes explainable citrus advice, no sensor prerequisite, and local languages. Methods and outcomes are not directly comparable from available evidence. |
| **IrriWatch** | Commercial daily irrigation service, described in Qatra's existing product documentation as using thermal satellite soil-moisture/stress estimates and a running water balance. The exact product claims and source documents should be refreshed before external publication. | Stronger positioning for estimated root-zone moisture and operational daily planning; subscription service. Qatra's current method is transparent FAO-style accounting plus satellite signals and a validation gate. |
| **FAO CROPWAT** | FAO software for crop-water requirements associated with FAO-56 methods; cited in Qatra documentation. | Reference calculation workflow rather than a direct commercial farm hardware ecosystem. Qatra packages agronomic calculations in a plot-oriented phone/web workflow. |
| **ORMVA irrigation bulletins** | Regional public guidance, as characterized in Qatra documentation. | Valuable official area-level guidance. Qatra aims to tailor advice to a farmer-defined plot, crop stage, and weather/satellite inputs. |

SOWIT's public site mentions satellite crop health and water stress but does not name the mission or disclose its soil-water balance method. The APK contains Sentinel Hub and index clues, but that does not establish the actual commercial irrigation algorithm. Do not claim that SOWIT uses the same method as Qatra or that Qatra is more accurate.

## Qatra compared with SOWIT

| Capability | SOWIT evidence in this investigation | Qatra MVP implementation |
| --- | --- | --- |
| Plot-level irrigation | Public app copy describes plot irrigation management; API host exposes device-data endpoints behind client access. | Plot-level recommendation path, validated before displaying dose. |
| Satellite | Public claim of satellite crop-health/water-stress analysis; APK contains Sentinel Hub and Sentinel-2/index clues. | Sentinel-2 NDVI/NDWI and Sentinel-1 fallback. Live Earth Engine authorization was unavailable in the recorded Docker run. |
| Weather | OneWeather hardware and public in-app forecasts. | Open-Meteo. |
| Telemetry | OneSensor, OneWeather, LevelSens, Konteau, Kontelec and dendrometers are named; IoT API documents device data. | No telemetry ingestion or hardware readings in the inspected MVP. |
| Irrigation method transparency | Not established by the public pages or APK string-level evidence here. | Deterministic agronomy services using FAO-style ET0/Kc and validation; implementation documented in Qatra architecture. |
| Users and field support | Agronomist-supported diagnosis/design/training; dashboard advertises user management. | Farmer/advisor roles and assigned plot workflows; no separate admin portal. |
| Language | French/English public pages; package resources include French, English and Arabic text variants. Runtime language behavior not tested. | French, Arabic and Darija support in the MVP. |
| Outcomes | Homepage marketing claim “up to 30%” and “2x”; no supporting study was in the captured page. | No measured water-saving or yield claim. |

## Security and authorization boundary

This report documents public pages, a locally supplied Android package, and an unauthenticated API schema. It does not include secrets or customer data. No attempt was made to bypass authentication, obtain an API key, use an emailed code, enumerate private farms/devices, submit the marketing form, or access admin routes. For further IoT testing, use an account and token issued to an authorized SOWIT client and restrict requests to its own devices and approved date range.

## Unknowns and confidence

- APK method bodies, complete endpoint schemas for the other hosts, app-side request construction, and runtime feature behavior remain unreviewed. JADX was not configured during the static pass; the APK was not installed or launched.
- The decoded satellite strings do not prove runtime use, image quality, or irrigation decisions.
- API response behavior and schema can change. The endpoint summary above is a point-in-time observation supplied by the user; re-open the live `/docs` before integration.
- Public-site statements are vendor claims. No independent validation of savings, productivity, accuracy, or customer adoption was performed here.
- The comparison does not benchmark recommendations against field measurements or conduct a controlled competitor trial.

## Investigation artifacts and references

Detailed REA evidence and notes are preserved under [`artifacts/investigations/sowit/`](../../artifacts/investigations/sowit/), including [`APK-FINDINGS.md`](../../artifacts/investigations/sowit/APK-FINDINGS.md), [`FINDINGS.md`](../../artifacts/investigations/sowit/FINDINGS.md), package inventories, API OpenAPI JSON, and public-page captures.

- SOWIT public homepage: <https://sowit.co/>
- SOWIT technology page: <https://sowit.co/technology/>
- User-observed IoT service docs: <http://agsens.sowit.app:8000/docs>
- SOWIT app listing: <https://play.google.com/store/apps/details?id=fr.sowit.core>
- Existing Qatra competitor notes: [`DOCUMENTATION.md`](../DOCUMENTATION.md), section “Ce qui existe déjà”. This contains the prior CROPWAT, SOWIT/SOWATER, IrriWatch and ORMVA comparison and its source list.

## Team reports incorporated — 11 November 2026

The following additions come from the three PDFs supplied by team members. They are attributed documentary findings; their external sources and technical observations have not been independently re-tested for this consolidation. Page references refer to PDF pages. The original PDFs remain in the user's Downloads folder; extracted text is retained locally in `artifacts/report-inputs/`.

| Contribution | Coverage | Additions to this report |
| --- | --- | --- |
| *Rapport d'intelligence concurrentielle CROPWAT*, DevOps Engineer Zakariae, 8 pages | Institutional positioning, SWOT, Moroccan market and adoption | Calculation benchmark, offline usability, segmentation and assisted distribution |
| *IrriWatch vs Qatra*, November 2026, 3 pages | Product comparison and team inspection of public compiled web assets | Thermal energy-balance method, frontend inventory, verification limits and implementation corrections |
| *Analyse détaillée de la solution SOWIT*, 11 November 2026, 19 pages | Products, public metadata, business model, partnerships and Qatra feature priorities | Distribution model, SoYield, commercial hypotheses and distinction between proposed and observed architecture |

### CROPWAT: missing findings and implications

Zakariae's report (pp. 1–4) describes CROPWAT as a free FAO desktop reference for ET0, crop-water requirements, irrigation scheduling and scheme-level planning. It identifies CLIMWAT climate averages and FAO-56 as its methodological foundations. Offline operation, reproducibility and established institutional use are strengths. Manual input, limited modern collaboration and the absence of an integrated mobile/cloud/IoT workflow are the report's principal limitations. These are product-workflow comparisons, not evidence of defective agronomy.

The strongest proposed action (pp. 5–6) is to compare Qatra and CROPWAT using identical climate, crop, soil and irrigation assumptions. This comparison has not been completed. A reproducible benchmark should record input datasets, units, Kc stages, effective-rainfall assumptions, irrigation efficiency, expected outputs and reasons for differences. A passing arithmetic unit test alone does not establish full FAO-56 conformity or CROPWAT equivalence.

The Moroccan adoption analysis (pp. 6–8) proposes three stages: medium/large irrigated farms; cooperatives and water-user associations; then smaller farmers reached through trusted advisors or public programs. It identifies price, literacy, language, connectivity and trust as hypotheses to validate through interviews and pilots. Seasonal pricing, deferred synchronization, a simplified message and assisted onboarding are proposals rather than implemented Qatra features. The PDF's national acreage targets, program dates and adoption estimates require original-source verification before use in a public presentation. It also names **AgriEdge** as a local actor to investigate; no completed technical comparison is supplied.

### IrriWatch: additional product and technical findings

The team report (pp. 1–3) attributes IrriWatch to Hydrosat following a 2023 acquisition and describes daily plot-level irrigation advice, estimated soil moisture, actual evapotranspiration, biomass and irrigation prioritization. It describes a SEBAL surface-energy-balance approach informed by satellite temperature and a 10 m output grid. This should be described as remote-sensing estimation: a 10 m output grid does not establish native thermal-sensor resolution, a fresh satellite observation every day, or superior accuracy without a controlled validation. Its reported country count, subscription packages, trial period and supported languages are dated claims that need current primary-source confirmation.

The team's inspection of public web assets reports React, TypeScript, React Router, Material UI, Jotai, TanStack React Query, Mapbox GL/Draw, i18next/Locize, AWS Amplify/Cognito/Kinesis Firehose, Sentry and a service worker (pp. 1–2). These are teammate-reported frontend findings. Raw bundle hashes, URLs and inspection records were not attached to this PDF, so the list is not independently authenticated REA evidence in this report. AWS client references do not prove the entire backend architecture or data-residency location. A service worker proves registration/caching machinery, not complete offline availability of maps, private data or calculations. Bundle size or caching libraries alone do not establish poor mobile usability.

The practical lesson is to investigate cached access to the latest recommendation, clear data timestamps, field prioritization and notes. Validate user understanding and speed on actual phones before declaring Qatra easier to use. Neither an unpublished price nor a language absent from one inspection proves that all small farms are excluded or that a capability is unavailable globally.

### SOWIT: missing commercial and ecosystem findings

The SOWIT report adds a source-to-field value-chain interpretation: water availability, flow and energy, soil/plant response, consolidated software, and agronomist support (pp. 5–10). It identifies white-labeling as a potential partner distribution route. Hardware sales, services, software subscriptions and institutional programs are possible revenue streams; the report explicitly marks subscription/pricing assumptions as deductions. Public feature advertising does not establish contract terms or margins.

It cites a 2022 BCP partnership, CIRAD work on **SoYield** mango-yield estimation from photos, and earlier machine-learning/smallholder positioning (pp. 11–13). These broaden SOWIT's competitive scope beyond irrigation and are teammate-sourced historical references, not evidence that Qatra needs to implement yield prediction. The report's headcount, revenue and download estimates come from third-party listings; they should not support claims of weak adoption, current scale or financial performance without verification. Store download bands for one application do not measure active customers across enterprise deployments.

The report identifies WordPress, Elementor, a Polylang-style selector and public SEO/font metadata on the marketing site (p. 13). This concerns the public website only. Its proposed MQTT, time-series database, gateway and multi-tenant architecture (p. 17) is explicitly hypothetical. The later APK and IoT OpenAPI observations in this consolidated report add actual mobile stack and FastAPI interface evidence, but still do not establish the sensor transport protocol or database.

Additional source leads supplied by the team include CIRAD's SoYield product page, the AMLD Africa 2022 SOWIT talk, MicroCapital's 2022 partnership coverage and the SOWIT organization profile at the World Economic Forum (pp. 18–19). The SOWIT SWOT also mentions **Agremo** as a competitor lead. Agremo and AgriEdge are leads for future research, rather than completed investigations.

### Corrections required when combining the team's comparisons

| Statement in a supplied PDF | Consolidated interpretation |
| --- | --- |
| Qatra and IrriWatch both use Mapbox | Qatra uses Leaflet/React Leaflet with OpenStreetMap. The teammate reports Mapbox for IrriWatch. |
| Qatra delivers advice and Darija voice through WhatsApp | The recorded MVP has in-app notifications, browser speech and a Telegram adapter. A live WhatsApp delivery channel and generated Darija voice messages are not established. |
| Qatra's satellite source is Copernicus Data Space | The inspected MVP uses Google Earth Engine services for Sentinel imagery. Provider availability must be stated; Earth Engine authorization failed in the recorded run. |
| Qatra stores plot geometry natively through PostGIS | Current geometry is GeoJSON in a TEXT field; the optional PostGIS extension does not change that implementation. |
| Ollama explains every recommendation | The inspected explanation/Ask path uses deterministic templates and reference retrieval. A local-model health probe does not establish LLM generation in this path. |
| Qatra offers a complete spray decision including published volume | Fungal-risk indicators exist; the architecture notes that spray volume is calculated but not published by the orchestrator. Avoid advertising a completed operational spray workflow. |
| Public competitor pages do not show a validator, messaging or phytosanitary functions | This means those functions were not observed in the reviewed material. It does not prove product-wide absence. |
| Free data makes Qatra free to operate, or demonstrates savings | Hosting, operations, support and validation still have costs. Water, energy and yield benefits need measured baselines and field evidence. |

### Consolidated priorities proposed by the team material

1. Establish the agronomic benchmark against CROPWAT with matched inputs and documented assumptions; obtain agronomist review of coefficients and quality rules.
2. Run a citrus pilot with a record of actual irrigation volumes, recommendation timestamps, rainfall and relevant crop outcomes. Keep advised volumes separate from measured consumption.
3. Test comprehension of the recommendation, uncertainty status and browser speech in French, Arabic and Darija with farmers and advisors.
4. Assess demand for cached access to the latest advice, short shareable reports and advisor/cooperative onboarding. These are proposals for subsequent implementation.
5. Verify competitor feature, language, pricing and methodology claims against dated primary sources before publishing sales comparisons. Obtain reproducible public-asset evidence for the IrriWatch technology inventory.
6. Investigate AgriEdge and Agremo separately if the team expands the competitive set; retain ORMVA bulletins and CROPWAT as institutional alternatives rather than treating every alternative as a commercial competitor.

The combined assessment supports a focused position: Qatra is a transparent citrus decision-support prototype with local-language workflows. Commercial reach, agronomic accuracy, offline capability and measured savings remain separate questions requiring evidence. The team PDFs provide useful strategic proposals; the implemented-state corrections above govern claims about what Qatra currently delivers.
