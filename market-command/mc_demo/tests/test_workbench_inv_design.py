"""«Почему изменилась цена» (F4) in the accepted design: frame, three-step form, answer card, price panel,
possible causes, company explanations as cards and the folded expert part; every number traced (RU and UZ)."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from mc_demo.tests.test_workbench_ev import assert_traced, jstate, sources  # noqa: F401 - module fixtures

if TYPE_CHECKING:
    from mc_demo import check
    from mc_demo.views import State

INV = {"w.fn": "inv", "w.pair": "bread_flour1", "w.end": "2026-10", "w.len": "12"}
TEXT = {"ru": ("Почему изменилась цена", "Параметры", "Ответа пока нет", "Объяснения компаний"),
        "uz": ("Narx nega oʻzgardi", "Parametrlar", "Hozircha javob yoʻq", "Kompaniyalarning tushuntirishlari")}
STEPS = 3


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_frame_form_and_result_blocks(jstate: State, sources: check.Sources, lang: str) -> None:  # noqa: F811
    body = assert_traced(jstate, sources, {**INV, "lang": lang})
    for text in TEXT[lang]:
        assert text in body
    assert '<header class="wb-lead">' in body
    assert '<aside class="controls panel wb">' in body
    assert 'data-param="w.fn"' not in body                       # the shell's side menu replaced the function list
    assert re.findall(r'<h3 class="stp"><span class="secnum">(\d)</span>', body) == ["1", "2", "3"][:STEPS]
    assert body.count('class="pick on card"') == 1               # the chosen product card
    for block in ('class="hero refusal answer"', 'class="panel pxpanel"', 'class="panel xmap"',
                  'class="expert more-inv"', 'class="panel plan"'):
        assert block in body, block
    assert '<polyline class="ln s0"' in body
    assert '<polyline class="ln s1"' in body                     # input price chart in the second colour


def test_company_explanations_are_cards_with_links(jstate: State, sources: check.Sources) -> None:  # noqa: F811
    body = assert_traced(jstate, sources, INV)
    block = body[body.index("Объяснения компаний"):]
    assert block.count('<div class="px-fig">') == len(("A", "B", "C"))
    assert len(re.findall(r'<a class="go" data-go="ev" href="', block)) == len(("A", "B", "C"))


def test_core_refusal_keeps_entered_numbers_without_section_numbers(jstate: State,  # noqa: F811
                                                                    sources: check.Sources) -> None:  # noqa: F811
    body = assert_traced(jstate, sources, {**INV, "w.margin": "1", "w.margin0": "0.2", "w.margin1": "1.5"})
    assert 'class="hero refusal' in body
    assert len(re.findall(r'class="secnum"', body)) == STEPS     # only the form's three steps are numbered
