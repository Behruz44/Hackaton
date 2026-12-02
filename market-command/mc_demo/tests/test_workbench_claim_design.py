"""«Проверить утверждение» (F5) in the accepted design: the phrase panel first (text, language, «Проверить»,
examples, folded fields), then the verdict tile, what was checked and the folded record; every number traced."""
from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mc_demo.tests.test_workbench_ev import assert_traced, jstate, sources  # noqa: F401 - module fixtures

if TYPE_CHECKING:
    from mc_demo import check
    from mc_demo.views import State


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_phrase_panel_comes_first_and_has_no_side_panel(jstate: State, sources: check.Sources,  # noqa: F811
                                                        lang: str) -> None:
    body = assert_traced(jstate, sources, {"w.fn": "claim", "lang": lang})
    assert '<div class="inv wbv full">' in body
    assert '<aside class="controls' not in body
    assert body.index('<section class="ask panel"') < body.index('<details class="fields-box">')
    assert 'data-commit="1"' in body
    assert 'data-param="w.c.text"' in body


@pytest.mark.parametrize("example", ["supported", "refuted", "non_identifiable"])
def test_examples_give_a_verdict_tile_and_the_record(jstate: State, sources: check.Sources,  # noqa: F811
                                                     example: str) -> None:
    body = assert_traced(jstate, sources, {"w.fn": "claim", "w.c.ex": example})
    tile = body.index('<div class="hero')
    assert body.index('<section class="ask panel"') < body.index('class="stephash"') < tile
    assert '<details class="record">' in body[tile:]
    if example == "supported":
        assert '<p class="flag">' in body
