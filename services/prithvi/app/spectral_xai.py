"""Post-hoc spectral band sensitivity using frozen Prithvi inference."""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

BANDS = ("Blue", "Green", "Red", "Narrow NIR", "SWIR1", "SWIR2")


def _distance(target, reference):
    return (1 - F.cosine_similarity(target, reference, dim=-1)).clamp(0, 2).numpy()


def fixed_robust_calibration(historical_embeddings, min_robust_scale=0.001):
    """LOO median/MAD calibration from historical embeddings only."""
    history = historical_embeddings
    if len(history) < 3:
        raise ValueError("insufficient_historical_embeddings")
    distances = []
    for index in range(len(history)):
        reference = torch.cat((history[:index], history[index + 1:])).median(dim=0).values
        distances.append(_distance(history[index], reference))
    distances = np.stack(distances)
    center = np.median(distances, axis=0)
    mad = np.median(np.abs(distances - center), axis=0)
    return center, np.maximum(1.4826 * mad, min_robust_scale)


def calibrated_zscore(target_embedding, historical_embeddings, center, scale):
    reference = historical_embeddings.median(dim=0).values
    return (_distance(target_embedding, reference) - center) / scale


def calibrate_cube_without_target(embedding_cube, min_robust_scale=0.001):
    """Explicitly exclude the final (test/target) date from calibration."""
    if len(embedding_cube) < 4:
        raise ValueError("insufficient_historical_embeddings")
    return fixed_robust_calibration(embedding_cube[:-1], min_robust_scale)


def signed_band_influence(original_zscore, ablated_zscore):
    """Positive means the band raises the original anomaly score; negative is retained."""
    return np.asarray(original_zscore, dtype=np.float64) - np.asarray(ablated_zscore, dtype=np.float64)


def generate_spectral_ablation(history, cube, shared_valid, preprocessor, extractor, output_dir,
                               *, threshold=3.5, max_selected=10):
    started = time.perf_counter()
    if len(cube) != len(history["images"]) or len(cube) < 4:
        return {"status": "unavailable", "reason": "insufficient_historical_embeddings"}
    valid_patches = preprocessor.valid_patches(shared_valid)
    if not valid_patches.any():
        return {"status": "unavailable", "reason": "no_valid_shared_patches"}
    try:
        center, scale = calibrate_cube_without_target(cube)
        original = calibrated_zscore(cube[-1], cube[:-1], center, scale)
    except ValueError:
        return {"status": "unavailable", "reason": "insufficient_historical_embeddings"}
    anomalous = np.argwhere(valid_patches & np.isfinite(original) & (original > threshold))
    if not len(anomalous):
        return {"status": "unavailable", "reason": "no_detected_anomalies"}
    order = np.argsort([original[r, c] for r, c in anomalous])[::-1][:max_selected]
    selected = anomalous[order]

    historical_images = np.stack(history["images"][:-1], axis=0)
    historical_pixel_median = np.median(historical_images, axis=0)
    target = history["images"][-1]
    results = []
    for band_index, band_name in enumerate(BANDS):
        ablated = target.copy()
        ablated[band_index, shared_valid] = historical_pixel_median[band_index, shared_valid]
        embedding, _ = extractor.extract(ablated, shared_valid)
        ablated_z = calibrated_zscore(embedding, cube[:-1], center, scale)
        influences = []
        for row, column in selected:
            value = float(signed_band_influence(original[row, column], ablated_z[row, column]))
            influences.append({"row": int(row), "column": int(column),
                               "original_zscore": float(original[row, column]),
                               "ablated_zscore": float(ablated_z[row, column]),
                               "signed_influence": value})
        results.append({"band": band_name, "channel_index": band_index,
                        "mean_signed_influence": float(np.mean([item["signed_influence"] for item in influences])),
                        "patches": influences})

    payload = {
        "schema_version": "1.0",
        "status": "experimental",
        "method": "single-band historical pixel-median ablation",
        "calibration": "fixed leave-one-out historical embedding median/MAD; unchanged for all ablations",
        "anomaly_threshold": float(threshold),
        "selected_patch_count": len(selected),
        "band_influence": results,
        "interpretation": "Post-hoc model sensitivity only; not causal or agronomic explanation.",
        "limitations": ["Correlated bands and nonlinear interactions are not isolated.",
                        "Replacing one band can create out-of-distribution inputs."],
        "runtime_seconds": float(time.perf_counter() - started),
    }
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "spectral_xai.json").write_text(json.dumps(payload, allow_nan=False, indent=2), encoding="utf-8")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, axis = plt.subplots(figsize=(8, 4.5))
        values = [item["mean_signed_influence"] for item in results]
        axis.bar(BANDS, values, color=["#4778a8" if x >= 0 else "#c66b58" for x in values])
        axis.axhline(0, color="#333333", linewidth=0.8)
        axis.set_ylabel("Original z-score − band-ablated z-score")
        axis.set_title("Prithvi spectral band sensitivity (experimental)")
        axis.tick_params(axis="x", rotation=20)
        fig.tight_layout()
        fig.savefig(output / "spectral_xai.png", dpi=140)
        plt.close(fig)
    except ImportError:
        payload["plot_status"] = "unavailable"
        (output / "spectral_xai.json").write_text(json.dumps(payload, allow_nan=False, indent=2), encoding="utf-8")
    return payload
