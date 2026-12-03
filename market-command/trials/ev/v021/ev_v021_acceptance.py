"""ag04: independent EV acceptance against contract v0.2.1 (docs/ev/EV_CONTRACT_v0.2.1.md) and CASE_PACK.

The tests were written before the EV code and only from the contract: mc_mvp/evidence.py was not opened. Until the
module exists, every test except test_ref_* (self-check of the reference arithmetic) fails on import, by design.

Machine codes are checked against the ag01 result schema mc_mvp/schemas/evidence_result.schema.json (ag01/ev
0cfcc26): every check, missing item, document, refusal and note code in an output must be a code of that schema,
and every expected outcome is asserted on its code (checks[].reason_code, status_reasons, defects, refusal_code,
notes[].code). Russian texts are asserted only where they are user-interface text, as in the product.

The file name does not start with test_, so the common pytest run and scripts/ci.py do not collect it. Run it by
path from market-command/:

    <python venv> -m pytest -q -p no:cacheprovider --basetemp=<WS>/.tmp/pytest trials/ev/v021/ev_v021_acceptance.py

Input: only trials/ev/v021/cases/*.json (generator build_cases.py, check with --check); the tests create no
temporary files. Calls are the contract functions of §C.2: load_case(path), check_claim(case, claim_id),
check_case(case).
"""
# ruff: noqa: INP001 - a test module run by path, not part of a package
from __future__ import annotations

import functools
import importlib
import importlib.util
import io
import json
import re
import sys
import tokenize
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import ModuleType

D = Decimal
Json = dict[str, Any]

ROOT = Path(__file__).resolve().parents[3]          # market-command/
CASES = "trials/ev/v021/cases"
RESULT_SCHEMA = ROOT / "mc_mvp" / "schemas" / "evidence_result.schema.json"
STATUSES = {"supported", "partially_supported", "contradicted", "insufficient_data"}
EPS = D("0.000001")


# ---------------------------------------------------------------- infrastructure

@pytest.fixture(autouse=True)
def _cwd(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)            # case paths are relative to the project root (§C.6.3, log §B.9)
    if str(ROOT) not in sys.path:
        monkeypatch.syspath_prepend(str(ROOT))


@pytest.fixture(scope="module")
def ev() -> ModuleType:
    """The EV module under test."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module("mc_mvp.evidence")


@functools.lru_cache(maxsize=1)
def schema_codes() -> dict[str, frozenset[str]]:
    """Code lists of the ag01 result schema: {definition name: codes}."""
    if not RESULT_SCHEMA.exists():
        pytest.fail(f"no result schema {RESULT_SCHEMA.relative_to(ROOT)} (ag01/ev 0cfcc26 or later is required)")
    defs = json.loads(RESULT_SCHEMA.read_text(encoding="utf-8"))["$defs"]
    out: dict[str, frozenset[str]] = {}
    for name in ("reason_code", "null_reason", "not_used_reason", "status_reason", "note_code", "defect_code",
                 "refusal_code"):
        d = defs[name]
        out[name] = frozenset(d["enum"] if "enum" in d else [x["const"] for x in d["oneOf"]])
    return out


def case_path(name: str) -> str:
    """Path of a case file relative to the project root."""
    return f"{CASES}/{name}.json"


def load(ev: ModuleType, name: str) -> Json:
    """Load a case; a refusal fails the test."""
    case: Json = ev.load_case(case_path(name))
    if isinstance(case, dict) and case.get("status") == "refused":
        pytest.fail(f"case {name} refused on load: {case.get('refusal_code')!r} {case.get('refusal_reason')!r}")
    return case


def claim(ev: ModuleType, name: str, claim_id: str) -> Json:
    """check_claim on a case file, with the invariants checked."""
    res: Json = ev.check_claim(load(ev, name), claim_id)
    invariants(res)
    return res


def num(x: object) -> Decimal:
    """Decimal of a number or of a {value: ...} object."""
    if isinstance(x, dict):
        x = x.get("value")
    return D(str(x))


def null_codes(res: Json) -> list[str]:
    """reason_code of every undecided check (passed is null); invariants() ties it to null_reason."""
    return [ch["reason_code"] for ch in res["checks"] if ch.get("passed") is None]


def note_codes(res: Json) -> list[str]:
    """Codes of the notes of a result."""
    return [n["code"] for n in res["notes"]]


def computed(res: Json, requirement_index: int = 0) -> Decimal:
    """Computed value of the first decided check of one requirement."""
    for ch in res["checks"]:
        if ch.get("requirement_index") == requirement_index and ch.get("computed") is not None:
            return num(ch["computed"])
    pytest.fail(f"no computed for entry {requirement_index}: {res['checks']!r}")


def doc_entry(res: Json, doc_id: str) -> Json:
    """Entry of one document in the documents block."""
    for d in res["documents"]:
        if d["doc_id"] == doc_id:
            return dict(d)
    pytest.fail(f"document {doc_id} is not in the documents block: {[d['doc_id'] for d in res['documents']]}")


def defects_in_case(summary: Json) -> dict[str, list[str]]:
    """Defects of every defective document of a case summary."""
    return {d["doc_id"]: list(d["defects"]) for d in summary.get("defective_documents", [])}


def texts(obj: object) -> Iterator[str]:
    """All strings of an output, recursively (values and keys)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from texts(k)
            yield from texts(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from texts(v)


def dump(obj: object) -> str:
    """JSON text of an output, for substring checks."""
    return json.dumps(obj, ensure_ascii=False, default=str)


def invariants(res: Json) -> None:
    """Invariants of every claim result (§C.6.1 and the result schema codes).

    contradicted <=> contradictions != []; partially_supported, insufficient_data => missing != []. Each check has
    reason_code (= null_reason when passed is null, within_claim / outside_claim otherwise); every code is a code of
    the result schema.
    """
    codes = schema_codes()
    cid = res["claim_id"]
    assert res["status"] in STATUSES, res["status"]
    assert (res["status"] == "contradicted") == bool(res["contradictions"]), (res["status"], res["contradictions"])
    if res["status"] in ("partially_supported", "insufficient_data"):
        assert res["missing"], f"{cid}: {res['status']} without missing"
    for ch in res["checks"]:
        assert ch["passed"] in (True, False, None)
        if ch["passed"] is None:
            assert ch.get("null_reason"), f"{cid}: passed null without null_reason"
            assert ch["null_reason"] in codes["null_reason"], (cid, ch["null_reason"])
            assert ch["reason_code"] == ch["null_reason"], (cid, ch["reason_code"], ch["null_reason"])
        else:
            assert ch["reason_code"] == ("within_claim" if ch["passed"] else "outside_claim"), (cid, ch)
    for m in res["missing"]:
        assert m["reason_code"] in codes["reason_code"], (cid, m)
    for r in res["status_reasons"]:
        assert r in codes["status_reason"], (cid, r)
    for n in res["notes"]:
        assert n["code"] in codes["note_code"], (cid, n)
    for d in res["documents"]:
        assert set(d["defects"]) <= codes["defect_code"], (cid, d["doc_id"], d["defects"])
        assert d["not_used_reason"] is None or d["not_used_reason"] in codes["not_used_reason"], (cid, d)


# ---------------------------------------------------------------- banned words (§C.8.3 + task: "guilt")
# Regular expressions over Russian and Uzbek user-interface text, so they stay in those languages.

ALWAYS = [r"\bнаруш", r"\bсговор", r"\bкартел", r"\bвиновн", r"\bвин(а|ы|е|у|ой)\b", r"\bзлоупотреб", r"\bмошенн",
          r"\bобман", r"\bнезаконн", r"\bпреступ", r"\bлжив", r"\bложь",
          r"\bqoidabuzar", r"\bqonunbuzar", r"\bhuquqbuzar", r"\btil\s*biriktir", r"\bkartel", r"\baybdor",
          r"\bfiribgar", r"\baldov", r"\baldash", r"\byolg'on", r"\bnoqonuniy", r"\bjinoy"]
IF_INSUFFICIENT = [r"\bпротивореч", r"\bрасходит", r"\bне\s+подтвержд", r"\bложн", r"\bопроверг",
                   r"\bzid\b", r"\bmos\s+kelmay", r"\btasdiqlanmad"]


def norm(s: str) -> str:
    """Lower case with every apostrophe form replaced by '."""
    s = s.lower()
    for q in "ʻʼ‘’`":
        s = s.replace(q, "'")
    return s


def banned_hits(obj: object, patterns: list[str]) -> list[tuple[str, str]]:
    """(pattern, text) for every banned pattern found in the strings of an output."""
    hits: list[tuple[str, str]] = []
    for s in texts(obj):
        n = norm(s)
        hits += [(p, s) for p in patterns if re.search(p, n)]
    return hits


# ================================================================ 0. self-check of the references (no EV module)

def test_ref_arithmetic_case_pack() -> None:
    """CASE_PACK references recomputed in Decimal; a failure here is an error in the tests, not in EV."""
    share = [D("0.648"), D("0.12"), D("0.14"), D("0.052"), D("0.04")]
    change = [D("0.125"), D("0.2"), D("0.06"), D("0.05"), D(0)]
    assert sum(share) == 1
    b = sum(s * c for s, c in zip(share, change, strict=True))
    assert b == D("0.116")
    s_cost = D(5000) / D(5800)
    assert abs(s_cost * b - D("0.1")) < EPS
    assert s_cost * b >= D("0.095")
    assert abs(s_cost * D("0.648") * D("0.125") - D("0.0698275862")) < EPS            # T08 "flour alone"
    assert D(5400) / D(4800) - 1 == D("0.125")                                          # A-C2
    assert D(368) / D(400) - 1 == D("-0.08")                                            # B-C1
    w = (368 * D(5060) + 32 * D(5800)) / 400
    assert w == D("5119.2")
    assert abs(w / 4600 - 1 - D("0.1128695652")) < EPS                                  # B-C2, T24 weighted
    assert abs((D(5060) + D(5800)) / 2 / 4600 - 1 - D("0.1804347826")) < EPS           # unweighted: forbidden
    assert abs(D(260) / D(390) - 1 - D("-0.3333333333")) < EPS                         # T20


def test_ref_float_trap_is_real() -> None:
    """§C.12.3 item 4: the float trap is real.

    The contract example 0.1 + 0.2 + 0.7 gives exactly 1.0 in Python (no trap), so case float_trap uses shares
    0.34 + 0.56 + 0.10: sequential float addition gives more than 1.
    """
    acc = 0.0
    for v in (0.1, 0.2, 0.7):
        acc += v
    assert acc == 1.0                                    # the contract example catches nothing: finding, README
    acc = 0.0
    for v in (0.34, 0.56, 0.10):
        acc += v
    assert acc > 1.0
    assert D("0.34") + D("0.56") + D("0.10") == 1


def test_ref_cases_reproducible() -> None:
    """Files cases/*.json equal the generator output (they can be rebuilt and checked)."""
    # Loaded from its file path: no sys.path change and no import statement (scripts/check_isolation.py).
    spec = importlib.util.spec_from_file_location("ag04_build_cases", Path(__file__).with_name("build_cases.py"))
    assert spec is not None
    assert spec.loader is not None
    build_cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_cases)
    for name, text in build_cases.build().items():
        assert (ROOT / CASES / f"{name}.json").read_bytes() == text.encode("utf-8"), name


# ---------------------------------------------------------------- codes expected by this file exist in the schema

EXPECTED_CODES = {
    "null_reason": {"period_mismatch", "geography_mismatch", "cost_share_in_price_missing", "document_defective",
                    "contract_terms_only", "quantity_missing", "share_basis_not_unit_cost", "wrong_company",
                    "no_document", "no_linked_document"},
    "status_reason": {"issuer_self_only", "independent_confirmation_after_statement"},
    "note_code": {"self_documents_only_contradicted", "independent_confirmation_after_statement"},
    "defect_code": {"share_sum_exceeds_one", "dated_after_check", "dated_before_period_end", "sum_mismatch",
                    "incomplete", "duplicate_row", "unit_mismatch"},
    "refusal_code": {"L8", "schema"},
}


@pytest.mark.parametrize("kind", sorted(EXPECTED_CODES))
def test_expected_codes_are_schema_codes(kind: str) -> None:
    """Every code this file asserts is a code of the ag01 result schema (a typo here would hide a failure)."""
    assert EXPECTED_CODES[kind] <= schema_codes()[kind], EXPECTED_CODES[kind] - schema_codes()[kind]


# ================================================================ 1. acceptance A / B / C (CASE_PACK §2-§5)

def test_A_supported(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """Company A: both claims supported (CASE_PACK §2)."""
    a1 = claim(ev, "base", "A-C1")
    assert a1["status"] == "supported", a1
    assert a1["status_reasons"] == []
    assert abs(computed(a1) - D("0.1")) < EPS            # s_cost 5000/5800 * 0.116 = 0.1 (§C.11.1)
    d3 = doc_entry(a1, "A-D3")
    assert d3["integrity"] == "ok"
    assert d3["defects"] == []
    assert d3["used"] is True
    assert d3["issued_after_statement"] is False
    a2 = claim(ev, "base", "A-C2")
    assert a2["status"] == "supported", a2
    assert abs(computed(a2) - D("0.125")) < EPS
    assert doc_entry(a2, "A-D2")["issuer"]["type"] == "counterparty"


def test_B_contradicted(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """Company B: the supply claim contradicted by its own log, the flour claim supported (§3)."""
    b1 = claim(ev, "base", "B-C1")
    assert b1["status"] == "contradicted", b1
    assert abs(computed(b1) - D("-0.08")) < EPS
    assert [ch["reason_code"] for ch in b1["checks"]] == ["outside_claim"]
    c = b1["contradictions"][0]
    assert c["claim_field"] == "metric.value"
    assert "B-D1" in c["docs"]
    assert num(c["stated"]) == D("-0.30")
    assert abs(num(c["computed"]) - D("-0.08")) < EPS
    assert "self_documents_only_contradicted" in note_codes(b1), b1["notes"]
    assert any("только по документам самой компании" in n for n in b1["notes_ru"]), b1["notes_ru"]
    b2 = claim(ev, "base", "B-C2")
    assert b2["status"] == "supported", b2
    assert abs(computed(b2) - D("0.1128695652")) < EPS


def test_C_insufficient(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """Company C: both claims insufficient_data, no false refuted from F5 (§4)."""
    c1 = claim(ev, "base", "C-C1")
    assert c1["status"] == "insufficient_data", c1
    assert null_codes(c1) == ["period_mismatch"]          # C-D1 for 2026-01..2026-10 does not cover 2025-10
    c2 = claim(ev, "base", "C-C2")
    assert c2["status"] == "insufficient_data", c2
    assert "geography_mismatch" in null_codes(c2)         # city "N" against the national series (§C.11.2)
    for ch in c2["checks"]:                               # F5 is not called on the national series: no false "refuted"
        f5 = ch.get("f5") or {}
        assert (f5.get("verdict") or {}).get("status") != "refuted"


def test_case_summary(ev: ModuleType) -> None:
    """Case summary of the demonstration case and the price synchronicity observation (§5)."""
    s = ev.check_case(load(ev, "base"))
    assert s["counts"] == {"supported": 3, "partially_supported": 0, "contradicted": 1, "insufficient_data": 2}
    assert {r["claim_id"]: r["status"] for r in s["results"]} == {
        "A-C1": "supported", "A-C2": "supported", "B-C1": "contradicted", "B-C2": "supported",
        "C-C1": "insufficient_data", "C-C2": "insufficient_data"}
    assert defects_in_case(s) == {}                       # CASE_PACK §5: no defective documents
    obs = s.get("observations", [])
    assert any(o.get("code") == "observation" and "не доказательство координации" in o.get("text_ru", "")
               for o in obs), obs                         # N03, §C.7.2 (interface text is Russian)


# ================================================================ 2. edge cases

def test_share_one_from_total_row_is_insufficient(ev: ModuleType) -> None:
    """§C.11.1 items 3-4: share 1.0 from the "total" row, no document with unit cost and unit price."""
    r = claim(ev, "share_total_one", "A-C1")
    assert r["status"] == "insufficient_data", r          # with s_cost = 1 it would be 0.116 >= 0.095: false supported
    assert "cost_share_in_price_missing" in null_codes(r)


def test_share_one_no_price_document(ev: ModuleType) -> None:
    """§C.11.1 item 3: a cost breakdown without the unit price -> s_cost is not substituted."""
    r = claim(ev, "no_price_doc", "A-C1")
    assert r["status"] == "insufficient_data", r
    assert null_codes(r) == ["cost_share_in_price_missing"]


def test_decimal_share_sum_exactly_one_A(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """§C.12.3 item 4: A shares 0.648 + 0.12 + 0.14 + 0.052 + 0.04 = 1 exactly, no defect."""
    s = ev.check_case(load(ev, "base"))
    d = defects_in_case(s)
    assert "A-D1" not in d, d
    assert "A-D3" not in d, d


def test_decimal_share_sum_float_trap(ev: ModuleType) -> None:
    """Shares 0.34 + 0.56 + 0.10 = 1 exactly.

    Sequential float addition gives 1.0000000000000002 and a false share_sum_exceeds_one.
    """
    r = claim(ev, "float_trap", "A-C1")
    d3 = doc_entry(r, "A-D3")
    assert "share_sum_exceeds_one" not in d3["defects"], d3
    assert d3["integrity"] == "ok", d3
    assert r["status"] == "supported", r
    assert abs(computed(r) - D(5000) / D(5800) * D("0.124")) < EPS


def test_decimal_share_sum_over_one_is_defect(ev: ModuleType) -> None:
    """Control: 1.001 > 1 is a defect, no tolerance (§C.4.1, §C.12.3 item 2)."""
    r = claim(ev, "share_sum_over", "A-C1")
    assert "share_sum_exceeds_one" in doc_entry(r, "A-D3")["defects"]
    assert r["status"] == "insufficient_data"
    assert null_codes(r) == ["document_defective"]


def test_no_float_in_module() -> None:
    """§C.12.3 item 1: float is forbidden in the EV module (the name float in code, comments and strings excluded)."""
    src = (ROOT / "mc_mvp" / "evidence.py").read_text(encoding="utf-8")
    names = [t for t in tokenize.generate_tokens(io.StringIO(src).readline)
             if t.type == tokenize.NAME and t.string == "float"]
    assert not names, [f"evidence.py:{t.start[0]}" for t in names]


def test_document_after_check_date(ev: ModuleType) -> None:
    """§C.4.1 dated_after_check: invoices dated 2026-11-30 with check date 2026-11-25."""
    r = claim(ev, "after_check", "A-C2")
    d2 = doc_entry(r, "A-D2")
    assert "dated_after_check" in d2["defects"], d2
    assert r["status"] == "insufficient_data"
    assert null_codes(r) == ["document_defective"]


def test_independent_confirmation_after_statement(ev: ModuleType) -> None:
    """§C.12.1 item 3: the independent document is only after the statement.

    All checks true -> partially_supported with a note.
    """
    r = claim(ev, "indep_after_statement", "A-C2")
    assert r["status"] == "partially_supported", r
    assert "independent_confirmation_after_statement" in r["status_reasons"]
    assert "independent_confirmation_after_statement" in note_codes(r), r["notes"]
    assert any("подтверждение выпущено после заявления" in n.lower() for n in r["notes_ru"]), r["notes_ru"]
    assert doc_entry(r, "A-D2")["issued_after_statement"] is True


def test_independent_before_statement_supported(ev: ModuleType) -> None:
    """§C.12.1 item 5: an independent document before the statement -> supported is possible.

    Base case: A-D2 of 06.11, statement 12.11.
    """
    r = claim(ev, "base", "A-C2")
    assert r["status"] == "supported"
    assert doc_entry(r, "A-D2")["issued_after_statement"] is False


def test_independent_after_statement_false_is_contradicted(ev: ModuleType) -> None:
    """§C.12.1 item 4: false on a document issued after the statement -> contradicted."""
    r = claim(ev, "indep_after_statement_false", "A-C2")
    assert r["status"] == "contradicted", r
    assert "outside_claim" in [ch["reason_code"] for ch in r["checks"]]


def test_contract_future_period_not_defect(ev: ModuleType) -> None:
    """§C.12.2 item 1: contracts B-D3 (signed 2025-01-12, valid to 2026-12) and C-D2 are not defective."""
    d = defects_in_case(ev.check_case(load(ev, "base")))
    assert "B-D3" not in d, d
    assert "C-D2" not in d, d


def test_contract_confirms_terms_not_delivery(ev: ModuleType) -> None:
    """§C.12.2 items 1-2: a contract signed before the period end is not a defect; it does not confirm delivery."""
    r = claim(ev, "contract", "B-C3")
    d4 = doc_entry(r, "B-D4")
    assert "dated_before_period_end" not in d4["defects"], d4
    assert d4["integrity"] == "ok", d4
    assert null_codes(r) == ["contract_terms_only"]
    assert r["status"] == "insufficient_data", r


def test_document_geography_mismatch(ev: ModuleType) -> None:
    """§C.11.2 item 5: a document of another geography -> null geography_mismatch, not above insufficient_data."""
    r = claim(ev, "geo_doc", "A-C2")
    assert "geography_mismatch" in null_codes(r)
    assert r["status"] == "insufficient_data", r


def test_unit_mismatch_line_vs_total(ev: ModuleType) -> None:
    """§C.4.1 unit_mismatch: a line of the A-D3 price block is in USD/kg, the declared total in UZS/kg.

    Director decision: units are ISO 4217 codes, different units -> unit_mismatch.
    """
    r = claim(ev, "unit_mismatch_money", "A-C1")
    d3 = doc_entry(r, "A-D3")
    assert "unit_mismatch" in d3["defects"], d3
    assert d3["integrity"] == "defective", d3
    assert r["status"] == "insufficient_data"
    assert null_codes(r) == ["document_defective"]


UNWEIGHTED_MARKS = ["5430", "0.1804", "0,1804", "18,04", "18.04", "0.18043", "0,18043"]


def test_weighted_average_18_vs_11_3(ev: ModuleType) -> None:
    """§C.4.4, T24: +18% claimed; weighted 11.287% -> contradicted. The unweighted 5430 and 18.04% never appear."""
    case = load(ev, "weighted_18")
    r = ev.check_claim(case, "B-C4")
    invariants(r)
    assert r["status"] == "contradicted", r
    assert [ch["reason_code"] for ch in r["checks"]] == ["outside_claim"]
    assert abs(computed(r) - D("0.1128695652")) < EPS
    out = dump(r) + dump(ev.check_case(case))
    assert not [m for m in UNWEIGHTED_MARKS if m in out]


def test_weighted_quantity_missing(ev: ModuleType) -> None:
    """§C.4.4 item 2: no quantity in a month row -> quantity_missing; no unweighted substitute."""
    r = claim(ev, "qty_missing", "B-C2")
    assert r["status"] == "insufficient_data"
    assert null_codes(r) == ["quantity_missing"]
    assert not [m for m in UNWEIGHTED_MARKS if m in dump(r)]


# ================================================================ 3. banned words

ALL_CASES = ["base", "share_total_one", "no_price_doc", "a_c1_both_docs", "float_trap", "share_sum_over",
             "after_check", "indep_after_statement", "indep_after_statement_false", "contract", "geo_doc",
             "weighted_18", "qty_missing", "unit_mismatch_money", "quote_trap", "T01", "T07", "T08", "T09", "T10",
             "T11", "T12", "T13", "T14", "T16", "T17", "T18", "T19", "T20", "T21_22", "T23b"]
REFUSED_AT_LOAD = ["T15", "T23"]          # not passed to check_case; refusal codes in test_T15_... and test_T23_...


@pytest.mark.parametrize("name", REFUSED_AT_LOAD)
def test_refusal_at_load_has_no_banned_words(ev: ModuleType, name: str) -> None:
    """Cases refused at load are checked as refusals, not through check_case; the refusal text has no banned word."""
    case = ev.load_case(case_path(name))
    assert isinstance(case, dict)
    assert case.get("status") == "refused", (name, case)
    assert not banned_hits(case, ALWAYS + IF_INSUFFICIENT)


@pytest.mark.parametrize("name", ALL_CASES)
def test_no_banned_words(ev: ModuleType, name: str) -> None:
    """§C.8.3: banned words never appear.

    The Russian words for "violation", "collusion", "guilt" and the whole list never appear; with insufficient_data
    neither do "contradicts" and the like (patterns in ALWAYS and IF_INSUFFICIENT, in Russian and Uzbek).
    """
    s = ev.check_case(load(ev, name))
    assert not banned_hits(s, ALWAYS)
    for r in s["results"]:
        if r["status"] == "insufficient_data":
            assert not banned_hits(r, IF_INSUFFICIENT), (r["claim_id"], banned_hits(r, IF_INSUFFICIENT))


def test_company_text_not_copied(ev: ModuleType) -> None:
    """§C.8 FORK-QUOTE: company words with banned stems do not reach the output."""
    s = ev.check_case(load(ev, "quote_trap"))
    out = dump(s)
    assert "Никакого" not in out
    assert "сговора нет" not in out
    assert not banned_hits(s, ALWAYS)


# ================================================================ 4. observer tests T01-T25 rewritten for v0.2.1
# (variant, claim, status, expected null reason_code / status_reason / defect code, computed)

T_TABLE = [
    ("T01", "T01", "A-C1", "insufficient_data", {"status_reason": "issuer_self_only"}, D("0.1")),
    ("T02", "base", "A-C2", "supported", {}, D("0.125")),
    ("T03", "base", "B-C1", "contradicted", {}, D("-0.08")),
    ("T04", "base", "B-C2", "supported", {}, D("0.1128695652")),
    ("T05", "base", "C-C1", "insufficient_data", {"null": "period_mismatch"}, None),
    ("T06", "base", "C-C2", "insufficient_data", {"null": "geography_mismatch"}, None),
    ("T07+T25", "T07", "A-C2", "insufficient_data", {"defect": ("A-D2", "dated_before_period_end"),
                                                     "null": "document_defective"}, None),
    ("T08", "T08", "A-C1", "contradicted", {}, D("0.0698275862")),
    ("T09", "T09", "A-C1", "insufficient_data", {"null": "share_basis_not_unit_cost"}, None),
    ("T10", "T10", "A-C1", "insufficient_data",
     {"defect": ("A-D3", "sum_mismatch"), "null": "document_defective"}, None),
    ("T11", "T11", "A-C1", "supported", {}, D("0.1")),
    ("T12", "T12", "A-C1", "insufficient_data",
     {"defect": ("A-D3", "incomplete"), "null": "document_defective"}, None),
    ("T13", "T13", "A-C2", "insufficient_data", {"null": "wrong_company"}, None),
    ("T14", "T14", "B-C1", "insufficient_data",
     {"defect": ("B-D1", "duplicate_row"), "null": "document_defective"}, None),
    ("T16", "T16", "B-C2", "partially_supported", {"null": "no_document"}, D("0.1128695652")),
    ("T17", "T17", "A-C3", "contradicted", {}, D("0.125")),
    ("T18", "T18", "A-C2", "contradicted", {}, D("0.125")),
    ("T19", "T19", "A-C1", "insufficient_data", {"null": "period_mismatch"}, None),
    ("T20", "T20", "B-C1", "insufficient_data", {"status_reason": "issuer_self_only"}, D("-0.3333333333")),
]


@pytest.mark.parametrize("row", T_TABLE, ids=[t[0] for t in T_TABLE])
def test_observer_rewritten(ev: ModuleType, row: tuple[Any, ...]) -> None:
    """Observer tests T01-T25 rewritten for v0.2.1: status, codes and computed value of each row."""
    tid, name, cid, status, why, value = row
    r = claim(ev, name, cid)
    assert r["status"] == status, (tid, r["status"], r["status_reasons"], r["checks"])
    if "null" in why:
        assert why["null"] in null_codes(r), (tid, null_codes(r))
    if "status_reason" in why:
        assert why["status_reason"] in r["status_reasons"], (tid, r["status_reasons"])
    if "defect" in why:
        doc_id, code = why["defect"]
        assert code in doc_entry(r, doc_id)["defects"], (tid, doc_entry(r, doc_id))
    if status == "contradicted":
        assert "outside_claim" in [ch["reason_code"] for ch in r["checks"]], (tid, r["checks"])
    if value is not None:
        assert abs(computed(r) - value) < EPS, (tid, computed(r))


def test_T15_two_requirements_for_pass_through_refused(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """T15: by v0.2 cost_pass_through has exactly one required_evidence entry, so the case is refused (L8)."""
    case = ev.load_case(case_path("T15"))
    assert isinstance(case, dict)
    assert case.get("status") == "refused", "case with two cost_pass_through entries accepted"
    assert case["refusal_code"] == "L8", case


def test_T23_noncanonical_unit_refused_at_load(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """T23: unit percent is not canonical (contract v0.2.2 sections 3-4), so the case is refused at load.

    A unit outside the canonical form is a schema error: refusal_code schema, the reason names the field.
    """
    case = ev.load_case(case_path("T23"))
    assert isinstance(case, dict)
    assert case.get("status") == "refused", "case with unit percent accepted"
    assert case["refusal_code"] == "schema", case
    assert "cost_change.flour.unit" in str(case.get("refusal_reason")), case


def test_T23b_unit_mismatch_inside_document(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """T23b: all units canonical, but the change fields of A-D3 do not share one unit (UZS/kg among ratio).

    The case loads; A-D3 is defective with unit_mismatch, so the claim is insufficient_data with null reason
    document_defective (contract v0.2.2 section 3; the same expectation as test_unit_mismatch_line_vs_total).
    """
    r = claim(ev, "T23b", "A-C1")
    d3 = doc_entry(r, "A-D3")
    assert "unit_mismatch" in d3["defects"], d3
    assert d3["integrity"] == "defective", d3
    assert null_codes(r) == ["document_defective"], null_codes(r)
    assert r["status"] == "insufficient_data", r


F5_MAP = {"supported_within_limits": "supported", "refuted": "contradicted",
          "non_identifiable": "insufficient_data", "depends_on_reading": "insufficient_data"}


@pytest.mark.parametrize(("cid", "v"), [("M-C1", "0.019"), ("M-C2", "0.10")], ids=["T21", "T22"])
def test_T21_T22_market_national_follows_f5(ev: ModuleType, cid: str, v: str) -> None:  # noqa: N802 - named after the case ID
    """§C.4.5: the status is the F5 verdict translated by the RD-1 table; the F5 verdict is copied to checks[].f5."""
    claims_live = importlib.import_module("mc_mvp.claims_live")
    f5 = claims_live.check({"product": "Хлеб пшеничный из муки 1-го сорта", "period_a": "2026-10",
                            "period_b": "2025-10", "direction": "up", "magnitude": float(D(v) * 100),
                            "unit": "percent", "qualifier": "about", "tolerance": 0.5})
    assert f5["status"] == "checked"
    expected = F5_MAP[f5["verdict"]["status"]]
    assert expected == {"M-C1": "supported", "M-C2": "contradicted"}[cid]      # observer reference T21/T22
    r = claim(ev, "T21_22", cid)
    assert r["status"] == expected, r
    assert r["checks"][0]["f5"]["verdict"]["status"] == f5["verdict"]["status"]


def test_claim_without_doc_link_is_insufficient(ev: ModuleType) -> None:
    """F1, Director decision: a claim with no document link at all (no doc_id) is not resolved by guessing.

    Not guessed among A-D1 and A-D3 -> insufficient_data, reason_code no_linked_document.
    """
    r = claim(ev, "a_c1_both_docs", "A-C1")
    assert r["status"] == "insufficient_data", r
    assert null_codes(r) == ["no_linked_document"]


# ================================================================ 5. provenance and repeatability (N04-N06)

def test_N04_checks_carry_issuer(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """N04: every check with a document carries the issuer type."""
    for r in ev.check_case(load(ev, "base"))["results"]:
        for ch in r["checks"]:
            if ch.get("doc") is not None:
                assert ch["doc"]["issuer"]["type"] in ("self", "counterparty", "independent", "official")


def test_N05_case_hash_ignores_crlf_and_key_order(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """N05: the case hash ignores CRLF and key order; paths are relative."""
    p1 = ev.check_claim(load(ev, "base"), "A-C1")["provenance"]
    p2 = ev.check_claim(load(ev, "base_crlf_reordered"), "A-C1")["provenance"]
    assert p1["case_sha256"] == p2["case_sha256"]
    assert p1["docs_sha256"] == p2["docs_sha256"]
    assert p1["ev_version"] == "ev-0.2"
    assert p1["rules_version"] == "ev-rules/0.2"
    path = p1["inputs"]["case"]["path"]
    assert not Path(path).is_absolute(), path
    assert ":" not in path, path


def test_N06_repeat_run_identical(ev: ModuleType) -> None:  # noqa: N802 - named after the case ID
    """N06: two runs give the same output."""
    a = dump(ev.check_case(load(ev, "base")))
    b = dump(ev.check_case(load(ev, "base")))
    assert a == b
