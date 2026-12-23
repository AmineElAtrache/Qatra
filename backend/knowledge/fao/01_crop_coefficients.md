# Crop coefficients (Kc) for citrus — Qatra project values

The values below are the **project's MVP values** used by the engine
(`app/services/agronomy_service.py:KC_TABLE`, version `citrus-mvp-0.1`).
They are close to, but not the same as, FAO-56 Table 12. They are kept so the
reference day stays ET0 4.2 × Kc 0.75 = ETc 3.15 mm, and must be reviewed by an
agronomist before field use.

## Project table (used by the engine)

| Stage | Kc | Typical window (Morocco) |
| --- | --- | --- |
| initial | 0.70 | post-planting / new growth |
| flowering | 0.75 | bloom |
| fruit_growth | 0.75 | fruit set → veraison |
| maturity | 0.70 | ripening |
| dormant | 0.65 | winter rest (project value, no FAO-56 stage) |

## FAO-56 Table 12 reference values for citrus (for comparison)

| Orchard | Kc ini | Kc mid | Kc end |
| --- | --- | --- | --- |
| No ground cover, 70 % canopy | 0.70 | 0.65 | 0.70 |
| Active ground cover, 70 % canopy | 0.75 | 0.70 | 0.75 |

Citrus Kc is lower in mid-season because the trees close their stomata under
high evaporative demand.

## Formula

`ETc = Kc × ET0`, in mm per day. ETc is the estimated water use of the trees,
**not** the dose to apply. ET0 comes from the FAO-56 Penman-Monteith equation.

Source: Allen et al. (1998), FAO Irrigation and Drainage Paper 56, Table 12.
https://www.fao.org/4/x0490e/x0490e0b.htm
