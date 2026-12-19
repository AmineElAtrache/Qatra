
import json
import numpy as np
import rasterio

from pathlib import Path
from scipy.stats import spearmanr
from .raster_utils import save_patch_raster


class SpectralComparison:

    def __init__(
        self,
        preprocessor,
        threshold=3.5,
        min_robust_scale=0.001
    ):

        self.preprocessor = preprocessor
        self.threshold = threshold
        self.min_robust_scale = min_robust_scale

    def compute_index(self, a, b, valid):

        denominator = a + b

        mask = (
            valid
            & np.isfinite(a)
            & np.isfinite(b)
            & (a >= 0)
            & (b >= 0)
            & (denominator > 1e-6)
        )

        result = np.full(
            a.shape,
            np.nan,
            dtype=np.float32
        )

        np.divide(
            a - b,
            denominator,
            out=result,
            where=mask
        )

        return result

    def aggregate_patches(self, array, mask):

        g = self.preprocessor.grid_size
        p = self.preprocessor.patch_size

        values = np.where(mask, array, 0)

        sums = values.reshape(
            g, p, g, p
        ).sum(axis=(1, 3))

        counts = mask.reshape(
            g, p, g, p
        ).sum(axis=(1, 3))

        return np.divide(
            sums,
            counts,
            out=np.full(
                sums.shape,
                np.nan,
                dtype=np.float32
            ),
            where=counts > 0
        )

    def robust_zscore(self, cube):

        history = cube[:-1]
        target = cube[-1]
        # Compute only columns with at least one finite reference. This keeps
        # invalid patches unavailable without triggering all-NaN reductions.
        has_reference = np.isfinite(history).any(axis=0)
        calculation_dtype = np.result_type(target.dtype, np.float32)
        median = np.full(target.shape, np.nan, dtype=calculation_dtype)
        mad = np.full(target.shape, np.nan, dtype=calculation_dtype)
        if has_reference.any():
            reference = history[:, has_reference]
            center = np.nanmedian(reference, axis=0)
            median[has_reference] = center
            deviations = np.abs(reference - center)
            mad[has_reference] = np.nanmedian(deviations, axis=0)
        scale = np.maximum(1.4826 * mad, self.min_robust_scale)
        return (target - median) / scale

    def correlation(self, a, b):

        if len(a) < 3:
            return None

        if np.std(a) == 0 or np.std(b) == 0:
            return None

        value = spearmanr(a, b).statistic

        return (
            float(value)
            if np.isfinite(value)
            else None
        )

    def analyze(
        self,
        history,
        anomaly_dir,
        output_dir
    ):

        anomaly_dir = Path(anomaly_dir)
        output = Path(output_dir)

        output.mkdir(
            parents=True,
            exist_ok=True
        )

        images = history["images"]
        dates = history["dates"]
        profile = history["profile"]

        shared_valid = self.preprocessor.shared_mask(
            history["masks"]
        )

        ndvi_images = []
        ndmi_images = []

        for image in images:

            red = image[2]
            nir = image[3]
            swir = image[4]

            ndvi_images.append(
                self.compute_index(
                    nir, red, shared_valid
                )
            )

            ndmi_images.append(
                self.compute_index(
                    nir, swir, shared_valid
                )
            )

        ndvi_images = np.stack(ndvi_images)
        ndmi_images = np.stack(ndmi_images)

        index_valid = (
            shared_valid
            & np.isfinite(ndvi_images).all(axis=0)
            & np.isfinite(ndmi_images).all(axis=0)
        )

        coverage = self.preprocessor.patch_coverage(
            index_valid
        )

        ndvi_cube = np.stack([
            self.aggregate_patches(image, index_valid)
            for image in ndvi_images
        ])

        ndmi_cube = np.stack([
            self.aggregate_patches(image, index_valid)
            for image in ndmi_images
        ])

        ndvi_z = self.robust_zscore(ndvi_cube)
        ndmi_z = self.robust_zscore(ndmi_cube)

        with rasterio.open(
            anomaly_dir / "anomaly_zscore.tif"
        ) as src:

            prithvi_z = src.read(
                1,
                masked=True
            ).filled(np.nan)

        with rasterio.open(
            anomaly_dir / "anomaly_quality_class.tif"
        ) as src:

            quality_class = src.read(
                1,
                masked=True
            ).filled(np.nan)

        valid = (
            (coverage >= self.preprocessor.min_valid_pct)
            & np.isfinite(prithvi_z)
            & np.isfinite(ndvi_z)
            & np.isfinite(ndmi_z)
            & np.isfinite(quality_class)
        )

        if not valid.any():

            return {
                "status": "unavailable",
                "reason": "no_comparable_patches"
            }

        ndvi_anomaly = (
            (np.abs(ndvi_z) > self.threshold)
            & valid
        )

        ndmi_anomaly = (
            (np.abs(ndmi_z) > self.threshold)
            & valid
        )

        prithvi_anomaly = (
            (prithvi_z > self.threshold)
            & valid
        )

        classical = (
            ndvi_anomaly | ndmi_anomaly
        )

        common = (
            classical & prithvi_anomaly
        )

        classical_only = (
            classical & ~prithvi_anomaly
        )

        prithvi_only = (
            prithvi_anomaly & ~classical
        )

        comparison = np.zeros(
            valid.shape,
            dtype=np.float32
        )

        comparison[classical_only] = 1
        comparison[prithvi_only] = 2
        comparison[common] = 3

        rasters = {
            "ndvi_anomaly_zscore.tif": ndvi_z,
            "ndmi_anomaly_zscore.tif": ndmi_z,
            "anomaly_comparison.tif": comparison
        }

        for filename, array in rasters.items():

            save_patch_raster(
                output / filename,
                array,
                profile,
                self.preprocessor.patch_size,
                valid
            )

        report = {
            "plot_id": history["metadata"]["plot_id"],
            "target_date": dates[-1],
            "reference_acquisitions": len(dates) - 1,
            "comparable_patches": int(valid.sum()),
            "prithvi_anomalies": int(
                prithvi_anomaly.sum()
            ),
            "ndvi_anomalies": int(
                ndvi_anomaly.sum()
            ),
            "ndmi_anomalies": int(
                ndmi_anomaly.sum()
            ),
            "classical_anomalies": int(
                classical.sum()
            ),
            "common_anomalies": int(
                common.sum()
            ),
            "prithvi_only_anomalies": int(
                prithvi_only.sum()
            ),
            "classical_only_anomalies": int(
                classical_only.sum()
            ),
            "prithvi_only_good_neighborhood": int(
                (prithvi_only & (quality_class == 2)).sum()
            ),
            "spearman_prithvi_ndvi": self.correlation(
                prithvi_z[valid],
                np.abs(ndvi_z[valid])
            ),
            "spearman_prithvi_ndmi": self.correlation(
                prithvi_z[valid],
                np.abs(ndmi_z[valid])
            ),
            "threshold": self.threshold,
            "analysis_scope": "surrounding_context",
            "status": "experimental"
        }

        with open(
            output / "comparison_report.json",
            "w"
        ) as file:

            json.dump(report, file, indent=2)

        return report
