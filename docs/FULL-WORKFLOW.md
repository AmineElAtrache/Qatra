# Qatra — expected full workflow

This is the product workflow Qatra is built toward: one citrus plot in Morocco, one daily recommendation, and the same path when a farmer asks for a single plot now.

It is the shared expectation for the five seats. A number the farmer can see comes from the agronomy code. A missing input stays empty. The language model explains stored numbers. It does not invent a dose.

## What one day produces

For each active plot the day produces three results:

1. **Irrigation.** How much water the crop still needs, from a water balance.
2. **Canopy.** A Sentinel-2 reading (NDVI and NDWI), with the scene date and the share of valid pixels. If clouds hide the plot, a Sentinel-1 scene is recorded and confidence goes down. NDVI stays empty.
3. **Spray window.** A weather-based fungal-risk alert, a spray volume from the plot area, and a block when the wind is too strong.

The farmer reads this on the phone site and, if they opted in, as a web or Telegram message, in text and as a Darija voice note. An advisor sees the same plots: vigor, who to visit, and the season’s water total.

## Who uses it

**Farmer.** Registers, draws a plot inside Morocco, and enters the citrus stage, drip or surface irrigation, the last watering, and a phone number if they want Telegram. Reads today’s card. Asks a question on the site or on Telegram. The opted-in demo account receives a Telegram message after every recommendation run.

**Advisor.** A cooperative or ORMVA adviser follows the plots linked to them. They see a vigor map, a visit list, and the season water total. They do not see plots that are not assigned to them.

**Operator.** Starts the API, the database, Redis, and the daily worker. Watches metrics. Does not type a dose into the interface.

## One picture

```mermaid
flowchart TD
  startDaily[Daily job: every active plot]
  startOne[One plot: POST recommendation]
  orch[Orchestrator loads the plot]
  meteo[Agent Meteo: Open-Meteo]
  sat[Agent Satellite: Sentinel-2]
  radar[Sentinel-1 if valid pixels under 70 percent]
  agro[Agent Agronome: ET0, water balance, fungal risk, spray]
  valid[Validator: show_dose or needs_check]
  explain[Agent Explication: Darija, French, Arabic]
  voice[Darija voice note, text always included]
  save[Store recommendation with engine version and input times]
  card[Farmer card and vigor image]
  advisor[Advisor map, visit list, season total]
  push[Web or Telegram only if the instruction changed and the farmer opted in]
  ask[Ask Qatra on the stored row]

  startDaily --> orch
  startOne --> orch
  orch --> meteo
  orch --> sat
  sat --> radar
  meteo --> agro
  radar --> agro
  agro --> valid
  valid --> explain
  explain --> voice
  voice --> save
  save --> card
  save --> advisor
  save --> push
  save --> ask
```

Weather and satellite run from the same plot. Agronomy waits for both. A missing image does not stop the day: the rest of the path still runs, and the validator hides the dose.

## How a day runs

1. The daily job loads every active plot. `POST /api/v1/plots/{id}/recommendation` runs the same path for one plot, so a demo does not wait until midnight. `POST /api/v1/jobs/daily` runs the caller’s own plots, or the plots assigned to that advisor.
2. The orchestrator loads the profile: polygon, area, crop, stage, irrigation method, last watering, advisor link, and notification opt-in.
3. Agent Météo writes weather with a source, a time, units, and a quality flag.
4. Agent Satellite writes the scene with a source, a date, a valid-pixel share, and a quality flag. A missing image stays null and carries a reason.
5. Agent Agronome computes ET0, crop water use, the deficit, the gross irrigation, the fungal risk, and the spray decision.
6. The validator sets `show_dose` or `needs_check`. Computed millimetres stay stored either way. Only `show_dose` may be shown as the dose.
7. Agent Explication writes Darija, French, and Arabic from that stored object. Every number in the text already exists in the object.
8. Agent Interface stores the row, updates the farmer card and advisor map, and sends the opted-in demo account a Telegram notification after every recommendation run.

An inbound question on the site or on Telegram uses Ask Qatra on the latest stored row for that plot. It does not start a second water-balance calculation.

## Agent Météo

**Owns.** Open-Meteo. No API key for the basic forecast.

**Brings in, each with a timestamp.** Temperature, humidity, wind, rain, and solar radiation. Past rain and forecast rain stay distinct. Wind used for spraying is in km/h.

**Computes.** Reference evapotranspiration ET0 with FAO-56 Penman-Monteith from those inputs. The source is `penman_monteith`. If an input for that formula is missing, Open-Meteo’s own FAO ET0 may be used, with source `open_meteo_et0`. If both are missing, ET0 is empty. Nothing is filled in to keep the day looking complete.

**Writes.** ET0, its source, the weather time in UTC, and quality. A failed call leaves every weather value empty so the validator returns `needs_check`.

## Agent Satellite

**Owns.** Sentinel-2 and Sentinel-1 for the exact polygon the farmer drew. Copernicus Data Space is the intended live source. Google Earth Engine is allowed only as an eligible research option. Leaflet and OpenStreetMap draw the map. Mapbox is not part of this product.

**Optical scene.** Look back up to 10 days. Mask clouds and unusable pixels. Count valid pixels inside the parcel only.

- NDVI = `(B08 - B04) / (B08 + B04)`
- NDWI, Gao form = `(B08 - B11) / (B08 + B11)`

**Quality.** Store the scene date and `valid_pixel_pct`. Render a vigor PNG for the card.

**Cloud fallback.** If valid optical pixels are under 70 percent, fetch a Sentinel-1 scene and set `radar_fallback` to true. Radar does not supply NDVI or NDWI. Those fields stay null. Confidence goes down.

**Failure.** No scene, a scene older than 10 days, or a provider that cannot be reached: indices stay null, with a reason. The pipeline continues.

## Agent Agronome

**Owns.** The water balance, the fungal-risk rule, and the spray decision. Same inputs always give the same outputs. This module does not call a language model.

**Crop water use.**

`ETc = Kc × ET0`

ETc and ET0 are millimetres per day. Kc comes from a versioned citrus table in code, reviewed before field use. An unknown stage does not silently pick a coefficient.

The locked sample day is ET0 = 4.2 mm, Kc = 0.75, ETc = 3.15 mm. That test stays green.

**Root zone.**

- Add irrigation already recorded.
- Add effective rain: a fraction of forecast rain. Soil, intensity, and timing decide that fraction. The whole forecast is not removed from today’s demand.
- Subtract ETc.
- If the deficit is above the readily available water, irrigate. If the soil reserve still covers the day, the net need is zero.
- Convert the net deficit to a gross amount with application efficiency: drip 0.90, surface 0.70. Gross = net / efficiency when net is above zero.

**Fungal risk.** The label is `fungal_risk`. It is not mildiou and not oïdium. Those names stay unused until an agronomist names a citrus disease.

Three conditions, counted only when humidity and temperature exist:

- Humid air: relative humidity at or above 80 percent.
- Mild temperature: 15 to 28 °C.
- Rain on the leaves: rain at or above 2 mm.

Three conditions is high, two is medium, zero or one is low. Missing humidity or temperature means the risk is unknown, not low. The factors are stored with the alert: `humid_air`, `mild_temperature`, `rain_wets_leaves`.

**Spray.** Volume comes from plot area. Wind at or above 15 km/h sets `spray_blocked` to true, and so does unknown wind. The spray text is withheld when the wind rule fails. The volume is not shown as advice on a blocked day.

**Stress, later.** A stress score may sit beside the dose. Version one would use the NDVI change, the deficit, and the growth stage, and list those factors in `reasons`. It does not replace the water balance. A learned stress model waits until field labels exist.

## Validator

The validator stands in front of anything the farmer can see. It does not invent numbers.

`show_dose` requires all of the following:

- A known citrus stage, so Kc exists.
- A known irrigation method, so efficiency exists.
- ET0 present and not negative.
- Weather observed within the last 48 hours.
- NDVI present, between −1 and 1.
- Valid pixels from 70 percent through 100 percent.
- A satellite date present and no older than 10 days.

Any miss sets `status` to `needs_check` and records the reason: missing stage, missing irrigation method, missing or stale weather, missing ET0, missing or invalid NDVI, low valid pixels, missing or stale satellite date.

The computed millimetres stay in the stored row. `display_dose` is set only when the status is `show_dose`. Otherwise the card does not show a precise dose.

Example the farmer can read when the scene is too old:

> Besoin à vérifier. La météo du jour est disponible. La dernière image satellite est trop ancienne. La dose précise n’est pas affichée tant que l’humidité du sol n’est pas confirmée.

## Agent Explication

**Owns.** Darija, French, and Arabic written from the validated object, plus a small FAO and INRA folder. English is available on Ask Qatra when the question is in English.

**Rules.**

- Every number in the text already exists in the stored recommendation.
- FAO and INRA pages can be quoted. They do not replace the formula and they do not estimate a depth.
- Ollama may run locally to phrase the explanation. If the model is down, a template still fills the languages from the JSON fields.
- Ask Qatra, on the site and from Telegram, reads the latest stored row for that plot. It does not recompute irrigation.

**Demo proof.** With Ollama stopped, three languages still answer, and no sentence adds a millimetre that was not stored.

## Agent Interface

**Farmer.**

- A map of Morocco and the farmer’s plots. The farmer draws the polygon.
- A form: crop, stage, drip or surface, last watering, phone opt-in.
- A result card: status, reasons, ETc, weather time, image time, spray decision, and the three languages.
- The vigor PNG on the card.
- Ask Qatra.

**Advisor.**

- A map of followed plots colored by status.
- A visit list: sensitive stages first (flowering, fruit growth), then the highest deficit, with the satellite age.
- A season balance from 1 September: rain, water advised, estimated crop need. A `needs_check` day adds no advised water. A day with nothing stored leaves the totals empty.

**Messages.**

- Opt-in is on the form.
- Outbound text is the deterministic explanation, sent after each opted-in demo recommendation run.
- A Darija voice note is attached when Piper or Web Speech returns audio. The text is always included.
- Inbound text is Ask Qatra for that phone’s plot.
- The free path is the in-app card or a Telegram bot. WhatsApp Cloud API is not the MVP channel.

## What is stored

A recommendation stores the engine version and the time of each input so the same inputs can be replayed to the same ETc, dose, spray decision, and fungal result.

| Record | Expected contents |
| --- | --- |
| Farmer | Account, role, phone, notification opt-in |
| Plot | Polygon, area, crop, stage, irrigation method, advisor link |
| Weather | Open-Meteo inputs, computed ET0, source, time |
| Satellite | NDVI, NDWI, scene date, valid-pixel share, radar flag, overlay path |
| Irrigation event | Date and known volume already applied |
| Recommendation | Contract fields, engine version, input timestamps |
| Message | Recommendation, language, text, audio path, send time |

Farmers read their own plots. Advisors read plots linked to them.

The shared shape lives in `docs/contract.json`. A field name changes only when the five seats agree, in a pull request titled `contract: …`.

Fields the day is expected to carry:

| Field | Meaning |
| --- | --- |
| `plot_id`, `crop`, `stage`, `area_ha`, `irrigation_method` | The plot profile |
| `et0_mm_day`, `et0_source` | Reference evapotranspiration and which formula produced it |
| `kc`, `etc_mm` | Crop coefficient and crop water use |
| `rain_forecast_mm`, `effective_rain_mm` | Forecast rain and the useful part of it |
| `deficit_mm`, `gross_irrigation_mm` | Net deficit and gross water to apply |
| `ndvi`, `ndwi`, `ndvi_observed_at`, `valid_pixel_pct`, `radar_fallback` | Canopy reading, or null plus the radar flag |
| `wind_kmh`, `spray_blocked`, `spray_volume_l` | Spray window |
| `disease_risk`, `reasons` | Fungal risk and the trace for the card |
| `status` | `show_dose` or `needs_check` |
| `text_fr`, `text_ary`, `text_ar` | Explanations. `text_ary` is Darija |

## Outside this workflow

- No sensor hardware and no automatic valve. The farmer still checks the soil before changing a real irrigation turn.
- No dose typed into the page or produced by the language model.
- No invented NDVI when the image is missing.
- No Mapbox token.
- No WhatsApp Cloud API in this build.
- FAO WaPOR, as a later evapotranspiration layer over Morocco, is not required for the first daily card.
- A trained stress model waits for field labels. The first dose is the reviewed water balance.

## Done when

One citrus plot in Morocco can be drawn on a phone, with live weather, a satellite date or an honest missing image, a dose or `needs_check`, a spray decision, an explanation in French and Darija, that same plot on the advisor map, and a Telegram message to one test phone.
