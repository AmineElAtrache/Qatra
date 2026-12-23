"""Translate recognized evidence only. Never interpolate provider or user prose."""

import math
from datetime import date
from typing import Any

from agent_ai_ask.core.messages import localized
from agent_ai_ask.core.models import LANGUAGES

from app.services.validator import MIN_VALID_PIXELS


def valid_number(value: Any) -> bool:
    return type(value) is int or (type(value) is float and math.isfinite(value))


# Several pipeline stages can flag the same gap. Render it only once.
_REASONS = {
    "stage": localized(
        "The crop stage is missing or unrecognized.", "Le stade de culture est absent ou inconnu.",
        "مرحلة نمو المحصول غير مسجلة أو غير معروفة.", "Marhalat nnomow ma msjjlach ola ma m3roufach."),
    "method": localized(
        "The irrigation method is missing or unrecognized.", "La méthode d’irrigation est absente ou inconnue.",
        "طريقة الري غير مسجلة أو غير معروفة.", "Tari9at s9i ma msjjlach ola ma m3roufach."),
    "geometry": localized(
        "The plot boundary is missing or invalid.", "Le contour de la parcelle est absent ou invalide.",
        "حدود القطعة غير مسجلة أو غير صالحة.", "L7doud dyal lard na9sin ola ma sal7inch."),
    "weather": localized(
        "Weather data is unavailable.", "Les données météo sont indisponibles.",
        "بيانات الطقس غير متاحة.", "Ma kaynach ma3loumat dyal tta9s."),
    "partial": localized(
        "Weather data is incomplete.", "Les données météo sont incomplètes.",
        "بيانات الطقس ناقصة.", "Ma3loumat dyal tta9s na9sa."),
    "weather_stale": localized(
        "The weather reading was too old.", "Les relevés météo étaient trop anciens.",
        "كانت بيانات الطقس قديمة جدا.", "Ma3loumat dyal tta9s kant 9dima bzzaf."),
    "invalid_weather_date": localized(
        "The weather timestamp is invalid.", "La date du relevé météo est invalide.",
        "تاريخ رصد الطقس غير صالح.", "Tarikh dyal tta9s ma s7i7ch."),
    "et0": localized(
        "Reference evapotranspiration is unavailable.", "L’évapotranspiration de référence est indisponible.",
        "التبخر والنتح المرجعي غير متاح.", "Ma kaynach l9ima lmarji3iya dyal tbakhor w nnet7."),
    "rain": localized(
        "Rainfall data is missing.", "Les données de pluie manquent.",
        "بيانات الأمطار غير متاحة.", "Ma kaynach ma3loumat dyal chta."),
    "etc": localized(
        "Crop water demand is unavailable.", "Le besoin en eau de la culture est indisponible.",
        "احتياج المحصول إلى الماء غير متاح.", "L7aja dyal lma ma m3roufach."),
    "wind": localized(
        "Wind speed is unavailable.", "La vitesse du vent est indisponible.",
        "سرعة الرياح غير متاحة.", "Sor3at rri7 ma m3roufach."),
    "image": localized(
        "No usable optical image was available.", "Aucune image optique exploitable n’était disponible.",
        "لم تتوفر صورة بصرية صالحة.", "Ma kant 7tta tswira optique sal7a."),
    "radar": localized(
        "The radar image provides neither NDVI nor NDMI.", "L’image radar ne fournit ni NDVI ni NDMI.",
        "صورة الرادار لا توفر مؤشري NDVI وNDMI.", "Tswira dyal radar ma kat3tich la NDVI la NDMI."),
    "coverage": localized(
        "Valid pixel coverage was insufficient or unknown.", "La couverture en pixels valides était insuffisante ou inconnue.",
        "تغطية البكسلات الصالحة غير كافية أو غير معروفة.", "Tghṭiya dyal pixels sal7in na9sa ola ma m3roufach."),
    "clouds": localized(
        "Cloud cover limited the optical image.", "Les nuages ont limité la visibilité sur l’image optique.",
        "حدت السحب من وضوح الصورة البصرية.", "S7ab ghtta tswira optique."),
    "stale": localized(
        "The satellite image was too old.", "L’image satellite était trop ancienne.",
        "كانت صورة القمر الصناعي قديمة جدا.", "Tswira dyal satellite kant 9dima bzzaf."),
    "date": localized(
        "The image date is missing or invalid.", "La date de l’image est absente ou invalide.",
        "تاريخ الصورة غير مسجل أو غير صالح.", "Tarikh dyal tswira na9es ola ma s7i7ch."),
    "unavailable": localized(
        "Satellite analysis is unavailable.", "L’analyse satellite est indisponible.",
        "تحليل صور الأقمار الصناعية غير متاح.", "Ta7lil dyal satellite ma kaynch."),
    "service": localized(
        "The satellite service was unavailable.", "Le service satellite était indisponible.",
        "خدمة صور الأقمار الصناعية لم تكن متاحة.", "Service dyal satellite ma kanch khddam."),
    "bands": localized(
        "Required spectral bands are missing.", "Des bandes spectrales nécessaires manquent.",
        "بعض النطاقات الطيفية المطلوبة مفقودة.", "Na9sin bandes spectrales li khassin."),
    "pair": localized(
        "Too few suitable images were available for comparison.",
        "Il manquait des images exploitables pour la comparaison.",
        "لم تتوفر صور صالحة كافية للمقارنة.", "Ma kanouch tsawer sal7in kafyin bach n9arno."),
    "incompatible": localized(
        "The selected images cannot be compared.", "Les images sélectionnées ne sont pas comparables.",
        "لا يمكن مقارنة الصور المختارة.", "Ma ymkench n9arno had tsawer."),
    "indices": localized(
        "The optical indices are incomplete.", "Les indices optiques sont incomplets.",
        "المؤشرات البصرية غير مكتملة.", "Lmo2achirat dyal tswira na9sin."),
    "ndvi": localized(
        "No usable NDVI value is recorded.", "Aucune valeur NDVI exploitable n’est enregistrée.",
        "لا توجد قيمة NDVI صالحة مسجلة.", "Ma kaynach 9ima sal7a dyal NDVI msjjla."),
    "ndmi": localized(
        "No usable NDMI value is recorded.", "Aucune valeur NDMI exploitable n’est enregistrée.",
        "لا توجد قيمة NDMI صالحة مسجلة.", "Ma kaynach 9ima sal7a dyal NDMI msjjla."),
}

_INPUT_CODES = {
    "stage": ("missing_stage", "unknown_stage"),
    "method": ("missing_irrigation_method", "unknown_irrigation_method"),
    "weather": ("missing_weather", "open_meteo_error"),
    "weather_stale": ("weather_stale",),
    "invalid_weather_date": ("invalid_weather_date",),
    "et0": ("missing_et0", "et0_inputs_missing"),
    "etc": ("missing_etc",),
    "rain": ("missing_rain",),
    "wind": ("wind_unknown", "missing_wind"),
}
_IMAGE_CODES = {
    "geometry": ("missing_plot_geometry", "missing_geometry", "parcel_polygon_required", "invalid_geojson"),
    "radar": ("radar_fallback", "sentinel-1"),
    "service": ("satellite_api_unavailable", "earth_engine_request_failed", "gee_project_id_missing",
                "earth_engine_authentication_failed", "earthengine_not_installed",
                "earth_engine_project_not_registered", "earth_engine_api_disabled", "earth_engine_permission_denied"),
    "image": ("no_valid_sentinel2_acquisitions", "no_sentinel2_scene", "no_scene", "missing_satellite",
              "missing_imagery", "optical_unusable", "poor", "invalid"),
    "clouds": ("cloudy", "cloud_cover_too_high"),
    "coverage": ("low_valid_pixels", "optical_low_valid_pixels", "optical_valid_pixel_pct_missing",
                 "observation_coverage_below_threshold"),
    "stale": ("satellite_stale", "stale_observation"),
    "date": ("invalid_satellite_date", "missing_satellite_date", "invalid_observation_date", "missing_observation_date"),
    "bands": ("missing_required_bands", "missing_bands"),
    "pair": ("fewer_than_two_acquisitions_for_comparison", "two_selected_scenes_required",
             "earlier_scene_not_available", "later_scene_not_available"),
    "incompatible": ("same_scene", "dates_not_chronological", "geometry_mismatch", "missing_scene_id",
                     "observation_quality_not_good", "optical_sentinel2_only"),
    "indices": ("observation_indices_missing", "incomplete_optical", "optical_indices_incomplete"),
    "ndvi": ("missing_ndvi", "invalid_ndvi"),
    "ndmi": ("missing_ndmi", "invalid_ndmi"),
}


def _codes(data: dict) -> set[str]:
    values = [data.get(key) for key in ("weather_reason", "satellite_reason", "satellite_quality", "satellite_source")]
    for key in ("reasons", "missing_data_reasons"):
        if isinstance(data.get(key), list):
            values.extend(data[key])
    return {v.partition(":")[0] for v in values if isinstance(v, str)}


def _image_gaps(data: dict) -> list[str]:
    codes = _codes(data)
    gaps = [name for name, aliases in _IMAGE_CODES.items() if not codes.isdisjoint(aliases)]
    if data.get("status") == "unavailable" and not gaps:
        return ["unavailable"]
    if data.get("status") == "no_data" or data.get("satellite_quality") in ("missing", "unavailable"):
        return gaps if gaps and gaps != ["ndvi"] else ["image"]
    if "ndvi_observed_at" in data and not data["ndvi_observed_at"] and data.get("ndvi") is not None:
        gaps.append("date")
    if "valid_pixel_pct" in data and (data.get("ndvi") is not None or "ndvi_change" in data or not gaps):
        pct = data["valid_pixel_pct"]
        if not valid_number(pct) or not MIN_VALID_PIXELS <= pct <= 100:
            gaps.append("coverage")
    if gaps:
        return list(dict.fromkeys(gaps))

    # The legacy recommendation field ndwi stores Gao NDWI (NDMI).
    for field in ("ndvi", "ndmi"):
        key = "ndwi" if field == "ndmi" and "ndmi" not in data else field
        if key in data and (not valid_number(data[key]) or not -1 <= data[key] <= 1):
            gaps.append(field)
    return gaps


def missing_inputs(data: dict, language: str) -> list[str]:
    codes = _codes(data)
    for field, code in (("stage", "missing_stage"), ("irrigation_method", "missing_irrigation_method"),
                        ("weather_observed_at", "missing_weather")):
        if field in data and not data[field]:
            codes.add(code)
    for field, code in (("et0_mm_day", "missing_et0"), ("etc_mm", "missing_etc"),
                        ("effective_rain_mm", "missing_rain"), ("wind_kmh", "wind_unknown")):
        if field in data and (not valid_number(data[field]) or data[field] < 0):
            codes.add(code)
    if data.get("weather_quality") in ("unavailable", "missing"):
        codes.add("missing_weather")
    gaps = [name for name, aliases in _INPUT_CODES.items() if not codes.isdisjoint(aliases)]
    if "weather" in gaps:
        gaps = [name for name in gaps if name not in ("et0", "etc", "rain", "wind")]
    elif data.get("weather_quality") == "partial" and "et0" not in gaps:
        gaps.append("partial")
    return [_REASONS[key][language] for key in gaps + _image_gaps(data)]


def absent_metrics(data: dict, language: str) -> list[str]:
    """Identify omissions in sparse recommendations when no cause was recorded."""
    if data.get("status") not in ("needs_check", "show_dose"):
        return []
    fields = {"etc_mm": "etc", "effective_rain_mm": "rain"}
    if "satellite_analysis" not in data:
        fields["ndvi"] = "ndvi"
    return [_REASONS[key][language] for field, key in fields.items() if field not in data]


_CHANGE = {
    "up": localized("increased", "en hausse", "ارتفع", "tla3"),
    "down": localized("decreased", "en baisse", "انخفض", "hbet"),
    "same": localized("unchanged", "stable", "لم يتغير", "ma tbeddelch"),
    "missing": localized("no usable change recorded", "aucune variation exploitable enregistrée",
                         "لا يوجد تغير مسجل صالح للمقارنة", "ma kaynch far9 msjjel sal7"),
}
_PRITHVI_FLAG = localized(
    "The experimental satellite analysis found an unusual signal in the surrounding area.",
    "L’analyse satellite expérimentale a repéré un signal inhabituel dans l’environnement de la parcelle.",
    "رصد التحليل التجريبي للأقمار الصناعية إشارة غير معتادة في محيط القطعة.",
    "Ta7lil tajribi dyal satellite rصد isharat ma m3tadach f jiwar l9it3a.")
_PRITHVI_NO_FLAG = localized(
    "No strong unusual signal was found in the valid surrounding-area observations.",
    "Aucun signal inhabituel marqué n’a été trouvé dans les observations valides de l’environnement.",
    "لم تُرصد إشارة غير معتادة واضحة في الملاحظات الصالحة للمحيط.",
    "Ma ban 7tta signal gharib wad7 f lmoلاحظat sal7in dyal jiwar.")
_PRITHVI_XAI_LIMIT = localized(
    "This describes the model’s response, not the cause of the change.",
    "Cela décrit la réaction du modèle, sans identifier la cause du changement.",
    "هذا يصف استجابة النموذج ولا يحدد سبب التغيير.",
    "Hada kaywasaf kifach tajawab lmodel, ma kay7eddedch sabab taghyir.")
_PRITHVI_BAND_REINFORCED = localized(
    "Signals in {bands} strengthened the model’s unusual-signal response.",
    "Les signaux {bands} ont renforcé la réponse inhabituelle du modèle.",
    "عززت إشارات {bands} استجابة النموذج غير المعتادة.",
    "Isharat {bands} 9wwat tajawob lmodel lsignal ma m3tadch.")
_PRITHVI_BAND_REDUCED = localized(
    "Recent observations in {bands} softened that response compared with historical values.",
    "Les observations récentes {bands} ont atténué cette réponse par rapport aux valeurs historiques.",
    "خففت الملاحظات الحديثة {bands} تلك الاستجابة مقارنة بالقيم التاريخية.",
    "Lmoلاحظat jdod {bands} hddaw dak tajawob m9aranatan b l9iyam l9dima.")
_BAND_NAMES = {
    "en": {"Blue": "blue visible", "Green": "green visible", "Red": "red visible", "Narrow NIR": "near-infrared", "SWIR1": "shortwave-infrared", "SWIR2": "a second shortwave-infrared band"},
    "fr": {"Blue": "bleus visibles", "Green": "verts visibles", "Red": "rouges visibles", "Narrow NIR": "proche infrarouge", "SWIR1": "infrarouge à ondes courtes", "SWIR2": "seconde bande infrarouge à ondes courtes"},
    "ar": {"Blue": "الأزرق المرئي", "Green": "الأخضر المرئي", "Red": "الأحمر المرئي", "Narrow NIR": "الأشعة تحت الحمراء القريبة", "SWIR1": "الأشعة تحت الحمراء قصيرة الموجة", "SWIR2": "النطاق الثاني للأشعة تحت الحمراء قصيرة الموجة"},
    "darija": {"Blue": "lazra lmar2iya", "Green": "lkhdra lmar2iya", "Red": "l7mra lmar2iya", "Narrow NIR": "ta7t l7amra l9riba", "SWIR1": "ta7t l7amra 9sira", "SWIR2": "band tani dyal ta7t l7amra 9sira"},
}
_OBSERVATION = localized("Stored reading", "Valeur enregistrée", "القيمة المسجلة", "L9ima li tsjjlat")
_RECOMMENDATION_READING = localized(
    "Reading used for the recommendation", "Relevé utilisé pour la recommandation",
    "القياس المستخدم في التوصية", "L9ima li tsta3mlat f tawsiya",
)


def _comparison(report: dict) -> tuple[dict, str]:
    """Accept only stored temporal results, independent of spatial overlay availability."""
    comparison = report.get("temporal_comparison")
    if not isinstance(comparison, dict) or report.get("status") not in (None, "complete", "partial"):
        return {}, ""
    if comparison.get("quality", "compatible") != "compatible" or _image_gaps(comparison):
        return {}, ""
    if comparison.get("earlier_scene_id") and comparison["earlier_scene_id"] == comparison.get("later_scene_id"):
        return {}, ""
    earlier, later = comparison.get("earlier_observed_at"), comparison.get("later_observed_at")
    if earlier is None and later is None:
        return comparison, ""
    try:
        start, end = date.fromisoformat(earlier), date.fromisoformat(later)
    except (ValueError, TypeError):
        return {}, ""
    if start >= end:
        return {}, ""
    return comparison, f"{earlier} → {later}"


def _localized_band_phrase(language: str, bands: list[str], reinforced: bool) -> str:
    names = _BAND_NAMES.get(language, _BAND_NAMES["en"])
    description = ", ".join(names.get(name, name) for name in bands)
    template = _PRITHVI_BAND_REINFORCED if reinforced else _PRITHVI_BAND_REDUCED
    return template[language].format(bands=description)


def satellite_text(data: dict, language: str) -> str:
    """A single recommendation can show a reading but can never establish a trend."""
    report = data.get("satellite_analysis", data)
    if not isinstance(report, dict):
        report = {}
    gaps = _image_gaps(report)
    comparison, period = _comparison(report) if not gaps else ({}, "")
    parts = [_REASONS[key][language] for key in gaps]
    changes = []
    absent = []
    for index in ("ndvi", "ndmi"):
        value = comparison.get(f"{index}_change")
        if valid_number(value) and -2 <= value <= 2:
            direction = "up" if value > 0 else "down" if value < 0 else "same"
            changes.append(f"{index.upper()} {_CHANGE[direction][language]} ({value}).")
        else:
            absent.append(index.upper())

    # A comparison may lack a usable pair even though the recommendation
    # has a dated reading. Keep its source separate from the change values.
    single = report is data and "temporal_comparison" not in data
    raw_date = data.get("ndvi_observed_at")
    try:
        observed = date.fromisoformat(raw_date).isoformat() if isinstance(raw_date, str) else None
    except ValueError:
        observed = None
    separate = (
        report is not data and report.get("status") == "partial"
        and gaps in (["incompatible"], ["pair"]) and not changes
        and data.get("status") == "show_dose" and data.get("satellite_quality") == "good"
        and observed is not None and not _image_gaps(data)
    )
    if (single and set(gaps) <= {"ndvi", "ndmi"}) or separate:
        readings = []
        for index, value in (("ndvi", data.get("ndvi")), ("ndmi", data.get("ndmi", data.get("ndwi")))):
            if index not in gaps and valid_number(value) and -1 <= value <= 1:
                readings.append(f"{index.upper()} {value}")
        if readings:
            label = _RECOMMENDATION_READING[language] if separate else _OBSERVATION[language]
            stamp = f" ({observed})" if observed else ""
            parts.append(f"{label}{stamp} — {', '.join(readings)}.")
    if period and changes:
        parts.append(period + ".")
    parts.extend(changes)
    prithvi = data.get("prithvi_analysis")
    if isinstance(prithvi, dict):
        anomaly = prithvi.get("anomaly_detection")
        if isinstance(anomaly, dict):
            count = anomaly.get("anomalous_patches")
            if isinstance(count, int) and not isinstance(count, bool):
                parts.append(_PRITHVI_FLAG[language] if count > 0 else _PRITHVI_NO_FLAG[language])
        xai = prithvi.get("spectral_xai")
        if isinstance(xai, dict) and xai.get("status") == "complete":
            bands = xai.get("band_influence")
            if isinstance(bands, list):
                names = {"Blue": "blue visible", "Green": "green visible", "Red": "red visible",
                         "Narrow NIR": "near-infrared", "SWIR1": "shortwave-infrared", "SWIR2": "second shortwave-infrared"}
                reinforced = [names[item["band"]] for item in bands if isinstance(item, dict)
                              and item.get("band") in names and valid_number(item.get("mean_signed_influence"))
                              and item["mean_signed_influence"] > 0]
                reduced = [names[item["band"]] for item in bands if isinstance(item, dict)
                           and item.get("band") in names and valid_number(item.get("mean_signed_influence"))
                           and item["mean_signed_influence"] < 0]
                if reinforced:
                    parts.append(_localized_band_phrase(language, reinforced, True))
                if reduced:
                    parts.append(_localized_band_phrase(language, reduced, False))
            parts.append(_PRITHVI_XAI_LIMIT[language])
        change = prithvi.get("change_detection")
        if isinstance(change, dict) and change.get("status") == "experimental":
            earlier, later = change.get("earlier_date"), change.get("later_date")
            if isinstance(earlier, str) and isinstance(later, str):
                parts.append(f"{earlier} → {later}.")
        comparison_data = prithvi.get("ndvi_ndmi_comparison")
        if isinstance(comparison_data, dict) and comparison_data.get("status") == "experimental":
            matching = comparison_data.get("common_anomalies")
            classical = comparison_data.get("classical_anomalies")
            if isinstance(matching, int) and isinstance(classical, int):
                if matching > 0:
                    parts.append(localized(
                        "Some areas also differed in the NDVI/NDMI comparison.",
                        "Certains signaux concordent avec la comparaison NDVI/NDMI; d’autres peuvent différer.",
                        "تتوافق بعض الإشارات مع مقارنة NDVI/NDMI وقد تختلف إشارات أخرى.",
                        "Chi ishara kaytchabho m3a NDVI/NDMI, w chi wa7din y9dro ykhtalfo.")[language])
                elif classical > 0:
                    parts.append(localized(
                        "NDVI/NDMI showed other unusual areas; the two methods do not have to agree.",
                        "NDVI/NDMI ont signalé d’autres zones; les deux méthodes ne donnent pas toujours le même résultat.",
                        "أظهرت مؤشرات NDVI/NDMI مناطق أخرى؛ ليس من الضروري أن تتطابق الطريقتان.",
                        "NDVI/NDMI banou مناطق okhrin; machi darori y3tiw nafs natija.")[language])
        limitations = prithvi.get("scientific_limitations")
        if isinstance(limitations, list) and limitations:
            parts.append("Prithvi is experimental and describes 480 m surrounding context, not parcel-level diagnosis.")
    if absent:
        parts.append(f"{' / '.join(absent)} — {_CHANGE['missing'][language]}.")
    return " ".join(parts)
