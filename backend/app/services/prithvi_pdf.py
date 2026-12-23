"""Farmer-facing PDF built only from a completed saved Prithvi report."""
from __future__ import annotations

from datetime import date
from io import BytesIO
from math import isfinite
from typing import Any


MAX_PDF_BYTES = 12 * 1024 * 1024
MAX_RGB_SOURCE_BYTES = 8 * 1024 * 1024


def _number(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        return None
    return int(value)


def _summary(report: dict[str, Any]) -> tuple[str, str]:
    anomaly = report.get("anomaly_detection") or {}
    if anomaly.get("status") == "unavailable" or anomaly.get("reason"):
        return "Données insuffisantes", "Les observations disponibles ne permettent pas de comparer suffisamment les dates. Une période plus longue peut apporter davantage de photos satellites."
    count = _number(anomaly.get("anomalous_patches"))
    if count is None:
        return "Analyse indisponible", "Le résultat ne permet pas de compter les zones observées. Consultez les informations disponibles et réessayez plus tard."
    if count > 0:
        return "Des changements à surveiller", "Les images montrent des changements inhabituels dans le contexte observé. Regardez vos cultures avant de modifier l’arrosage."
    return "Aucun changement inhabituel détecté", "Aucun changement inhabituel n’a été signalé dans les zones et les observations analysées. Cela ne constitue pas un diagnostic de bonne santé des cultures."


def _xai_text(report: dict[str, Any]) -> str:
    xai = report.get("spectral_xai")
    items = xai.get("band_influence") if isinstance(xai, dict) else None
    if xai is None or xai.get("status") == "unavailable" or not isinstance(items, list) or not items:
        return "Une explication d\u00e9taill\u00e9e de ce changement n\u2019est pas disponible pour le moment."
    signed = [item.get("mean_signed_influence") for item in items if isinstance(item, dict) and isinstance(item.get("mean_signed_influence"), (int, float)) and isfinite(item["mean_signed_influence"])]
    positive = any(value > 0 for value in signed)
    negative = any(value < 0 for value in signed)
    if positive and negative:
        detail = "La comparaison indique que certaines informations vues par le satellite renforcent le signal inhabituel, tandis que d\u2019autres semblent l\u2019att\u00e9nuer."
    elif positive:
        detail = "La comparaison indique que des informations vues par le satellite renforcent le signal inhabituel du mod\u00e8le."
    elif negative:
        detail = "La comparaison indique que certaines informations vues par le satellite att\u00e9nuent le signal inhabituel du mod\u00e8le."
    else:
        return "Les comparaisons disponibles ne font pas appara\u00eetre de diff\u00e9rence marqu\u00e9e. Elles ne permettent pas d\u2019expliquer la cause d\u2019un changement sur le terrain."
    return detail + " Cette comparaison d\u00e9crit la r\u00e9action du mod\u00e8le; elle ne prouve pas la cause du changement et ne constitue pas un diagnostic agricole."


def _polygons(geometry: dict[str, Any] | None):
    if not isinstance(geometry, dict):
        return []
    value = geometry.get("geometry", geometry)
    if not isinstance(value, dict):
        return []
    kind, coordinates = value.get("type"), value.get("coordinates")
    if kind == "Polygon":
        return coordinates if isinstance(coordinates, list) else []
    if kind == "MultiPolygon" and isinstance(coordinates, list):
        return [ring for polygon in coordinates if isinstance(polygon, list) for ring in polygon]
    return []


def _crop_saved_rgb_panels(png: bytes | None) -> list[bytes]:
    """Crop the two real RGB cells from the fixed saved 3x3 figure layout.

    These are photo previews only, never geographic layers. Georeferenced
    positioning remains based on the saved raster preview and affine.
    """
    if not png or len(png) > MAX_RGB_SOURCE_BYTES or not png.startswith(b"\x89PNG\r\n\x1a\n"):
        return []
    try:
        from io import BytesIO
        from PIL import Image as PILImage

        with PILImage.open(BytesIO(png)) as source:
            width, height = source.size
            if width < 1000 or height < 800 or width > 5000 or height > 5000 or width * height > 20_000_000:
                return []
            image = source.convert("RGB")
            # Axes 0 and 1 occupy the first two cells in AnalysisVisualizer's
            # fixed 3x3 layout. Keep the titles and full image extents.
            boxes = (
                (0, int(height * 0.045), int(width * 0.262), int(height * 0.340)),
                (int(width * 0.332), int(height * 0.045), int(width * 0.594), int(height * 0.340)),
            )
            outputs = []
            for box in boxes:
                buffer = BytesIO()
                image.crop(box).save(buffer, format="PNG", optimize=True)
                outputs.append(buffer.getvalue())
            return outputs
    except (ImportError, OSError, ValueError):
        return []


def generate_farmer_prithvi_pdf(
    *, plot_id: str, requested_start: date, requested_end: date,
    geometry_snapshot: dict[str, Any], report: dict[str, Any],
    raster_png: bytes | None = None,
    raster_bounds: tuple[float, float, float, float] | None = None,
    advanced_png: bytes | None = None,
    geometry_stale: bool = False,
) -> bytes:
    """Return a bounded three-page French PDF; no paths or network URLs accepted."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, Image, PageTemplate,
                                    PageBreak, Paragraph, Spacer, Table, TableStyle)
    from reportlab.lib.utils import ImageReader

    navy = colors.HexColor("#14283F")
    green = colors.HexColor("#397653")
    orange = colors.HexColor("#D27A2C")
    gray = colors.HexColor("#6B7280")
    pale = colors.HexColor("#F1F4F2")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="QTitle", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=22, leading=27, textColor=navy, alignment=TA_LEFT, spaceAfter=8))
    styles.add(ParagraphStyle(name="QHead", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=navy, spaceBefore=5, spaceAfter=7))
    styles.add(ParagraphStyle(name="QBody", parent=styles["BodyText"], fontName="Helvetica", fontSize=10.5, leading=15, textColor=navy, spaceAfter=7))
    styles.add(ParagraphStyle(name="QSmall", parent=styles["BodyText"], fontName="Helvetica", fontSize=8.5, leading=11, textColor=gray, spaceAfter=5))
    styles.add(ParagraphStyle(name="QCard", parent=styles["BodyText"], fontName="Helvetica-Bold", fontSize=13, leading=17, textColor=navy, spaceAfter=4))
    result = BytesIO()
    doc = BaseDocTemplate(result, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm, title=f"Rapport Qatra {plot_id}", author="Qatra")
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="normal", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    class ContextMap(Flowable):
        def __init__(self, png, bounds, geometry, width, height):
            super().__init__(); self.png = png; self.bounds = bounds; self.geometry = geometry; self.width = width; self.height = height
        def wrap(self, available_width, available_height): return min(self.width, available_width), self.height
        def draw(self):
            west, south, east, north = self.bounds
            self.canv.drawImage(ImageReader(BytesIO(self.png)), 0, 0, width=self.width, height=self.height, mask="auto")
            self.canv.saveState()
            clip = self.canv.beginPath(); clip.rect(0, 0, self.width, self.height); self.canv.clipPath(clip, stroke=0, fill=0)
            self.canv.setStrokeColor(orange); self.canv.setLineWidth(1.5)
            for ring in _polygons(self.geometry):
                points = [(p[0], p[1]) for p in ring if isinstance(p, (list, tuple)) and len(p) >= 2 and all(isinstance(n, (int, float)) and isfinite(n) for n in p[:2]) and -180 <= p[0] <= 180 and -90 <= p[1] <= 90]
                if len(points) < 3: continue
                path = self.canv.beginPath()
                path.moveTo((points[0][0] - west) / (east - west) * self.width, (points[0][1] - south) / (north - south) * self.height)
                for lon, lat in points[1:]: path.lineTo((lon - west) / (east - west) * self.width, (lat - south) / (north - south) * self.height)
                path.close(); self.canv.drawPath(path, stroke=1, fill=0)
            self.canv.setFillColor(navy); self.canv.setStrokeColor(navy); self.canv.setFont("Helvetica-Bold", 9)
            self.canv.drawRightString(self.width - 5 * mm, self.height - 5 * mm, "N")
            north_x, north_y = self.width - 3 * mm, self.height - 5 * mm
            self.canv.line(north_x, north_y - 4 * mm, north_x, north_y - 13 * mm)
            self.canv.line(north_x, north_y - 4 * mm, north_x - 2 * mm, north_y - 8 * mm)
            self.canv.line(north_x, north_y - 4 * mm, north_x + 2 * mm, north_y - 8 * mm)
            # Equirectangular scale is estimated at the raster mid-latitude.
            from math import cos, radians, floor, log10
            width_m = 111_320 * (east - west) * max(0.05, cos(radians((south + north) / 2)))
            target_m = width_m * 0.22
            if target_m > 0:
                step = 10 ** floor(log10(target_m)); scale_m = max(v * step for v in (1, 2, 5) if v * step <= target_m)
                bar_w = self.width * scale_m / width_m
                self.canv.setLineWidth(2); self.canv.line(5 * mm, 6 * mm, 5 * mm + bar_w, 6 * mm)
                self.canv.setFont("Helvetica", 7); self.canv.drawString(5 * mm, 2 * mm, f"{scale_m / 1000:g} km")
            self.canv.restoreState()
    class SmallTrendChart(Flowable):
        def __init__(self, title: str, dates: list[str], values: list[float], stroke_color):
            super().__init__()
            self.title, self.dates, self.values, self.stroke_color = title, dates, values, stroke_color
            self.width = doc.width
            self.height = 58 * mm

        def wrap(self, available_width, available_height):
            return min(self.width, available_width), self.height

        def draw(self):
            canvas = self.canv
            canvas.saveState()
            canvas.setFillColor(navy); canvas.setFont("Helvetica-Bold", 9)
            canvas.drawString(0, self.height - 4 * mm, self.title)
            left, right = 13 * mm, self.width - 5 * mm
            bottom, top = 17 * mm, self.height - 11 * mm
            low, high = min(self.values), max(self.values)
            if high - low < 1e-9:
                low -= 0.05; high += 0.05
            else:
                pad = (high - low) * 0.1; low -= pad; high += pad
            canvas.setStrokeColor(colors.HexColor("#D6DCE2")); canvas.setLineWidth(.5)
            for fraction in (0, .5, 1):
                y = bottom + fraction * (top - bottom)
                canvas.line(left, y, right, y)
                canvas.setFillColor(gray); canvas.setFont("Helvetica", 6.5)
                canvas.drawRightString(left - 2 * mm, y - 2, f"{low + fraction * (high - low):.2f}")
            points = []
            for index, value in enumerate(self.values):
                x = left if len(self.values) == 1 else left + index * (right - left) / (len(self.values) - 1)
                y = bottom + (value - low) / (high - low) * (top - bottom)
                points.append((x, y))
            canvas.setStrokeColor(self.stroke_color); canvas.setFillColor(self.stroke_color); canvas.setLineWidth(1.6)
            path = canvas.beginPath(); path.moveTo(*points[0])
            for point in points[1:]: path.lineTo(*point)
            canvas.drawPath(path, stroke=1, fill=0)
            for x, y in points: canvas.circle(x, y, 1.4, stroke=0, fill=1)
            canvas.setFillColor(gray); canvas.setFont("Helvetica", 5.6)
            for index, observed in enumerate(self.dates):
                canvas.saveState(); canvas.translate(points[index][0] - 1, bottom - 2 * mm); canvas.rotate(55)
                canvas.drawString(0, 0, observed); canvas.restoreState()
            canvas.restoreState()

    def page(canvas, document):
        canvas.saveState(); canvas.setFillColor(navy); canvas.rect(0, A4[1] - 8 * mm, A4[0], 8 * mm, fill=1, stroke=0)
        canvas.setFont("Helvetica-Bold", 9); canvas.setFillColor(green); canvas.drawString(18 * mm, 10 * mm, "QATRA  ·  SUIVI AGRICOLE")
        canvas.setFont("Helvetica", 8); canvas.setFillColor(gray); canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"{plot_id}  ·  Page {document.page}")
        canvas.restoreState()
    doc.addPageTemplates([PageTemplate(id="qatra", frames=[frame], onPage=page)])

    story = []
    title, summary = _summary(report)
    dates = report.get("acquisition_dates") if isinstance(report.get("acquisition_dates"), list) else []
    anomaly = report.get("anomaly_detection") if isinstance(report.get("anomaly_detection"), dict) else {}
    total = _number(anomaly.get("total_patches"))
    valid = _number(anomaly.get("valid_patches"))
    flagged = _number(anomaly.get("anomalous_patches"))
    missing = max(0, total - valid) if total is not None and valid is not None else None
    normal = max(0, valid - flagged) if valid is not None and flagged is not None else None
    story += [Paragraph("Que se passe-t-il sur vos terres ?", styles["QTitle"]), Paragraph(f"Parcelle <b>{plot_id}</b>  ·  Rapport généré le {date.today().isoformat()}", styles["QBody"])]
    card = Table([[Paragraph(title, styles["QCard"])], [Paragraph(summary, styles["QBody"])]], colWidths=[doc.width])
    card.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), pale), ("BOX", (0, 0), (-1, -1), 0.8, orange if flagged else green), ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12), ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story += [card, Spacer(1, 7 * mm), Paragraph("Périodes observées", styles["QHead"]), Paragraph(f"Période demandée : {requested_start.isoformat()} au {requested_end.isoformat()}.", styles["QBody"])]
    story.append(Paragraph(f"Photos satellites utilisées pour l’analyse du contexte : {len(dates)}" + (f", du {dates[0]} au {dates[-1]}." if dates else ". Aucune date exploitable n’est disponible."), styles["QBody"]))
    story.append(Paragraph("Les photos utilisées dépendent de la couverture et de la qualité observées. Une date demandée peut ne pas fournir assez d’images valides.", styles["QSmall"]))
    rgb_panels = _crop_saved_rgb_panels(advanced_png)
    if len(rgb_panels) == 2:
        initial_date = dates[0] if dates else "indisponible"
        latest_date = report.get("target_date") or (dates[-1] if dates else "indisponible")
        photo_width = (doc.width - 8 * mm) / 2
        photo_cells = []
        for image_bytes, label, observed in zip(rgb_panels, ("Photo satellite initiale", "Photo satellite la plus récente"), (initial_date, latest_date)):
            photo = Image(BytesIO(image_bytes), width=photo_width, height=photo_width * 0.97, kind="proportional")
            photo_cells.append(Table([[photo], [Paragraph(f"{label} · {observed}", styles["QSmall"])]], colWidths=[photo_width]))
        photo_table = Table([[photo_cells[0], photo_cells[1]]], colWidths=[photo_width + 4 * mm] * 2)
        photo_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
        story += [Paragraph("Photos satellites de cette analyse", styles["QHead"]), photo_table]
        story.append(Paragraph("Ces images montrent le contexte observé. Le contour et la carte géographique sont présentés à la page suivante.", styles["QSmall"]))
    else:
        story.append(Paragraph("Les images satellites initiale et récente ne sont pas disponibles séparément dans les fichiers enregistrés. Aucune image d’une autre parcelle n’est utilisée.", styles["QSmall"]))
    story.append(Paragraph("Zones observées dans le contexte", styles["QHead"]))
    if all(v is not None for v in (normal, flagged, missing)) and total:
        cells = [[f"{normal} zone(s) sans changement inhabituel détecté", f"{flagged} zone(s) à surveiller", f"{missing} zone(s) sans informations suffisantes"]]
        table = Table(cells, colWidths=[doc.width / 3] * 3, rowHeights=[24 * mm])
        table.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#DDEBE2")), ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#F8E5D5")), ("BACKGROUND", (2, 0), (2, 0), colors.HexColor("#E7E9EC")), ("BOX", (0, 0), (-1, -1), .5, colors.white), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (-1, -1), "CENTER"), ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9), ("TEXTCOLOR", (0, 0), (-1, -1), navy), ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8)]))
        story.append(table)
    else:
        story.append(Paragraph("Le nombre de zones par catégorie n’est pas disponible pour cette analyse.", styles["QBody"]))
    story += [Spacer(1, 5 * mm), Paragraph("Qatra compare une photo récente à des photos plus anciennes pour repérer les changements. Les zones observées couvrent le contexte autour de la parcelle; elles ne sont pas des subdivisions de votre champ.", styles["QBody"]), PageBreak()]

    story += [Paragraph("Où observer les changements ?", styles["QTitle"]), Paragraph("Carte des zones observées autour de la parcelle", styles["QHead"])]
    evidence = report.get("anomaly_evidence") if isinstance(report.get("anomaly_evidence"), list) else []
    location = report.get("anomaly_location_summary") if isinstance(report.get("anomaly_location_summary"), dict) else None
    if location and location.get("accounting_complete"):
        intersects = _number(location.get("intersecting_parcel"))
        surrounding = _number(location.get("surrounding_context"))
        unresolved = _number(location.get("geographically_unresolved"))
        story.append(Paragraph(f"Parmi les changements inhabituels, {intersects if intersects is not None else 'indisponible'} recouvrent une partie du contour, {surrounding if surrounding is not None else 'indisponible'} se trouvent uniquement autour et {unresolved if unresolved is not None else 'indisponible'} ne peuvent pas être localisés. Chaque zone est large et peut couvrir plusieurs parcelles; un recouvrement ne localise pas précisément un problème dans votre champ.", styles["QBody"]))
    else:
        story.append(Paragraph("Le nombre de changements inhabituels est conservé, mais leur position par rapport au contour ne peut pas être établie pour cette analyse.", styles["QBody"]))
    if raster_png and raster_bounds and len(raster_bounds) == 4:
        west, south, east, north = raster_bounds
        aspect = (north - south) / max(east - west, 1e-9)
        if aspect <= (90 * mm) / doc.width:
            map_w, map_h = doc.width, doc.width * aspect
        else:
            map_h, map_w = 90 * mm, (90 * mm) / aspect
        if not all(isfinite(v) for v in raster_bounds) or not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raster_png = None
        else:
            story.append(ContextMap(raster_png, raster_bounds, geometry_snapshot, map_w, map_h))
        story += [Spacer(1, map_h + 4 * mm), Paragraph(f"Carte des zones de contexte · date {report.get('target_date') or 'indisponible'} · résolution native d’environ 480 m par zone. Chaque carré représente une grande zone autour de votre champ et peut couvrir plusieurs parcelles.", styles["QSmall"])]
        legend = Table([["Vert : observation valide sans anomalie", "Orange/rouge : changement inhabituel", "Transparent : informations manquantes"]], colWidths=[doc.width / 3] * 3)
        legend.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#DDEBE2")), ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#F8E5D5")), ("BACKGROUND", (2, 0), (2, 0), colors.HexColor("#E7E9EC")), ("FONTNAME", (0, 0), (-1, -1), "Helvetica"), ("FONTSIZE", (0, 0), (-1, -1), 7), ("TEXTCOLOR", (0, 0), (-1, -1), navy), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        story.append(legend)
        story.append(Paragraph("L’image de fond est indisponible; seules les zones scientifiques et le contour sont affichés.", styles["QSmall"]))
        story.append(Paragraph("Contour orange : ancienne géométrie de la parcelle." if geometry_stale else "Contour orange : contour enregistré pour cette analyse.", styles["QSmall"]))
    else:
        story.append(Paragraph("La carte géographique n’a pas pu être récupérée. Aucun emplacement n’est inventé. Les autres informations de ce rapport restent disponibles.", styles["QBody"]))
    story += [Spacer(1, 4 * mm), Paragraph("Evolution dans le temps", styles["QHead"])]
    example = next((item for item in evidence if isinstance(item, dict) and isinstance(item.get("dates"), list) and isinstance(item.get("ndvi_history"), list)), None)
    if example:
        story.append(Paragraph("Exemple d’une zone observée dans le contexte; ces courbes ne sont pas des moyennes de votre parcelle. Toutes les dates affichées correspondent aux observations de cette zone.", styles["QSmall"]))
        for key, label, line_color in (("ndvi_history", "Végétation apparente · zone de contexte", green), ("ndmi_history", "Humidité apparente de la végétation et de la surface · zone de contexte", colors.HexColor("#2876A8"))):
            dates_for_chart, values_for_chart = [], []
            for observed, value in zip(example.get("dates", []), example.get(key, [])):
                if isinstance(observed, str) and isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
                    dates_for_chart.append(observed); values_for_chart.append(float(value))
            if dates_for_chart:
                story.append(SmallTrendChart(label, dates_for_chart, values_for_chart, line_color))
            else:
                story.append(Paragraph(label + " : informations indisponibles.", styles["QSmall"]))
    else:
        story.append(Paragraph("Une tendance temporelle représentative de la parcelle n’est pas disponible pour cette analyse.", styles["QBody"]))
    story.append(PageBreak())

    story += [Paragraph("Que dois-je faire maintenant ?", styles["QTitle"]), Paragraph("Comprendre le résultat", styles["QHead"]), Paragraph(_xai_text(report), styles["QBody"])]
    if flagged and flagged > 0:
        actions = ["Observez les feuilles et la croissance dans les zones concernées.", "Vérifiez la terre près des racines avant de modifier l’arrosage.", "Contrôlez le fonctionnement de l’irrigation et demandez conseil à votre technicien agricole si le changement persiste."]
    elif anomaly.get("status") == "unavailable" or anomaly.get("reason"):
        actions = ["Attendez de nouvelles photos satellites ou choisissez explicitement une période plus longue.", "Vérifiez vos cultures directement sur le terrain."]
    else:
        actions = ["Poursuivez l’observation habituelle de vos cultures.", "Aucun changement inhabituel détecté ne remplace une vérification sur le terrain."]
    story.append(Paragraph("Vérifications utiles", styles["QHead"]))
    for action in actions: story.append(Paragraph("• " + action, styles["QBody"]))
    story += [Spacer(1, 5 * mm), Paragraph("À retenir", styles["QHead"]), Paragraph("Les photos satellites ne permettent pas de savoir exactement combien d’eau vos plantes ont besoin. Un changement visible depuis le ciel ne signifie pas forcément que vos cultures sont malades. L’indice d’humidité décrit un signal spectral de la végétation et de la surface, pas une mesure directe de l’humidité du sol.", styles["QBody"])]
    if report.get("execution_status") == "partial" or report.get("status") == "partial":
        story.append(Paragraph("Certaines informations sont indisponibles; interprétez les résultats avec prudence.", styles["QSmall"]))
    doc.build(story)
    content = result.getvalue()
    if not content.startswith(b"%PDF-") or len(content) > MAX_PDF_BYTES:
        raise ValueError("generated_pdf_invalid_or_oversized")
    return content
