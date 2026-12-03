"""EV screen quotes by the ag02 rule (board for_ag01/AI_quote_markup_from_ag02.md): a value's quote is marked with
the sha256 of the document text and its place only when that text is known and matches; otherwise a data string."""
from __future__ import annotations

import copy
import hashlib
import html
import json
import re
import shutil
from typing import TYPE_CHECKING, Any

import pytest

from mc_demo import check, workbench
from mc_demo.tests.test_workbench_ev import CASE, assert_traced, jstate, page, sources  # noqa: F401
from mc_mvp import evidence_view

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mc_demo.views import State

TEXT = ("Калькуляция себестоимости хлеба, октябрь 2026.\nДоля муки в себестоимости — 64,8%.\n"
        "Рост цены муки — 12,5%.\n")
SHA = hashlib.sha256(TEXT.encode("utf-8")).hexdigest()
SHARE, CHANGE = "Доля муки в себестоимости — 64,8%", "Рост цены муки — 12,5%"
QUERY = {"w.fn": "ev", "w.e.case": "quoted_case", "w.e.co": "A", "w.e.claim": "A-C1"}
QUOTE_RE = re.compile(r'<span class="quote" data-doc="([0-9a-f]{64})" data-at="(\d+)" data-len="(\d+)">([^<]*)</span>')


def _case(share_at: list[Any], doc_sha: str = SHA) -> dict[str, Any]:
    case = json.loads((evidence_view.ROOT / "data" / "synthetic" / CASE / "case.json").read_text(encoding="utf-8"))
    d = next(x for x in case["documents"] if x["doc_id"] == "A-D3")   # the document A-C1 is decided on
    d["doc_sha256"] = doc_sha
    d["fields"]["cost_share.flour"].update(source="ai_recorded", source_span=SHARE, source_at=share_at,
                                           doc_ref="A-D3")
    d["fields"]["cost_change.flour"].update(source="ai_recorded", source_span=CHANGE,
                                            source_at=[TEXT.index(CHANGE), len(CHANGE)], doc_ref="A-D3")
    return case


@pytest.fixture
def upload(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Uploaded case folder inside the project (removed afterwards); the inbox has one document text."""
    folder = evidence_view.ROOT / "demo" / "ev_cases_test_quotes_tmp"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    monkeypatch.setattr(evidence_view, "UPLOAD_DIR", folder)
    monkeypatch.setattr(workbench, "document_texts", lambda _state: {SHA: TEXT})

    def put(case: dict[str, Any]) -> None:
        (folder / "quoted_case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    try:
        yield put
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def verified_quotes(body: str, texts: dict[str, str]) -> tuple[str, list[tuple[str, int, int, str]]]:
    """Check each quote element against the document text (ag02's rule) and blank its content for the number check.

    ag02's mc_demo.check.check_quotes does this in the product; it is used when present on this build.
    """
    found = [(m.group(1), int(m.group(2)), int(m.group(3)), html.unescape(m.group(4))) for m in QUOTE_RE.finditer(body)]
    for sha, at, size, shown in found:
        assert texts[sha][at:at + size] == shown
    ag02 = getattr(check, "check_quotes", None)
    if ag02 is not None:
        _, problems = ag02(body, texts)
        assert problems == []
        return body, found              # check_fragment checks and blanks the quotes itself on this build
    return QUOTE_RE.sub(lambda m: m.group(0).replace(m.group(4), ""), body), found


def traced(state: State, srcs: check.Sources, query: dict[str, str]) -> list[tuple[str, int, int, str]]:
    body, found = verified_quotes(page(state, query), {SHA: TEXT})
    srcs = copy.copy(srcs)
    srcs.texts = {SHA: TEXT}            # the inbox of the upload fixture, as the independent check reads it
    r = check.check_fragment(body, check.bundles_for(state, "workbench", query),
                             check.sources_for(state, "workbench", query, srcs))
    assert r["problems"] == [], r["problems"][:5]
    return found


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_matching_quotes_are_marked_with_hash_and_place(jstate: State, sources: check.Sources,  # noqa: F811
                                                        upload: Any, lang: str) -> None:
    upload(_case([TEXT.index(SHARE), len(SHARE)]))
    found = traced(jstate, sources, {**QUERY, "lang": lang})
    assert sorted(found) == sorted([(SHA, TEXT.index(SHARE), len(SHARE), SHARE),
                                    (SHA, TEXT.index(CHANGE), len(CHANGE), CHANGE)])
    vm = evidence_view.view(evidence_view.select("quoted_case", "A", "A-C1"))
    assert vm["result"]["status"] == "supported"        # quote fields never change a status


def test_shifted_place_or_unknown_document_falls_back_to_data_string(jstate: State, sources: check.Sources,  # noqa: F811
                                                                    upload: Any) -> None:
    upload(_case([TEXT.index(SHARE) + 1, len(SHARE)]))               # place off by one: not marked
    found = traced(jstate, sources, QUERY)
    assert [q[3] for q in found] == [CHANGE]
    assert f'<code class="lit">{html.escape(SHARE)}</code>' in page(jstate, QUERY)
    upload(_case([TEXT.index(SHARE), len(SHARE)], doc_sha="b" * 64))  # text not in the inbox: nothing marked
    assert_traced(jstate, sources, QUERY)
    assert traced(jstate, sources, QUERY) == []


def test_series_row_with_several_quotes_is_marked_part_by_part() -> None:
    text = "янв: 100 кг / фев: 120 кг"
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    result = {"documents": [{"doc_id": "D", "doc_sha256": sha}],
              "checks": [{"inputs": [{"doc_id": "D", "source_span": "янв: 100 кг / фев: 120 кг",
                                      "source_at": [[0, 11], [14, 11]]},
                                     {"doc_id": "D", "source_span": "янв: 100 кг", "source_at": [[0, 11], [14, 11]]},
                                     {"doc_id": "D", "source_span": "янв: 100 кг"}]}]}
    out = evidence_view.quotes(result, {sha: text})
    assert out == [{"check": 0, "input": 0, "parts": [{"doc": sha, "at": 0, "len": 11, "text": "янв: 100 кг"},
                                                     {"doc": sha, "at": 14, "len": 11, "text": "фев: 120 кг"}]}]
    assert evidence_view.quotes(result, {}) == []


def test_without_inbox_reader_no_texts(jstate: State) -> None:  # noqa: F811
    """On a build without ag02's reader the screen gets no texts, so quotes stay data strings."""
    if getattr(check, "document_texts", None) is None:
        assert workbench.document_texts(jstate) == {}
