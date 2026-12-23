"""Authenticated read-only publication of fixed Prithvi benchmark outputs."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from app.api.deps import get_current_farmer
from app.core.config import settings
from app.domain.models import Farmer

router = APIRouter()
_DATASETS = {
    "agri001_v1_retry": ("AGRI-001", "agri001_v1_retry"),
    "ma001_v1": ("MA-001", "ma001_v1"),
}
_JSON_LIMIT = 2 * 1024 * 1024
_PNG_LIMIT = 16 * 1024 * 1024
_LIMITATIONS = [
    "Experimental frozen Prithvi-EO-2.0-tiny-TL; weights were not modified.",
    "NDVI/NDMI labels are proxy agreement, not independent field ground truth.",
    "Synthetic labels mark injected locations only; natural anomalies may count as false positives.",
    "Repeated patch observations are not independent field samples; threshold 3.5 was fixed, not tuned on final test samples.",
    "These results do not establish operational agricultural stress detection accuracy.",
]


def _path(benchmark_id: str, filename: str) -> Path:
    if benchmark_id not in _DATASETS or filename not in {"evaluation.json", "evaluation_curves.png"}:
        raise HTTPException(404, "benchmark_not_found")
    root = Path(settings.prithvi_evaluation_dir).resolve()
    folder = root / _DATASETS[benchmark_id][1]
    raw = folder / filename
    if folder.is_symlink() or raw.is_symlink():
        raise HTTPException(404, "benchmark_not_found")
    candidate = raw.resolve()
    if candidate.parent.parent != root:
        raise HTTPException(404, "benchmark_not_found")
    return candidate


def _read(benchmark_id: str) -> dict:
    path = _path(benchmark_id, "evaluation.json")
    try:
        if not path.is_file() or path.stat().st_size > _JSON_LIMIT:
            raise HTTPException(404, "benchmark_unavailable")
        result = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(result, dict) or result.get("schema_version") != "1.0"
                or result.get("status") != "experimental"
                or result.get("plot_id") != _DATASETS[benchmark_id][0]
                or not isinstance(result.get("proxy_agreement"), dict)
                or not isinstance(result.get("synthetic_injection"), dict)):
            raise HTTPException(502, "benchmark_invalid")
        # Reject non-standard JSON numeric values before returning evidence.
        json.dumps(result, allow_nan=False)
        return result
    except HTTPException:
        raise
    except (OSError, ValueError, TypeError, OverflowError):
        raise HTTPException(404, "benchmark_unavailable") from None


def _check(request: Request) -> None:
    if not settings.prithvi_enabled:
        raise HTTPException(503, "prithvi_disabled")


@router.get("/evaluations")
def list_evaluations(request: Request, _: Farmer = Depends(get_current_farmer)):
    _check(request)
    items = []
    for key, (plot_id, _) in _DATASETS.items():
        try:
            data = _read(key)
            items.append({"benchmark_id": key, "plot_id": plot_id, "status": data["status"],
                          "model": "Prithvi-EO-2.0-tiny-TL", "acquisition_count": data.get("source_acquisitions"),
                          "artifacts": {"evaluation_json": f"/api/v1/prithvi/evaluations/{key}",
                                        "curves_png": f"/api/v1/prithvi/evaluations/{key}/curves"},
                          "limitations": _LIMITATIONS})
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            items.append({"benchmark_id": key, "plot_id": plot_id, "status": "unavailable",
                          "model": "Prithvi-EO-2.0-tiny-TL", "limitations": _LIMITATIONS})
    return {"benchmarks": items}


@router.get("/evaluations/{benchmark_id}")
def get_evaluation(benchmark_id: str, request: Request, _: Farmer = Depends(get_current_farmer)):
    _check(request)
    data = _read(benchmark_id)
    return {**data, "model_metadata": {"name": "Prithvi-EO-2.0-tiny-TL", "weights_modified": False,
                                       "source_resolution_m": 30, "patch_resolution_m": 480},
            "limitations": _LIMITATIONS,
            "artifacts": {"curves_png": f"/api/v1/prithvi/evaluations/{benchmark_id}/curves"}}


@router.get("/evaluations/{benchmark_id}/curves")
def get_curves(benchmark_id: str, request: Request, _: Farmer = Depends(get_current_farmer)):
    _check(request)
    path = _path(benchmark_id, "evaluation_curves.png")
    try:
        if not path.is_file() or path.stat().st_size > _PNG_LIMIT:
            raise HTTPException(404, "benchmark_artifact_unavailable")
        with path.open("rb") as stream:
            if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                raise HTTPException(502, "benchmark_invalid")
    except OSError:
        raise HTTPException(404, "benchmark_artifact_unavailable") from None
    return FileResponse(path, media_type="image/png", filename=f"{benchmark_id}-evaluation-curves.png",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})
