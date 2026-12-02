"""Каждое правило mc_proof/axes.md: условие, результат оси, влияние на статус."""
from __future__ import annotations

import itertools
import json
import re
from copy import deepcopy

import pytest

from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.validate import _satisfies as validator_satisfies  # эталон арифметики FC-5: только для сверки
from mc_contracts.validate import validate
from mc_proof import axes as ax
from mc_proof import engine
from mc_proof import scope as sc
from mc_proof.tests.helpers import (AUG_PERIOD, CLAIM, OCT, OCT_PERIOD, ROOT, SCOPE, SEP, SEP_PERIOD, Run, hypothesis_record,
                                    moved, obs_copy, variant, w4_in)

OTHERS = [a for a in ax.AXES if a != ax.FC]


def run(mutate=None) -> Run:
    result = Run(variant(mutate))
    assert validate(result.out) == []
    return result


def blocked(result: Run, axis: str, rule: str, outcome: str) -> None:
    """Ось получила результат по названному правилу, и определённого вердикта нет."""
    assert result.axis(axis) == outcome
    assert f"[{rule}]" in result.note(axis)
    assert result.status == "non_identifiable"                                   # ST-4
    assert axis in result.verdict["blocking_reason"]
    assert result.claim["epistemic_status"] == "unverified" and result.claim["calculation_id"] is None


# ---------- source_authenticity ----------

def test_sa1_synthetic_inputs_make_the_axis_not_applicable():
    result = run()
    assert result.axis(ax.SA) == "not_applicable" and "[SA-1]" in result.note(ax.SA)


def real_inputs(*ids):
    def mutate(recs, doc):
        for oid in ids:
            recs[oid]["synthetic"] = False
            recs[oid]["method"] = "published_statistic"
    return variant(mutate)


def trusted_for(doc, **changed) -> ax.Trusted:
    """Доверенная передача с наблюдениями документа; changed подменяет content_hash отдельных записей."""
    hashes = {r["id"]: r["content_hash"] for r in doc["records"] if r["type"] == "observation"}
    hashes.update(changed)
    return ax.Trusted(label="w1_observations.json", sha256="ab" * 32, records=len(hashes), hashes=hashes)


@pytest.mark.parametrize("real, basis", [((SEP, OCT), "real"), ((OCT,), "mixed")])
def test_sa2_real_observations_without_a_trusted_handoff_are_not_assessed(real, basis):
    result = Run(real_inputs(*real))
    assert validate(result.out) == []
    blocked(result, ax.SA, "SA-2", "not_assessed")
    assert result.verdict["data_basis"] == basis
    assert result.axis(ax.FC) == "pass"                                          # число сходится, но поддержки нет
    assert any("подлинность источника не проверялась" in line for line in result.verdict["limits"])


@pytest.mark.parametrize("real, basis", [((SEP, OCT), "real"), ((OCT,), "mixed")])
def test_sa3_real_observations_matching_the_trusted_handoff_pass(real, basis):
    doc = real_inputs(*real)
    result = Run(doc, trusted=trusted_for(doc))
    assert validate(result.out) == []
    assert result.axis(ax.SA) == "pass" and "[SA-3]" in result.note(ax.SA)
    assert "w1_observations.json" in result.note(ax.SA) and "ab" * 32 in result.note(ax.SA)
    assert result.status == "supported_within_limits" and result.verdict["data_basis"] == basis
    assert any("сырой файл источника" in line for line in result.verdict["limits"])   # предел проверки назван


def test_sa3_observation_absent_from_or_different_from_the_trusted_handoff_fails():
    doc = real_inputs(SEP, OCT)
    altered = Run(doc, trusted=trusted_for(doc, **{OCT: "sha256:" + "0" * 64}))    # в доверенной передаче другое содержимое
    blocked(altered, ax.SA, "SA-3", "fail")
    assert OCT in altered.note(ax.SA) and SEP not in altered.note(ax.SA).split("отсутствуют")[0]
    hashes = {SEP: next(r for r in doc["records"] if r["id"] == SEP)["content_hash"]}
    absent = Run(doc, trusted=ax.Trusted(label="w1.json", sha256="cd" * 32, records=1, hashes=hashes))
    blocked(absent, ax.SA, "SA-3", "fail")
    assert absent.axis(ax.FC) == "pass"                                          # число сходится, вердикт не определённый


def test_sa3_trusted_handoff_is_not_consulted_for_synthetic_inputs():
    doc = w4_in()
    result = Run(doc, trusted=ax.Trusted(label="w1.json", sha256="cd" * 32, records=0, hashes={}))
    assert result.axis(ax.SA) == "not_applicable" and "[SA-1]" in result.note(ax.SA)
    assert result.status == "supported_within_limits"


def test_trusted_handoff_is_loaded_from_a_file(tmp_path):
    doc = real_inputs(SEP, OCT)
    path = tmp_path / "w1.out.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    trusted = engine.load_trusted(str(path))
    assert trusted.label == "w1.out.json" and trusted.records == 2 and len(trusted.sha256) == 64
    assert trusted.hashes == {r["id"]: r["content_hash"] for r in doc["records"] if r["type"] == "observation"}
    assert Run(doc, trusted=trusted).status == "supported_within_limits"


# ---------- data_quality ----------

def test_dq1_unverified_observation_fails_data_quality():
    def mutate(recs, doc):
        recs[SEP]["epistemic_status"] = "unverified"
    blocked(run(mutate), ax.DQ, "DQ-1", "fail")


def test_dq2_inputs_in_different_units_fail_and_block_the_calculation():
    def mutate(recs, doc):
        recs[SEP]["unit"] = "UZS/т"
    result = run(mutate)
    blocked(result, ax.DQ, "DQ-2", "fail")
    assert result.calcs == [] and result.evidence == []
    assert result.axis(ax.FC) == "not_assessed" and "[FC-2]" in result.note(ax.FC) and "DQ-2" in result.note(ax.FC)


def test_dq2_known_spellings_of_percent_are_one_unit():
    def mutate(recs, doc):
        recs[SEP].update(variable="margin_share", unit="%", value=20.0)
        recs[OCT].update(variable="margin_share", unit="процентов", value=25.0)
        recs[CLAIM]["formal"]["scope"]["variable"] = "margin_share"
    result = run(mutate)
    assert result.axis(ax.DQ) == "pass" and result.status == "supported_within_limits"


@pytest.mark.parametrize("stated_at", ["2026-11-09T23:59:59Z", "2026-10-15T08:00:00Z", "2026-10-09T00:00:00Z"])
def test_dq3_data_unavailable_at_claim_time_fail_data_quality(stated_at):
    def mutate(recs, doc):
        recs[CLAIM]["stated_at"] = stated_at
    result = run(mutate)
    blocked(result, ax.DQ, "DQ-3", "fail")
    assert OCT in result.note(ax.DQ)
    assert result.axis(ax.FC) == "pass" and result.calcs                         # расчёт есть, поддержки нет


def test_dq3_availability_exactly_at_claim_time_is_accepted():
    def mutate(recs, doc):
        recs[CLAIM]["stated_at"] = "2026-11-10T00:00:00Z"
    assert run(mutate).status == "supported_within_limits"


@pytest.mark.parametrize("base", [0, -20000])
def test_dq4_non_positive_base_fails_and_blocks_percent_change(base):
    def mutate(recs, doc):
        recs[SEP]["value"] = base
    result = run(mutate)
    blocked(result, ax.DQ, "DQ-4", "fail")
    assert result.calcs == []


def test_dq4_does_not_apply_to_difference():
    def mutate(recs, doc):
        recs[SEP]["value"] = 0
        recs[CLAIM]["formal"].update(metric="difference", unit="UZS/кг", value=25000.0, tolerance=0.5)
    result = run(mutate)
    assert "[DQ-4]" not in result.note(ax.DQ) and result.status == "supported_within_limits"


def test_dq5_names_superseded_revisions():
    def mutate(recs, doc):
        doc["records"].append(obs_copy(recs[SEP], "obs_price_a_sep_r1", revision=1, supersedes=SEP))
    result = run(mutate)
    assert result.axis(ax.DQ) == "pass" and "[DQ-5]" in result.note(ax.DQ) and SEP in result.note(ax.DQ)
    assert result.calcs[0]["inputs"] == [OCT, "obs_price_a_sep_r1"]


# ---------- formula_correctness ----------

@pytest.mark.parametrize("metric", ["jevons_index", "ratio", "mean", "pass_through", "нет_такой"])
def test_fc1_metric_without_selection_rule_is_not_assessed(metric):
    def mutate(recs, doc):
        recs[CLAIM]["formal"]["metric"] = metric
    result = run(mutate)
    blocked(result, ax.FC, "FC-1", "not_assessed")
    assert result.calcs == []
    for axis, rule in ((ax.SA, "SA-0"), (ax.DQ, "DQ-0"), (ax.SS, "SS-0"), (ax.CM, "CM-0")):
        assert result.axis(axis) == "not_assessed" and f"[{rule}]" in result.note(axis)


def test_fc2_registry_refusal_leaves_the_axis_not_assessed(monkeypatch):
    def refuse(name, version, inputs, params):
        raise calc.CalcError("подложенный отказ")
    monkeypatch.setattr(engine.calc, "compute", refuse)
    result = Run(w4_in())
    blocked(result, ax.FC, "FC-2", "not_assessed")
    assert "подложенный отказ" in result.note(ax.FC) and result.calcs == []


def test_fc2_arithmetic_overflow_is_not_a_crash(monkeypatch):
    def overflow(name, version, inputs, params):
        raise OverflowError("слишком большое число")
    monkeypatch.setattr(engine.calc, "compute", overflow)
    blocked(Run(w4_in()), ax.FC, "FC-2", "not_assessed")


@pytest.mark.parametrize("unit", ["процентный пункт", "п.п.", "UZS/кг", "доля"])
def test_fc3_claim_unit_must_match_result_unit(unit):
    def mutate(recs, doc):
        recs[CLAIM]["formal"]["unit"] = unit
    result = run(mutate)
    blocked(result, ax.FC, "FC-3", "fail")
    assert "[FC-5]" not in result.note(ax.FC)                                    # значение не сравнивалось
    assert result.calcs                                                          # расчёт выполнен и назван в вердикте


@pytest.mark.parametrize("unit", ["%", "процентов", " Процент "])
def test_fc3_accepts_known_spellings_of_percent(unit):
    def mutate(recs, doc):
        recs[CLAIM]["formal"]["unit"] = unit
    assert run(mutate).status == "supported_within_limits"


def test_fc3_percentage_points_stated_as_percent_are_not_supported():
    """Доля выросла с 10% до 15%: разность — 5 процентных пунктов, относительное изменение — 50%."""
    def share(recs, doc):
        recs[SEP].update(variable="margin_share", unit="процент", value=10.0)
        recs[OCT].update(variable="margin_share", unit="процент", value=15.0)
        recs[CLAIM]["formal"]["scope"]["variable"] = "margin_share"

    def as_percent(recs, doc):
        share(recs, doc)
        recs[CLAIM]["formal"].update(metric="difference", unit="процент", value=5.0)

    def as_points(recs, doc):
        share(recs, doc)
        recs[CLAIM]["formal"].update(metric="difference", unit="процентный пункт", value=5.0)

    def as_relative(recs, doc):
        share(recs, doc)
        recs[CLAIM]["formal"].update(metric="pct_change", unit="процент", value=5.0)

    wrong = run(as_percent)
    blocked(wrong, ax.FC, "FC-3", "fail")
    assert wrong.calcs[0]["output"] == {"value": 5.0, "unit": "процентный пункт"}
    assert run(as_points).status == "supported_within_limits"
    relative = run(as_relative)
    assert relative.status == "refuted" and relative.calcs[0]["output"] == {"value": 50.0, "unit": "процент"}


@pytest.mark.parametrize("patch", [{"operator": "eq", "value": None}, {"operator": "le", "value": None},
                                   {"operator": "in", "interval": None, "value": None},
                                   {"operator": "in", "interval": [30.0, 20.0], "value": None}])
def test_fc4_incomplete_formal_record_is_not_assessed(patch):
    def mutate(recs, doc):
        recs[CLAIM]["formal"].update(patch)
    blocked(run(mutate), ax.FC, "FC-4", "not_assessed")


@pytest.mark.parametrize("patch, status", [
    ({"operator": "eq", "value": 25.04}, "supported_within_limits"),
    ({"operator": "eq", "value": 25.06}, "refuted"),
    ({"operator": "ge", "value": 20.0, "tolerance": 0.0}, "supported_within_limits"),
    ({"operator": "ge", "value": 25.5, "tolerance": 0.0}, "refuted"),
    ({"operator": "le", "value": 30.0, "tolerance": 0.0}, "supported_within_limits"),
    ({"operator": "le", "value": 24.0, "tolerance": 0.0}, "refuted"),
    ({"operator": "in", "value": None, "interval": [20.0, 30.0], "tolerance": 0.0}, "supported_within_limits"),
    ({"operator": "in", "value": None, "interval": [26.0, 30.0], "tolerance": 0.0}, "refuted"),
    ({"operator": "in", "value": None, "interval": [26.0, 30.0], "tolerance": 1.0}, "supported_within_limits"),
])
def test_fc5_compares_recomputation_with_the_formal_record(patch, status):
    def mutate(recs, doc):
        recs[CLAIM]["formal"].update(patch)
        recs[CLAIM]["claim_type"] = "descriptive_quantity" if patch["operator"] == "eq" else "threshold"
    result = run(mutate)
    assert result.status == status and "[FC-5]" in result.note(ax.FC)
    assert result.axis(ax.FC) == ("pass" if status == "supported_within_limits" else "fail")


def test_fc5_arithmetic_is_the_validators_arithmetic():
    grid = [-1.0, 0.0, 24.94, 24.95, 24.949999, 25.0, 25.05, 25.050001, 25.06, 1e9]
    for op, value, tol, x in itertools.product(("eq", "le", "ge"), (25.0, 0.0, -3.5), (0.0, 0.05, 0.5), grid):
        formal = {"operator": op, "value": value, "interval": None, "tolerance": tol}
        assert ax.satisfies(formal, x) == validator_satisfies(formal, x), (formal, x)
    for (lo, hi), tol, x in itertools.product(((20.0, 30.0), (25.0, 25.0), (-5.0, 0.0)), (0.0, 0.05), grid):
        formal = {"operator": "in", "value": None, "interval": [lo, hi], "tolerance": tol}
        assert ax.satisfies(formal, x) == validator_satisfies(formal, x), (formal, x)


# ---------- statistical_sufficiency ----------

def test_ss1_no_sampling_no_declared_uncertainty():
    result = run()
    assert result.axis(ax.SS) == "not_applicable" and "[SS-1]" in result.note(ax.SS)


def test_ss2_declared_uncertainty_has_no_propagation_rule():
    def mutate(recs, doc):
        recs[OCT]["uncertainty"] = {"kind": "interval", "low": 24000, "high": 26000}
    blocked(run(mutate), ax.SS, "SS-2", "not_assessed")


def test_ss2_sampled_observation_has_no_inference_rule():
    def mutate(recs, doc):
        recs[SEP]["method"] = "audit_sample"
    blocked(run(mutate), ax.SS, "SS-2", "not_assessed")


# ---------- coverage_match: сверка данных с областью утверждения ----------

def scoped(**over):
    """Правка области утверждения фикстуры."""
    def mutate(recs, doc):
        recs[CLAIM]["formal"]["scope"].update(over)
    return mutate


def test_cm1_claim_without_scope_gets_no_determinate_verdict():
    def mutate(recs, doc):
        recs[CLAIM]["formal"]["scope"] = None
    result = run(mutate)
    blocked(result, ax.CM, "CM-1", "not_assessed")
    assert "не задана" in result.note(ax.CM) and result.calcs == []
    for axis, rule in ((ax.SA, "SA-0"), (ax.DQ, "DQ-0"), (ax.SS, "SS-0")):
        assert result.axis(axis) == "not_assessed" and f"[{rule}]" in result.note(axis)


def test_cm1_wrong_number_without_scope_is_not_refuted_either():
    def mutate(recs, doc):
        recs[CLAIM]["formal"]["scope"] = None
        recs[CLAIM]["formal"]["value"] = 30.0
    result = run(mutate)
    assert result.status == "non_identifiable" and result.calcs == []


@pytest.mark.parametrize("over, word", [
    ({"product": None}, "товар не назван"),
    ({"regions": ["region_a", "region_b"]}, "регионов в области 2"),
    ({"base_period": None}, "базовый период не задан"),
    ({"base_period": {"start": "2026-09-15", "end": "2026-10-14"}}, "пересекаются"),
    ({"base_period": dict(OCT_PERIOD)}, "пересекаются"),
])
def test_cm2_scope_unfit_for_a_two_period_comparison_is_not_assessed(over, word):
    result = run(scoped(**over))
    blocked(result, ax.CM, "CM-2", "not_assessed")
    assert word in result.note(ax.CM) and result.calcs == []


def test_cm3_period_without_data_fails_coverage():
    """Наблюдение за октябрь относится к другому региону: в периоде области данных нет."""
    def mutate(recs, doc):
        recs[OCT]["entity"]["region"] = "region_b"
    result = run(mutate)
    blocked(result, ax.CM, "CM-3", "fail")
    assert "[CM-4] базовый период 2026-09-01..2026-09-30 покрыт" in result.note(ax.CM)
    assert result.calcs == [] and "[FC-2]" in result.note(ax.FC) and "CM-3" in result.note(ax.FC)


def test_cm3_week_does_not_cover_a_month():
    def mutate(recs, doc):
        recs[OCT]["observed_period"] = {"start": "2026-10-25", "end": "2026-10-31"}
    result = run(mutate)
    blocked(result, ax.CM, "CM-3", "fail")
    assert "покрыто 7 из 31 дней" in result.note(ax.CM) and "нет данных за 2026-10-01..2026-10-24" in result.note(ax.CM)
    assert result.calcs == []


def test_cm3_period_wider_than_claimed_is_outside_the_scope():
    def mutate(recs, doc):                                                       # октябрь и ноябрь одним наблюдением
        moved(recs[OCT], {"start": "2026-10-01", "end": "2026-11-30"}, "2026-12-10T00:00:00Z")
        recs[OCT]["retrieved_at"] = "2026-12-12T09:00:00Z"
        recs[CLAIM]["stated_at"] = "2026-12-12T08:00:00Z"
    result = run(mutate)
    blocked(result, ax.CM, "CM-3", "fail")
    assert "наблюдений в нём 0" in result.note(ax.CM) and "[CM-6]" in result.note(ax.CM)


@pytest.mark.parametrize("period, lag_to", [(AUG_PERIOD, "2026-09-10T00:00:00Z"),
                                            ({"start": "2025-10-01", "end": "2025-10-31"}, "2025-11-10T00:00:00Z")])
def test_cm4_base_from_another_period_fails_coverage(period, lag_to):
    """Текст называет базой сентябрь, приложено наблюдение за август или за октябрь прошлого года."""
    def mutate(recs, doc):
        moved(recs[SEP], period, lag_to)
    result = run(mutate)
    blocked(result, ax.CM, "CM-4", "fail")
    assert "[CM-3] период 2026-10-01..2026-10-31 покрыт" in result.note(ax.CM)
    assert result.calcs == []                                                    # число по чужой базе не считается


def test_cm5_several_observations_in_a_period_have_no_reduction_rule():
    def mutate(recs, doc):                                                       # второе наблюдение за тот же сентябрь
        doc["records"].append(obs_copy(recs[SEP], "obs_price_a_sep_other_source", value=20500))
    result = run(mutate)
    blocked(result, ax.CM, "CM-5", "not_assessed")
    assert "базовый период — 2" in result.note(ax.CM) and result.calcs == []
    assert result.verdict["blocking_reason"].startswith("В периоде области несколько наблюдений")


def test_cm6_observations_outside_the_scope_are_counted_and_not_used():
    """В наборе есть другой регион, другой товар и другой месяц: верное утверждение поддержано по своим данным."""
    def mutate(recs, doc):
        doc["records"] += [
            obs_copy(recs[OCT], "obs_price_b_oct", value=99999, entity={"product": "товар X (синтетика)", "region": "region_b"}),
            obs_copy(recs[OCT], "obs_price_a_oct_other", value=88888, entity={"product": "товар X2 (синтетика)", "region": "region_a"}),
            obs_copy(recs[SEP], "obs_price_a_aug", value=77777, observed_period=dict(AUG_PERIOD), available_at="2026-09-10T00:00:00Z"),
            obs_copy(recs[SEP], "obs_cost_a_sep", value=66666, variable="wholesale_cost"),
        ]
    result = run(mutate)
    assert result.status == "supported_within_limits" and result.calcs[0]["inputs"] == [OCT, SEP]
    assert "[CM-6] наблюдений набора вне области: 4" in result.note(ax.CM)
    assert result.evidence[0]["items"] == [SEP, OCT, result.calcs[0]["id"]]


def test_cm7_says_in_plain_words_what_is_claimed_covered_and_missing():
    def mutate(recs, doc):
        for oid in (SEP, OCT):
            recs[oid]["entity"]["region"] = "region_b"
    result = run(mutate)
    note = result.note(ax.CM)
    assert "[CM-7] Заявлено: retail_price, товар «товар X (синтетика)», регион region_a" in note
    assert "Данные набора в области: период 2026-10-01..2026-10-31 — наблюдений нет" in note
    assert "Не хватает: наблюдений retail_price по товару «товар X (синтетика)», регион region_a" in note
    assert f"{OCT}: регион region_b вместо region_a" in note
    assert result.verdict["blocking_reason"].startswith("Данные набора не покрывают область утверждения, не хватает наблюдений retail_price")


def test_cm7_supported_verdict_states_that_scope_is_confirmed_by_a_human():
    result = run()
    assert result.axis(ax.CM) == "pass" and "[CM-7] данные покрывают область целиком" in result.note(ax.CM)
    assert any("движок текст не читает" in line for line in result.verdict["limits"])
    assert "область утверждения (formal.scope) верно передаёт текст утверждения" in result.verdict["assumptions"]


def test_wrong_region_named_in_the_claim_is_detected():
    """Оба наблюдения из region_b, утверждение о регионе A: до области утверждения это был пропуск."""
    def mutate(recs, doc):
        for oid in (SEP, OCT):
            recs[oid]["entity"]["region"] = "region_b"
    result = run(mutate)
    blocked(result, ax.CM, "CM-3", "fail")
    assert "[CM-4] базовый период 2026-09-01..2026-09-30 покрыт данными не полностью" in result.note(ax.CM)
    assert result.calcs == [] and result.evidence == []


@pytest.mark.parametrize("field, value, word", [
    ("variable", "wholesale_cost", "переменная wholesale_cost вместо retail_price"),
    ("entity", {"product": "товар X (синтетика), сорт 2", "region": "region_a"}, "товар «товар X (синтетика), сорт 2» вместо «товар X (синтетика)»"),
    ("entity", {"product": "товар X (синтетика)", "region": "region_b"}, "регион region_b вместо region_a"),
])
def test_one_input_from_another_series_is_named_and_not_used(field, value, word):
    def mutate(recs, doc):
        recs[SEP][field] = value
    result = run(mutate)
    blocked(result, ax.CM, "CM-4", "fail")
    assert word in result.note(ax.CM) and result.calcs == []


def test_year_over_year_claim_is_supported_when_the_scope_names_that_base():
    """База — октябрь прошлого года: с областью утверждения несмежная база допустима."""
    def mutate(recs, doc):
        moved(recs[SEP], {"start": "2025-10-01", "end": "2025-10-31"}, "2025-11-10T00:00:00Z")
        recs[CLAIM]["formal"]["scope"]["base_period"] = {"start": "2025-10-01", "end": "2025-10-31"}
    result = run(mutate)
    assert result.status == "supported_within_limits"
    assert result.evidence[0]["coverage"]["period"] == {"start": "2025-10-01", "end": "2026-10-31"}
    assert any("период 2026-10-01..2026-10-31 к периоду 2025-10-01..2025-10-31" in line for line in result.verdict["limits"])


def test_scope_is_authoritative_for_periods_of_different_length():
    """Если в тексте сравнивается неделя с месяцем и область это называет, данные проверяются по области."""
    week = {"start": "2026-10-01", "end": "2026-10-07"}

    def mutate(recs, doc):
        moved(recs[OCT], week, "2026-10-17T00:00:00Z")
        recs[CLAIM]["formal"]["scope"]["period"] = dict(week)
    assert run(mutate).status == "supported_within_limits"


def test_base_after_the_period_takes_roles_from_the_scope_not_from_dates():
    """Область называет базой более поздний период: роли берутся из области, порядок дат их не задаёт."""
    def mutate(recs, doc):
        recs[CLAIM]["formal"]["scope"].update(period=dict(SEP_PERIOD), base_period=dict(OCT_PERIOD))
        recs[CLAIM]["formal"]["value"] = -20.0                                    # (20000 - 25000) / 25000
    result = run(mutate)
    assert result.status == "supported_within_limits" and result.calcs[0]["inputs"] == [SEP, OCT]
    assert result.evidence[0]["coverage"]["period"] == {"start": "2026-09-01", "end": "2026-10-31"}


def test_evidence_coverage_is_derived_from_the_inputs():
    result = run()
    (evidence,) = result.evidence
    assert evidence["coverage"] == {"product": "товар X (синтетика)", "regions": ["region_a"],
                                    "period": {"start": "2026-09-01", "end": "2026-10-31"}}
    assert evidence["items"] == [SEP, OCT, result.calcs[0]["id"]]
    assert evidence["provenance"] == {"independence_group": "synthetic_fixture", "attestation": "none", "attested_by": None}


def test_scope_helpers():
    month = lambda s, e: {"start": s, "end": e}
    october = month("2026-10-01", "2026-10-31")
    assert sc.days(october) == 31 and sc.span(october) == "2026-10-01..2026-10-31"
    assert sc.inside(month("2026-10-01", "2026-10-07"), october) and sc.inside(october, october)
    assert not sc.inside(month("2026-09-30", "2026-10-07"), october) and not sc.inside(month("2026-10-25", "2026-11-01"), october)
    assert sc.overlap(october, month("2026-10-31", "2026-11-30")) and not sc.overlap(october, month("2026-11-01", "2026-11-30"))
    assert sc.gaps(october, [october]) == []
    assert sc.gaps(october, []) == [october]
    assert sc.gaps(october, [month("2026-10-08", "2026-10-14"), month("2026-10-01", "2026-10-07")]) == [month("2026-10-15", "2026-10-31")]
    assert sc.gaps(october, [month("2026-10-02", "2026-10-10"), month("2026-10-12", "2026-10-30")]) == [
        month("2026-10-01", "2026-10-01"), month("2026-10-11", "2026-10-11"), month("2026-10-31", "2026-10-31")]
    assert sc.gaps(october, [month("2026-10-01", "2026-10-20"), month("2026-10-05", "2026-10-10"), month("2026-10-21", "2026-10-31")]) == []
    assert sc.problems(SCOPE) == []
    assert sc.problems({**SCOPE, "period": month("2026-10-31", "2026-10-01")}) == ["период: начало 2026-10-31 позже конца 2026-10-01"]
    assert len(sc.problems({**SCOPE, "product": None, "regions": ["a", "b"], "base_period": None})) == 3


def test_selection_sorts_observations_into_period_base_and_outside():
    doc = w4_in()
    sep, oct_ = (next(r for r in doc["records"] if r["id"] == i) for i in (SEP, OCT))
    extra = obs_copy(oct_, "obs_price_b_oct", entity={"product": "товар X (синтетика)", "region": "region_b"})
    sel = sc.select(SCOPE, [extra, oct_, sep])
    assert [o["id"] for o in sel.current] == [OCT] and [o["id"] for o in sel.base] == [SEP]
    assert [(o["id"], why) for o, why in sel.outside] == [("obs_price_b_oct", ["регион region_b вместо region_a"])]
    assert sel.covered and sel.single and sc.missing_text(sel) == ""
    lonely = sc.select(SCOPE, [oct_])
    assert not lonely.covered and not lonely.single and lonely.gaps_base == [SEP_PERIOD]
    assert "базовый период: дни 2026-09-01..2026-09-30" in sc.missing_text(lonely)


def test_outside_listing_names_the_nearest_observations_and_counts_the_rest():
    doc = w4_in()
    oct_ = next(r for r in doc["records"] if r["id"] == OCT)
    far = [obs_copy(oct_, f"obs_far_{i}", variable="other", entity={"product": "другой", "region": "region_z"}) for i in range(6)]
    near = obs_copy(oct_, "obs_near", entity={"product": "товар X (синтетика)", "region": "region_b"})
    text = sc.outside_text(sc.select(SCOPE, [*far, near]))
    assert text.startswith("obs_near: регион region_b вместо region_a;") and text.endswith("; и ещё 3")


def test_unit_helpers():
    assert ax.canon_unit(" Процентов ") == "процент" and ax.canon_unit("п.п.") == "процентный пункт"
    assert ax.canon_unit("UZS / кг") == "UZS / кг" != ax.canon_unit("UZS/кг")    # незнакомые единицы сравниваются буквально
    assert ax.result_unit("pct_change", "UZS/кг") == "процент"
    assert ax.result_unit("difference", "UZS/кг") == "UZS/кг"
    assert ax.result_unit("difference", "%") == "процентный пункт"
    with pytest.raises(ValueError):
        ax.result_unit("ratio", "UZS/кг")


# ---------- causal_interpretation ----------

def test_ci1_descriptive_claim_makes_no_causal_inference():
    result = run()
    assert result.axis(ax.CI) == "not_applicable" and "[CI-1]" in result.note(ax.CI)


def test_ci2_claim_tied_to_hypotheses_is_outside_scope():
    def mutate(recs, doc):
        recs[CLAIM]["hypothesis_ids"] = ["hyp_cost"]
        doc["records"].append(hypothesis_record("hyp_cost"))
    result = run(mutate)
    blocked(result, ax.CI, "CI-2", "not_assessed")
    assert result.axis(ax.FC) == "pass"                                          # число сходится, вердикт не определённый
    assert result.records["hyp_cost"]["type"] == "hypothesis"                    # запись гипотезы передана дальше без изменений


@pytest.mark.parametrize("text", [
    "Розничная цена товара X в регионе A в октябре выросла на 25% к сентябрю из-за роста издержек.",
    "Цена выросла на 25% ВСЛЕДСТВИЕ изменения поведения продавцов.",
    "Рост цены на 25% стал причиной падения продаж.",
    "Цена выросла на 25%, что указывает на сговор продавцов.",
    "Рост цены на 25% — нарушение, цена монопольно высокая.",
])
def test_ci3_causal_or_evaluative_wording_blocks_a_determinate_verdict(text):
    def mutate(recs, doc):
        recs[CLAIM]["text"] = text
    result = run(mutate)
    blocked(result, ax.CI, "CI-3", "not_assessed")
    assert result.axis(ax.FC) == "pass"                                          # число сходится, вердикт всё равно не определённый
    written = " ".join([result.note(ax.CI), result.verdict["blocking_reason"], *result.verdict["limits"]]).casefold()
    assert not any(marker in written for marker in ax.LEGAL_MARKERS)             # найденное слово в вердикт не переносится


def test_ci3_refutation_is_also_withheld_for_causal_wording():
    def mutate(recs, doc):
        recs[CLAIM]["text"] = "Цена выросла на 30% из-за роста издержек."
        recs[CLAIM]["formal"]["value"] = 30.0
    result = run(mutate)
    assert result.status == "non_identifiable" and result.axis(ax.FC) == "fail"


def test_ci4_other_claim_types_are_not_assessed_by_the_rule():
    claim = deepcopy(next(r for r in w4_in()["records"] if r["id"] == CLAIM))
    claim["claim_type"] = "explanation_necessity"
    (finding,) = ax.rule_causal(ax.Context(claim=claim))
    assert (finding.rule, finding.result) == ("CI-4", "not_assessed")


# ---------- ось без правила, сведение результатов, статус ----------

@pytest.mark.parametrize("axis", ax.AXES)
def test_axis_without_a_rule_is_not_assessed_and_forbids_support(axis):
    """Убираем правила одной оси: она получает not_assessed, поддержки нет даже при совпавшем числе."""
    doc = w4_in()
    claim = next(r for r in doc["records"] if r["id"] == CLAIM)
    observations = [r for r in doc["records"] if r["type"] == "observation"]
    pre = {k: v for k, v in ax.PRE_CALC_RULES.items() if k != axis}
    post = {k: v for k, v in ax.POST_CALC_RULES.items() if k != axis}
    result = engine.verify_claim(deepcopy(claim), observations, {r["id"] for r in doc["records"]},
                                 as_of="2026-11-12T09:00:00Z", pre_rules=pre, post_rules=post)
    verdict = result["verdict"]
    assert verdict["axes"][axis] == {"result": "not_assessed", "note": "[нет правила] для оси не применено ни одно правило"}
    assert result["status"] == "non_identifiable" != "supported_within_limits"
    assert result["claim"]["epistemic_status"] == "unverified"
    out = {"schema_version": SCHEMA_VERSION, "stream": "w4", "direction": "out",
           "records": [*observations, *(r for r in (result["calculation"], result["evidence"]) if r), result["claim"], verdict]}
    assert validate(out) == []


def test_combine_takes_the_worst_result_and_keeps_every_note():
    F = ax.Finding
    axes = ax.combine([F(ax.DQ, "DQ-1", "pass", "a"), F(ax.DQ, "DQ-3", "fail", "b"), F(ax.DQ, "DQ-5", "pass", "c"),
                       F(ax.SS, "SS-1", "not_applicable", "d"), F(ax.CM, "CM-1", "pass", "e"), F(ax.CM, "CM-0", "not_assessed", "f"),
                       F(ax.CI, "CI-1", "not_applicable", "g"), F(ax.CI, "X", "pass", "h"), F(ax.FC, "CM-7", None, "только пояснение")])
    assert axes[ax.DQ] == {"result": "fail", "note": "[DQ-1] a; [DQ-3] b; [DQ-5] c"}
    assert axes[ax.SS]["result"] == "not_applicable" and axes[ax.CM]["result"] == "not_assessed" and axes[ax.CI]["result"] == "pass"
    assert axes[ax.FC]["result"] == "not_assessed" and axes[ax.SA]["result"] == "not_assessed"       # пояснение — не результат


def test_status_rule_over_all_axis_combinations():
    """ST-2..ST-4 перебором: 4^6 сочетаний результатов осей и три состояния сравнения значения."""
    results = ("pass", "fail", "not_assessed", "not_applicable")
    clean = ("pass", "not_applicable")
    for combo in itertools.product(results, repeat=6):
        axes = {a: {"result": r, "note": ""} for a, r in zip(ax.AXES, combo)}
        others_clean = all(axes[a]["result"] in clean for a in OTHERS)
        for value_verdict in (None, True, False):
            status = ax.decide(axes, value_verdict)
            if all(r in clean for r in combo) and axes[ax.FC]["result"] == "pass":
                assert status == "supported_within_limits"
            elif others_clean and axes[ax.FC]["result"] == "fail" and value_verdict is False:
                assert status == "refuted"
            else:
                assert status == "non_identifiable"
            if status == "supported_within_limits":
                assert "fail" not in combo and "not_assessed" not in combo


# ---------- документ правил ----------

RULE_ID = re.compile(r"\b(?:SEL|SA|DQ|FC|SS|CM|CI|RD|ST|UPD)-\d\b")


def test_every_documented_rule_is_implemented_and_tested():
    documented = set(RULE_ID.findall((ROOT / "mc_proof" / "axes.md").read_text(encoding="utf-8")))
    code = "".join((ROOT / "mc_proof" / name).read_text(encoding="utf-8") for name in ("axes.py", "engine.py"))
    tests = "".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "mc_proof" / "tests").glob("test_*.py")))
    implemented = set(RULE_ID.findall(code))
    assert len(documented) >= 40
    assert documented == implemented, (sorted(documented - implemented), sorted(implemented - documented))
    assert documented <= set(RULE_ID.findall(tests)), sorted(documented - set(RULE_ID.findall(tests)))
