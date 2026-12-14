"""Retrieval acceptance gates. No network or model credentials required."""
import json
from collections import Counter

from benchmarks.retrieval.run import HERE, Legacy, Retriever, cases, evaluate
from parth.kb import KnowledgeBase


def test_split_contract_and_frozen_report():
    kb = KnowledgeBase.load()
    rows = list(cases(kb))
    assert Counter(row[0] for row in rows) == {"dev": 210, "heldout": 90, "pilot": 36}
    expected = json.loads((HERE / "results.json").read_text(encoding="utf8"))
    assert evaluate(("dev", "heldout", "pilot")) == expected


def test_production_matches_previous_topic_detection():
    kb = KnowledgeBase.load()
    reference, production = Legacy(kb), Retriever(kb)
    for topic in kb.situations:
        for keyword in topic["keywords"]:
            for question in (keyword, "Test: " + keyword.upper() + "!", "a" + keyword + "a"):
                assert production.situations_in(question) == reference.situations_in(question)


def test_model_hints_and_boundaries():
    retriever = Retriever(KnowledgeBase.load())
    found, topics = retriever.search("और?", english="angry", situation_ids=["anger", "unknown", "anger"])
    assert topics == ["anger"]
    assert found and all(v.verse.answerable for v in found)
    assert retriever.search("anger", k=0)[0] == []
    assert retriever.search("anger", k=-1)[0] == []
    assert retriever.search("") == ([], [])
