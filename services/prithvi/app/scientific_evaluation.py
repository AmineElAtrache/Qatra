"""Reproducible proxy-agreement and controlled-injection benchmark tools.

No threshold fitting is performed. The configured operational threshold and
historical leave-one-out calibration remain fixed throughout evaluation.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import rasterio

from .preprocessing import HLSPreprocessor
from .spectral_xai import calibrated_zscore, calibrate_cube_without_target


def binary_metrics(labels, scores, threshold):
    labels = np.asarray(labels, dtype=bool).ravel()
    scores = np.asarray(scores, dtype=np.float64).ravel()
    valid = np.isfinite(scores)
    labels, scores = labels[valid], scores[valid]
    if not len(labels):
        return {"sample_count": 0, "class_counts": {"negative": 0, "positive": 0},
                "prevalence": None, "confusion_matrix": [[0, 0], [0, 0]],
                **{key: None for key in ("accuracy", "precision", "recall", "f1", "specificity", "balanced_accuracy", "roc_auc", "average_precision")}}
    predicted = scores > threshold
    tp = int(np.sum(predicted & labels)); fp = int(np.sum(predicted & ~labels))
    tn = int(np.sum(~predicted & ~labels)); fn = int(np.sum(~predicted & labels))
    positives = tp + fn; negatives = tn + fp
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / positives if positives else None
    specificity = tn / negatives if negatives else None
    f1 = 2 * precision * recall / (precision + recall) if precision is not None and recall is not None and precision + recall else (0.0 if precision == 0 and recall == 0 else None)
    auc = None
    ap = None
    if positives and negatives:
        order = np.argsort(scores, kind="mergesort")
        ranks = np.empty(len(scores), dtype=float)
        sorted_scores = scores[order]
        start = 0
        while start < len(order):
            end = start + 1
            while end < len(order) and sorted_scores[end] == sorted_scores[start]:
                end += 1
            ranks[order[start:end]] = (start + 1 + end) / 2
            start = end
        auc = float((ranks[labels].sum() - positives * (positives + 1) / 2) / (positives * negatives))
        descending = np.argsort(-scores, kind="mergesort")
        sorted_labels = labels[descending]
        cumulative_tp = np.cumsum(sorted_labels)
        cumulative_fp = np.cumsum(~sorted_labels)
        # Integrate only at distinct score thresholds, after all tied examples.
        ends = np.r_[np.flatnonzero(np.diff(scores[descending]) != 0), len(scores) - 1]
        previous_tp = 0
        ap_value = 0.0
        for index in ends:
            current_tp = int(cumulative_tp[index])
            recall_increment = (current_tp - previous_tp) / positives
            precision_at_threshold = current_tp / (current_tp + int(cumulative_fp[index]))
            ap_value += recall_increment * precision_at_threshold
            previous_tp = current_tp
        ap = float(ap_value)
    balanced = (recall + specificity) / 2 if recall is not None and specificity is not None else None
    return {
        "sample_count": int(len(labels)),
        "class_counts": {"negative": int(negatives), "positive": int(positives)},
        "prevalence": float(positives / len(labels)),
        "confusion_matrix": [[tn, fp], [fn, tp]],
        "accuracy": float((tp + tn) / len(labels)),
        "precision": None if precision is None else float(precision),
        "recall": None if recall is None else float(recall),
        "f1": None if f1 is None else float(f1),
        "specificity": None if specificity is None else float(specificity),
        "balanced_accuracy": None if balanced is None else float(balanced),
        "roc_auc": auc, "average_precision": ap,
    }


def _read(path):
    with rasterio.open(path) as source:
        return source.read(1, masked=True).filled(np.nan)


def _perturb(image, valid, row, column, patch_size, kind, intensity):
    changed = image.copy()
    ys = slice(row * patch_size, (row + 1) * patch_size)
    xs = slice(column * patch_size, (column + 1) * patch_size)
    region_valid = valid[ys, xs]
    channels = {"nir": (3,), "swir1": (4,), "swir2": (5,), "multiband": (0, 2, 3, 4, 5)}[kind]
    directions = {0: -1, 2: -1, 3: 1, 4: -1, 5: 1}
    for channel in channels:
        block = changed[channel, ys, xs]
        sign = directions.get(channel, 1)
        factor = max(0.0, 1.0 + sign * intensity)
        block[region_valid] *= factor
    return changed


def _plot_curves(labels, scores, path):
    if len(np.unique(labels)) < 2:
        return False
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    labels = np.asarray(labels, dtype=np.int64)
    scores = np.asarray(scores, dtype=np.float64)
    order = np.argsort(-scores, kind="mergesort")
    y = np.asarray(labels, dtype=bool)[order]
    xscore = np.asarray(scores)[order]
    ends = np.r_[np.flatnonzero(np.diff(xscore) != 0), len(y) - 1]
    tp = np.cumsum(y)[ends]
    fp = np.cumsum(~y)[ends]
    tpr = np.r_[0, tp / max(1, y.sum()), 1]
    fpr = np.r_[0, fp / max(1, (~y).sum()), 1]
    precision = tp / np.maximum(1, tp + fp)
    recall = tp / max(1, y.sum())
    fig, axes = plt.subplots(1, 2, figsize=(9, 4))
    axes[0].plot(fpr, tpr); axes[0].plot([0, 1], [0, 1], "--", color="grey"); axes[0].set(xlabel="False positive rate", ylabel="True positive rate", title="ROC")
    axes[1].plot(recall, precision); axes[1].set(xlabel="Recall", ylabel="Precision", title="Precision–recall")
    fig.suptitle("Prithvi proxy / synthetic injection evaluation")
    fig.tight_layout(); fig.savefig(path, dpi=140); plt.close(fig)
    return True


def evaluate_dataset(data_dir, analysis_dir, output_dir, config_path, *, seed=20261222,
                     intensities=(0.1, 0.2, 0.3), model=None):
    started = time.perf_counter()
    data_dir, analysis_dir, output_dir, config_path = map(Path, (data_dir, analysis_dir, output_dir, config_path))
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError("evaluation_output_directory_must_be_empty")
    anomaly_path = analysis_dir / "anomaly" / "anomaly_zscore.tif"
    ndvi_path = analysis_dir / "comparison" / "ndvi_anomaly_zscore.tif"
    ndmi_path = analysis_dir / "comparison" / "ndmi_anomaly_zscore.tif"
    if not all(path.is_file() for path in (anomaly_path, ndvi_path, ndmi_path)):
        metadata_path = data_dir / "metadata.json"
        plot_id = json.loads(metadata_path.read_text(encoding="utf-8")).get("plot_id") if metadata_path.is_file() else None
        return {"schema_version": "1.0", "status": "unavailable", "reason": "required_real_pipeline_outputs_missing",
                "plot_id": plot_id, "metrics": None, "runtime_seconds": float(time.perf_counter() - started)}
    metadata_path = data_dir / "metadata.json"
    if not metadata_path.is_file():
        return {"schema_version": "1.0", "status": "unavailable", "reason": "source_metadata_missing",
                "plot_id": None, "metrics": None, "runtime_seconds": float(time.perf_counter() - started)}
    prithvi_config_path = config_path.with_name("prithvi_config.json")
    if not config_path.is_file() or not prithvi_config_path.is_file():
        return {"schema_version": "1.0", "status": "unavailable", "reason": "analysis_configuration_missing",
                "plot_id": json.loads(metadata_path.read_text(encoding="utf-8")).get("plot_id"),
                "metrics": None, "runtime_seconds": float(time.perf_counter() - started)}
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    pre = HLSPreprocessor(str(prithvi_config_path))
    history = pre.load_history(data_dir)
    shared = pre.shared_mask(history["masks"])
    valid_patch = pre.valid_patches(shared)
    prithvi_z, ndvi_z, ndmi_z = map(_read, (anomaly_path, ndvi_path, ndmi_path))
    threshold = float(json.loads(config_path.read_text(encoding="utf-8"))["anomaly_threshold"])
    comparable = valid_patch & np.isfinite(prithvi_z) & np.isfinite(ndvi_z) & np.isfinite(ndmi_z)
    proxy_labels = (np.abs(ndvi_z) > threshold) | (np.abs(ndmi_z) > threshold)
    proxy_metrics = binary_metrics(proxy_labels[comparable], prithvi_z[comparable], threshold)

    embedding_path = analysis_dir / "temporal_embeddings.npy"
    if not embedding_path.is_file():
        raise ValueError("real_temporal_embeddings_missing")
    import torch
    cube = torch.from_numpy(np.load(embedding_path, allow_pickle=False)).float()
    if len(cube) != len(history["images"]):
        raise ValueError("embedding_history_mismatch")
    center, scale = calibrate_cube_without_target(cube)
    base_z = calibrated_zscore(cube[-1], cube[:-1], center, scale)
    test_patch_mask = valid_patch & ((np.indices(valid_patch.shape).sum(axis=0) % 2) == 1)
    if not test_patch_mask.any():
        test_patch_mask = valid_patch.copy()
    coordinates = np.argwhere(test_patch_mask)
    rng = np.random.default_rng(seed)
    rng.shuffle(coordinates)
    if model is None:
        from .feature_extractor import PrithviFeatureExtractor
        model = PrithviFeatureExtractor(pre, device="cpu")

    controls = {"metrics": binary_metrics(np.zeros(test_patch_mask.sum(), dtype=bool), base_z[test_patch_mask], threshold),
                "natural_anomalies_in_test_context": int(np.sum((base_z >= threshold) & test_patch_mask))}
    scenarios = []
    all_labels, all_scores = [], []
    kinds = ("nir", "swir1", "swir2", "multiband")
    for number, (kind, intensity) in enumerate((kind, value) for kind in kinds for value in intensities):
        row, column = map(int, coordinates[number % len(coordinates)])
        injected = _perturb(history["images"][-1], shared, row, column, pre.patch_size, kind, float(intensity))
        injected_embedding, inference_seconds = model.extract(injected, shared)
        scores = calibrated_zscore(injected_embedding, cube[:-1], center, scale)
        labels = np.zeros(test_patch_mask.shape, dtype=bool)
        labels[row, column] = True
        evaluated = test_patch_mask.copy()
        metrics = binary_metrics(labels[evaluated], scores[evaluated], threshold)
        scenarios.append({"scenario_id": f"{kind}_{intensity:.3f}", "perturbation": kind,
                          "intensity_fraction": float(intensity), "injected_patch": {"row": row, "column": column},
                          "injected_patch_score": float(scores[row, column]), "inference_seconds": float(inference_seconds),
                          "metrics": metrics, "test_spatial_partition": "odd row+column parity"})
        all_labels.extend(labels[evaluated].tolist()); all_scores.extend(scores[evaluated].tolist())
    aggregate = binary_metrics(all_labels, all_scores, threshold)
    curves_created = _plot_curves(all_labels, all_scores, output_dir / "evaluation_curves.png")
    payload = {
        "schema_version": "1.0", "status": "experimental", "evaluation_type": "proxy_agreement_and_controlled_synthetic_injection",
        "label_interpretation": "NDVI/NDMI masks are agreement proxies, not ground truth; synthetic labels identify injected locations only.",
        "plot_id": metadata.get("plot_id"), "target_date": history["dates"][-1],
        "source_acquisitions": len(history["dates"]), "valid_comparable_patches": int(comparable.sum()),
        "threshold": threshold, "threshold_policy": "fixed configuration value; not tuned on evaluation samples",
        "seed": int(seed), "spatial_partition": "controlled test metrics evaluate odd row+column parity; calibration uses historical dates only",
        "configuration": {"perturbation_types": list(kinds), "intensity_fractions": [float(value) for value in intensities],
                          "patch_size_pixels": int(pre.patch_size), "patch_resolution_m": float(pre.patch_size * abs(history["profile"]["transform"].a)),
                          "minimum_valid_pixel_pct": float(pre.min_valid_pct), "model_device": str(getattr(getattr(model, "device", None), "type", "unknown"))},
        "proxy_agreement": proxy_metrics, "unperturbed_control": controls,
        "synthetic_injection": {"scenario_count": len(scenarios), "scenarios": scenarios, "aggregate_test_metrics": aggregate,
                                "natural_anomalies_may_score_as_false_positives": True},
        "curves_plot": "evaluation_curves.png" if curves_created else None,
        "model": "Prithvi-EO-2.0-tiny-TL", "model_weights_changed": False,
        "runtime_seconds": float(time.perf_counter() - started),
        "limitations": ["Synthetic perturbations do not represent validated field events.",
                        "NDVI/NDMI proxy agreement is not independent truth.",
                        "Patch predictions cover surrounding context at native 480 m resolution."],
    }
    (output_dir / "evaluation.json").write_text(json.dumps(payload, allow_nan=False, indent=2), encoding="utf-8")
    return payload


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--analysis", type=Path, required=True, help="Existing output from the real Prithvi pipeline")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parent.parent / "config" / "analysis_config.json")
    parser.add_argument("--seed", type=int, default=20261222)
    args = parser.parse_args(argv)
    result = evaluate_dataset(args.data, args.analysis, args.output, args.config, seed=args.seed)
    print(json.dumps({"status": result["status"], "plot_id": result.get("plot_id"), "output": str(args.output)}))
    return 0 if result["status"] == "experimental" else 2


if __name__ == "__main__":
    raise SystemExit(main())
