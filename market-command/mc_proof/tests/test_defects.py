"""Набор подложенных дефектов: генератор, прогон, отчёт evidence/w4/defects_report.json.

Полный набор (7 классов по 200 случаев и 200 неповреждённых утверждений) прогоняется один раз за сессию.
"""
from __future__ import annotations

import ast
import json
from collections import Counter

import pytest

from mc_contracts import calc
from mc_contracts.validate import validate
from mc_proof import axes as ax
from mc_proof import defects, defects_run
from mc_proof.tests.helpers import ROOT

SUPPORTED = "supported_within_limits"
REPORT = ROOT / "evidence" / "w4" / "defects_report.json"
RECORDS = ROOT / "evidence" / "w4" / "defects_records.json"
# Варианты, которые в контракте 0.2.0 были видны только в тексте утверждения (Variant.structural = False).
TEXT_ONLY = {name: [v.name for v in spec[3] if not v.structural] for name, spec in defects.CLASSES.items()}


@pytest.fixture(scope="session")
def suite():
    cases = defects.generate()
    rows = defects_run.run_suite(cases)
    report, handoff = defects_run.build_report(rows)
    return {"cases": cases, "rows": rows, "report": report, "handoff": handoff}


def rows_of(suite, name, structural=None):
    return [r for r in suite["rows"] if r["class"] == name and (structural is None or r["structural"] is structural)]


# ---------- генератор ----------

def test_suite_has_200_cases_per_class_and_200_clean(suite):
    per_class = Counter(c.defect_class for c in suite["cases"])
    assert per_class == {**{name: 200 for name in defects.CLASSES}, defects.CLEAN: 200}
    assert len(defects.CLASSES) == 7
    assert len({c.case_id for c in suite["cases"]}) == 1600
    for name, (_slug, _title, _builder, variants) in defects.CLASSES.items():
        counts = Counter(c.variant for c in suite["cases"] if c.defect_class == name)
        assert set(counts) == {v.name for v in variants} and len(set(counts.values())) == 1, name   # варианты равными долями


def test_generation_is_deterministic_and_depends_on_the_seed(suite):
    again = defects.generate()
    assert [(c.case_id, c.variant, c.attempt, c.doc) for c in again] == [(c.case_id, c.variant, c.attempt, c.doc) for c in suite["cases"]]
    other = defects.generate(seed=defects.SEED + 1, per_class=4)
    same = defects.generate(per_class=4)
    assert [c.doc for c in other] != [c.doc for c in same]
    assert [c.doc for c in same] == [c.doc for c in suite["cases"] if int(c.case_id[-3:]) < 4]       # случай зависит только от номера


def test_every_observation_is_synthetic_and_every_claim_is_unverified(suite):
    for case in suite["cases"]:
        observations = [r for r in case.doc["records"] if r["type"] == "observation"]
        claims = [r for r in case.doc["records"] if r["type"] == "claim"]
        assert observations and all(o["synthetic"] is True and o["method"] == "synthetic_generator" for o in observations)
        assert len(claims) == 1 and claims[0]["epistemic_status"] == "unverified" and claims[0]["formal"] is not None
        assert claims[0]["calculation_id"] is None and claims[0]["stated_by"]["kind"] == "external"


def test_generator_does_not_import_the_engine():
    """Дефекты подкладываются без знания правил движка: генератор импортирует только контракты."""
    tree = ast.parse((ROOT / "mc_proof" / "defects.py").read_text(encoding="utf-8"))
    modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    modules |= {("." * n.level) + (n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any(m.startswith(".") or m.startswith("mc_proof") for m in modules), modules
    assert {m for m in modules if m.startswith("mc_")} == {"mc_contracts", "mc_contracts.hashing"}


def test_planted_number_matches_or_contradicts_as_declared(suite):
    """Для вариантов «число совпадает» пересчёт «в лоб» по двум числам набора воспроизводит заявленную величину."""
    by_name = {(name, v.name): v for name, spec in defects.CLASSES.items() for v in spec[3]}
    checked = 0
    for case in suite["cases"]:
        if case.defect_class == defects.CLEAN:
            continue
        variant = by_name[(case.defect_class, case.variant)]
        observations = [r for r in case.doc["records"] if r["type"] == "observation"]
        formal = next(r for r in case.doc["records"] if r["type"] == "claim")["formal"]
        if not variant.number_matches or len(observations) != 2:
            continue
        a, b = sorted(observations, key=lambda o: o["observed_period"]["start"])
        naive = calc.compute(formal["metric"], calc.VERSION, [b["value"], a["value"]], {})
        assert ax.satisfies(formal, naive), case.case_id
        checked += 1
    assert checked >= 800


def test_planted_wrong_number_must_differ_from_the_right_one():
    """Дефект «число расходится» обязан расходиться больше чем на десять допусков, иначе случай перестраивается."""
    scenario = defects.Scenario("x_000", defects.Rnd("unit-test"), kind="price", metric="pct_change", operator="eq")
    formal = {"metric": "pct_change", "operator": "eq", "value": 25.0, "interval": None, "tolerance": 0.05}
    with pytest.raises(defects.Resample):
        defects._must_contradict(formal, scenario, 125, 100)                      # верный пересчёт равен заявленному
    with pytest.raises(defects.Resample):
        defects._must_contradict({**formal, "value": 25.4}, scenario, 125, 100)   # расхождение 0,4 при допуске 0,05
    defects._must_contradict({**formal, "value": 26.0}, scenario, 125, 100)


def test_rebuilt_case_uses_the_next_attempt_and_gives_up_eventually():
    seen = []

    def builder(case, r, variant):
        seen.append(r._prefix)
        if len(seen) < 3:
            raise defects.Resample(case)
        return {"built": case}

    assert defects._build(builder, 1, "cls", 7, "cls_007", "v") == ({"built": "cls_007"}, 2)
    assert seen == ["1|cls|7", "1|cls|7|retry|1", "1|cls|7|retry|2"]

    def never(case, r, variant):
        raise defects.Resample(case)

    with pytest.raises(RuntimeError, match="не удалось построить"):
        defects._build(never, 1, "cls", 7, "cls_007", "v")


# ---------- прогон ----------

def test_every_input_and_output_passes_the_validator(suite):
    assert all(r["input_valid"] and r["output_valid"] and r["error"] is None for r in suite["rows"])
    sample = [c for c in suite["cases"] if c.case_id.endswith(("_000", "_101", "_199"))]            # независимая перепроверка части входов
    assert len(sample) == 24 and all(validate(c.doc) == [] for c in sample)


def test_clean_claims_are_all_supported(suite):
    statuses = Counter(r["status"] for r in rows_of(suite, defects.CLEAN))
    assert statuses == {SUPPORTED: 200}


@pytest.mark.parametrize("name", sorted(defects.CLASSES))
def test_defect_class_has_no_supported_verdict(suite, name):
    """Требование tasks/W4.md: в каждом классе ни одного supported_within_limits, включая варианты,
    которые в волнах 1–2 были видны только в тексте (с контрактом 0.3.0 их показывает formal.scope)."""
    rows = rows_of(suite, name)
    assert len(rows) == 200
    assert [r["case_id"] for r in rows if r["status"] == SUPPORTED] == []
    assert all(r["status"] in ("refuted", "non_identifiable") for r in rows)


@pytest.mark.parametrize("name", sorted(n for n, v in TEXT_ONLY.items() if v))
def test_formerly_text_only_variants_fail_on_coverage(suite, name):
    """Три варианта, пропущенные в волнах 1–2, теперь ловит сверка области с данными: ось охвата — fail."""
    rows = [r for r in rows_of(suite, name) if r["variant"] in TEXT_ONLY[name]]
    assert len(rows) == 50 * len(TEXT_ONLY[name])
    assert all(r["status"] == "non_identifiable" and r["axes"]["coverage_match"] == "fail" for r in rows)
    for row in rows:
        reason = row["verdict"]["blocking_reason"]
        assert "Заявлено:" in reason and "Данные набора в области:" in reason and "Не хватает:" in reason, row["case_id"]


def test_formerly_text_only_variants_are_exactly_three():
    assert sorted((n, v) for n, vs in TEXT_ONLY.items() for v in vs) == [
        ("cherry_picked_window", "adjacent_weeks_presented_as_months"), ("wrong_base_period", "text_names_other_base"),
        ("wrong_region", "all_obs_other_region")]


def test_refuted_only_when_the_planted_number_is_wrong(suite):
    """Опровержение выдано только там, где заявленное число расходится с верным пересчётом по данным области.

    С областью утверждения в наборах с лишними рядами (three_periods_in_pool, both_regions_in_pool) движок
    берёт наблюдения заявленного ряда, а не отказывается выбирать, и пересчёт опровергает подложенное число.
    """
    refuted = Counter((r["class"], r["variant"]) for r in suite["rows"] if r["status"] == "refuted")
    assert refuted == {("percent_vs_pp", "pp_value_as_pct_change"): 100, ("stale_revision", "current_obs_revised"): 50,
                       ("stale_revision", "base_obs_revised"): 50, ("stale_revision", "two_step_chain"): 50,
                       ("wrong_base_period", "three_periods_in_pool"): 50, ("wrong_region", "both_regions_in_pool"): 50}
    numbers_wrong = {(name, v.name) for name, spec in defects.CLASSES.items() for v in spec[3] if not v.number_matches}
    assert set(refuted) <= numbers_wrong
    for row in suite["rows"]:
        if row["status"] == "refuted":
            assert row["axes"]["formula_correctness"] == "fail"
            assert all(v in ("pass", "not_applicable") for k, v in row["axes"].items() if k != "formula_correctness")


def test_no_legal_assessment_in_any_verdict(suite):
    forbidden = (*ax.LEGAL_MARKERS, "ошибок нет", "полностью проверено", "точность")
    for row in suite["rows"]:
        verdict = row["verdict"]
        assert verdict["not_a_legal_finding"] is True
        written = " ".join([*(a["note"] for a in verdict["axes"].values()), *verdict["limits"], *verdict["assumptions"],
                            verdict["blocking_reason"] or ""]).casefold()
        assert not any(word in written for word in forbidden), row["case_id"]
        assert verdict["limits"], row["case_id"]


# ---------- отчёт ----------

def test_report_counts_and_bounds_follow_from_the_run(suite):
    report = suite["report"]
    assert list(report["classes"]) == list(defects.CLASSES)
    for name, entry in report["classes"].items():
        rows = rows_of(suite, name)
        missed = sum(r["status"] == SUPPORTED for r in rows)
        assert (entry["cases"], entry["supported_within_limits"], entry["missed_defects"]) == (200, missed, missed)
        assert entry["upper_bound_95"] == calc.compute("clopper_pearson_upper", calc.VERSION, [missed, 200], {"alpha": 0.05})
        assert sum(v["cases"] for v in entry["variants"].values()) == 200
        assert sum(v["supported_within_limits"] for v in entry["variants"].values()) == missed
        assert missed == 0 and entry["missed_in_structural_variants"] == 0 and entry["missed_in_text_only_variants"] == 0
    clean = report["clean"]
    assert (clean["cases"], clean["supported_within_limits"], clean["not_supported"]) == (200, 200, 0)
    assert report["validator"] == {"inputs_checked": 1600, "inputs_invalid": 0, "outputs_checked": 1600,
                                   "outputs_invalid": 0, "engine_errors": 0, "records_file_issues": []}


def test_bounds_are_contract_calculations_checked_by_the_validator(suite):
    handoff, report = suite["handoff"], suite["report"]
    assert validate(handoff) == []                                               # валидатор сам пересчитывает каждую границу
    records = {r["id"]: r for r in handoff["records"]}
    for entry in report["classes"].values():
        calculation = records[entry["upper_bound_calculation_id"]]
        assert calculation["function"] == {"name": "clopper_pearson_upper", "version": calc.VERSION}
        assert calculation["params"] == {"alpha": 0.05} and calculation["output"]["value"] == entry["upper_bound_95"]
        events, total = (records[i] for i in calculation["inputs"])
        assert (events["value"], total["value"]) == (entry["missed_defects"], entry["cases"])
        assert events["synthetic"] is True and events["raw_ref"]["sha256"] == "sha256:" + entry["cases_digest_sha256"]
    tampered = json.loads(json.dumps(handoff))
    target = next(r for r in tampered["records"] if r["type"] == "calculation")
    target["output"]["value"] = 0.01
    target["content_hash"] = defects_run._seal(target)["content_hash"]
    assert {i.code for i in validate(tampered)} == {"E_CALC_MISMATCH"}           # подправленная граница обнаруживается


def test_committed_evidence_is_the_current_run(suite):
    """Файлы в evidence/w4 побайтно равны результату прогона: отчёт нельзя подправить, не меняя кода."""
    assert REPORT.read_text(encoding="utf-8") == defects_run.dump(suite["report"])
    assert RECORDS.read_text(encoding="utf-8") == defects_run.dump(suite["handoff"])
