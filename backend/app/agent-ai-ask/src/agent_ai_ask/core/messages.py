"""Shared offline replies. These do not require plot records."""

from .models import LANGUAGES


def localized(en: str, fr: str, ar: str, darija: str) -> dict[str, str]:
    return dict(zip(LANGUAGES, (en, fr, ar, darija), strict=True))


GREETING = localized(
    "Hi! What would you like to know about this plot? You can ask about irrigation, spraying or satellite readings.",
    "Bonjour ! Que voulez-vous savoir sur cette parcelle ? Vous pouvez me parler d’irrigation, de traitement ou de données satellite.",
    "مرحباً! ماذا تريد أن تعرف عن هذه القطعة؟ يمكنك سؤالي عن الري أو الرش أو بيانات الأقمار الصناعية.",
    "Salam! Ach bghiti t3ref 3la had lard? T9der tsowelni 3la s9i, rrach wla tsawer dyal satellite.",
)
INTRODUCTION = localized(
    "Nice to meet you, {name}! What would you like to know about your plot?",
    "Enchanté, {name} ! Que souhaitez-vous savoir sur votre parcelle ?",
    "تشرفت بمعرفتك يا {name}! ماذا تريد أن تعرف عن قطعتك؟",
    "Mtcherrfin a {name}! Ach bghiti t3ref 3la lard dyalek?",
)
