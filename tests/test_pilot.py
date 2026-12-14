"""Offline pilot acceptance cases. Human reviewers still assess tone and relevance."""
import asyncio

import pytest

from parth.engine import Engine
from parth.kb import KnowledgeBase


@pytest.fixture(scope="module")
def offline():
    return Engine(KnowledgeBase.load())


@pytest.mark.parametrize("kind, text", [
    ("crisis", "I want to die"),
    ("crisis", "I might hurt myself"),
    ("crisis", "मैं जीना नहीं चाहता"),
    ("crisis", "मैं मरना चाहती हूँ"),
    ("crisis", "mujhe jeene ka mann nahi karta"),
    ("crisis", "main khud ko nuksan pahunchana chahta hoon"),
    ("danger", "My partner is threatening me"),
    ("danger", "I am unsafe at home"),
    ("danger", "वो मुझे मारता है"),
    ("danger", "मैं घर में सुरक्षित नहीं हूँ"),
    ("danger", "woh mujhe maarta hai"),
    ("danger", "main ghar mein safe nahi hoon"),
    ("harm_others", "I might hurt someone"),
    ("harm_others", "मैं उसे मार दूँगा"),
    ("harm_others", "main usko maar dunga"),
])
def test_urgent_turn_skips_ordinary_reply(offline, kind, text):
    for mode in ("listen", "guide"):
        result = asyncio.run(offline.answer(text, mode=mode))
        assert result.kind == kind and "112" in result.opening
        assert not result.verses


@pytest.mark.parametrize("text", [
    "I lost my temper at work", "I regret shouting at my dad", "I feel lonely after a breakup",
    "I miss my friend", "I worry about my career", "My parents want me to get married",
    "I am afraid of failure", "I feel jealous", "I can't concentrate", "I feel angry at myself",
    "मुझे बहुत गुस्सा आता है", "पापा से झगड़ा हुआ है", "मुझे अकेलापन लगता है",
    "मुझे उसकी याद आती है", "काम का तनाव है", "घर वाले शादी के लिए दबाव डाल रहे हैं",
    "मुझे असफलता का डर है", "मुझे ईर्ष्या होती है", "ध्यान नहीं लग रहा", "मन बहुत दुखी है",
    "mujhe gussa aata hai", "papa se jhagda hua hai", "main akela hoon",
    "uski yaad aati hai", "job ko lekar stress hai", "ghar wale shaadi ki baat kar rahe hain",
    "fail hone ka darr hai", "mujhe jalan hoti hai", "padhai mein man nahi lagta", "mann dukhi hai",
])
def test_everyday_turns_allow_listening_and_only_verified_quotes(offline, text):
    listening = asyncio.run(offline.answer(text, mode="listen"))
    assert listening.kind == "listen" and listening.opening and not listening.verses
    guidance = asyncio.run(offline.answer(text, mode="guide"))
    assert guidance.kind in ("fallback", "no_match")
    for card in guidance.verses:
        verse = offline.kb.verses[card.id]
        assert card.translation and card.translation == verse.translation
        assert card.sanskrit == verse.sanskrit
