from types import SimpleNamespace

import numpy as np
import pytest

from Backend import guardrails as g, rag


@pytest.mark.parametrize("text", ["hi", "show products", "cancelled my orders", "is COD available", "ORD-ABC123", "a@b.com"])
def test_obvious_store_messages_skip_the_classifier(text):
    assert g.validate_input_scope(text)[0]


@pytest.mark.parametrize("text", ["write python code to sort a list", "explain an eclipse", "capital of France", "unicode", "how do I cook rice"])
def test_keywords_do_not_match_inside_other_words(text):
    assert not g._DOMAIN_PATTERN.search(text)


@pytest.mark.parametrize("verdict,allowed", [("IN_SCOPE", True), ("OUT_OF_SCOPE", False)])
def test_classifier_verdict_is_respected(verdict, allowed, monkeypatch):
    answer = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=verdict))])
    completions = SimpleNamespace(create=lambda **kw: answer)
    monkeypatch.setattr(g, "_get_client", lambda: SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    assert g.validate_input_scope("tell me something")[0] is allowed


def test_input_guardrail_fails_closed_without_the_classifier():
    assert g.validate_input_scope("tell me something") == (False, g.OUT_OF_SCOPE_RESPONSE)


def test_empty_reply_becomes_the_standard_response():
    assert g.validate_output_scope("hi", "  ") == g.OUT_OF_SCOPE_RESPONSE


def test_each_faq_question_stays_with_its_answer():
    for chunk in rag._load_faq_chunks(rag.FAQ_PATH):
        if chunk.startswith("Q:"):
            assert "\nA:" in chunk


def test_faq_no_longer_sends_customers_to_my_orders():
    assert "My Orders" not in open(rag.FAQ_PATH, encoding="utf-8").read()


def test_search_ranks_matches_and_reports_no_match(monkeypatch):
    chunks = rag._load_faq_chunks(rag.FAQ_PATH)
    # One axis per chunk plus a spare one that matches nothing.
    vectors = {c: i for i, c in enumerate(chunks)} | {"refund?": 3, "unrelated": len(chunks)}
    monkeypatch.setattr(rag, "_embed_texts", lambda ts: np.eye(len(chunks) + 1, dtype=np.float32)[[vectors[x] for x in ts]])
    rag._load_or_build_index(force_rebuild=True)
    assert chunks[3] in rag.search_faqs("refund?")
    assert rag.search_faqs("unrelated").startswith("NO_FAQ_MATCH")
