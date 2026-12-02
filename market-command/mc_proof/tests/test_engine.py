"""PROOF ENGINE на входной фикстуре W4: вердикт, записи, обновление утверждения, время, пропуски."""
from __future__ import annotations

import ast
import json
from copy import deepcopy

import pytest

from mc_contracts import calc
from mc_contracts.validate import validate
from mc_proof import ENGINE, VERSION, engine
from mc_proof.engine import InputError, verify_document
from mc_proof.tests.helpers import (AUG_PERIOD, CLAIM, OCT, ROOT, SCOPE, SEP, SEP_PERIOD, W4_OUT, Run, moved, obs_copy, reseal,
                                    variant, w4_in)

AXES = ("source_authenticity", "data_quality", "formula_correctness",
        "statistical_sufficiency", "coverage_match", "causal_interpretation")


def claims_30(recs, doc):
    recs[CLAIM]["formal"]["value"] = 30.0
    recs[CLAIM]["text"] = "Розничная цена товара X в регионе A в октябре выросла на 30% к сентябрю."


# ---------- задание: 25% поддержано, 30% опровергнуто ----------

def test_fixture_claim_is_supported_with_25_percent():
    run = Run(w4_in())
    assert run.status == "supported_within_limits"                               # ST-2
    (calculation,) = run.calcs
    assert calculation["function"] == {"name": "pct_change", "version": calc.VERSION}
    assert calculation["inputs"] == [OCT, SEP]                                    # SEL-4: [текущий, базовый]
    assert calculation["output"] == {"value": 25.0, "unit": "процент"}
    assert {a: run.axis(a) for a in AXES} == {
        "source_authenticity": "not_applicable", "data_quality": "pass", "formula_correctness": "pass",
        "statistical_sufficiency": "not_applicable", "coverage_match": "pass", "causal_interpretation": "not_applicable"}
    assert run.verdict["error_control"]["method"] == "recomputation"
    assert run.verdict["computed_by"] == {"engine": ENGINE, "version": VERSION}
    assert run.verdict["limits"] and run.verdict["data_basis"] == "synthetic"
    assert run.verdict["not_a_legal_finding"] is True
    assert validate(run.out) == []


def test_same_claim_with_30_percent_is_refuted_on_formula_axis():
    run = Run(variant(claims_30))
    assert run.status == "refuted"                                               # ST-3
    assert run.axis("formula_correctness") == "fail"
    assert "[FC-5]" in run.note("formula_correctness")
    assert all(run.axis(a) in ("pass", "not_applicable") for a in AXES if a != "formula_correctness")
    assert run.calcs[0]["output"]["value"] == 25.0
    assert run.verdict["calculation_ids"] == [run.calcs[0]["id"]]
    assert run.verdict["what_would_suffice"] is None and run.verdict["blocking_reason"] is None
    assert validate(run.out) == []


def test_output_agrees_with_reference_fixture_on_substance():
    """Образец W0 отличается идентификаторами, временем и текстами; существо обязано совпасть."""
    ref = {r["type"]: r for r in json.loads(W4_OUT.read_text(encoding="utf-8"))["records"] if r["type"] != "observation"}
    run = Run(w4_in())
    mine_calc, mine_ev = run.calcs[0], run.evidence[0]
    assert (mine_calc["function"], mine_calc["inputs"], mine_calc["params"], mine_calc["output"]) == \
           (ref["calculation"]["function"], ref["calculation"]["inputs"], ref["calculation"]["params"], ref["calculation"]["output"])
    assert mine_ev["coverage"] == ref["evidence"]["coverage"]
    assert mine_ev["items"][:2] == ref["evidence"]["items"][:2] and mine_ev["items"][2] == mine_calc["id"]
    assert mine_ev["provenance"]["attestation"] == "none"
    assert run.claim["epistemic_status"] == ref["claim"]["epistemic_status"] == "computed"
    plain = lambda formal: {k: v for k, v in formal.items() if k != "scope"}
    assert plain(run.claim["formal"]) == plain(ref["claim"]["formal"])
    assert run.claim["formal"]["scope"] == SCOPE
    if ref["claim"]["formal"].get("scope") is not None:                          # образец 0.3.0 несёт ту же область
        assert ref["claim"]["formal"]["scope"] == SCOPE
    assert run.status == ref["verdict"]["status"]
    assert {a: run.axis(a) for a in AXES} == {a: ref["verdict"]["axes"][a]["result"] for a in AXES}
    assert run.verdict["error_control"] == ref["verdict"]["error_control"]
    # порядок записей как в образце: наблюдения, расчёт, доказательство, утверждение, вердикт
    assert [r["type"] for r in run.out["records"]] == ["observation", "observation", "calculation", "evidence", "claim", "verdict"]


def test_committed_handoff_is_the_engine_output_for_the_fixture():
    from mc_proof.run import dump
    committed = (ROOT / "handoffs" / "w4" / "price_rise.json").read_text(encoding="utf-8")
    out, _ = verify_document(w4_in())
    assert committed == dump(out)
    doc = json.loads(committed)
    assert validate(doc) == []
    verdict = next(r for r in doc["records"] if r["type"] == "verdict")
    assert verdict["status"] == "supported_within_limits"
    assert next(r for r in doc["records"] if r["type"] == "calculation")["output"]["value"] == 25.0


# ---------- обновление утверждения (UPD-1..UPD-3) ----------

def test_supported_claim_gets_calculation_evidence_and_computed_status():
    run = Run(w4_in())                                                           # UPD-1
    assert run.claim["calculation_id"] == run.calcs[0]["id"]
    assert run.claim["evidence_ids"] == [run.evidence[0]["id"]]
    assert run.claim["epistemic_status"] == "computed"


def test_refuted_claim_keeps_unverified_status_but_names_the_calculation():
    run = Run(variant(claims_30))                                                # UPD-2
    assert run.claim["epistemic_status"] == "unverified"
    assert run.claim["calculation_id"] == run.calcs[0]["id"]
    assert run.claim["evidence_ids"] == [run.evidence[0]["id"]]


def test_claim_record_is_untouched_without_a_determinate_verdict():
    def early(recs, doc):                                                        # утверждение сделано до выхода данных: DQ-3
        recs[CLAIM]["stated_at"] = "2026-11-01T08:00:00Z"
    doc = variant(early)
    before = deepcopy(next(r for r in doc["records"] if r["id"] == CLAIM))
    run = Run(doc)                                                               # UPD-3
    assert run.status == "non_identifiable"
    assert run.claim == before
    assert run.calcs and run.verdict["calculation_ids"] == [run.calcs[0]["id"]]  # расчёт выполнен и назван только в вердикте


# ---------- подбор входов ----------

def test_only_latest_revision_enters_the_calculation():
    def revised(recs, doc):                                                      # SEL-1: октябрь пересмотрен с 24000 до 25000
        old = recs[OCT]
        old["value"] = 24000
        doc["records"].insert(0, obs_copy(old, "obs_price_a_oct_r1", value=25000, revision=1, supersedes=OCT))
    run = Run(variant(revised))
    assert run.calcs[0]["inputs"] == ["obs_price_a_oct_r1", SEP]
    assert run.status == "supported_within_limits"
    assert "[DQ-5]" in run.note("data_quality") and OCT in run.note("data_quality")
    assert any(OCT in line for line in run.verdict["limits"])
    assert validate(run.out) == []


def test_claim_matching_only_a_superseded_revision_is_refuted():
    def revised(recs, doc):                                                      # утверждение верно на старой ревизии (25%), новая даёт 20%
        doc["records"].append(obs_copy(recs[OCT], "obs_price_a_oct_r1", value=24000, revision=1, supersedes=OCT))
    run = Run(variant(revised))
    assert run.status == "refuted"
    assert run.calcs[0]["output"]["value"] == 20.0


def test_categorical_observations_are_listed_and_not_used():
    def with_category(recs, doc):                                                # SEL-2
        doc["records"].append(obs_copy(recs[OCT], "obs_price_a_oct_grade", value=None, category="высокий"))
    run = Run(variant(with_category))
    assert run.status == "supported_within_limits"
    assert any("obs_price_a_oct_grade" in line for line in run.verdict["limits"])


@pytest.mark.parametrize("keep", [(), (OCT,), (SEP,)])
def test_no_inputs_are_taken_when_the_data_do_not_cover_the_scope(keep):
    """SEL-3: вне области ничего не берётся. Нет наблюдения за период или за базу — расчёта нет."""
    def drop(recs, doc):
        doc["records"] = [r for r in doc["records"] if r["type"] != "observation" or r["id"] in keep]
    run = Run(variant(drop))
    assert run.status == "non_identifiable"                                      # ST-4
    assert run.calcs == [] and run.evidence == []
    assert run.verdict["data_basis"] == "none" and run.verdict["error_control"]["method"] == "none"
    for axis, rule in (("source_authenticity", "SA-0"), ("data_quality", "DQ-0"), ("statistical_sufficiency", "SS-0"),
                       ("formula_correctness", "FC-2")):
        assert run.axis(axis) == "not_assessed" and f"[{rule}]" in run.note(axis)
    assert run.axis("coverage_match") == "fail"
    assert ("[CM-3] период 2026-10-01..2026-10-31 покрыт:" in run.note("coverage_match")) == (OCT in keep)
    assert ("[CM-4] базовый период 2026-09-01..2026-09-30 покрыт:" in run.note("coverage_match")) == (SEP in keep)
    assert run.verdict["blocking_reason"].startswith("Данные набора не покрывают область утверждения")
    assert validate(run.out) == []


def test_inputs_are_selected_from_a_larger_pool_by_the_scope():
    """SEL-3, SEL-4: в наборе три месяца; утверждение «октябрь к сентябрю» считается по своим двум наблюдениям."""
    def more(recs, doc):
        doc["records"].append(obs_copy(recs[SEP], "obs_price_a_aug", value=16000, observed_period=dict(AUG_PERIOD),
                                       available_at="2026-09-10T00:00:00Z"))
    run = Run(variant(more))
    assert run.status == "supported_within_limits" and run.calcs[0]["inputs"] == [OCT, SEP]
    assert "obs_price_a_aug" not in run.evidence[0]["items"]


def test_claims_with_different_scopes_share_one_pool():
    """Два утверждения в одном документе: «октябрь к сентябрю» и «сентябрь к августу»; у каждого свои входы."""
    def second(recs, doc):
        doc["records"].append(obs_copy(recs[SEP], "obs_price_a_aug", value=16000, observed_period=dict(AUG_PERIOD),
                                       available_at="2026-09-10T00:00:00Z"))
        other = deepcopy(recs[CLAIM])
        other["id"] = "clm_price_rise_sep"
        other["formal"]["scope"].update(period=dict(SEP_PERIOD), base_period=dict(AUG_PERIOD))
        doc["records"].append(other)                                             # (20000 - 16000) / 16000 = 25%
    run = Run(variant(second))
    assert [item["status"] for item in run.report] == ["supported_within_limits"] * 2
    inputs = {c["id"]: c["inputs"] for c in run.calcs}
    assert inputs == {"calc_price_rise": [OCT, SEP], "calc_price_rise_sep": [SEP, "obs_price_a_aug"]}
    assert validate(run.out) == []


def test_verdict_does_not_depend_on_record_order():
    doc = w4_in()
    flipped = deepcopy(doc)
    flipped["records"].reverse()
    a, b = Run(doc), Run(flipped)
    assert a.verdict == b.verdict and a.calcs == b.calcs and a.evidence == b.evidence and a.claim == b.claim


# ---------- время ----------

def test_default_as_of_is_derived_from_the_input_and_runs_are_identical():
    first, second = Run(w4_in()), Run(w4_in())
    assert first.out == second.out
    assert first.calcs[0]["as_of"] == first.verdict["issued_at"] == "2026-11-12T09:00:00Z"   # позднейший retrieved_at входа


def test_explicit_as_of_is_accepted_only_at_or_after_the_input():
    late = Run(w4_in(), as_of="2026-11-12T10:00:00Z")
    assert late.calcs[0]["as_of"] == late.verdict["issued_at"] == "2026-11-12T10:00:00Z"
    assert validate(late.out) == []
    with pytest.raises(InputError, match="раньше содержимого входа"):
        verify_document(w4_in(), as_of="2026-11-12T08:59:59Z")
    with pytest.raises(InputError, match="ожидается время UTC"):
        verify_document(w4_in(), as_of="12.11.2026")


def test_engine_and_rules_never_read_the_clock_or_randomness():
    banned = {"now", "utcnow", "today", "time", "random", "uuid4", "urandom"}
    for name in ("engine.py", "axes.py", "scope.py", "run.py"):
        tree = ast.parse((ROOT / "mc_proof" / name).read_text(encoding="utf-8"))
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not (used & banned), (name, used & banned)
        assert not (imported & {"time", "random", "uuid", "os", "secrets"}), name


# ---------- непригодный вход ----------

def test_invalid_input_is_rejected_with_validator_codes():
    doc = w4_in()
    doc["records"][0]["value"] = 20001                                           # хеш не пересчитан
    with pytest.raises(InputError) as info:
        verify_document(doc)
    assert any(line.startswith("E_HASH") for line in info.value.issues)


def test_full_bundle_or_garbage_is_not_accepted():
    bundle = json.loads((ROOT / "fixtures" / "valid" / "bundle_valid.json").read_text(encoding="utf-8"))
    for bad in (bundle, [], {"records": []}):
        with pytest.raises(InputError, match="передача потока"):
            verify_document(bad)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_nan_and_infinity_in_input_are_rejected_as_schema_errors(bad):
    """Валидатор 0.2.3 отклоняет нечисла кодом E_SCHEMA; движок своего обхода не держит."""
    doc = w4_in()
    doc["records"][0]["value"] = bad
    with pytest.raises(InputError, match="не проходит валидатор") as info:
        verify_document(doc)
    assert info.value.issues and all(line.startswith("E_SCHEMA") for line in info.value.issues)


def test_reference_to_a_record_outside_the_handoff_is_rejected():
    """Валидатор 0.2.1 (Q8): передача потока самодостаточна, ссылка на отсутствующую гипотезу — E_REF."""
    def dangling(recs, doc):
        recs[CLAIM]["hypothesis_ids"] = ["hyp_cost"]
    with pytest.raises(InputError) as info:
        verify_document(variant(dangling))
    assert any(line.startswith("E_REF") and "hyp_cost" in line for line in info.value.issues)


# ---------- какие утверждения проверяются ----------

def _skip(mutate) -> dict:
    out, report = verify_document(variant(mutate))
    assert [r for r in out["records"] if r["type"] in ("verdict", "calculation", "evidence")] == []
    (item,) = report
    assert item["action"] == "skipped" and item["status"] is None
    return item


def test_claims_outside_scope_are_left_untouched_with_a_reason():
    def system(recs, doc):
        recs[CLAIM]["stated_by"] = {"kind": "system", "name": "market_command"}

    def detector(recs, doc):
        recs[CLAIM]["claim_type"] = "detector_performance"

    def no_formal(recs, doc):
        recs[CLAIM].update(quantitative=False, formal=None)

    assert "заявлено системой" in _skip(system)["reason"]
    assert "вне области" in _skip(detector)["reason"]
    assert "нет формальной записи" in _skip(no_formal)["reason"]


def test_already_processed_claims_are_not_verified_again():
    done, _ = verify_document(w4_in())
    out, report = verify_document(done)                                          # статус computed
    assert out["records"] == done["records"] and report[0]["action"] == "skipped" and "computed" in report[0]["reason"]

    refuted, _ = verify_document(variant(claims_30))                             # unverified, но уже с вердиктом
    out, report = verify_document(refuted)
    assert report[0]["action"] == "skipped" and "уже есть вердикт" in report[0]["reason"]
    assert len([r for r in out["records"] if r["type"] == "verdict"]) == 1


def test_unverified_claim_carrying_a_calculation_is_skipped():
    refuted, _ = verify_document(variant(claims_30))
    refuted["records"] = [r for r in refuted["records"] if r["type"] != "verdict"]
    _, report = verify_document(refuted)
    assert report[0]["action"] == "skipped" and "уже несёт расчёт" in report[0]["reason"]


def test_two_claims_in_one_document_get_separate_records():
    def second(recs, doc):
        other = deepcopy(recs[CLAIM])
        other["id"] = "clm_price_rise_at_least_20"
        other["claim_type"] = "threshold"
        other["formal"].update(operator="ge", value=20.0, tolerance=0.0)
        doc["records"].append(other)
    run = Run(variant(second))
    assert [item["status"] for item in run.report] == ["supported_within_limits"] * 2
    ids = [r["id"] for r in run.out["records"]]
    assert len(ids) == len(set(ids)) and "calc_price_rise_at_least_20" in ids and "vrd_price_rise_at_least_20" in ids
    assert validate(run.out) == []


def test_new_identifiers_avoid_existing_records():
    def occupied(recs, doc):
        doc["records"].append(obs_copy(recs[OCT], "obs_other", value=None, category="занято"))
    doc = variant(occupied)
    taken = {"calc_price_rise", "ev_price_rise"}
    assert engine._new_id("calc", "price_rise", taken) == "calc_price_rise_2"
    assert engine._new_id("calc", "price_rise", taken) == "calc_price_rise_3"
    long = "x" * 60
    assert engine._new_id("vrd", long, {f"vrd_{long}"}) == "vrd_" + "x" * 58 + "_2"
    assert Run(doc).status == "supported_within_limits"


def test_case_block_of_the_input_is_passed_through():
    bundle = json.loads((ROOT / "fixtures" / "streams" / "w6.in.json").read_text(encoding="utf-8"))
    doc = w4_in()
    doc["case"] = bundle["case"]
    out, _ = verify_document(doc)
    assert out["case"] == bundle["case"] and out["stream"] == "w4" and out["direction"] == "out"


def test_internal_inconsistency_is_not_written_out(monkeypatch):
    """Самопроверка: если выход не проходит валидатор, движок останавливается с EngineError."""
    monkeypatch.setattr(engine.ax, "result_unit", lambda metric, unit: "")       # пустая единица нарушает схему
    with pytest.raises(engine.EngineError, match="E_SCHEMA"):
        verify_document(w4_in())


def test_reseal_helper_matches_contract_hash():
    record = w4_in()["records"][0]
    assert reseal(deepcopy(record))["content_hash"] == record["content_hash"]
