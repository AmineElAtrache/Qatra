
import numpy as np
import rasterio

from pathlib import Path
from affine import Affine


def save_patch_raster(
    path,
    array,
    source_profile,
    patch_size,
    valid_mask=None,
    nodata=-9999
):

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    array = np.asarray(array, dtype=np.float32)

    if array.ndim != 2:
        raise ValueError("Expected a 2D array")

    if valid_mask is not None:

        if valid_mask.shape != array.shape:
            raise ValueError("Invalid mask shape")

        array = np.where(
            valid_mask,
            array,
            nodata
        )

    array = np.where(
        np.isfinite(array),
        array,
        nodata
    ).astype(np.float32)

    profile = {
        "driver": "GTiff",
        "height": array.shape[0],
        "width": array.shape[1],
        "count": 1,
        "dtype": "float32",
        "crs": source_profile["crs"],
        "transform": (
            source_profile["transform"]
            * Affine.scale(patch_size, patch_size)
        ),
        "nodata": nodata,
        "compress": "lzw"
    }

    with rasterio.open(path, "w", **profile) as dst:
        dst.write(array, 1)

    return str(path)
