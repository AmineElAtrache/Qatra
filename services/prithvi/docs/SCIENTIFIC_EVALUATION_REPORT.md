# Prithvi-EO-2.0-tiny-TL: research evaluation and XAI report

This report is for research and engineering review. It is not an operational
agricultural accuracy claim. It must remain outside the farmer-facing Qatra
application unless a protected developer/research role is introduced.

## Model and inference

The pipeline uses the frozen, pretrained Prithvi-EO-2.0-tiny-TL encoder. The
configured encoder has six input channels, embedding width 192, 12 transformer
blocks and 3 attention heads; no weights are fine-tuned. Inputs are HLS
reflectance bands Blue (B02), Green (B03), Red (B04), Narrow NIR (B05), SWIR1
(B06) and SWIR2 (B07). Source imagery is 30 m. A 224-pixel input is divided
into 16-pixel patches, yielding a 14 by 14 grid; each native anomaly patch
covers about 480 m on the ground. Predictions describe surrounding context and
do not establish a condition inside an individual parcel.

The acquisition stage selects valid HLS observations for the requested period,
applies the fixed common validity masks and quality thresholds, then runs the
frozen encoder. Change detection compares temporal embeddings. Anomaly scores
compare current embeddings with historical robust references (median/MAD) and
use the fixed z threshold 3.5; at least eight historical observations are
required. These are experimental anomaly signals, not diagnoses.

## Reproducibility and artifacts

The checked-in versioned outputs are the source of truth:

| Dataset | Evaluation JSON | Curves |
|---|---|---|
| AGRI-001 (`agri001_v1_retry`) | [`evaluation.json`](../evaluation/v1/agri001_v1_retry/evaluation.json) | [`evaluation_curves.png`](../evaluation/v1/agri001_v1_retry/evaluation_curves.png) |
| MA-001 (`ma001_v1`) | [`evaluation.json`](../evaluation/v1/ma001_v1/evaluation.json) | [`evaluation_curves.png`](../evaluation/v1/ma001_v1/evaluation_curves.png) |

The nine-panel scientific outputs generated from the same real pipeline runs:

**AGRI-001**

![AGRI-001 Prithvi nine-panel scientific visualization](figures/agri001-nine-panel.png)

**MA-001 (urban demonstration/test case)**

![MA-001 Prithvi nine-panel scientific visualization](figures/ma001-nine-panel.png)

Re-run on the existing local HLS outputs and model configuration with:

```powershell
docker exec qatra-prithvi-api-1 python -m app.scientific_evaluation `
  --data /model/data_agri_001_dynamic_20261219_173340 `
  --analysis /model/results_agri_001_dynamic_20261219_173750 `
  --output /evaluation/v1/agri001_v1_reproduced `
  --config /app/config/analysis_config.json --seed 20261222
docker exec qatra-prithvi-api-1 python -m app.scientific_evaluation `
  --data /model/data_dynamic_MA001_20261219_171901 `
  --analysis /model/results_dynamic_MA001_20261219_172326 `
  --output /evaluation/v1/ma001_v1_reproduced `
  --config /app/config/analysis_config.json --seed 20261222
```

The container must have the current source, its cached model/configuration and
the sibling `model` directory mounted read-only at `/model` and the evaluation
directory mounted at `/evaluation` by `docker-compose.prithvi.yml`. Set
`$env:PRITHVI_MODEL_DATA_DIR` to the absolute sibling model path before service
recreation if it is not `../model`. Evaluation JSON records
the seed, configuration, threshold, runtime and scenario results. The model
weights remain unchanged. Exact paths can be overridden with the CLI's
`--data`, `--analysis`, `--output`, and `--config` options for the host's model directory.

## Proxy agreement (not ground truth)

The binary labels are NDVI/NDMI anomaly masks on comparable valid patches.
They are proxies only. Curves use continuous anomaly scores. Rows below show
the fixed-threshold confusion matrix as `[[TN, FP], [FN, TP]]`.

| Dataset | n (negative / positive) | prevalence | confusion matrix | accuracy | precision | recall | F1 | specificity | balanced accuracy | ROC-AUC | average precision |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| AGRI-001 | 194 (189 / 5) | 2.58% | `[[189, 0], [4, 1]]` | **97.9%** | **100.0%** | 20.0% | 33.3% | 100.0% | 60.0% | 0.4899 | 0.2221 |
| MA-001 | 171 (166 / 5) | 2.92% | `[[162, 4], [5, 0]]` | 94.7% | 0.0% | 0.0% | 0.0% | 97.6% | 48.8% | 0.7699 | 0.0907 |

AGRI-001 accuracy is 97.9%; its precision is 100%. These are distinct metrics.
MA-001 is an urban demonstration/test case and is not representative of an
agricultural plot. Both datasets are small and strongly imbalanced; especially
for the proxy positives, these figures are unstable.

## Controlled synthetic injection

Evaluation copies a real HLS target image, preserves historical embeddings and
calibration, and recomputes actual target embeddings and anomaly scores with
fixed random seed 20261222. The 12 scenarios cover NIR, SWIR1, SWIR2 and
multiband perturbations at 0.1, 0.2 and 0.3 intensity fractions. Unperturbed
controls are included. The spatial parity holdout is used for test scoring;
the threshold is fixed at 3.5 and is not tuned on final test samples.

| Dataset | scenarios | aggregate n (negative / injected) | confusion matrix | accuracy | precision | recall | F1 | specificity | balanced accuracy | ROC-AUC | average precision | runtime |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| AGRI-001 | 12 | 1164 (1152 / 12) | `[[1152, 0], [2, 10]]` | 99.83% | 100.0% | 83.3% | 90.9% | 100.0% | 91.7% | 0.9982 | 0.9437 | 24.07 s |
| MA-001 | 12 | 1020 (1008 / 12) | `[[996, 12], [1, 11]]` | 98.73% | 47.8% | 91.7% | 62.9% | 98.8% | 95.2% | 0.9940 | 0.7579 | 19.81 s |

Synthetic labels mark injected locations only. Repeated patch observations
across scenarios are not independent field samples, and a naturally occurring
anomaly can be scored as a synthetic false positive. Synthetic recovery does
not establish agricultural stress detection accuracy.

## Spectral ablation and evidence

For each selected anomalous patch, each target band is replaced on the fixed
common valid mask by that pixel's historical median. The frozen model is run
again while historical embeddings, robust calibration and threshold remain
fixed. Signed influence is `original z-score - ablated z-score`; negative
contributions are retained. This is post-hoc model sensitivity, not a causal
or agronomic explanation. Temporal and NDVI/NDMI evidence remain separate
complementary evidence.

Per-analysis reports may publish genuine spectral ablation records and their
bar-chart artifact. Historical reports without those optional fields remain
valid and should show “explication non disponible.” Do not infer missing
influences from the benchmark or from this report. The original nine-panel
scientific visualization is available from each completed analysis's
`advanced_satellite_analysis` artifact; it is retained for technical review,
not used as a georeferenced raster overlay.

## Limitations

- No independent field ground truth is available in these evaluations.
- NDVI/NDMI masks are proxy labels, not validated labels.
- Synthetic perturbations do not represent field events.
- Patch observations are context at about 480 m, not parcel-level diagnoses.
- Clouds, missing acquisitions, georegistration, seasonality and domain shift
  affect evidence quality.
- An anomaly alone does not establish water stress, disease, irrigation need,
  or a cause of change. Field observations are required.
