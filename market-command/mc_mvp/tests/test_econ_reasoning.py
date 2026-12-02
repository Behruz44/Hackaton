"""W7-D6: утверждения справок, которых нет на указанных страницах, помечены как рассуждение составителя."""
from __future__ import annotations

import re

import pytest

from mc_mvp import econ

SIX = ("Рынок раздроблен", "Таможенная статистика импорта муки и пшеницы", "Экспортные ограничения соседей в 2022",
       "Субсидии и возврат НДС", "Импорт кукурузы, сои и шротов по месяцам (объём",
       "Импорт кукурузы, сои и шротов по месяцам (таможенная")   # начала текстов по отчёту W7-D6
VIOLATION = re.compile(r"сговор|картел|нарушени|незаконн|противоправн|злоупотреблен|манипуляц|монопольно высок", re.I)


def claims(pair_id, lang):
    n = econ.note(pair_id, lang)
    assert n["status"] == "ok", (pair_id, n)
    return [c for s in n["sections"] for c in s["claims"]]


def all_pairs():
    return list(econ._known_ids())


@pytest.mark.parametrize("prefix", SIX)
def test_each_of_the_six_is_marked_as_the_compilers_reasoning(prefix):
    found = []
    for pair in all_pairs():
        found += [c for c in claims(pair, "ru") if c["text"].startswith(prefix)]
    assert found, prefix
    for c in found:
        assert c["kind"] == "reasoning" and "рассуждение составителя" in c["kind_label"], (prefix, c["kind"])


@pytest.mark.parametrize("prefix", SIX)
def test_uzbek_label_is_reasoning_too(prefix):
    uz = {}
    for pair in all_pairs():
        ru = claims(pair, "ru")
        for c_ru, c_uz in zip(ru, claims(pair, "uz")):
            if c_ru["text"].startswith(prefix):
                uz[pair] = c_uz
    assert uz and all(c["kind"] == "reasoning" and "mulohaza" in c["kind_label"] for c in uz.values())


def test_the_six_say_nothing_about_violations_and_keep_their_text():
    for prefix in SIX:
        for pair in all_pairs():
            for c in claims(pair, "ru"):
                if c["text"].startswith(prefix):
                    assert not VIOLATION.search(c["text"])


def test_no_fact_claim_in_any_note_matches_the_six():
    for pair in all_pairs():
        for c in claims(pair, "ru"):
            if c["kind"] == "fact":
                assert not any(c["text"].startswith(p) for p in SIX), c["text"][:60]
