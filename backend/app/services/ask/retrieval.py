"""Small BM25 index over local summaries. Never use a model-supplied path."""
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_TERMS = {
    "rain": "rain rainfall pluie pluies مطر المطر الأمطار امطار الأمطار chta shta",
    "effective": "effective utile efficace الفعالة النافع نافعة nafi3a",
    "efficiency": "efficiency efficacité efficience rendement كفاءة نجاعة",
    "irrigation": "irrigation irriguer الري السقي سقي s9i",
    "gross": "gross brute brut الإجمالية الاجمالية",
    "drip": "drip goutte التنقيط بالتنقيط tna9it",
    "spray": "spray spraying pulvérisation pulvériser traiter traitement الرش رش rrach nrach",
    "wind": "wind vent الرياح الريح rri7",
    "risk": "risk risque maladie fongique خطر مرض الأمراض khatar",
    "humidity": "humidity humidité الرطوبة rtouba",
    "temperature": "temperature température الحرارة skhouniya",
    "kc": "kc coefficient coefficients معامل",
    "etc": "etc évapotranspiration",
    "et0": "et0",
    "formula": "formula formule calcul حساب معادلة",
}
_ALIAS = {word: term for term, words in _TERMS.items() for word in words.split()}


def _tokens(text):
    return [_ALIAS.get(t, t) for t in re.findall(r"[^\W_]+", text.casefold())]


@dataclass(frozen=True)
class Passage:
    id: str
    title: str
    section: str
    text: str
    url: str | None = None

    def source(self):
        return {"id": self.id, "title": f"Qatra · local summary · {self.title}", "section": self.section,
                "url": self.url}


@lru_cache(maxsize=4)
def _index(files):
    rows = []
    frequency = Counter()
    for path, relative, _, _ in files:
        content = path.read_text(encoding="utf-8")
        title = content.split("\n", 1)[0].lstrip("# ").strip()
        link = re.search(r"^https://www\.fao\.org/[\w./-]+$", content, re.M) if relative.startswith("fao/") else None
        sections = re.split(r"^## +(.+)$", content, flags=re.M)
        for heading, body in zip(sections[1::2], sections[2::2]):
            slug = re.sub(r"\W+", "-", heading.casefold()).strip("-")
            for offset in range(0, len(body.strip()), 800):
                chunk = body.strip()[offset:offset + 800]
                key = f"{relative}#{slug}" + (f"-{offset}" if offset else "")
                counts = Counter(_tokens(heading + " " + chunk))
                rows.append((Passage(key, title, heading, chunk, link[0] if link else None), counts))
                frequency.update(counts.keys())
    average = sum(c.total() for _, c in rows) / max(1, len(rows))
    return rows, frequency, average


def retrieve(root: Path, question: str) -> list[Passage]:
    terms = set(_tokens(question)) & _TERMS.keys()
    if not terms:
        return []
    try:
        files = []
        for folder in ("fao", "inra"):
            for path in sorted((root / folder).glob("*.md")):
                if path.stem.lower() != "readme" and not path.is_symlink():
                    stat = path.stat()
                    files.append((path, path.relative_to(root).as_posix(), stat.st_mtime_ns, stat.st_size))
        rows, frequency, average = _index(tuple(files))
    except (OSError, UnicodeError):
        return []
    ranked = []
    for passage, counts in rows:
        score = 0
        for term in terms & counts.keys():
            idf = math.log(1 + (len(rows) - frequency[term] + .5) / (frequency[term] + .5))
            score += idf * counts[term] * 2.2 / (counts[term] + 1.2 * (.25 + .75 * counts.total() / average))
        if score >= 1.0:
            ranked.append((score, passage))
    return [p for _, p in sorted(ranked, key=lambda row: -row[0])[:3]]
