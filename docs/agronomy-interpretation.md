# Reading NDVI and NDMI changes — Agronomy guide

Owner: Agronomy seat. Readers: Explanation (prompts, templates, evaluation),
Interface (labels), Satellite (report shapes).

Qatra's satellite indices are **observations of the canopy seen from space**.
They are not measurements of soil water and not a diagnosis. The dose stays
the FAO-56 result; an index never raises, lowers or unlocks a dose.

## 1. What each index measures

| Index | Formula in Qatra | What moves it | What it is not |
| --- | --- | --- | --- |
| NDVI | (B08 − B04) / (B08 + B04) | Amount of green, active leaf area in the pixel | Not water status, not yield, not tree health on its own |
| NDMI | (B08 − B11) / (B08 + B11), Gao NDWI, stored in the `ndwi` field | Water held in leaves, plus wet soil and wet weeds | Not soil moisture in the root zone, not an irrigation need |
| ΔNDVI, ΔNDMI | later − earlier, two compatible scenes | A change between two dates | Not a trend over the season, not a cause |

Things that change both indices without any problem in the trees:

- **Soil and inter-row.** Young or widely spaced citrus covers part of the
  ground. The parcel value mixes canopy, bare soil and inter-row grass.
- **Weeds and cover crops.** Green inter-row vegetation raises NDVI and NDMI.
- **Recent rain or irrigation.** Wet soil and wet leaves raise NDMI for a few
  days, whatever the trees need.
- **Field work.** Pruning, hedging, harvest and weeding lower NDVI.
- **Resolution.** B04 and B08 are 10 m pixels, B11 is 20 m. On a small parcel,
  border pixels mix in the road, a wall or the neighbour's field.
- **Season.** Citrus keeps its leaves, but flushes of new leaves and summer
  heat change the signal through the year.

## 2. Quality gates (from the code — do not explain around them)

| Situation | Code rule | What Qatra says |
| --- | --- | --- |
| No image | `ndvi = null` | No recent usable image. The dose is withheld (`needs_check`). |
| Too cloudy | valid pixels < 70 % | The image is mostly cloud or shadow. No index is reported. |
| Too old | image > 10 days | The last usable image is from {date}; it is too old to support today's advice. |
| Radar fallback | `quality = radar_fallback` | Radar confirms the parcel was observed; radar gives no NDVI or NDMI. |
| Incompatible pair | comparison rejected | These two dates cannot be compared (different source, geometry or quality). |

Missing stays missing: an absent index is never filled with the last value,
an average or a value from another parcel.

## 3. Allowed wording

Report the observation, its date, its quality, and what to check. Do not name
a cause the data cannot show.

| Observation | Allowed | Not allowed |
| --- | --- | --- |
| NDVI lower than at the previous compatible date | "Leaf cover looks lower on {date} than on {date}." | "Your trees are stressed / sick / lacking water." |
| NDMI lower | "Leaves and ground looked drier on {date} than on {date}." | "Irrigate more." / "The soil is dry." |
| NDMI higher after rain | "The parcel looked wetter after the rain of {date}." | "The trees have enough water." |
| Part of the parcel differs | "One area of the parcel looks different on the map." | "That area has a disease." |
| No change | "No clear change between {date} and {date}." | "Everything is fine." |
| Fungal risk high | "Weather today favours fungal disease (humid, mild, rain)." | Naming a disease, or any claim the disease is present. |

Rules for the Explanation seat:

- Keep the date of every image and the quality next to any index value.
- Keep ETc (need of the trees) and the gross dose (water to apply) as two
  different numbers with their units. Never present one as the other.
- Never present advised water as water actually applied or measured.
- Qatra has **no validated threshold** that turns a ΔNDVI or ΔNDMI into
  "significant", "stress" or "damage". Do not add one in a prompt.

## 4. When to tell the farmer to go and look

Recommend a field visit (no diagnosis) when:

1. NDVI and NDMI both drop between two compatible, good-quality images and no
   pruning, harvest or weeding explains it.
2. One area of the parcel differs clearly from the rest on the overlay.
3. The drop repeats on the next compatible image.
4. The fungal risk is high for several days in a row.
5. The dose is withheld (`needs_check`) and the farmer still has to decide
   today: check the soil by hand at root depth before irrigating.

What to check on the spot: soil moisture at 20–40 cm near the drippers,
blocked or leaking drippers, leaf colour and wilting at midday, new flush,
pests and spots on leaves and fruit.

## 5. What the season totals mean

| Field | Meaning |
| --- | --- |
| `etc_mm` | Estimated need of the trees, sum over the days where ETc was known. |
| `water_advised_mm` | Doses Qatra showed (`show_dose`). A withheld day adds nothing. |
| `water_applied_mm` | Water the farmer reported as applied. `null` until such records exist. |
| `rain_mm` | Useful rain, sum over the days where rain was known. |
| `days_without_record`, `days_missing_etc`, `days_missing_rain` | Gaps. A gap is never counted as zero. |
| `complete` | True only if every day of the season has a record with ETc and rain. |

When `complete` is false, say "over the {days_counted} days recorded", not
"this season".

## 6. Scientific review log (23 Dec 2026)

| Item reviewed | Result |
| --- | --- |
| Prithvi farmer report (`prithvi_pdf.py`) | OK: says "not a diagnosis of crop health" and "check the soil before changing irrigation". |
| Ask Qatra templates (`ask/templates.py`) | OK: dose only when `show_dose`; ETc and dose labelled apart; fungal risk stated as a risk; no disease named. |
| Ask Qatra model prompt (`ask/providers.py`) | OK: the model never sees numbers (placeholders), any number in its draft is rejected. |
| FAO/INRA reference pages (`backend/knowledge/`) | **Fixed**: fungal rule, effective-rain rule, Kc source, spray threshold and rate now match the engine. Locked by `test_agronomy_knowledge.py`. |
| Ask reason codes (`grounding.py`, Explanation seat) | To fix by Explanation: `invalid_rain`, `invalid_et0`, `invalid_wind` are not mapped, so Ask says "no specific reason" when the reason is known. |
| `explanation.py` (Oct prototype, Explanation seat) | Not used by the app (only its own test). Contains wrong claims ("soil has enough moisture", hours of irrigation, mildew in Darija). Recommend deleting it. |

## Sources

- Allen R.G., Pereira L.S., Raes D., Smith M. (1998). *Crop evapotranspiration*,
  FAO Irrigation and Drainage Paper 56. https://www.fao.org/4/x0490e/x0490e00.htm
- Gao B.-C. (1996). NDWI — A normalized difference water index for remote sensing
  of vegetation liquid water from space. *Remote Sensing of Environment* 58(3).
- ESA Sentinel-2 user documentation (band resolutions, scene classification).
