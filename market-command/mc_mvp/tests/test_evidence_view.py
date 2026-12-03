"""EV screen logic (mc_mvp.evidence_view): case whitelist, selection, JSON-safe results, journal replay, case file."""
from __future__ import annotations

import json
import shutil
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from mc_mvp import case_file, evidence_view, journal
from mc_mvp.provenance import sha256_obj

if TYPE_CHECKING:
    from pathlib import Path

CASE = "ev_case_three_companies_v1"
CASE_PATH = f"data/synthetic/{CASE}/case.json"
EXPECTED = {"A": "supported", "B": "contradicted", "C": "insufficient_data"}


def _leaves(obj: object) -> list[object]:
    if isinstance(obj, dict):
        return [x for v in obj.values() for x in _leaves(v)]
    if isinstance(obj, list):
        return [x for v in obj for x in _leaves(v)]
    return [obj]


def test_demo_case_is_whitelisted() -> None:
    files = evidence_view.case_files()
    assert files[0] == evidence_view.CaseFile(CASE, CASE_PATH, "demo")
    assert evidence_view.find_case("nope") is None


def test_select_defaults_and_company_of_claim() -> None:
    sel = evidence_view.select(None, None, None)
    assert (sel.case.name, sel.company, sel.claim) == (CASE, "A", "A-C1")
    sel = evidence_view.select(CASE, None, "C-C2")
    assert (sel.company, sel.claim) == ("C", "C-C2")
    assert evidence_view.request_of(sel) == {"case_path": CASE_PATH, "claim_id": "C-C2"}


@pytest.mark.parametrize(("case", "company", "claim"), [
    ("nope", None, None), ("../../etc", None, None), ("UPPER", None, None),
    (CASE, "Z", None), (CASE, None, "Z-C9"), (CASE, "A", "B-C1"), (CASE, "<script>", None),
])
def test_select_rejects_values_outside_whitelist(case: str, company: str | None, claim: str | None) -> None:
    with pytest.raises(evidence_view.SelectionError):
        evidence_view.select(case, company, claim)


@pytest.mark.parametrize("company", ["A", "B", "C"])
def test_view_company_statuses(company: str) -> None:
    vm = evidence_view.view(evidence_view.select(CASE, company, None))
    assert vm["status"] == "checked"
    assert vm["company_status"]["status"] == EXPECTED[company]
    assert {c["claim_id"] for c in vm["claims"]} == {f"{company}-C1", f"{company}-C2"}
    assert not any(isinstance(x, Decimal) for x in _leaves(vm))
    assert json.loads(json.dumps(vm)) == vm


def test_view_result_equals_run_claim() -> None:
    """Screen, journal replay and case-file rebuild hash the same object."""
    vm = evidence_view.view(evidence_view.select(CASE, "B", "B-C2"))
    again = evidence_view.run_claim(CASE_PATH, "B-C2")
    assert sha256_obj(vm["result"]) == sha256_obj(again)
    assert again["checks"][0]["computed"]["value"] == pytest.approx(0.1128695652)


def test_run_claim_refusals_are_results() -> None:
    assert evidence_view.run_claim(CASE_PATH, None)["status"] == "refused"
    assert evidence_view.run_claim(CASE_PATH, "Z-C9")["refusal_code"] == "unknown_claim"
    assert evidence_view.run_claim("data/nope.json", "A-C1")["refusal_code"] == "unreadable"


def test_journal_record_and_replay_match(tmp_path: Path) -> None:
    request = {"case_path": CASE_PATH, "claim_id": "A-C1"}
    result = evidence_view.run_claim(CASE_PATH, "A-C1")
    rec = journal.record("evidence.check_claim", request, result, tmp_path, "2026-12-02T12:00:00Z")
    assert rec["status"] == "ok", rec
    entries = journal.read_journal(tmp_path / rec["file"])
    assert entries["status"] == "ok"
    entry = entries["entries"][0]
    assert entry == rec["entry"]
    assert entry["input_sha256"]["case"]["path"] == CASE_PATH
    assert journal.replay(entry)["status"] == "match"


def test_journal_refuses_request_without_claim(tmp_path: Path) -> None:
    rec = journal.record("evidence.check_claim", {"case_path": CASE_PATH}, {"status": "refused"}, tmp_path,
                         "2026-12-02T12:00:00Z")
    assert rec["status"] == "refused"
    rec = journal.record("evidence.check_claim", {"case_path": "C:\\case.json", "claim_id": "A-C1"},
                         {"status": "refused"}, tmp_path, "2026-12-02T12:00:00Z")
    assert rec["status"] == "refused"


def test_case_file_step_for_ev() -> None:
    result = evidence_view.run_claim(CASE_PATH, "B-C1")
    html_text, bundle = case_file.build([{"fn": "evidence.check_claim",
                                          "request": {"case_path": CASE_PATH, "claim_id": "B-C1"}, "result": result}])
    assert bundle["schema"] == "mc_mvp.case_file/0.2"
    step = bundle["steps"][0]
    assert step["title"] == "Проверить документы (EV)"
    assert step["status"] == "contradicted"
    labels = {k["label"]: k["value"] for k in step["key_numbers"]}
    assert labels["утверждение"] == "B-C1"
    assert labels["проверка 1: series_change, документ B-D1, код причины"] == "outside_claim"
    assert labels["проверка 1: series_change, документ B-D1, расчёт"] == pytest.approx(-0.08)
    assert labels["расхождение 1: заявлено / по расчёту"] == [pytest.approx(-0.3), pytest.approx(-0.08)]
    assert any(x.startswith("Проверено конкретное числовое утверждение") for x in step["limits"])
    assert "Проверить документы (EV)" in html_text
    assert "s-warn" in html_text


def test_case_file_ev_minimal_and_refused_results() -> None:
    _, bundle = case_file.build([{"fn": "evidence.check_claim", "request": {}, "result": {"status": "refused",
                                                                                         "refusal_reason": "нет"}}])
    assert bundle["steps"][0]["status"] == "refused"


# ---------- F4 block "company explanations" (contract C.9)

def test_explanations_for_the_demo_pair_and_window() -> None:
    doc = evidence_view.explanations("bread_flour1", "2025-10", "2026-10")
    assert doc["schema"] == evidence_view.EXPLANATIONS_SCHEMA
    [case] = [c for c in doc["cases"] if c["name"] == CASE]
    assert {c["company_id"]: c["status"] for c in case["companies"]} == EXPECTED
    assert case["claims_count"] == sum(c["claims_count"] for c in case["companies"]) == 6
    a = case["companies"][0]
    assert [s["statement_id"] for s in a["statements"]] == ["A-S1"]
    assert [c["claim_id"] for c in a["claims"]] == ["A-C1", "A-C2"]
    assert all(not isinstance(x, (Decimal, float)) for x in _leaves(doc))


@pytest.mark.parametrize(("pair", "start", "end"), [("bread_flour1", "2025-11", "2026-10"),
                                                    ("bread_flour1", "2025-10", "2026-09"),
                                                    ("other_pair", "2025-10", "2026-10")])
def test_explanations_need_the_same_pair_and_window(pair: str, start: str, end: str) -> None:
    assert evidence_view.explanations(pair, start, end)["cases"] == []


def test_explanations_skip_refused_and_include_uploaded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Uploaded cases count too; a case refused at load is left out (temporary folder inside the project)."""
    folder = evidence_view.ROOT / "demo" / "ev_cases_test_view_tmp"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        src = json.loads((evidence_view.ROOT / CASE_PATH).read_text(encoding="utf-8"))
        monkeypatch.setattr(evidence_view, "UPLOAD_DIR", folder)
        (folder / "copy_case.json").write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
        broken = dict(src, claims=[dict(src["claims"][0], statement_id="NOPE")])
        (folder / "broken_case.json").write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
        names = [c["name"] for c in evidence_view.explanations("bread_flour1", "2025-10", "2026-10")["cases"]]
        assert names == [CASE, "copy_case"]
    finally:
        shutil.rmtree(folder, ignore_errors=True)
