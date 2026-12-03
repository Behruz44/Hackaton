"""F4 block "company explanations" (EV contract C.9): shown when an EV case has the page's pair and window,
per company statements and EV statuses, links to the EV screen with the case and company chosen."""
from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING

import pytest

from mc_demo.tests.test_workbench_ev import CASE, EXPECTED, assert_traced, jstate, page, sources  # noqa: F401
from mc_demo.workbench import _pairs
from mc_mvp import evidence_view

if TYPE_CHECKING:
    from mc_demo import check
    from mc_demo.views import State

TITLE = {"ru": "Объяснения компаний", "uz": "Kompaniyalarning tushuntirishlari"}
INV = {"w.fn": "inv", "w.pair": "bread_flour1", "w.end": "2026-10", "w.len": "12"}


def ev_links(body: str) -> list[str]:
    return [html.unescape(h) for h in re.findall(r'<a class="go" data-go="ev" href="([^"]+)"', body)]


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_block_on_matching_pair_and_window(jstate: State, sources: check.Sources, lang: str) -> None:  # noqa: F811
    body = assert_traced(jstate, sources, {**INV, "lang": lang})
    assert html.escape(TITLE[lang]) in body
    doc = evidence_view.explanations("bread_flour1", "2025-10", "2026-10")
    comps = doc["cases"][0]["companies"]
    for comp in comps:
        assert html.escape(comp["status_label_" + lang]) in body
        for c in comp["claims"]:
            assert html.escape(c["status_label_" + lang]) in body
    links = ev_links(body)
    assert len(links) == len(comps) == len(EXPECTED)
    for comp, link in zip(comps, links, strict=True):
        assert f"w.e.case={CASE}" in link
        assert f"w.e.co={comp['company_id']}" in link
        assert f"lang={lang}" in link


def test_default_investigation_page_shows_the_block(jstate: State) -> None:  # noqa: F811
    """The first page of F4 (default pair and window) is the demo pair: the block is on it."""
    assert html.escape(TITLE["ru"]) in page(jstate, {"w.fn": "inv"})


def test_link_opens_ev_screen_with_case_and_company(jstate: State, sources: check.Sources) -> None:  # noqa: F811
    body = page(jstate, INV)
    for link, (company, status) in zip(ev_links(body), EXPECTED.items(), strict=True):
        query = dict(x.split("=", 1) for x in link.split("?", 1)[1].split("&"))
        query.pop("screen")
        ev = assert_traced(jstate, sources, query)
        vm = evidence_view.view(evidence_view.select(CASE, company, None))
        assert vm["company"] == company
        assert vm["company_status"]["status"] == status
        assert html.escape(vm["company_status"]["status_label_ru"]) in ev


@pytest.mark.parametrize("query", [{"w.len": "6"}, {"w.end": "2026-09"}, {"w.pair": "other"}])
def test_no_block_when_pair_or_window_differs(jstate: State, query: dict[str, str]) -> None:  # noqa: F811
    q = {**INV, **query}
    if q["w.pair"] == "other":
        q["w.pair"] = next(p for p in _pairs() if p != "bread_flour1")
    body = page(jstate, q)
    assert html.escape(TITLE["ru"]) not in body
    assert ev_links(body) == []


def test_block_also_when_core_refuses(jstate: State, sources: check.Sources) -> None:  # noqa: F811
    """A core refusal (entered margin out of range) does not hide what the companies said."""
    body = assert_traced(jstate, sources, {**INV, "w.margin": "1", "w.margin0": "0.2", "w.margin1": "1.5"})
    assert html.escape(TITLE["ru"]) in body
    assert len(ev_links(body)) == len(EXPECTED)
