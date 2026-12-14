"""Find candidate verses for a question.

Two signals, combined:
1. the life-situation index (kb/situations.json): Hindi, Hinglish and English keywords mapped to the
   verses that address that situation, most central first. This is what lets a Hindi question find
   English-language verses without any model;
2. BM25 over each verse's English text (verified translation + search text + chapter theme), for
   questions the index does not cover. When the model's "understand" step runs, it adds an English
   restatement of the question and situation ids, which feed both signals.
Only answerable verses (with a verified translation) are returned."""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from parth.kb import KnowledgeBase, Verse

_STOP = set("""a an the and or but if then so of to in on at for with from by as is are was were be been being am i me my
mine myself you your yours we our us he him his she her it its they them their what which who whom this that these
those do does did doing have has had having not no nor can could should would will shall may might must very just
about into over under again further once here there when where why how all any both each few more most other some
such only own same than too s t don now get got feel feeling really always never every much many one also like""".split())


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z]+", text.lower())
    return [w[:-1] if w.endswith("s") and len(w) > 4 else w for w in words if w not in _STOP and len(w) > 2]


@dataclass
class Candidate:
    verse: Verse
    score: float
    situations: list[str]


# Supplement the broad topics with natural inflections, phone spellings and
# specific teachings. These are query hints, never new source quotations.
_ALIASES = {
    "anger": "gusse|ghussa|ghusse|gusa|guse|irritation|irritability|frustrated|गुस्से|ग़ुस्से|चिढ़ा|चिढ़ना|तमतमा",
    "desire_craving": "hanker|लालसा|इच्छाओं|चाहत|ichchha|ichchhaen|long for",
    "devotion_surrender": "भक्त|शरण|पूजा|अर्पित|आराधना|भजन|bhakt|sharan|puja|pooja|offering|worship|refuge|devotee|offer|krishna|कृष्ण|kanha|कान्हा",
    "grief_loss": "bereaved|grieve|grieves|deceased|dying|गुज़र गए|गुजर गए|देहांत|मरना|मरे|guzar gaye|inteqal",
    "death_fear": "dying|मौत|मृत्यु|maut|death",
    "failure_setback": "नाकामी|निराशा|asafalta|flunked",
    "guilt_past_mistakes": "remorse|गलतियों|अपराधबोध|शर्मिंदा|पछताने|pachtawa|galtiyan|pachtava",
    "results_anxiety": "नतीजे|अंक|इम्तिहान|नतीजों|imtihan|natije|pariksha|nateeje|grades",
    "restless_mind": "mann|wandering|wander|distract|meditate|meditating|धैर्य|एकाग्रता|भटकता|भटके|भटकना|शांत|ashanti|shaant",
    "jealousy_comparison": "irsha|eershya|ईर्षा|जलता|जलती",
    "anxiety_overthinking": "चिन्ता|चिंतित|चिन्तित|चिन्ताओं|चिंताओं|pareshaan|fikr|फ़िक्र|फिक्र|uneasy|nervous",
    "pride_ego": "boast|conceit|egoism|take credit|the credit|i alone|my achievement|अकेले मैंने|मैंने ही|credit khud|श्रेय|घमण्ड|अहं|अहंकारी|अहंकार",
    "relationships_attachment": "possessive|affection|लगाव|संबंध|वियोग|जुड़ाव|bichhadna",
    "laziness_procrastination": "indolence|drowsy|नींद|sone|sleep|sleepiness|आलस्य|सुस्ती|टालता|टालती|postpone|put off|susti",
    "equanimity": "balanced|steady|संतुलन|संतुलित|स्थिर|sthira|santulan|samta|समता|लाभ हानि|gain loss|profit loss",
    "self_doubt_weakness": "निराश|कायरता|डरपोक|himmat|कमजोरी|helpless|weakness",
    "confused_duty": "जिम्मेदारी|जिम्मेदारियों|दायित्व|फ़ैसला|फैसले|responsibility|duties|zimmedari",
    "work_stress": "तरक्की|दफ्तर|दफ़्तर|वेतन|रोजगार|ऑफिस|karya|tarakki|livelihood",
    "loneliness_unloved": "lonelier|loneliest|अकेले|अकेलापन|तन्हा|तन्हाई|akele|tanha",
}
_TEACHINGS = {
    "2.60": "लत|आदत|addiction|addicted|aadat|urge|compulsion",
    "2.59": "लालसा|craving|long for|तलब|talab",
    "17.15": "speech|words|feedback|hurtful|harsh words|वाणी|मधुर|शब्दों|बोलना|बोलूँ|vani|vaani|bolun|bolna",
    "17.20": "charity|charitable|donation|दान|दानशीलता|daan",
    "4.34": "teacher|guru|mentor|गुरु|शिक्षक|आचार्य",
    "6.16": "sleeping|sleep|overeating|fasting|eating|सोने|सोना|खाने|उपवास|भूखा|sone|sona|khana|vrat",
    "6.19": "lamp|candle|दीप|दीपक|दीया|दीये|diya|diye",
    "6.10": "solitude|quiet place|एकांत|एकान्त|ekant|quiet jagah",
    "2.58": "tortoise|turtle|कछुआ|कछुए|kachhua|kachua",
    "2.70": "ocean|sea|समुद्र|सागर|samudra|sagar",
    "2.22": "garment|clothes|वस्त्र|कपड़े|कपड़ों|kapde|kapdon",
    "2.30": "soul|indweller|आत्मा|atma|aatma",
    "8.6": "last thought|final thought|अंतिम विचार|अंतिम समय|आखिरी विचार|antim vichar",
    "3.21": "leader|leadership|example|role model|नेता|मिसाल|उदाहरण|आदर्श|अनुकरण|misaal",
    "6.32": "empathy|another person's pain|दूसरे के दर्द|दूसरों का दर्द|dusron ka pain",
    "5.18": "social status|class distinction|हैसियत|जाति|jaati|जात|caste|समान दृष्टि",
    "12.13": "forgive|forgiveness|compassion|hatred|hating|kindness|करुणा|दया|क्षमा|माफ़|माफ|नफरत|नफ़रत|nafrat|maaf|kshama",
    "12.18": "praise|blame|criticism|प्रशंसा|निंदा|तारीफ|tareef|सम्मान|अपमान",
    "2.14": "heat and cold|सर्दी और गर्मी|गर्मी और सर्दी|heat aur cold",
    "2.40": "wasted|waste|व्यर्थ|बेकार|bekaar|vyarth",
    "6.30": "all beings|all things|every being|हर प्राणी|सभी प्राणियों|हर जीव|har jeev|har living being",
    "9.26": "flower|leaf|फूल|पुष्प|पत्ता|phool",
    "9.30": "redemption|wrongdoer|sinful|पापी|बदल सकता|बदल सकती|galat kaam",
}


def _words(value: str) -> list[str]:
    # Python's \b breaks Hindi combining marks; preserve them inside tokens.
    return re.findall(r"[a-z]+|[\u0900-\u0963\u0970-\u097f]+", unicodedata.normalize("NFKC", value).casefold())


class Retriever:
    def __init__(self, kb: KnowledgeBase):
        self.kb = kb
        self.docs = {}
        for v in kb.answerable:
            ch = kb.chapters[v.chapter]
            text = " ".join([v.translation or "", *v.search_en, ch["name_en"], ch["meaning"]])
            self.docs[v.id] = Counter(_tokens(text))
        self.avg_len = sum(sum(c.values()) for c in self.docs.values()) / max(1, len(self.docs))
        df: Counter = Counter()
        for c in self.docs.values():
            df.update(c.keys())
        n = len(self.docs)
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}
        self.topics = {s["id"]: s for s in kb.situations}
        self.index = {}
        self.width = 1
        def add(phrase, key):
            words = tuple(self._stem(w) if w.isascii() else w for w in _words(phrase))
            if words:
                self.index.setdefault(words, set()).add(key)
                self.width = max(self.width, len(words))
        for sid, topic in self.topics.items():
            for phrase in topic["keywords"] + _ALIASES.get(sid, "").split("|"):
                add(phrase, sid)
        for ref, phrases in _TEACHINGS.items():
            if f"BG {ref}" in self.docs:
                for phrase in phrases.split("|"):
                    add(phrase, f"BG {ref}")

    @staticmethod
    def _stem(word: str) -> str:
        """Light English stemmer for keyword matching: comparing / compared / compares -> compar."""
        for suf in ("ingly", "edly", "ness", "ing", "ed", "es", "ly", "s", "e"):
            if word.endswith(suf) and len(word) - len(suf) >= 4:
                return word[: -len(suf)]
        return word

    def _matches(self, text: str) -> set[str]:
        words = [self._stem(w) if w.isascii() else w for w in _words(text)]
        hits = set()
        for i in range(len(words)):
            for size in range(1, min(len(words)-i, self.width) + 1):
                hits.update(self.index.get(tuple(words[i:i+size]), ()))
        return hits

    def situations_in(self, text: str) -> list[str]:
        hits = self._matches(text)
        return [sid for sid in self.topics if sid in hits]

    def _bm25(self, q: list[str], doc: Counter, k1: float = 1.4, b: float = 0.75) -> float:
        dl = sum(doc.values())
        s = 0.0
        for w in q:
            f = doc.get(w)
            if f:
                s += self.idf[w] * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / self.avg_len))
        return s

    def search(self, question: str, *, english: str = "", situation_ids: list[str] | None = None,
               k: int = 8) -> tuple[list[Candidate], list[str]]:
        matches = self._matches(question) | self._matches(english)
        by_id = self.topics
        hinted = [sid for sid in (situation_ids or []) if isinstance(sid, str) and sid in by_id]
        sits = list(dict.fromkeys(hinted + [sid for sid in by_id if sid in matches]))
        specific = sorted(key for key in matches if key.startswith("BG "))
        if k <= 0:
            return [], sits
        # De-duplicate terms to cap the influence of repeated words.
        q = _tokens(question + " " + english + " " + " ".join(by_id[s]["en"] for s in sits if s in by_id))
        scores: dict[str, float] = {}
        tags: dict[str, list[str]] = {}
        if not sits and not specific:
            # A single generic word is insufficient evidence for an answer.
            evidence = {w for w in q if self.idf.get(w, 0) > 2.0}
            if len(evidence) < 2 or not any(len(evidence.intersection(doc)) >= 2 for doc in self.docs.values()):
                return [], []
        if q:
            q = list(dict.fromkeys(q))[:64]
            raw = {vid: self._bm25(q, doc) for vid, doc in self.docs.items()}
            top = max(raw.values()) or 1.0
            for vid, s in raw.items():
                if s > 0:
                    scores[vid] = s / top  # 0..1
        for sid in sits:
            refs = by_id[sid]["verses"] if sid in by_id else []
            for rank, ref in enumerate(refs):
                vid = f"BG {ref}"
                if vid in self.docs:
                    bonus = 1.5 - rank * 0.08  # curated: strong, ordered
                    if self.kb.verses[vid].speaker != "Krishna":
                        bonus *= 0.8  # the teaching comes from Krishna; Arjuna's words describe the problem
                    scores[vid] = scores.get(vid, 0.0) + bonus
                    tags.setdefault(vid, []).append(sid)
        for vid in specific:
            scores[vid] = scores.get(vid, 0.0) + 2.2
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:k]
        return [Candidate(self.kb.verses[vid], round(s, 3), tags.get(vid, [])) for vid, s in ranked], sits
