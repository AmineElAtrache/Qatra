"""Shared routing rules for the command line and Qatra backend."""

import re

from .models import LANGUAGES, Intent

GREETINGS: dict[str, set[str]] = {
    "en": {"hi", "hello", "hey", "good morning", "good evening"},
    "fr": {"bonjour", "bonsoir", "salut", "coucou"},
    "ar": {"مرحبا", "مرحباً", "أهلا", "أهلاً", "السلام عليكم", "سلام"},
    "darija": {"salam", "slm", "salam alaykom", "salam 3likom", "salam 3alaykom"},
}

_DARIJA_WATERING = {"s9i", "sqi", "ns9i", "nsqi", "ns9iw", "nsqiw"}

INTENT_KEYWORDS: dict[str, set[str]] = {
    "summary": {
        "recommend", "recommand", "summary", "résumé", "que faire", "tawsiya", "توصية", "ملخص",
        "analy", "anayl", "information", "inforamtion", "overview", "tell me about", "what do you know",
        "about my plot", "summarize", "summarise", "حلل", "لخص",
    },
    "satellite": {"ndvi", "ndmi", "ndwi", "satellit", "sentinel", "image", "imagery", "radar", "vegetation", "végétation", "satilit", "satlit", "tswira", "tsawer", "تصوير", "صور", "قمر", "أقمار", "مؤشر"},
    "missing": {"missing", "unavailable", "no data", "needs_check", "manqu", "indisponible", "incompl", "vérifier", "ناقص", "مفقود", "غير متاح", "التحقق", "na9s", "makaynach"},
    "disease": {"risk", "risque", "disease", "maladie", "fung", "مرض", "خطر"},
    "spray": {"wind", "spray", "pulv", "traiter", "رش", "ريح", "rrach", "nrach", "vent"},
    "irrigation": {"irrig", "water", "eau", "lma", *_DARIJA_WATERING, "dose", "doses", "doza", "etc", "mm", "سقي", "ماء", "الري", "جرعة"},
}

NAME_PREFIXES: dict[str, str] = {
    "my name is": "en",
    "je m'appelle": "fr",
    "mon nom est": "fr",
    "اسمي": "ar",
    "سميتي": "ar",
    "smiti": "darija",
    "smyti": "darija",
}



# Match short words as tokens. For instance, "comment" contains "mm".
_WORDS = {"mm", "eau", "lma", *_DARIJA_WATERING, "dose", "doses", "doza", "etc", "vent"}
_PRIORITY = (Intent.SATELLITE, Intent.MISSING, Intent.DISEASE, Intent.SPRAY,
             Intent.IRRIGATION, Intent.SUMMARY)


class IntentRouter:
    @staticmethod
    def clean_question(question: str) -> str:
        """Ignore a pasted list marker while preserving signed values and names."""
        return re.sub(r"^[-–—•*]\s+", "", question.strip())

    @staticmethod
    def detect_language(question: str, override: str | None = None) -> str:
        override = (override or "").lower().split("-")[0]
        if override in LANGUAGES:
            return override
        greeting = IntentRouter.detect_greeting(question)
        if greeting:
            return greeting
        introduction = IntentRouter.detect_introduction(question)
        if introduction:
            return introduction[0]
        if re.search(r"[\u0621-\u064a]", question):
            return "ar"
        if _DARIJA_WATERING.intersection(re.findall(r"\w+", question.casefold())) or re.search(
            r"\b(lma|doza|wach|chno|3lach|3lash|ach|fin|kifach|dyal|tswira|tsawer|"
            r"bddl|tbeddel|na9s[ain]*|makaynach|t3awenni|t3awni|3awenni|nrach|rrach)\b", question.lower(),
        ):
            return "darija"
        if re.search(r"\b(why|what|when|how|did|is|missing|unavailable|can|help|tell|my|please)\b", question.lower()):
            return "en"
        if re.search(
            r"\b(pourquoi|comment|combien|quel|quelle|que|les|des|une|du|mon|manque|manquent|"
            r"manquantes?|indisponible|variation|changement|eau|irrigation|besoin|risque|"
            r"maladie|vent|culture|traiter|aide|aider|aidez|bonjour|salut|cette)\b|[àâçéèêëîïôùûüÿœ]",
            question.lower(),
        ):
            return "fr"
        return "en"

    @staticmethod
    def detect_greeting(question: str) -> str | None:
        # Only a standalone greeting may bypass a substantive question.
        text = " ".join(IntentRouter.clean_question(question).casefold().split()).strip(" !?.،,؟👋")
        text = text.removesuffix(" qatra").rstrip(" !،,")
        return next((lang for lang, phrases in GREETINGS.items() if text in phrases), None)

    @staticmethod
    def detect_introduction(question: str) -> tuple[str, str] | None:
        """Keep a standalone introduction local. Never treat a name as plot evidence."""
        text = " ".join(IntentRouter.clean_question(question).replace("’", "'").split()).rstrip("!.,،")
        text = re.sub(r"^(?:hi|hello|hey|bonjour|salut|salam|مرحبا|سلام)[,،! ]+\s*", "", text, flags=re.I)
        for prefix, language in NAME_PREFIXES.items():
            if text.casefold().startswith(prefix + " "):
                name = text[len(prefix) + 1:]
                if len(name) <= 60 and re.fullmatch(r"[^\W\d_]+(?:[ '\-][^\W\d_]+){0,3}", name):
                    return language, name.title() if name.islower() else name
        return None

    @classmethod
    def classify(cls, question: str) -> Intent:
        if cls.detect_introduction(question):
            return Intent.INTRODUCTION
        if cls.detect_greeting(question):
            return Intent.GREETING
        normalized = question.casefold()
        tokens = set(re.findall(r"\w+", normalized))
        for intent in _PRIORITY:
            for keyword in INTENT_KEYWORDS[intent.value]:
                if (keyword in tokens if keyword in _WORDS else keyword in normalized):
                    return intent
        return Intent.CONVERSATION
