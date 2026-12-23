# Fungal risk and spraying — Qatra engine rules

Notes the explanation module may cite. The label stays the generic
`fungal_risk`: no citrus disease is named until an agronomist names it
(mildiou and oïdium are vine and vegetable diseases, not citrus labels).

## Fungal risk (weather rule v1)

The risk is a forecast from today's weather, **not** an observation of disease
on the trees. Three wet-weather conditions are counted:

| Condition | Threshold |
| --- | --- |
| Humid air | relative humidity ≥ 80 % |
| Mild temperature | 15 to 28 °C |
| Rain | ≥ 2 mm |

3 conditions → `high`, 2 → `medium`, 0–1 → `low`.
Humidity or temperature unknown → risk unknown. Rain unknown → risk unknown
whenever rain could change the level.

## Spraying

- Spraying is blocked when wind is **at or above 15 km/h**, or when wind is
  unknown (no guess).
- Spray volume = plot area × 400 L/ha (project value). The product amount needs the product's
  dose per 100 L.

## What an explanation may say

- "Today's weather favours fungal disease (humid, mild, rainy)."
- "Do not spray today: wind is too strong (or unknown)."
- Never name a disease, claim a disease is present, or recommend a product.
