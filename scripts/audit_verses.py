"""Offline catalog and retrieval audit. Run python -m scripts.audit_verses."""
from collections import Counter
from parth import talk
from parth.engine import Engine
from parth.kb import KnowledgeBase
from benchmarks.retrieval.run import cases


def audit():
    kb = KnowledgeBase.load()
    engine = Engine(kb, None)
    expected = [47,72,43,42,29,47,30,28,34,42,55,20,35,27,20,24,28,78]
    refs = {f"BG {ch}.{n}" for ch, count in enumerate(expected, 1) for n in range(1,count+1)}
    assert set(kb.verses) == refs
    for key, verse in kb.verses.items():
        assert verse.sanskrit.strip() and verse.transliteration.strip()
        assert talk.exact(kb, key) is verse
        results = talk.sources(engine, key)
        assert [r['id'] for r in results] == ([key] if verse.answerable else [])
    print("Exact references",len(refs),"eligible translations",len(kb.answerable))
    counts = Counter()
    for split, topic, lang, prompt, gold in cases(kb):
        if split != "heldout":
            continue
        hits = talk.sources(engine,prompt)
        assert all(kb.get(v["ref"]).answerable for v in hits)
        if not gold:
            counts["unsupported"] += 1
            counts["abstained"] += not hits
            continue
        counts[lang] += 1
        counts[lang+" matched"] += bool(set(gold).intersection(v['ref'] for v in hits))
    print("Top three", dict(counts))


if __name__ == "__main__":
    audit()
