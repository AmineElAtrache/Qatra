# Effective rain, irrigation efficiency and the daily dose — Qatra engine

What the engine does, so explanations match it. These notes never replace the
code (`app/services/agronomy_service.py`).

## Effective rain

- FAO-56 counts useful rain as precipitation minus runoff (P − RO).
- **Qatra MVP:** runoff is ignored for daily rain. When the root-zone water room
  is known, rain above that room drains and is not counted. Otherwise the whole
  day's rain is subtracted from the need.
- Rain 0 mm is a measurement: the dose is computed. Rain unknown is not: no dose
  is computed and the result is `needs_check` (`missing_rain`).

## Irrigation efficiency (project values)

| Method | Efficiency |
| --- | --- |
| Drip (`drip`) | 0.90 |
| Surface / gravity (`surface`) | 0.70 |

`gross_irrigation_mm = net_irrigation_mm / efficiency`

## Three different quantities

| Quantity | Meaning |
| --- | --- |
| ETc (mm/day) | Estimated water use of the trees |
| Gross dose (mm) | Water to apply today, after rain and efficiency, shown only when every input is known |
| Applied water (mm) | Water the farmer reports as applied; Qatra has no meter |

1 mm over 1 ha = 10 m³.

Source: Allen et al. (1998), FAO-56, chapter 8 (root-zone water balance, eq. 85).
https://www.fao.org/4/x0490e/x0490e0e.htm
