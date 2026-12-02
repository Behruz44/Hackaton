"""Набор «охват» волны 3: генератор, прогон, отчёт evidence/w4/defects_wave3_report.json.

Полный набор (8 вариантов дефектов по 200 случаев и 200 верных утверждений) прогоняется один раз за сессию.
"""
from __future__ import annotations

import ast
import hashlib
import json
from collections import Counter

import pytest

from mc_contracts import calc
from mc_contracts.validate import validate
from mc_proof import defects, defects_wave3, defects_wave3_run
from mc_proof.defects_run import run_suite
from mc_proof.engine import verify_document
from mc_proof.tests import c1_check
from mc_proof.tests.helpers import ROOT

SUPPORTED = "supported_within_limits"
W4 = ROOT / "evidence" / "w4"
REPORT = W4 / "defects_wave3_report.json"
RECORDS = W4 / "defects_wave3_records.json"
FREEZE = W4 / "wave3_freeze.json"
REQUIRED_NEW = {"base_shifted_one_month", "part_obs_other_region", "weeks_cover_month_partially",
                "product_near_name", "period_wider_than_claimed"}     # список нового варианта из задания волны 3


@pytest.fixture(scope="session")
def suite():
    cases = defects_wave3.generate()
    rows = run_suite(cases)
    report, handoff = defects_wave3_run.build_report(rows)
    return {"cases": cases, "rows": rows, "report": report, "handoff": handoff}


def _claim(doc):
    return next(r for r in doc["records"] if r["type"] == "claim")


def _observations(doc):
    return [r for r in doc["records"] if r["type"] == "observation"]


# ---------- генератор ----------

def test_at_least_200_cases_of_each_variant_and_200_clean(suite):
    counts = Counter(c.variant for c in suite["cases"] if c.defect_class != defects.CLEAN)
    assert counts == {name: 200 for name in defects_wave3.VARIANTS}
    assert REQUIRED_NEW <= set(defects_wave3.VARIANTS)
    assert {"text_names_other_base", "all_obs_other_region", "adjacent_weeks_presented_as_months"} <= set(counts)
    clean = Counter(c.variant for c in suite["cases"] if c.defect_class == defects.CLEAN)
    assert clean == {v: 50 for v in defects_wave3.CLEAN_VARIANTS}
    assert len({c.case_id for c in suite["cases"]}) == len(suite["cases"]) == 1800


def test_cases_differ_from_the_main_suite(suite):
    """Три старых варианта в наборе волны 3 — новые случаи, а не повтор основного набора."""
    main = {json.dumps(c.doc, sort_keys=True) for c in defects.generate(per_class=8)}
    assert not any(json.dumps(c.doc, sort_keys=True) in main for c in suite["cases"])


def test_generation_is_deterministic(suite):
    again = defects_wave3.generate(per_variant=3)
    assert [c.doc for c in again] == [c.doc for c in suite["cases"] if int(c.case_id[-3:]) < 3 and c.defect_class != defects.CLEAN] + \
        [c.doc for c in suite["cases"] if c.defect_class == defects.CLEAN and int(c.case_id[-3:]) < 3]


def test_generator_does_not_import_the_engine():
    tree = ast.parse((ROOT / "mc_proof" / "defects_wave3.py").read_text(encoding="utf-8"))
    modules = {("." * n.level) + (n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    modules |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert modules == {"__future__", "datetime", "mc_contracts", ".defects"}


def test_every_case_is_synthetic_and_has_a_scope(suite):
    for case in suite["cases"]:
        assert all(o["synthetic"] for o in _observations(case.doc))
        scope = _claim(case.doc)["formal"]["scope"]
        assert scope is not None and scope["base_period"] is not None and len(scope["regions"]) == 1


def test_scope_follows_the_text_not_the_planted_data(suite):
    """Независимо от движка (перебор дней, mc_proof/tests/c1_check.py): у каждого дефектного случая данные,
    лежащие в области, не покрывают её. Если бы область строилась из подложенных данных, покрытие было бы полным."""
    for case in suite["cases"]:
        scope = _claim(case.doc)["formal"]["scope"]
        full = True
        for period in (scope["period"], scope["base_period"]):
            wanted, got = c1_check._days(period), set()
            for obs in _observations(case.doc):
                inside = (obs["variable"] == scope["variable"] and obs["entity"]["region"] in scope["regions"]
                          and obs["entity"]["product"] == scope["product"])
                seen = c1_check._days(obs["observed_period"])
                if inside and seen <= wanted:
                    got |= seen
            full = full and got == wanted
        assert full is (case.defect_class == defects.CLEAN), case.case_id


def test_text_names_what_the_scope_says(suite):
    for case in suite["cases"]:
        claim = _claim(case.doc)
        scope = claim["formal"]["scope"]
        assert f"«{scope['product']}»" in claim["text"] and f"регионе {scope['regions'][0]}" in claim["text"], case.case_id


# ---------- прогон ----------

def test_every_input_and_output_passes_validator_0_3_0(suite):
    assert all(r["input_valid"] and r["output_valid"] and r["error"] is None for r in suite["rows"])


@pytest.mark.parametrize("name", sorted(defects_wave3.VARIANTS))
def test_no_defect_variant_gets_support_and_coverage_fails(suite, name):
    rows = [r for r in suite["rows"] if r["variant"] == name]
    assert len(rows) == 200
    assert [r["case_id"] for r in rows if r["status"] == SUPPORTED] == []
    assert all(r["axes"]["coverage_match"] == "fail" for r in rows)
    for row in rows:
        reason = row["verdict"]["blocking_reason"] or ""
        assert "Заявлено:" in reason and "Не хватает:" in reason, row["case_id"]


def test_clean_claims_are_all_supported(suite):
    statuses = Counter((r["variant"], r["status"]) for r in suite["rows"] if r["class"] == defects.CLEAN)
    assert statuses == {(v, SUPPORTED): 50 for v in defects_wave3.CLEAN_VARIANTS}


def test_supported_outputs_satisfy_the_independent_c1_check(suite):
    for row in suite["rows"]:
        if row["status"] == SUPPORTED:
            case = next(c for c in suite["cases"] if c.case_id == row["case_id"])
            out, _ = verify_document(case.doc)
            assert c1_check.violations(out, every_refuted=True) == [], row["case_id"]


# ---------- отчёт ----------

def test_report_counts_and_bounds_follow_from_the_run(suite):
    report = suite["report"]
    for name, entry in report["variants"].items():
        assert (entry["cases"], entry["missed_defects"], entry["coverage_match_fail"]) == (200, 0, 200)
        assert entry["upper_bound_95"] == calc.compute("clopper_pearson_upper", calc.VERSION, [0, 200], {"alpha": 0.05})
    for name, entry in report["classes"].items():
        assert entry["cases"] == 200 * len(entry["variants"]) and entry["missed_defects"] == 0
    assert report["clean"]["false_refusals"] == 0 and report["clean"]["cases"] == 200
    assert report["validator"]["outputs_invalid"] == 0 and report["validator"]["records_file_issues"] == []
    assert validate(suite["handoff"]) == []


def test_committed_evidence_is_the_current_run(suite):
    assert REPORT.read_text(encoding="utf-8") == defects_wave3_run.dump(suite["report"])
    assert RECORDS.read_text(encoding="utf-8") == defects_wave3_run.dump(suite["handoff"])


def test_rules_are_the_ones_frozen_before_the_new_variants():
    """Правила охвата не менялись после того, как были написаны новые варианты (evidence/w4/wave3_freeze.json)."""
    freeze = json.loads(FREEZE.read_text(encoding="utf-8"))
    for rel, digest in freeze["rules_sha256"].items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel
