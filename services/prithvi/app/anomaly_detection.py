
import json
import torch
import numpy as np
import torch.nn.functional as F

from pathlib import Path
from scipy.ndimage import minimum_filter
from .raster_utils import save_patch_raster


class TemporalAnomalyDetector:

    def __init__(
        self,
        preprocessor,
        threshold=3.5,
        min_robust_scale=0.001,
        min_reference_acquisitions=8,
        min_neighborhood_quality=90
    ):

        self.preprocessor = preprocessor
        self.threshold = threshold
        self.min_robust_scale = min_robust_scale
        self.min_reference_acquisitions = min_reference_acquisitions
        self.min_neighborhood_quality = min_neighborhood_quality

    def distance(self, a, b):

        return (
            1 - F.cosine_similarity(a, b, dim=-1)
        ).clamp(0, 2).numpy()

    def analyze(
        self,
        history,
        cube,
        shared_valid,
        output_dir
    ):

        output = Path(output_dir)
        output.mkdir(parents=True, exist_ok=True)

        dates = history["dates"]
        profile = history["profile"]

        if len(cube) != len(dates):
            raise ValueError("Embedding and date mismatch")

        if len(dates) - 1 < self.min_reference_acquisitions:
            return {
                "status": "unavailable",
                "reason": "insufficient_reference_acquisitions",
                "available": len(dates) - 1,
                "required": self.min_reference_acquisitions
            }

        coverage = self.preprocessor.patch_coverage(
            shared_valid
        )

        valid_patches = (
            coverage >= self.preprocessor.min_valid_pct
        )

        if not valid_patches.any():
            return {
                "status": "unavailable",
                "reason": "no_valid_shared_patches"
            }

        historical_cube = cube[:-1]
        target = cube[-1]

        reference = historical_cube.median(
            dim=0
        ).values

        target_distance = self.distance(
            target,
            reference
        )

        historical_distances = []

        for i in range(len(historical_cube)):

            remaining = torch.cat([
                historical_cube[:i],
                historical_cube[i + 1:]
            ])

            local_reference = remaining.median(
                dim=0
            ).values

            historical_distances.append(
                self.distance(
                    historical_cube[i],
                    local_reference
                )
            )

        historical_distances = np.stack(
            historical_distances
        )

        median_distance = np.median(
            historical_distances,
            axis=0
        )

        mad = np.median(
            np.abs(
                historical_distances - median_distance
            ),
            axis=0
        )

        robust_scale = np.maximum(
            1.4826 * mad,
            self.min_robust_scale
        )

        robust_z = (
            target_distance - median_distance
        ) / robust_scale

        anomaly_mask = (
            (robust_z > self.threshold)
            & valid_patches
        )

        neighborhood_quality = minimum_filter(
            coverage,
            size=3,
            mode="nearest"
        )

        good_neighborhood = (
            anomaly_mask
            & (
                neighborhood_quality
                >= self.min_neighborhood_quality
            )
        )

        quality_warning = (
            anomaly_mask
            & ~good_neighborhood
        )

        quality_class = np.zeros(
            coverage.shape,
            dtype=np.float32
        )

        quality_class[quality_warning] = 1
        quality_class[good_neighborhood] = 2

        patch_size = self.preprocessor.patch_size

        rasters = {
            "anomaly_distance.tif": target_distance,
            "anomaly_zscore.tif": robust_z,
            "anomaly_mask.tif": anomaly_mask,
            "historical_variability.tif": mad,
            "historical_reference_distance.tif": median_distance,
            "anomaly_quality_class.tif": quality_class
        }

        for filename, array in rasters.items():

            save_patch_raster(
                output / filename,
                array,
                profile,
                patch_size,
                valid_patches
            )

        save_patch_raster(
            output / "patch_valid_coverage.tif",
            coverage,
            profile,
            patch_size
        )

        save_patch_raster(
            output / "neighborhood_quality.tif",
            neighborhood_quality,
            profile,
            patch_size
        )

        np.save(
            output / "temporal_embeddings.npy",
            cube.numpy()
        )

        valid_count = int(valid_patches.sum())
        anomaly_count = int(anomaly_mask.sum())

        report = {
            "plot_id": history["metadata"]["plot_id"],
            "model": "Prithvi-EO-2.0-tiny-TL",
            "analysis_type": "temporal_anomaly_detection",
            "reference_dates": dates[:-1],
            "target_date": dates[-1],
            "acquisitions": len(dates),
            "reference_acquisitions": len(dates) - 1,
            "embedding_cube_shape": list(cube.shape),
            "source_resolution_m": abs(profile["transform"].a),
            "map_resolution_m": abs(profile["transform"].a) * patch_size,
            "shared_valid_pixel_pct": float(shared_valid.mean() * 100),
            "total_patches": int(valid_patches.size),
            "valid_patches": valid_count,
            "valid_patch_pct": float(valid_patches.mean() * 100),
            "mean_anomaly_distance": float(
                target_distance[valid_patches].mean()
            ),
            "max_anomaly_distance": float(
                target_distance[valid_patches].max()
            ),
            "mean_robust_zscore": float(
                robust_z[valid_patches].mean()
            ),
            "max_robust_zscore": float(
                robust_z[valid_patches].max()
            ),
            "anomalous_patches": anomaly_count,
            "anomalous_patch_pct": float(
                anomaly_count / valid_count * 100
            ),
            "good_neighborhood_anomalies": int(
                good_neighborhood.sum()
            ),
            "quality_warning_anomalies": int(
                quality_warning.sum()
            ),
            "anomaly_threshold": self.threshold,
            "minimum_robust_scale": self.min_robust_scale,
            "minimum_neighborhood_quality": self.min_neighborhood_quality,
            "mask_strategy": "shared_all_dates",
            "reference_calibration": "leave_one_out",
            "temporal_coordinates_used": False,
            "location_coordinates_used": False,
            "analysis_scope": "surrounding_context",
            "status": "experimental"
        }

        with open(output / "anomaly_report.json", "w") as file:
            json.dump(report, file, indent=2)

        return report
