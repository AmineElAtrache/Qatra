
import json
import numpy as np
import rasterio
import torch

from pathlib import Path
from datetime import date


class HLSPreprocessor:

    def __init__(self, config_path, min_valid_pct=90):

        with open(config_path) as file:
            self.config = json.load(file)["pretrained_cfg"]

        self.image_size = self.config["img_size"]
        self.patch_size = self.config["patch_size"][-1]
        self.grid_size = self.image_size // self.patch_size
        self.channels = self.config["in_chans"]
        self.min_valid_pct = min_valid_pct

        self.mean = (
            np.array(self.config["mean"], dtype=np.float32)
            / 10000
        )[:, None, None]

        self.std = (
            np.array(self.config["std"], dtype=np.float32)
            / 10000
        )[:, None, None]

    def load_image(self, path):

        with rasterio.open(path) as src:
            data = src.read().astype(np.float32)
            profile = src.profile.copy()

        expected_shape = (
            self.channels + 1,
            self.image_size,
            self.image_size
        )

        if data.shape != expected_shape:
            raise ValueError(
                f"Invalid image shape: {data.shape}"
            )

        spectral = data[:self.channels]

        valid = (
            (data[self.channels] == 1)
            & np.isfinite(spectral).all(axis=0)
            & (spectral != -9999).all(axis=0)
        )

        return spectral, valid, profile

    def load_history(self, data_dir):

        data_dir = Path(data_dir)

        with open(data_dir / "metadata.json") as file:
            metadata = json.load(file)

        expected_bands = [
            "B2", "B3", "B4",
            "B8A", "B11", "B12", "valid"
        ]

        if metadata["bands"] != expected_bands:
            raise ValueError("Unexpected HLS band order")

        scenes = sorted(
            metadata["scenes"],
            key=lambda item: date.fromisoformat(item["date"])
        )

        if len(scenes) < 2:
            raise ValueError("At least two acquisitions required")

        images = []
        masks = []
        dates = []
        profile = None

        for scene in scenes:

            path = data_dir / scene["filename"]

            image, valid, current_profile = self.load_image(path)

            if profile is None:
                profile = current_profile
            else:
                for key in [
                    "crs", "transform", "width", "height"
                ]:
                    if profile[key] != current_profile[key]:
                        raise ValueError(
                            f"Spatial grid mismatch: {path.name}"
                        )

            images.append(image)
            masks.append(valid)
            dates.append(scene["date"])

            print(
                f"{scene['date']} | "
                f"Valid pixels: {valid.mean() * 100:.2f}%"
            )

        if len(set(dates)) != len(dates):
            raise ValueError("Duplicate acquisition dates")

        return {
            "images": images,
            "masks": masks,
            "dates": dates,
            "profile": profile,
            "metadata": metadata
        }

    def shared_mask(self, masks):

        return np.logical_and.reduce(masks)

    def patch_coverage(self, mask):

        return mask.reshape(
            self.grid_size,
            self.patch_size,
            self.grid_size,
            self.patch_size
        ).mean(axis=(1, 3)) * 100

    def valid_patches(self, mask):

        return (
            self.patch_coverage(mask)
            >= self.min_valid_pct
        )

    def normalize(self, image, valid_mask):

        normalized = (image - self.mean) / self.std

        normalized[:, ~valid_mask] = 0

        tensor = (
            torch.from_numpy(normalized)
            .unsqueeze(0)
            .unsqueeze(2)
        )

        if not torch.isfinite(tensor).all():
            raise ValueError("Non-finite normalized values")

        return tensor
