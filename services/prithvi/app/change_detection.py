
import json
import numpy as np
import torch.nn.functional as F

from pathlib import Path
from .raster_utils import save_patch_raster


class ChangeDetector:

    def __init__(self, preprocessor, extractor):

        self.preprocessor = preprocessor
        self.extractor = extractor

    def analyze(
        self,
        history,
        output_dir,
        earlier_date=None,
        later_date=None
    ):

        output = Path(output_dir)
        output.mkdir(parents=True, exist_ok=True)

        dates = history["dates"]
        images = history["images"]
        masks = history["masks"]
        profile = history["profile"]

        earlier_date = earlier_date or dates[0]
        later_date = later_date or dates[-1]

        if earlier_date not in dates or later_date not in dates:
            raise ValueError("Requested dates unavailable")

        if earlier_date >= later_date:
            raise ValueError("Invalid date order")

        i = dates.index(earlier_date)
        j = dates.index(later_date)

        shared_valid = (
            masks[i] & masks[j]
        )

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

        embedding_t1, time_t1 = self.extractor.extract(
            images[i],
            shared_valid
        )

        embedding_t2, time_t2 = self.extractor.extract(
            images[j],
            shared_valid
        )

        similarity = F.cosine_similarity(
            embedding_t1,
            embedding_t2,
            dim=-1
        )

        change = (
            1 - similarity
        ).clamp(0, 2).numpy()

        scores = change[valid_patches]

        patch_size = self.preprocessor.patch_size

        save_patch_raster(
            output / "prithvi_change_map.tif",
            change,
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

        np.save(
            output / "embedding_t1.npy",
            embedding_t1.numpy()
        )

        np.save(
            output / "embedding_t2.npy",
            embedding_t2.numpy()
        )

        report = {
            "plot_id": history["metadata"]["plot_id"],
            "model": "Prithvi-EO-2.0-tiny-TL",
            "analysis_type": "spatial_change_detection",
            "earlier_date": earlier_date,
            "later_date": later_date,
            "distance_metric": "cosine_distance",
            "source_resolution_m": abs(profile["transform"].a),
            "map_resolution_m": abs(profile["transform"].a) * patch_size,
            "total_patches": int(valid_patches.size),
            "valid_patches": int(valid_patches.sum()),
            "valid_patch_pct": float(valid_patches.mean() * 100),
            "shared_valid_pixel_pct": float(shared_valid.mean() * 100),
            "change_score": float(scores.mean()),
            "median_change": float(np.median(scores)),
            "min_change": float(scores.min()),
            "max_change": float(scores.max()),
            "std_change": float(scores.std()),
            "inference_time_seconds": time_t1 + time_t2,
            "mask_strategy": "shared_two_dates",
            "temporal_coordinates_used": False,
            "location_coordinates_used": False,
            "analysis_scope": "surrounding_context",
            "status": "experimental"
        }

        with open(output / "change_report.json", "w") as file:
            json.dump(report, file, indent=2)

        return report
