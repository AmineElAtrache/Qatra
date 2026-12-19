
import json
import numpy as np
import rasterio
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt

from pathlib import Path
from matplotlib.colors import ListedColormap, BoundaryNorm
from matplotlib.patches import Patch


class AnalysisVisualizer:

    def _require_raster(self, path):
        path = Path(path)
        if not path.is_file():
            try:
                identifier = path.resolve().relative_to(self._artifact_root.resolve()).as_posix()
            except (AttributeError, ValueError):
                identifier = path.name
            raise FileNotFoundError(identifier)
        return path

    def read_raster(self, path):

        path = self._require_raster(path)

        with rasterio.open(path) as src:

            array = src.read(
                1,
                masked=True
            ).filled(np.nan)

            bounds = src.bounds

        extent = [
            bounds.left,
            bounds.right,
            bounds.bottom,
            bounds.top
        ]

        return array, extent

    def read_rgb(self, path):

        path = self._require_raster(path)

        with rasterio.open(path) as src:

            data = src.read().astype(np.float32)
            bounds = src.bounds

        rgb = data[[2, 1, 0]].transpose(
            1, 2, 0
        )

        valid = (
            (data[6] == 1)
            & np.isfinite(rgb).all(axis=2)
            & (rgb != -9999).all(axis=2)
        )

        rgb[~valid] = np.nan

        return rgb, [
            bounds.left,
            bounds.right,
            bounds.bottom,
            bounds.top
        ]

    def generate(self, data_dir, results_dir, report=None):

        data_dir = Path(data_dir)
        results = Path(results_dir)
        self._artifact_root = results

        if report is None:
            report_path = results / "report.json"
            if not report_path.is_file():
                raise FileNotFoundError("report.json")
            with report_path.open(encoding="utf-8") as file:
                report = json.load(file)

        change = report["change_detection"]
        anomaly = report["anomaly_detection"]

        if (
            change["status"] == "unavailable"
            or anomaly["status"] == "unavailable"
        ):
            raise ValueError(
                "Both analyses must be available"
            )

        earlier = change["earlier_date"]
        later = change["later_date"]

        rgb1, extent1 = self.read_rgb(
            data_dir / f"hls_{earlier}.tif"
        )

        rgb2, extent2 = self.read_rgb(
            data_dir / f"hls_{later}.tif"
        )

        combined = np.concatenate([
            rgb1.reshape(-1, 3),
            rgb2.reshape(-1, 3)
        ])

        low = np.nanpercentile(
            combined, 2, axis=0
        )

        high = np.nanpercentile(
            combined, 98, axis=0
        )

        scale = np.maximum(
            high - low, 1e-6
        )

        rgb1 = np.nan_to_num(
            np.clip((rgb1 - low) / scale, 0, 1)
        )

        rgb2 = np.nan_to_num(
            np.clip((rgb2 - low) / scale, 0, 1)
        )

        fig, axes = plt.subplots(
            3, 3,
            figsize=(19, 17),
            constrained_layout=True
        )

        axes = axes.ravel()

        axes[0].imshow(
            rgb1,
            extent=extent1
        )

        axes[0].set_title(
            f"RGB — {earlier}"
        )

        axes[1].imshow(
            rgb2,
            extent=extent2
        )

        axes[1].set_title(
            f"RGB — {later}"
        )

        def show_map(
            ax,
            path,
            title,
            cmap,
            vmin=None,
            vmax=None
        ):

            array, extent = self.read_raster(path)

            image = ax.imshow(
                array,
                extent=extent,
                cmap=cmap,
                vmin=vmin,
                vmax=vmax,
                interpolation="nearest"
            )

            ax.set_title(title)

            fig.colorbar(
                image,
                ax=ax,
                shrink=0.75
            )

        show_map(
            axes[2],
            results / "change/prithvi_change_map.tif",
            "Prithvi Change Detection",
            "inferno",
            vmin=0
        )

        show_map(
            axes[3],
            results / "anomaly/anomaly_distance.tif",
            "Historical Anomaly Distance",
            "magma",
            vmin=0
        )

        show_map(
            axes[4],
            results / "anomaly/anomaly_zscore.tif",
            "Prithvi Robust Z-score",
            "coolwarm"
        )

        show_map(
            axes[5],
            results / "anomaly/patch_valid_coverage.tif",
            "Shared Pixel Coverage (%)",
            "viridis",
            vmin=0,
            vmax=100
        )

        ndvi, _ = self.read_raster(
            results / "comparison/ndvi_anomaly_zscore.tif"
        )

        ndmi, _ = self.read_raster(
            results / "comparison/ndmi_anomaly_zscore.tif"
        )

        limit = max(
            3.5,
            float(np.nanmax(np.abs(ndvi))),
            float(np.nanmax(np.abs(ndmi)))
        )

        show_map(
            axes[6],
            results / "comparison/ndvi_anomaly_zscore.tif",
            "NDVI Robust Z-score",
            "RdBu_r",
            -limit,
            limit
        )

        show_map(
            axes[7],
            results / "comparison/ndmi_anomaly_zscore.tif",
            "NDMI Robust Z-score",
            "RdBu_r",
            -limit,
            limit
        )

        comparison, extent = self.read_raster(
            results / "comparison/anomaly_comparison.tif"
        )

        colors = [
            "#d9d9d9",
            "#3182bd",
            "#e6550d",
            "#31a354"
        ]

        labels = [
            "No anomaly",
            "Classical only",
            "Prithvi only",
            "Both approaches"
        ]

        cmap = ListedColormap(colors)

        norm = BoundaryNorm(
            [-0.5, 0.5, 1.5, 2.5, 3.5],
            cmap.N
        )

        axes[8].imshow(
            comparison,
            extent=extent,
            cmap=cmap,
            norm=norm,
            interpolation="nearest"
        )

        axes[8].set_title(
            "Anomaly Comparison"
        )

        axes[8].legend(
            handles=[
                Patch(
                    facecolor=color,
                    label=label
                )
                for color, label in zip(
                    colors, labels
                )
            ],
            loc="upper center",
            bbox_to_anchor=(0.5, -0.03),
            fontsize=8
        )

        for ax in axes:

            ax.set_xticks([])
            ax.set_yticks([])
            ax.set_aspect("equal")

        fig.suptitle(
            f"QATRA — Advanced Satellite Analysis\n"
            f"{report['plot_id']} | "
            f"Prithvi-EO-2.0-tiny-TL | "
            f"Experimental analysis",
            fontsize=20,
            fontweight="bold"
        )

        path = results / "advanced_satellite_analysis.png"

        fig.savefig(
            path,
            dpi=180,
            bbox_inches="tight"
        )

        plt.close(fig)

        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError("visualization_output_empty")
        return str(path)
