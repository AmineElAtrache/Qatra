from datetime import date

import pytest

from app.services.prithvi_pdf import _summary, _xai_text, generate_farmer_prithvi_pdf
from app.services.prithvi_pdf import _crop_saved_rgb_panels


def test_pdf_summary_distinguishes_flagged_unavailable_and_no_anomaly():
    assert _summary({"anomaly_detection": {"status": "complete", "anomalous_patches": 2}})[0] == "Des changements à surveiller"
    assert _summary({"anomaly_detection": {"status": "complete", "anomalous_patches": 0}})[0] == "Aucun changement inhabituel détecté"
    assert _summary({"anomaly_detection": {"status": "unavailable", "reason": "insufficient_historical_references"}})[0] == "Données insuffisantes"
    assert _summary({"anomaly_detection": {"status": "complete"}})[0] == "Analyse indisponible"


def test_xai_wording_uses_actual_signed_evidence_and_old_report_fallback():
    assert "pas disponible" in _xai_text({"spectral_xai": {"status": "unavailable"}})
    evidence = {"spectral_xai": {"status": "experimental", "band_influence": [
        {"band": "Narrow NIR", "mean_signed_influence": 0.8},
        {"band": "SWIR1", "mean_signed_influence": -0.2},
    ]}}
    text = _xai_text(evidence)
    assert "informations vues par le satellite" in text
    assert "tandis que d" in text and "semblent l" in text
    assert "ne constitue pas un diagnostic" in text
    assert "SWIR" not in text and "infrarouge" not in text


def test_pdf_generation_returns_a_valid_bounded_document_when_reportlab_is_installed():
    pytest.importorskip("reportlab")
    report = {
        "execution_status": "partial", "status": "partial", "target_date": "2026-12-03",
        "acquisition_dates": ["2026-10-12", "2026-12-03"],
        "anomaly_detection": {"status": "partial", "total_patches": 196, "valid_patches": 140, "anomalous_patches": 30},
        "spectral_xai": {"status": "unavailable"}, "anomaly_evidence": [],
    }
    pdf = generate_farmer_prithvi_pdf(
        plot_id="MA-004", requested_start=date(2026, 10, 1), requested_end=date(2026, 12, 22),
        geometry_snapshot={"type": "Polygon", "coordinates": [[[-7.5, 31], [-7.4, 31], [-7.4, 31.1], [-7.5, 31.1], [-7.5, 31]]]},
        report=report,
    )
    assert pdf.startswith(b"%PDF-") and len(pdf) > 1000


def test_saved_rgb_panel_crops_are_actual_first_and_latest_cells():
    image_module = pytest.importorskip("PIL.Image")
    from io import BytesIO

    source = image_module.new("RGB", (2000, 1800), "black")
    from PIL import ImageDraw
    draw = ImageDraw.Draw(source)
    draw.rectangle((0, 81, 523, 611), fill=(220, 20, 30))
    draw.rectangle((664, 81, 1187, 611), fill=(20, 40, 220))
    original = BytesIO(); source.save(original, format="PNG")
    panels = _crop_saved_rgb_panels(original.getvalue())
    assert len(panels) == 2
    colors = [image_module.open(BytesIO(panel)).getpixel((panel_w // 2, panel_h // 2))
              for panel in panels
              for panel_w, panel_h in [image_module.open(BytesIO(panel)).size]]
    assert colors == [(220, 20, 30), (20, 40, 220)]

