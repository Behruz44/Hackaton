"""Правило 0.2.5 «достижимость ответа»: края по тексту README."""
import pytest

from mc_verify.attainability import PROBES, attain_mutations, build_probe
from mc_verify.checker import check_document

from .conftest import load


def _rule(d, q="q_cost_only"):
    ch = check_document(d)
    return ch.derive_question(q)["rule"]


def test_unattainable_fixture_is_r7():
    assert _rule(load("valid/bundle_unattainable.json")) == "R7"


def test_valid_fixture_is_attainable_r6():
    assert _rule(load("valid/bundle_valid.json")) == "R6"


@pytest.mark.parametrize("name,expected", [
    ("attain_no_implication", {"q_cost_only": "R7"}),
    ("attain_explicit_full_set", {"q_cost_only": "R7"}),
    ("attain_noisy_only_unobtained_resolves", {"q_cost_only": "R7"}),
    ("attain_noisy_obtained_resolves", {"q_cost_only": "R5"}),
    ("attain_count_measurement", {"q_cost_only": "R7"}),
    ("attain_empty_consistent_only", {"q_cost_only": "R7"}),
    ("attain_two_questions", {"q_cost_only": "R7", "q_cost_role": "R6"}),
])
def test_edge_probes(name, expected):
    d, ders = build_probe(name)
    assert {q: v["rule"] for q, v in ders.items()} == expected
    assert check_document(d).findings == []


def test_one_stop_for_two_questions_with_different_conditions_is_flagged():
    d, _ = build_probe("attain_two_questions_one_stop")
    assert {f.code for f in check_document(d).findings} == {"E_STOP"}


def test_attain_mutations_count_and_conformance():
    ms = attain_mutations()
    assert len(ms) >= 20
    for base, desc, doc, variant, rule in ms:
        codes = {f.code for f in check_document(doc).findings}
        if variant == "conformed":
            assert not codes, desc
        else:
            assert codes, desc
