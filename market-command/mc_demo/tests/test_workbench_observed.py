"""W7-D22: страница F4 показывает наблюдённые цены рядом с введёнными числами при отказе ядра."""
from __future__ import annotations

from urllib.parse import quote

import pytest

from mc_demo.serve import respond
from mc_demo.views import State

Q = {"w.fn": "inv", "w.pair": "bread_flour1", "w.len": "12", "w.end": "2026-10", "w.volume": "1", "w.volume0": "1200",
     "w.volume1": "1100", "w.margin": "1", "w.margin0": "0.2", "w.margin1": "0.3"}


@pytest.fixture(scope="module")
def state():
    return State()


def get(state, q):
    return respond(state, "/view/workbench?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items()))


def test_refusal_page_shows_observed_prices_with_sources(state):
    code, _, body, _ = get(state, Q)
    assert code == 200
    for s in ("6282,9", "6403,2", "6800,8", "7019,1"):
        assert s in body, s
    assert "1,91" in body


def test_page_without_entered_numbers_has_no_observed_block(state):
    q = {k: v for k, v in Q.items() if not k.startswith(("w.volume", "w.margin"))}
    code, _, body, _ = get(state, q)
    assert code == 200 and "observed_changes" not in body
