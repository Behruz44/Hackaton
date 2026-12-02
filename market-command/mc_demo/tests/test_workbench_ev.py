"""EV screen "check documents" in the workbench: companies A, B and C through the interface, traced numbers,
menu position, journal, case file and whitelist."""
from __future__ import annotations

import html
import json
import re
import shutil
from urllib.parse import quote

import pytest

from mc_demo import check
from mc_demo.serve import respond
from mc_demo.views import State
from mc_demo.workbench import FNS, FUNCTION
from mc_mvp import evidence_view
from mc_mvp.provenance import sha256_obj

CASE = "ev_case_three_companies_v1"
EXPECTED = {"A": "supported", "B": "contradicted", "C": "insufficient_data"}
LABEL_RU = {"supported": "Подтверждается приложенными документами",
            "contradicted": "Число расходится с приложенными документами",
            "insufficient_data": "Недостаточно данных для проверки"}


@pytest.fixture(scope="module")
def jstate(tmp_path_factory: pytest.TempPathFactory) -> State:
    """Server state with a journal in a temporary directory (outside the repository)."""
    return State(journal_path=tmp_path_factory.mktemp("journal") / "runs.jsonl")


@pytest.fixture(scope="module")
def sources(jstate: State) -> check.Sources:
    return check.Sources(jstate)


def target(query: dict[str, str]) -> str:
    return "/view/workbench?" + "&".join(f"{k}={quote(v)}" for k, v in query.items())


def page(state: State, query: dict[str, str]) -> str:
    code, _, body, _ = respond(state, target(query))
    assert code == 200, (query, body[:300])
    return body.replace("<wbr>", "")


def assert_traced(state: State, sources: check.Sources, query: dict[str, str]) -> str:
    """The page renders, every number has a source that resolves to the shown value, no external addresses."""
    body = page(state, query)
    r = check.check_fragment(body, check.bundles_for(state, "workbench", query),
                             check.sources_for(state, "workbench", query, sources))
    assert r["problems"] == [], (query, r["problems"][:5])
    assert check.external_addresses(body) == []
    return body


def ev_query(company: str, claim: str | None = None, lang: str = "ru") -> dict[str, str]:
    q = {"w.fn": "ev", "w.e.case": CASE, "w.e.co": company, "lang": lang}
    if claim:
        q["w.e.claim"] = claim
    return q


# ---------- companies A, B, C through the interface

@pytest.mark.parametrize("company", ["A", "B", "C"])
@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_companies_a_b_c_pass_through_the_interface(jstate: State, sources: check.Sources, company: str,
                                                    lang: str) -> None:
    case = evidence_view.find_case(CASE)
    assert case is not None
    comp = next(c for c in evidence_view.companies(evidence_view.load(case)) if c["company_id"] == company)
    for claim in comp["claims"]:
        body = assert_traced(jstate, sources, ev_query(company, claim, lang))
        assert f"<code>{claim}</code>" in body
        vm = evidence_view.view(evidence_view.select(CASE, company, claim))
        assert vm["company_status"]["status"] == EXPECTED[company]
        label = vm["company_status"]["status_label_" + lang]
        assert html.escape(label) in body
        if lang == "ru":
            assert LABEL_RU[EXPECTED[company]] in body


def test_company_hero_and_claim_details(jstate: State) -> None:
    body = page(jstate, ev_query("B", "B-C1"))
    assert 'class="hero alarm small"' in body                       # company B: contradicted
    assert "outside_claim" in body
    assert "B-D1" in body
    assert 'data-src="json:wbev:result.checks.0.computed.value"' in body
    assert 'data-src="json:wbev:result.checks.0.inputs.0.qty"' in body   # origin table: every series row
    body = page(jstate, ev_query("C", "C-C2"))
    assert "geography_mismatch" in body
    assert 'class="hero refusal small"' in body
    body = page(jstate, ev_query("A", "A-C1"))
    assert "cost_share_in_price_missing" in body                     # A-D1 not used, reason shown
    assert "A-D3" in body
    assert "unit_cost_at_period_start" in body


def test_default_page_picks_first_case_company_and_claim(jstate: State, sources: check.Sources) -> None:
    body = assert_traced(jstate, sources, {"w.fn": "ev"})
    assert "<code>A-C1</code>" in body


# ---------- menu

def test_menu_item_between_claim_check_and_case() -> None:
    assert FNS.index("claim") < FNS.index("ev") < FNS.index("case")
    assert FNS.index("ev") == FNS.index("claim") + 1
    assert FUNCTION["ev"] == "EV"


def test_side_menu_has_ev_between_claim_check_and_case(jstate: State) -> None:
    """Design shell: «Проверить документы» is between «Проверить утверждение» and «Дело», current on its page."""
    code, _, body, _ = respond(jstate, "/?screen=workbench&w.fn=ev")
    assert code == 200
    menu = re.search(r'<nav class="menu".*?</nav>', body, re.DOTALL)
    assert menu is not None
    items = re.findall(r'<a class="mi" href="([^"]+)"( aria-current="page")?>.*?<span>(.*?)</span></a>', menu.group(0))
    titles = [x[2] for x in items]
    i = titles.index("Проверить документы")
    assert titles[i - 1:i + 2] == ["Проверить утверждение", "Проверить документы", "Дело"]
    assert items[i][1]
    assert "w.fn=ev" in html.unescape(items[i][0])


# ---------- journal and case file

def test_page_load_is_journaled_with_contract_request(jstate: State) -> None:
    before = jstate.journal.count()
    page(jstate, ev_query("B", "B-C2"))
    assert jstate.journal.count() == before + 1
    entry = jstate.journal.tail(1)[-1]
    assert entry["function"] == "EV"
    assert entry["params"] == {"case_path": f"data/synthetic/{CASE}/case.json", "claim_id": "B-C2"}
    result = evidence_view.run_claim(entry["params"]["case_path"], "B-C2")
    assert entry["result_sha256"] == sha256_obj(result)


def test_add_to_case_and_export(jstate: State) -> None:
    body = page(jstate, ev_query("B", "B-C1"))
    found = re.findall(r'<a class="go" data-go="case-add"[^>]* href="([^"]+)"', body)
    assert found, "case-add link"
    add = html.unescape(found[0]).replace("/?screen=workbench&", "/view/workbench?")
    code, _, _, _ = respond(jstate, add)
    assert code == 200
    code, _, raw, _ = respond(jstate, "/case.json")
    assert code == 200
    bundle = json.loads(raw)
    steps = [s for s in bundle["steps"] if s["fn"] == "evidence.check_claim"]
    assert steps, bundle.get("status")
    step = steps[-1]
    assert step["status"] == "contradicted"
    assert step["request"] == {"case_path": f"data/synthetic/{CASE}/case.json", "claim_id": "B-C1"}
    labels = {k["label"]: k["value"] for k in step["key_numbers"]}
    assert labels["утверждение"] == "B-C1"
    assert labels["статус"] == "contradicted"
    assert any(lim.startswith("Проверено конкретное числовое утверждение") for lim in step["limits"])
    code, _, page_html, _ = respond(jstate, "/case.html")
    assert code == 200
    assert "Проверка документов (EV)" in page_html


# ---------- whitelist and uploaded cases

@pytest.mark.parametrize("bad", [{"w.e.case": "nope"}, {"w.e.case": "../../etc"}, {"w.e.co": "Z"},
                                 {"w.e.claim": "Z-C9"}, {"w.e.co": "A", "w.e.claim": "B-C1"},
                                 {"w.e.co": "<script>"}])
def test_values_outside_whitelist_rejected(jstate: State, bad: dict[str, str]) -> None:
    code, _, _, _ = respond(jstate, target({"w.fn": "ev", **bad}))
    assert code == 400


def test_uploaded_case_listed_and_broken_file_refused(jstate: State, sources: check.Sources,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Uploads must live under the repository root (relative case_path); the folder is removed afterwards."""
    folder = evidence_view.ROOT / "demo" / "ev_cases_test_tmp"
    assert not folder.exists()
    folder.mkdir()
    try:
        shutil.copy(evidence_view.ROOT / "data" / "synthetic" / CASE / "case.json", folder / "my_case.json")
        (folder / "broken.json").write_text('{"schema": "x"}', encoding="utf-8")
        monkeypatch.setattr(evidence_view, "UPLOAD_DIR", folder)
        body = page(jstate, {"w.fn": "ev"})
        assert "my_case" in body
        assert "broken" in body
        assert "загружен" in body
        assert_traced(jstate, sources, {"w.fn": "ev", "w.e.case": "my_case", "w.e.co": "B", "w.e.claim": "B-C1"})
        body = assert_traced(jstate, sources, {"w.fn": "ev", "w.e.case": "broken"})
        assert 'class="hero refusal small"' in body
        code, _, _, _ = respond(jstate, target({"w.fn": "ev", "w.e.case": "broken", "w.e.co": "A"}))
        assert code == 400
    finally:
        shutil.rmtree(folder)
