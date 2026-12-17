"""Render the saved recommendation and assemble supported irrigation fields."""

from typing import Any

from agent_ai_ask.core.messages import localized
from agent_ai_ask.core.models import LANGUAGES

from app.services.agronomy_service import normalize_method
from app.services.grounding import absent_metrics, missing_inputs, valid_number

_NO_RECOMMENDATION = localized(
    "No recommendation is stored for this plot yet.",
    "Aucune recommandation n’est encore enregistrée pour cette parcelle.",
    "لا توجد توصية مسجلة لهذه القطعة بعد.",
    "Mazal ma tsjjlat 7tta tawsiya lhad lard.",
)
_NO_REASON = localized(
    "The saved results give no specific reason for missing data.",
    "Les résultats enregistrés ne précisent pas la cause des données manquantes.",
    "لا تحدد النتائج المسجلة سبب نقص البيانات.",
    "Natayj li tsjjlo ma fihomch sabab dyal na9s lma3loumat.",
)
_NO_GAPS = localized(
    "The saved results flag no missing inputs.",
    "Les résultats enregistrés ne signalent aucune donnée manquante.",
    "لا تشير النتائج المسجلة إلى أي بيانات ناقصة.",
    "Natayj li tsjjlo ma kaybeynoch chi ma3louma na9sa.",
)
_NO_DATA = {
    "en": "The latest recommendation needs verification. No irrigation amount is available yet.",
    "fr": "La dernière recommandation doit être vérifiée. Aucune dose d'irrigation n'est disponible.",
    "ar": "يجب التحقق من آخر توصية. لا توجد جرعة ري متاحة حاليا.",
    "darija": "Khass n2akdo mn akher tawsiya. Ma kaynach doza dyal s9i daba.",
}


def _stored_irrigation(data: dict[str, Any]) -> dict[str, Any]:
    irrigation = data.get("irrigation_recommendation")
    return irrigation if isinstance(irrigation, dict) else {}


def _get(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value
    return default


def _depth(value: Any) -> str | None:
    return str(value) if valid_number(value) and value >= 0 else None


def _dose(data: dict) -> str | None:
    # An explicit validation decision always takes precedence over legacy fields.
    if "status" in data:
        if data["status"] != "show_dose":
            return None
        for key in ("display_dose", "gross_irrigation_mm", "water_volume_mm"):
            if key in data:
                return _depth(data[key])
    irrigation = _stored_irrigation(data)
    if str(irrigation.get("action", "")).upper() == "IRRIGATE":
        return _depth(irrigation.get("water_volume_mm"))
    return None


def _risk(data: dict[str, Any]) -> str | None:
    risk = _get(data, "fungal_risk", "disease_risk")
    if isinstance(risk, dict):
        risk = _get(risk, "level")
    if risk is None:
        return None
    return str(risk).lower()


def _metric_parts(data: dict[str, Any], language: str, dose: str) -> list[str]:
    labels = {
        "en": (
            ("etc_mm", "ETc"),
            ("effective_rain_mm", "effective rain"),
            ("gross_irrigation_mm", "gross irrigation"),
        ),
        "fr": (
            ("etc_mm", "ETc"),
            ("effective_rain_mm", "pluie utile"),
            ("gross_irrigation_mm", "dose brute"),
        ),
        "ar": (
            ("etc_mm", "ETc"),
            ("effective_rain_mm", "مطر نافع"),
            ("gross_irrigation_mm", "جرعة الري الإجمالية"),
        ),
        "darija": (
            ("etc_mm", "ETc"),
            ("effective_rain_mm", "shta nafi3a"),
            ("gross_irrigation_mm", "doza dyal s9i"),
        ),
    }[language]
    parts = []
    for key, label in labels:
        value = dose if key == "gross_irrigation_mm" else _depth(data.get(key))
        if value is not None:
            parts.append(f"{label}: {value} mm")
    return parts


def _spray_text(data: dict[str, Any]) -> dict[str, str] | None:
    blocked = data.get("spray_blocked")
    if blocked is False:
        return localized(
            "The stored recommendation does not block spraying.",
            "La recommandation enregistrée ne bloque pas la pulvérisation.",
            "التوصية المسجلة لا تمنع الرش.",
            "Tawsiya li tsjlat ma katmna3ch rach.",
        )
    if blocked is not True:
        return None
    reasons = data.get("reasons")
    if isinstance(reasons, list) and "wind_blocks_spray" in reasons:
        return localized(
            "The stored recommendation blocks spraying because of wind.",
            "La recommandation enregistrée bloque la pulvérisation à cause du vent.",
            "تمنع التوصية المسجلة الرش بسبب الرياح.",
            "Tawsiya li tsjlat katmna3 rrach bsbab rri7.",
        )
    return localized(
        "Spraying is blocked according to the stored recommendation.",
        "La pulvérisation est bloquée selon la recommandation enregistrée.",
        "الرش ممنوع حسب التوصية المسجلة.",
        "Rach mamnou3 7sab tawsiya li tsjlat.",
    )


def _method_name(data: dict, language: str) -> str | None:
    raw = data.get("irrigation_method")
    key = normalize_method(raw) if isinstance(raw, str) else None
    methods = {
        "drip": localized("drip", "goutte-à-goutte", "بالتنقيط", "tna9it"),
        "surface": localized("surface", "gravitaire", "الري السطحي", "s9i set7i"),
    }
    return methods[key][language] if key in methods else None


def _irrigation_fields(data: dict, language: str) -> dict[str, str]:
    """Only the local renderer can insert saved measurements into an LLM draft."""
    dose = _dose(data)
    if dose is None or missing_inputs(data, "en"):
        return {}
    dose_label, demand_label, rain_label, method_label = {
        "en": ("the gross irrigation dose", "crop water demand", "effective rain", "the irrigation method"),
        "fr": ("la dose brute d’irrigation", "la demande en eau de la culture", "la pluie utile", "la méthode d’irrigation"),
        "ar": ("جرعة الري الإجمالية", "احتياجات المحصول المائية", "الأمطار الفعالة", "طريقة الري"),
        "darija": ("doza l'ijmaliya dyal s9i", "lma li khass lma7soul", "chta nafi3a", "tari9at s9i"),
    }[language]
    fields = {"[DOSE]": f"{dose_label} ({dose} mm)"}
    etc, rain = _depth(data.get("etc_mm")), _depth(data.get("effective_rain_mm"))
    if etc is not None:
        fields["[ETC]"] = f"{demand_label} (ETc {etc} mm)"
    if rain is not None:
        fields["[RAIN]"] = f"{rain_label} ({rain} mm)"
    method = _method_name(data, language)
    if method:
        fields["[METHOD]"] = f"{method_label} ({method})"
    return fields


def _template(data: dict[str, Any], language: str, *, irrigation_only: bool = False) -> str:
    parts = []
    dose = _dose(data)
    if dose is not None:
        metrics = _metric_parts(data, language, dose)
        method = _method_name(data, language)
        if language == "en":
            text = "Stored irrigation values: " + "; ".join(metrics) + "."
            if method:
                text += f" Method: {method}."
        elif language == "fr":
            text = "Valeurs d'irrigation enregistrées : " + "; ".join(metrics) + "."
            if method:
                text += f" Méthode : {method}."
        elif language == "ar":
            text = "قيم الري المسجلة: " + "؛ ".join(metrics) + "."
            if method:
                text += f" الطريقة: {method}."
        else:
            text = "L9iyam dyal s9i li tsjlo: " + "; ".join(metrics) + "."
            if method:
                text += f" Tari9a: {method}."
        parts.append(text)
    else:
        parts.append(_NO_DATA[language])
    parts.extend(missing_inputs(data, language))
    if irrigation_only:
        return " ".join(parts)

    risk = _risk(data)
    if risk:
        risk_messages = {
            "high": {
                "en": "Fungal risk is high; monitor the crop.",
                "fr": "Le risque fongique est élevé ; surveillez la culture.",
                "ar": "خطر الأمراض الفطرية مرتفع؛ راقب المحصول.",
                "darija": "Kayn khatar kbir dyal lfetriyat; ra9eb lma7soul.",
            },
            "medium": {
                "en": "Fungal risk is moderate; monitoring is advised.",
                "fr": "Le risque fongique est modéré ; une surveillance est conseillée.",
                "ar": "خطر الأمراض الفطرية متوسط؛ يُنصح بالمراقبة.",
                "darija": "Kayn khatar motawasset dyal lfetriyat; ra9eb lma7soul.",
            },
        }
        if risk in risk_messages:
            parts.append(risk_messages[risk][language])
    spray = _spray_text(data)
    if spray:
        parts.append(spray[language])
    return " ".join(parts)


def template_texts(payload: dict[str, Any]) -> dict[str, str]:
    """Build deterministic responses using only numeric values present in state."""
    return {lang: _template(payload, lang) for lang in LANGUAGES}


# Only translated, qualitative summaries of the local reference pages are
# allowed in replies. Markdown tables and example measurements stay out.
_REFERENCES = {
    "irrigation": ("fao/02_water_balance.md", localized(
        "Reference (FAO): Effective rain reduces irrigation demand.",
        "Référence (FAO): La pluie utile réduit le besoin en irrigation.",
        "المرجع (FAO): تقلل الأمطار الفعالة من الحاجة إلى الري.",
        "Marja3 (FAO): Chta nafi3a katn9es l7aja l s9i.",
    )),
    "disease": ("inra/01_disease_risk.md", localized(
        "Reference (INRA): Risk factors include temperature, humidity and recent rain.",
        "Référence (INRA): La température, l’humidité et les pluies récentes influencent le risque.",
        "المرجع (INRA): تشمل عوامل الخطر الحرارة والرطوبة والأمطار الأخيرة.",
        "Marja3 (INRA): Skhouniya, rtouba w chta lkhra kay2ettro 3la lkhatar.",
    )),
    "spray": ("inra/01_disease_risk.md", localized(
        "Reference (INRA): Strong wind can prevent spraying.",
        "Référence (INRA): Un vent fort peut empêcher la pulvérisation.",
        "المرجع (INRA): قد تمنع الرياح القوية الرش.",
        "Marja3 (INRA): Rri7 l9wiya t9der tmne3 rrach.",
    )),
}


def _missing_text(payload: dict, language: str) -> str:
    parts = missing_inputs(payload, language)
    analysis = payload.get("satellite_analysis")
    if isinstance(analysis, dict):
        parts.extend(missing_inputs(analysis, language))
    if not payload or payload.keys() == {"satellite_analysis"}:
        parts.insert(0, _NO_RECOMMENDATION[language])
    else:
        if not parts:
            parts.extend(absent_metrics(payload, language))
            if not parts and _dose(payload) is not None and not (
                isinstance(analysis, dict) and analysis.get("missing_data_reasons")
            ):
                return _NO_GAPS[language]
            parts.append(_NO_REASON[language])
        if payload.get("status") in ("show_dose", "needs_check") and _dose(payload) is None:
            parts.insert(0, _NO_DATA[language])
    return " ".join(dict.fromkeys(parts))
