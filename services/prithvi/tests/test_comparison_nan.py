import warnings

import numpy as np

from app.comparison import SpectralComparison


def test_robust_zscore_leaves_invalid_patches_nan_without_all_nan_warning():
    comparison = SpectralComparison(preprocessor=None)
    cube = np.array(
        [
            [[1.0, np.nan], [np.nan, 4.0]],
            [[2.0, np.nan], [np.nan, 5.0]],
            [[3.0, np.nan], [np.nan, 6.0]],
            [[4.0, np.nan], [np.nan, 7.0]],
        ],
        dtype=np.float32,
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        result = comparison.robust_zscore(cube)
    assert result[0, 0] == np.float32((4.0 - 2.0) / 1.4826)
    assert np.isnan(result[0, 1]) and np.isnan(result[1, 0])
    assert not [warning for warning in caught if issubclass(warning.category, RuntimeWarning)]


def test_robust_zscore_preserves_existing_valid_patch_values():
    comparison = SpectralComparison(preprocessor=None)
    cube = np.array([[[1.0]], [[3.0]], [[5.0]], [[7.0]]], dtype=np.float32)
    actual = comparison.robust_zscore(cube)[0, 0]
    expected = (7.0 - np.median([1.0, 3.0, 5.0])) / max(1.4826 * np.median([2.0, 0.0, 2.0]), comparison.min_robust_scale)
    assert actual == np.float32(expected)
