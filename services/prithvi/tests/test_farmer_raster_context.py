import numpy as np
from affine import Affine
from shapely.geometry import box

from app.explanation import _patch_intersects_plot
from app.main import _anomaly_mask_preview_rgba


def test_patch_intersection_uses_full_patch_footprint_not_only_center():
    transform = Affine(30, 0, 0, 0, -30, 480)
    # 16 x 16 source pixels form one 480 m patch from (0,0) to (480,480).
    assert _patch_intersects_plot(transform, 0, 0, 16, box(470, 100, 490, 200))
    assert not _patch_intersects_plot(transform, 0, 0, 16, box(500, 100, 520, 200))


def test_anomaly_preview_distinguishes_normal_anomaly_and_no_data():
    values = np.array([[0.0, 1.0, -9999.0]], dtype=np.float32)
    valid = np.array([[True, True, False]])
    rgba = _anomaly_mask_preview_rgba(values, valid)
    assert tuple(rgba[0, 0]) == (52, 145, 91, 105)
    assert tuple(rgba[0, 1]) == (214, 69, 65, 205)
    assert tuple(rgba[0, 2]) == (0, 0, 0, 0)
