"""EV demo case 'Three companies' (synthetic): check_case summary, forbidden words (C.8.3), output stability."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from mc_mvp import evidence as ev
from mc_mvp.tests.test_evidence_fixtures import (
    JSON,
    missing_codes,
    reason_codes,
    validate_ev_outputs,  # noqa: F401 - autouse: outputs are schema-checked
    walk_strings,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

CASE_REL = "data/synthetic/ev_case_three_companies_v1/case.json"
CASE_PATH = ev.ROOT / CASE_REL

# C.8.3: stems matched at word start after normalization (lower case, apostrophes unified). RU and UZ.
ALWAYS = [r"\bнаруш", r"\bсговор", r"\bкартел", r"\bвиновн", r"\bзлоупотреб", r"\bмошенн", r"\bобман",
          r"\bнезаконн", r"\bпреступ", r"\bлжив", r"\bложь",
          r"\bqoidabuzar", r"\bqonunbuzar", r"\bhuquqbuzar", r"\btil\s*biriktir", r"\bkartel", r"\baybdor",
          r"\bfiribgar", r"\baldov", r"\baldash", r"\byolg'on", r"\bnoqonuniy", r"\bjinoy"]
WHEN_INSUFFICIENT = [r"\bпротивореч", r"\bрасходит", r"\bне\s+подтвержд", r"\bложн", r"\bопроверг",
                     r"\bzid\b", r"\bmos\s+kelmay", r"\btasdiqlanmad"]


def _norm(s: str) -> str:
    s = s.lower()
    for ch in "ʻʼ‘’`":
        s = s.replace(ch, "'")
    return s


def forbidden_hits(obj: object, patterns: list[str]) -> list[str]:
    hits = []
    for s in walk_strings(obj):
        n = _norm(s)
        hits += [f"{p} in '{s[:80]}'" for p in patterns if re.search(p, n)]
    return hits


@pytest.fixture(scope="module")
def summary() -> JSON:
    out = ev.check_case(CASE_PATH)
    assert out["status"] == "checked", out
    return out


def by_claim(summary: JSON) -> dict[str, JSON]:
    return {r["claim_id"]: r for r in summary["results"]}


def test_demo_case_is_synthetic() -> None:
    loaded = ev.load_case(CASE_PATH)
    assert loaded["status"] == "loaded", loaded
    c = loaded["case"]
    assert c["synthetic"] is True
    assert c["synthetic_note_ru"].startswith("SYNTHETIC")
    assert all(x["synthetic"] for x in c["companies"])
    assert all(d["synthetic"] for d in c["documents"])
    assert loaded["case_path"] == CASE_REL


def test_demo_company_statuses(summary: JSON) -> None:
    """Owner's expectation: A supported, B contradicted, C insufficient_data."""
    assert {c["company_id"]: c["status"] for c in summary["companies"]} == {
        "A": "supported", "B": "contradicted", "C": "insufficient_data"}
    assert summary["counts"] == {"supported": 3, "partially_supported": 0, "contradicted": 1, "insufficient_data": 2}
    assert summary["company_rule"] == ev.COMPANY_RULE


def test_demo_claim_details(summary: JSON) -> None:
    r = by_claim(summary)
    assert {k: v["status"] for k, v in r.items()} == {
        "A-C1": "supported", "A-C2": "supported", "B-C1": "contradicted", "B-C2": "supported",
        "C-C1": "insufficient_data", "C-C2": "insufficient_data"}
    a1 = r["A-C1"]["checks"]
    assert [c["doc"]["doc_id"] for c in a1] == ["A-D3"]
    assert a1[0]["computed"]["value"] == Decimal("0.1")
    assert {d["doc_id"]: d["not_used_reason"] for d in r["A-C1"]["documents"]} == {
        "A-D1": "cost_share_in_price_missing", "A-D3": None}
    assert r["A-C2"]["checks"][0]["computed"]["value"] == Decimal("0.125")
    assert r["B-C1"]["contradictions"] == [{"requirement_index": 0, "claim_field": "metric.value",
                                            "stated": Decimal("-0.3"), "computed": Decimal("-0.08"),
                                            "docs": ["B-D1"], "source": "document"}]
    assert r["B-C2"]["checks"][0]["computed"]["value"] == Decimal("0.1128695652")
    assert reason_codes(r["C-C1"]) == ["period_mismatch"]
    assert reason_codes(r["C-C2"]) == ["geography_mismatch"]
    assert missing_codes(r["C-C2"]) == ["geography_mismatch"]


def test_demo_contracts_not_defective(summary: JSON) -> None:
    """C.12.2: contracts B-D3 and C-D2 were signed before their validity period; not a defect."""
    assert summary["defective_documents"] == []


def test_invariants(summary: JSON) -> None:
    for r in summary["results"]:
        assert (r["status"] == "contradicted") == bool(r["contradictions"])
        if r["status"] in ("partially_supported", "insufficient_data"):
            assert r["missing"]
        assert all(m["reason_code"] for m in r["missing"])
        for ch in r["checks"]:
            assert (ch["passed"] is None) == (ch["null_reason"] is not None)
            assert ch["reason_code"]
            assert ch["reason_ru"]
            assert ch["reason_uz"]


def test_no_forbidden_words(summary: JSON) -> None:
    assert forbidden_hits(summary, ALWAYS) == []
    for r in summary["results"]:
        if r["status"] == "insufficient_data":
            assert forbidden_hits(r, ALWAYS + WHEN_INSUFFICIENT) == [], r["claim_id"]


def test_company_text_not_copied(summary: JSON) -> None:
    case = ev.load_case(CASE_PATH)["case"]
    texts = [s["text_ru"] for s in case["statements"]] + [c["text_ru"] for c in case["claims"]]
    out = set(walk_strings(summary))
    assert not any(t in out for t in texts)


def test_check_claim_matches_case_result(summary: JSON) -> None:
    single = ev.check_claim(CASE_PATH, "B-C2")
    assert single["provenance"]["params"] == {"claim_id": "B-C2"}
    assert ev.dumps(single) == ev.dumps(by_claim(summary)["B-C2"])


def test_provenance(summary: JSON) -> None:
    p = summary["provenance"]
    assert p["inputs"]["case"]["path"] == CASE_REL
    assert p["ev_version"] == "ev-0.2"
    assert p["rules_version"] == "ev-rules/0.2"
    assert p["case_sha256"] == ev.sha256_canonical(ev.load_case(CASE_PATH)["case"])
    assert set(p["docs_sha256"]) == {"A-D1", "A-D2", "A-D3", "B-D1", "B-D2", "B-D3", "C-D1", "C-D2"}


def test_repeat_run_byte_identical_and_crlf(summary: JSON, tmp_path: Path) -> None:
    assert ev.dumps(ev.check_case(CASE_PATH)) == ev.dumps(summary)
    crlf = tmp_path / "case_crlf.json"
    crlf.write_bytes(CASE_PATH.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    other = ev.check_case(crlf)
    assert other["provenance"]["case_sha256"] == summary["provenance"]["case_sha256"]
    assert [r["status"] for r in other["results"]] == [r["status"] for r in summary["results"]]


def _leaves(obj: object) -> Iterator[object]:
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _leaves(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _leaves(v)
    else:
        yield obj


def test_output_is_valid_json_without_float(summary: JSON) -> None:
    back = json.loads(ev.dumps(summary), parse_float=Decimal)
    assert back["companies"][0]["status"] == "supported"
    assert not any(isinstance(v, float) for v in _leaves(back))


def test_observation_price_notices() -> None:
    case = ev.load_case(CASE_PATH)["case"]
    for cid, before, after, day in (("A", 5800, 6380, "2026-10-01"), ("B", 6250, 6850, "2026-10-06")):
        case["documents"].append({"doc_id": f"{cid}-N1", "company_id": cid, "kind": "price_notice", "date": day,
                                  "synthetic": True, "issuer": {"type": "self", "name": cid},
                                  "geography": {"level": "company", "name": cid}, "integrity": [],
                                  "price_before": before, "price_after": after, "price_unit": "UZS/kg",
                                  "effective_date": day})
    out = ev.check_case(case)
    obs = out["observations"]
    assert len(obs) == 1
    assert obs[0]["code"] == "observation"
    assert [r["change"] for r in obs[0]["rows"]] == [Decimal("0.1"), Decimal("0.096")]
    assert [s["code"] for s in out["scope_notes"]] == ["base", "observation"]
    assert forbidden_hits(out, ALWAYS) == []


def test_refused_case_summary() -> None:
    out = ev.check_case({"schema": "x"})
    assert out["status"] == "refused"
    assert out["refusal_code"] == "schema"
