"""Deterministic, multilingual Ask Qatra answers grounded in stored state and references."""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any

import httpx

from app.core.config import settings
from app.services.agronomy_service import normalize_method
from app.services.grounding import LANGUAGES, absent_metrics, localized, missing_inputs, satellite_text, valid_number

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
_NO_DATA = {
    "en": "The latest recommendation needs verification. No irrigation amount is available yet.",
    "fr": "La dernière recommandation doit être vérifiée. Aucune dose d'irrigation n'est disponible.",
    "ar": "يجب التحقق من آخر توصية. لا توجد جرعة ري متاحة حاليا.",
    "darija": "Khass n2akdo mn akher tawsiya. Ma kaynach doza dyal s9i daba.",
}


def knowledge_dir() -> Path:
    """Resolve the knowledge folder relative to the backend package."""
    root = Path(settings.knowledge_dir)
    return root if root.is_absolute() else Path(__file__).resolve().parents[2] / root


def list_reference_pages() -> list[Path]:
    """Return all static FAO and INRA markdown reference pages."""
    root = knowledge_dir()
    if not root.is_dir():
        return []
    return sorted(page for page in root.rglob("*.md") if page.is_file())


def load_reference() -> str:
    """Concatenate all static reference pages."""
    return "\n\n---\n\n".join(
        page.read_text(encoding="utf-8") for page in list_reference_pages()
    )


def last_stored_state_path() -> Path:
    """Resolve the local JSON state path."""
    path = Path(settings.last_stored_state_path)
    return path if path.is_absolute() else Path(__file__).resolve().parents[2] / path


def load_last_stored_state() -> dict[str, Any]:
    """Load the last recommendation snapshot, failing explicitly on invalid JSON."""
    path = last_stored_state_path()
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read stored Ask Qatra state at {path}") from exc
    if not isinstance(state, dict):
        raise ValueError(f"Stored Ask Qatra state at {path} must be a JSON object")
    return state


def save_last_stored_state(state: dict[str, Any]) -> None:
    """Atomically persist the latest recommendation for offline channel webhooks."""
    path = last_stored_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        serialized_state = json.dumps(state, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Unable to serialize Ask Qatra state for {path}") from exc
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as state_file:
            state_file.write(serialized_state + "\n")
            temporary_path = Path(state_file.name)
        temporary_path.replace(path)
    except OSError as exc:
        raise ValueError(f"Unable to save Ask Qatra state at {path}") from exc


def with_satellite_analysis(payload: dict, analysis: dict | None) -> dict:
    """Enrich Ask's copy without changing the recommendation or its replay."""
    return {**payload, "satellite_analysis": analysis} if analysis is not None else payload


def refresh_snapshot_analysis(plot_id: str, analysis: dict | None) -> None:
    """Keep the existing offline snapshot in sync only for its own plot."""
    try:
        state = load_last_stored_state()
    except ValueError:
        return
    if state.get("plot_id") == plot_id:
        state.pop("satellite_analysis", None)
        save_last_stored_state(with_satellite_analysis(state, analysis))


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


def _template(data: dict[str, Any], language: str) -> str:
    parts = []
    dose = _dose(data)
    if dose is not None:
        metrics = _metric_parts(data, language, dose)
        raw_method = data.get("irrigation_method")
        method_key = normalize_method(raw_method) if isinstance(raw_method, str) else None
        methods = {
            "drip": localized("drip", "goutte-à-goutte", "بالتنقيط", "tna9it"),
            "surface": localized("surface", "gravitaire", "الري السطحي", "s9i set7i"),
        }
        method = methods[method_key][language] if method_key else None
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
    if _get(data, "spray_blocked") is True:
        spray = {
            "en": "Spraying is blocked according to the stored recommendation.",
            "fr": "La pulvérisation est bloquée selon la recommandation enregistrée.",
            "ar": "الرش ممنوع حسب التوصية المسجلة.",
            "darija": "Rach mamnou3 7sab tawsiya li tsjlat.",
        }
        parts.append(spray[language])
    elif _get(data, "spray_blocked") is False:
        spray = {
            "en": "The stored recommendation does not block spraying.",
            "fr": "La recommandation enregistrée ne bloque pas la pulvérisation.",
            "ar": "التوصية المسجلة لا تمنع الرش.",
            "darija": "Tawsiya li tsjlat ma katmna3ch rach.",
        }
        parts.append(spray[language])
    return " ".join(parts)


def template_texts(payload: dict[str, Any]) -> dict[str, str]:
    """Build deterministic responses using only numeric values present in state."""
    return {lang: _template(payload, lang) for lang in LANGUAGES}


async def ollama_available() -> bool:
    """Check local Ollama health; answers remain deterministic even when it is healthy."""
    try:
        async with httpx.AsyncClient(timeout=1.0) as client:
            response = await client.get(f"{settings.ollama_base_url}/api/tags")
            return response.status_code == 200
    except httpx.HTTPError:
        return False


async def explain(payload: dict[str, Any]) -> dict[str, str]:
    """Return offline templates; never accept generated model content as advice."""
    await ollama_available()
    return template_texts(payload)


def _language(question: str, language: str | None = None) -> str:
    override = (language or "").lower().split("-")[0]
    if override in LANGUAGES:
        return override
    if re.search(r"[\u0600-\u06ff]", question):
        return "ar"
    if re.search(
        r"\b(lma|s9i|sqi|doza|wach|chno|3lach|3lash|ach|fin|kifach|dyal|tswira|tsawer|"
        r"bddl|tbeddel|na9s[ain]*|makaynach)\b", question.lower(),
    ):
        return "darija"
    if re.search(r"\b(why|what|when|how|did|is|missing|unavailable)\b", question.lower()):
        return "en"
    if re.search(
        r"\b(pourquoi|comment|combien|quel|quelle|que|les|des|une|du|mon|manque|manquent|"
        r"manquantes?|indisponible|variation|changement|eau|irrigation|besoin|risque|"
        r"maladie|vent|culture|traiter)\b|[àâçéèêëîïôùûüÿœ]",
        question.lower(),
    ):
        return "fr"
    return "en"


def _topic(question: str) -> str:
    normalized = question.lower()
    if any(word in normalized for word in (
        "ndvi", "ndmi", "ndwi", "satellit", "sentinel", "image", "imagery", "radar",
        "vegetation", "végétation", "satilit", "satlit", "tswira", "tsawer", "تصوير", "صور", "قمر", "أقمار", "مؤشر",
    )):
        return "satellite"
    if any(word in normalized for word in (
        "missing", "unavailable", "no data", "needs_check", "manqu", "indisponible", "incompl",
        "vérifier", "ناقص", "مفقود", "غير متاح", "التحقق", "na9s", "makaynach",
    )):
        return "missing"
    if any(
        word in normalized
        for word in ("irrig", "water", "eau", "lma", "s9i", "sqi", "سقي", "ماء", "ري")
    ):
        return "irrigation"
    if any(
        word in normalized
        for word in ("risk", "risque", "disease", "maladie", "fung", "مرض", "خطر")
    ):
        return "disease"
    if any(
        word in normalized for word in ("wind", "spray", "vent", "pulv", "traiter", "رش", "ريح")
    ):
        return "spray"
    return "general"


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
            parts.append(_NO_REASON[language])
        if payload.get("status") in ("show_dose", "needs_check") and _dose(payload) is None:
            parts.insert(0, _NO_DATA[language])
    return " ".join(dict.fromkeys(parts))


async def ask_qatra(
    question: str,
    last_payload: dict[str, Any] | None = None,
    language: str | None = None,
) -> dict[str, str]:
    """Unified Ask handler for app and messaging webhooks."""
    if last_payload is None:
        try:
            last_payload = load_last_stored_state()
        except ValueError:
            last_payload = {}
    payload = last_payload
    language = _language(question, language)
    topic = _topic(question)
    if topic == "satellite":
        texts = {lang: satellite_text(payload, lang) for lang in LANGUAGES}
    elif topic == "missing":
        texts = {lang: _missing_text(payload, lang) for lang in LANGUAGES}
    elif not payload or payload.keys() == {"satellite_analysis"}:
        texts = _NO_RECOMMENDATION
    else:
        texts = template_texts(payload)
        if topic in _REFERENCES and not missing_inputs(payload, "en"):
            path, summary = _REFERENCES[topic]
            if (knowledge_dir() / path).is_file() and (topic != "irrigation" or _dose(payload) is not None):
                texts = {lang: f"{text} {summary[lang]}" for lang, text in texts.items()}
    return {
        **texts,
        "language": language,
        "answer": texts[language],
        "note": "Answered from stored results and qualitative references only.",
    }
