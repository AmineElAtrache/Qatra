"""Resolve personal and history questions locally, outside agronomic evidence."""

from agent_ai_ask.core.messages import localized
from agent_ai_ask.core.routing import IntentRouter

# Match whole requests so "what is my irrigation dose?" still reads plot data.
_NAME = {
    "en": {"what is my name", "what's my name", "whats my name", "do you remember my name",
           "do you know my name", "who am i", "tell me my name", "my name"},
    "fr": {"quel est mon nom", "quel est mon prénom", "comment je m'appelle", "comment je m’appelle",
           "comment je m'appelle déjà", "comment est-ce que je m'appelle", "tu te souviens de mon nom",
           "tu connais mon nom", "comment m'appelle-je", "je m'appelle comment", "mon nom"},
    "ar": {"ما اسمي", "ما هو اسمي", "هل تتذكر اسمي", "من أنا", "ما إسمي"},
    "darija": {"chno smiti", "chno smiyti", "chnou smiti", "wach 3a9el 3la smiti",
               "wach 3arf smiti", "شنو سميتي", "شنو سميتي أنا"},
}
_LAST = {
    "en": {"what did i ask", "what did i ask before", "what did i just ask", "what did i ask you",
           "what was my last question", "what was my previous question", "what did i ask you before"},
    "fr": {"quelle était ma dernière question", "quelle était ma question précédente",
           "ma dernière question", "quelle est ma dernière question", "qu'est-ce que je t'ai demandé"},
    "ar": {"ما كان سؤالي السابق", "ما هو سؤالي السابق", "ما هو آخر سؤال طرحته", "ماذا سألتك"},
    "darija": {"chno sweltek", "chno sweltk", "chno sweltek 9bel", "شنو سولتك"},
}
_HISTORY = {
    "en": {"what did i ask earlier", "what have i asked", "what were my previous questions",
           "show my previous questions", "my previous questions", "what have i asked you so far"},
    "fr": {"mes questions précédentes", "quelles étaient mes questions précédentes",
           "quelles sont mes questions précédentes", "rappelle-moi mes questions"},
    "ar": {"ما هي أسئلتي السابقة", "أسئلتي السابقة"},
    "darija": {"chno sweltk 9bel", "chno homa l2as2ila li sweltk"},
}


def recall(question: str, language: str | None, name: str | None, questions: list[str]) -> dict | None:
    key = " ".join(question.lower().replace("’", "'").split()).strip(" !?.،,؟")
    for phrases in (_NAME, _LAST, _HISTORY):
        matched = next((lang for lang, variants in phrases.items() if key in variants), None)
        if not matched:
            continue
        lang = IntentRouter.detect_language(question, language or matched)
        if phrases is _NAME:
            texts = localized(
                f"Your name is {name}.", f"Vous vous appelez {name}.",
                f"اسمك {name}.", f"Smitk {name}.",
            ) if name else localized(
                "You haven't told me your name in this conversation yet.",
                "Vous ne m’avez pas encore donné votre nom dans cette discussion.",
                "لم تخبرني باسمك في هذه المحادثة بعد.", "Mazal ma gltich liya smitk f had lhdra.",
            )
        elif questions:
            # Quote user text explicitly. It is never used to answer plot questions.
            quoted = " ".join(f"« {q} »" for q in (questions if phrases is _HISTORY else questions[-1:]))
            texts = localized(
                f"You wrote {quoted}", f"Vous avez écrit {quoted}",
                f"كتبت {quoted}", f"Ktebti {quoted}",
            )
        else:
            texts = localized(
                "This is your first message here.", "C’est votre premier message ici.",
                "هذه أول رسالة لك هنا.", "Hadi hiya awel risala dyalk hna.",
            )
        return {**texts, "language": lang, "answer": texts[lang], "source": "template",
                "note": "Conversation memory"}
    return None
