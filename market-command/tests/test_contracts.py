"""Тесты контрактов v0. Запуск из корня репозитория: pytest -q"""
from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy
from math import exp, lgamma, log
from pathlib import Path

import pytest

from mc_contracts import build_fixtures as bf
from mc_contracts import calc
from mc_contracts.hashing import content_hash
from mc_contracts.validate import CODES, codes, validate

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "fixtures"
STOPS = ["protocol_complete", "budget_exhausted", "noise_limited", "data_unavailable", "non_identifiable", "model_rejected", "proxy_limited"]


@pytest.fixture(scope="session", autouse=True)
def _fixtures_on_disk():
    bf.main()


def load(rel: str) -> dict:
    return json.loads((FIX / rel).read_text(encoding="utf-8"))


def messages(doc) -> list[str]:
    return [str(i) for i in validate(doc)]


def rebuilt(mutate, base="bundle_valid") -> dict:
    b = deepcopy(bf.named(base))
    mutate(b)
    bf.reseal(b)
    bf.rechain(b)
    return b


# ---------- корректные пакеты и передачи ----------

VALID_FILES = [*bf.VALID, "bundle_with_revision", "bundle_joint_resolved"]


@pytest.mark.parametrize("name", VALID_FILES)
def test_valid_bundles_have_no_issues(name):
    assert messages(load(f"valid/{name}.json")) == []


def test_fixtures_are_reproducible_byte_for_byte():
    before = {str(p.relative_to(FIX)): p.read_bytes() for p in FIX.rglob("*.json")}
    bf.main()
    after = {str(p.relative_to(FIX)): p.read_bytes() for p in FIX.rglob("*.json")}
    assert before == after


STREAM_DOCS, STREAM_EXPECTED = bf.build_streams()


@pytest.mark.parametrize("name", sorted(STREAM_DOCS))
def test_stream_handoffs_validate(name):
    assert messages(load(f"streams/{name}.json")) == []


def test_stream_expected_json_matches_generator():
    assert load("streams/expected.json") == STREAM_EXPECTED


# ---------- нарушения: ровно один ожидаемый код на файл ----------

EXPECTED = {name + ".json": code for name, (code, _) in bf.build_invalid().items()}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_invalid_fixture_yields_exactly_expected_codes(name):
    assert codes(load(f"invalid/{name}")) == set(EXPECTED[name])


def test_expected_json_matches_generator():
    assert load("invalid/expected.json") == EXPECTED


def test_every_error_code_has_a_fixture():
    assert {c for cs in EXPECTED.values() for c in cs} == set(CODES)


# ---------- R1–R7: статус и условие остановки выводятся из записей ----------

@pytest.mark.parametrize("name", list(bf.VALID))
def test_question_status_and_stop_follow_from_records(name):
    b = load(f"valid/{name}.json")
    status, stop = bf.VALID[name]["expect"]
    verdict = next(r for r in b["records"] if r["id"] == "vrd_cost_only")
    assert (verdict["status"], b["journal"][-1]["stop_condition"]) == (status, stop)


@pytest.mark.parametrize("name", VALID_FILES)
@pytest.mark.parametrize("stop", STOPS)
def test_any_other_stop_condition_is_rejected(name, stop):
    b = deepcopy(load(f"valid/{name}.json"))
    if b["journal"][-1]["stop_condition"] == stop:
        return
    b["journal"][-1]["stop_condition"] = stop
    bf.rechain(b)
    assert codes(b) == {"E_STOP"}


QUESTION_STATUSES = ["resolved_within_limits", "insufficient_evidence", "non_identifiable", "model_rejected"]


@pytest.mark.parametrize("name", VALID_FILES)
@pytest.mark.parametrize("status", QUESTION_STATUSES)
def test_any_other_question_status_is_rejected(name, status):
    b = deepcopy(load(f"valid/{name}.json"))
    live = "vrd_cost_only_v2" if name == "bundle_with_revision" else "vrd_cost_only"
    v = bf.rec(b, live)
    if v["status"] == status:
        return
    v["status"] = status
    bf.reseal(b)
    assert "E_VERDICT_RULE" in codes(b)


@pytest.mark.parametrize("label", sorted(bf.W3_CASES))
def test_w3_conformance_vectors(label):
    want = STREAM_EXPECTED[f"w3.in.{label}.json"]
    out = load(f"streams/{want['reference_output']}")
    verdict = next(r for r in out["records"] if r["type"] == "verdict")
    assert (verdict["status"], out["stop_condition"]) == (want["status"], want["stop_condition"])
    # входной файл не содержит решения: гипотезы открыты, измерение не выполнено
    given = load(f"streams/w3.in.{label}.json")
    assert all(r["state"] == "open" for r in given["records"] if r["type"] == "hypothesis")
    assert not [r for r in given["records"] if r["type"] == "verdict"]


def test_handoff_with_wrong_stop_condition_is_rejected():
    doc = deepcopy(load("streams/w3.out.base.json"))
    doc["stop_condition"] = "protocol_complete"
    assert codes(doc) == {"E_STOP"}


def test_resolution_after_new_measurement():
    b = load("valid/bundle_with_revision.json")
    v = bf.rec(b, "vrd_cost_only_v2")
    assert (v["status"], v["answer"], b["journal"][-1]["stop_condition"]) == (
        "resolved_within_limits", "conduct_changed", "protocol_complete")


def test_noise_widens_outcome_instead_of_forcing_a_sign():
    b = load("valid/bundle_noise_limited.json")
    m = bf.rec(b, "msr_wholesale_cost")
    assert sorted(m["outcome"]["labels"]) == ["flat", "up"]
    assert all(r["state"] == "consistent" for r in b["records"] if r["type"] == "hypothesis")


# ---------- S1: применимость статистической гарантии ----------

def test_both_refusal_statuses_are_present_and_distinct():
    b = load("valid/bundle_valid.json")
    insufficient, blocked = bf.rec(b, "vrd_detector_fnr"), bf.rec(b, "vrd_cost_only")
    assert insufficient["status"] == "insufficient_evidence"
    assert insufficient["what_would_suffice"]["required_n"] == 1033
    assert insufficient["blocking_reason"] is None
    assert blocked["status"] == "non_identifiable"
    assert blocked["blocking_reason"] and blocked["what_would_suffice"] is None
    assert blocked["measurements_that_would_identify"] == ["msr_firm_margin"]


def test_supported_detector_claim_needs_enough_data_and_verified_protocol():
    b = load("valid/bundle_blindspot_supported.json")
    v = bf.rec(b, "vrd_detector_fnr")
    assert v["status"] == "supported_within_limits"
    assert bf.rec(b, "calc_support_pvalue")["output"]["value"] <= 0.05 < bf.rec(load("valid/bundle_valid.json"), "calc_support_pvalue")["output"]["value"]


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize("status", ["declared", "violated", "not_checked"])
def test_unverified_protocol_precondition_withdraws_the_guarantee(index, status):
    def mutate(b):
        bf.rec(b, "vrd_detector_fnr")["error_control"]["preconditions"][index].update(status=status, evidence_ref=None)
    assert codes(rebuilt(mutate, "bundle_blindspot_supported")) == {"E_VERDICT_RULE"}


def test_reference_procedure_may_be_declared_but_not_violated():
    def mutate(b):
        bf.rec(b, "vrd_detector_fnr")["error_control"]["preconditions"][3].update(status="violated")
    assert codes(rebuilt(mutate, "bundle_blindspot_supported")) == {"E_VERDICT_RULE"}


def test_violated_protocol_with_refusal_is_accepted():
    """Нарушение протокола не обязано давать ошибку вывода: корректный исход — отказ от гарантии."""
    def mutate(b):
        v = bf.rec(b, "vrd_detector_fnr")
        v["error_control"]["preconditions"][1].update(status="violated", evidence_ref=bf.PROTOCOL_CHECK)
        v["status"] = "insufficient_evidence"
        v["axes"]["statistical_sufficiency"] = {"result": "fail", "note": "выборка не совпала с зафиксированным жребием"}
        v["what_would_suffice"] = {"description": "Новая выборка по зафиксированному протоколу.",
                                   "measurement_ids": ["msr_audit_extension"], "required_n": None,
                                   "required_n_calculation_id": None}
        bf.rec(b, "clm_detector_fnr")["epistemic_status"] = "unverified"
    assert validate(rebuilt(mutate, "bundle_blindspot_supported")) == []


# ---------- отдельные правила ----------

TAMPER = {
    "observation": lambda r: r.__setitem__("unit", r["unit"] + " (изм.)"),
    "calculation": lambda r: r["output"].__setitem__("unit", r["output"]["unit"] + " (изм.)"),
    "evidence": lambda r: r["coverage"].__setitem__("product", "другой товар"),
    "claim": lambda r: r.__setitem__("text", r["text"] + " Дополнено."),
    "hypothesis": lambda r: r.__setitem__("label", r["label"] + " (изм.)"),
    "measurement": lambda r: r.__setitem__("description", r["description"] + " Дополнено."),
    "verdict": lambda r: r["limits"].append("ограничение дописано задним числом"),
}


def test_every_record_is_tamper_evident_and_closed_to_extra_fields():
    base = bf.named("bundle_valid")
    assert {r["type"] for r in base["records"]} == set(TAMPER)
    for i, r in enumerate(base["records"]):
        b = deepcopy(base)
        b["records"][i]["undeclared_field"] = 1
        assert codes(b) == {"E_SCHEMA"}, r["id"]
        b = deepcopy(base)
        TAMPER[r["type"]](b["records"][i])
        assert codes(b) == {"E_HASH"}, r["id"]


def test_external_wrong_claim_can_be_refuted_cleanly():
    def mutate(b):
        bf.rec(b, "clm_price_rise")["formal"]["value"] = 30.0
        v = bf.rec(b, "vrd_price_rise")
        v["status"] = "refuted"
        v["axes"]["formula_correctness"] = {"result": "fail", "note": "пересчёт даёт 25%, заявлено 30%"}
    assert validate(rebuilt(mutate)) == []


def test_unverified_external_claim_may_lack_calculation_but_cannot_be_supported():
    def mutate(b):
        c = bf.rec(b, "clm_price_rise")
        c["calculation_id"], c["epistemic_status"] = None, "unverified"
    found = codes(rebuilt(mutate))
    assert "E_CALC_REQUIRED" not in found
    assert found == {"E_EPISTEMIC", "E_VERDICT_RULE"}


def test_error_corrected_entry_permits_revision_without_new_observations():
    b = bf.build_revision(new_evidence=False)
    assert codes(b) == {"E_REVISION"}
    bf.add_entry(b, "2026-11-13T11:30:00Z", "error_corrected", ["vrd_cost_only"],
                 "исправлена формулировка блокирующей причины")
    b["journal"].sort(key=lambda e: (e["at"], e["action"] == "stopped"))
    bf.rechain(b)
    assert validate(b) == []


def test_nonexistent_date_is_schema_error():
    b = deepcopy(bf.named("bundle_valid"))
    bf.rec(b, "obs_price_a_oct")["observed_period"]["end"] = "2026-10-32"
    bf.reseal(b)
    assert codes(b) == {"E_SCHEMA"}


def test_content_hash_ignores_only_its_own_field():
    r = bf.named("bundle_valid")["records"][0]
    assert content_hash(r) == r["content_hash"]
    assert content_hash({**r, "content_hash": "sha256:" + "f" * 64}) == r["content_hash"]


def test_cli_exit_codes():
    def run(rel):
        return subprocess.run([sys.executable, "-m", "mc_contracts.validate", str(FIX / rel)],
                              cwd=ROOT, capture_output=True, text=True)
    ok, bad = run("valid/bundle_valid.json"), run("invalid/E_PIT__calculation_uses_future_observation.json")
    assert ok.returncode == 0 and ok.stdout.strip() == "OK"
    assert bad.returncode == 1 and bad.stdout.startswith("E_PIT ")


# ---------- расчёты: независимая сверка ----------

def test_descriptive_functions():
    assert calc.pct_change([25000, 20000], {}) == 25.0
    assert calc.pass_through([25000, 20000, 19000, 15000], {}) == 1.25
    assert calc.difference([0.136, 0.12], {}) == pytest.approx(0.016, abs=1e-15)
    assert calc.jevons_index([25000, 20000, 21000, 20000], {"base": 100}) == pytest.approx(100 * (1.25 * 1.05) ** 0.5, rel=1e-12)
    assert calc.fnr_threshold_count([100], {"tau": 0.2}) == 25
    assert calc.fnr_threshold_count([99], {"tau": 0.2}) == 24


@pytest.mark.parametrize("x, dead, noise, want", [
    (26.7, 2.0, 0.0, {"up"}), (-6.7, 2.0, 0.0, {"down"}), (1.3, 2.0, 0.0, {"flat"}),
    (2.0, 2.0, 0.0, {"flat"}), (-2.0, 2.0, 0.0, {"flat"}), (2.0001, 2.0, 0.0, {"up"}),
    (1.3, 2.0, 1.5, {"flat", "up"}), (-1.3, 2.0, 1.5, {"down", "flat"}), (0.0, 2.0, 5.0, {"down", "flat", "up"}),
    (9.0, 2.0, 1.5, {"up"}), (0.0, 0.0, 0.0, {"flat"}),
])
def test_outcome_set_sign(x, dead, noise, want):
    mask = calc.outcome_set_sign([x], {"dead_zone": dead, "noise_halfwidth": noise})
    assert calc.decode_sign_mask(mask) == want


def _log_pmf(N, M, n, j):
    """Независимая реализация через логарифмы гамма-функции (не использует calc)."""
    def lc(a, b):
        return lgamma(a + 1) - lgamma(b + 1) - lgamma(a - b + 1)
    return lc(M, j) + lc(N - M, n - j) - lc(N, n)


def _cdf_float(N, M, n, k):
    lo, hi = max(0, n - (N - M)), min(k, M, n)
    return sum(exp(_log_pmf(N, M, n, j)) for j in range(lo, hi + 1))


def test_hypergeometric_functions_against_independent_implementation():
    N0, alpha = 9500, 0.05
    for n, k in ((300, 0), (300, 2), (1000, 5), (2500, 40)):
        m_u = calc.hypergeom_upper_bound([N0, n, k], {"alpha": alpha})
        assert _cdf_float(N0, m_u, n, k) > alpha
        assert _cdf_float(N0, m_u + 1, n, k) <= alpha
    for m_star, k in ((25, 0), (25, 3), (60, 0)):
        need = calc.hypergeom_min_n_support([N0, m_star], {"alpha": alpha, "k": k})
        assert _cdf_float(N0, m_star + 1, need, k) <= alpha
        assert _cdf_float(N0, m_star + 1, need - 1, k) > alpha
    p = calc.hypergeom_support_pvalue([N0, 300, 0, 25], {})
    assert p == pytest.approx(exp(sum(log((N0 - 26 - i) / (N0 - i)) for i in range(300))), rel=1e-9)
    assert calc.hypergeom_refute_pvalue([N0, 300, 0, 25], {}) == 1.0
    assert calc.hypergeom_refute_pvalue([N0, 300, 5, 25], {}) == pytest.approx(1 - _cdf_float(N0, 25, 300, 4), rel=1e-7)


def test_audit_size_matches_earlier_independent_study():
    # N0=9500, T1=100, FNR<=20% -> m*=25; при k=0 ранее независимо получено n=1033
    assert calc.hypergeom_min_n_support([9500, 25], {"alpha": 0.05, "k": 0}) == 1033


def _binom_cdf_lgamma(x, n, p):
    return sum(exp(lgamma(n + 1) - lgamma(j + 1) - lgamma(n - j + 1) + j * log(p) + (n - j) * log(1 - p))
               for j in range(x + 1))


@pytest.mark.parametrize("x, n", [(0, 30), (0, 299), (1, 473), (4, 1000), (12, 200), (3, 76),
                                  (411, 500), (1000, 10000), (72, 600), (9990, 10000), (5000, 10000)])
def test_clopper_pearson_upper_against_independent_implementation(x, n):
    u = calc.clopper_pearson_upper([x, n], {"alpha": 0.05})
    assert _binom_cdf_lgamma(x, n, u) == pytest.approx(0.05, rel=1e-6)
    assert u > x / n, "граница обязана быть строго выше точечной доли"
    if x == 0:
        assert u == pytest.approx(1 - 0.05 ** (1 / n), rel=1e-9)


def test_clopper_pearson_upper_covers_in_simulation():
    """Независимо от формул: доля прогонов, где граница ниже истинной доли, не превышает alpha заметно."""
    import random
    rng = random.Random(11)
    n, p, runs, miss = 400, 0.8, 600, 0
    for _ in range(runs):
        x = sum(rng.random() < p for _ in range(n))
        miss += calc.clopper_pearson_upper([x, n], {"alpha": 0.05}) < p
    assert miss / runs <= 0.08


def test_calc_rejects_bad_inputs():
    for fn, inputs, params in (("pct_change", [1, 0], {}), ("pass_through", [2, 1, 3, 3], {}),
                               ("jevons_index", [1, 2, 3], {}), ("hypergeom_upper_bound", [10, 20, 0], {"alpha": 0.05}),
                               ("hypergeom_upper_bound", [10, 5, 0], {}), ("mean", [], {}),
                               ("outcome_set_sign", [1.0], {"dead_zone": 2.0}),
                               ("clopper_pearson_upper", [5, 3], {"alpha": 0.05}), ("nope", [1], {})):
        with pytest.raises(calc.CalcError):
            calc.compute(fn, calc.VERSION, inputs, params)


def test_nan_is_schema_error_not_a_crash():
    b = deepcopy(bf.named("bundle_valid"))
    bf.rec(b, "obs_price_a_oct")["value"] = float("nan")
    assert codes(b) == {"E_SCHEMA"}


# ---------- редакция 0.3.0: совместные исходы, канонический список, заместитель, область, семейство прогонов ----------

def _open_publicly(*ids):
    def f(b):
        for rid in ids:
            bf.rec(b, rid).update(availability="available_public", status="candidate")
    return f


def test_r3_continues_with_measurement_that_is_informative_only_jointly():
    """Ни объём, ни маржа в одиночку пару не различают, но оба входят в M*: остановка преждевременна."""
    b = rebuilt(_open_publicly("msr_sales_volume", "msr_firm_margin"), base="bundle_joint_pair")
    text = "\n".join(messages(b))
    assert codes(b) == {"E_STOP", "E_VERDICT_RULE"}
    assert "msr_firm_margin" in text and "msr_sales_volume" in text


def test_budget_exhausted_names_whole_canonical_list_including_gated_measurement():
    def mutate(b):
        _open_publicly("msr_firm_margin")(b)
        b["case"]["budget"]["amount"] = 4
    text = "\n".join(messages(rebuilt(mutate, base="bundle_joint_pair")))
    assert "должен быть insufficient_evidence" in text
    assert "budget_exhausted" in text


def test_two_sign_measurements_of_one_variable_are_rejected():
    b = rebuilt(lambda b: bf.rec(b, "msr_sales_volume").update(variable="firm_unit_margin_share"))
    assert "E_MSR_STATE" in codes(b)
    assert any("уже измеряется" in m for m in messages(b))


def test_proxy_outcome_is_recorded_but_eliminates_nothing():
    b = bf.named("bundle_proxy")
    msr = bf.rec(b, "msr_wholesale_cost")
    assert msr["indicator"] == "proxy" and msr["status"] == "executed" and msr["outcome"]["labels"] == ["up"]
    assert all(r["state"] == "consistent" for r in b["records"] if r["type"] == "hypothesis")
    assert messages(b) == []


def test_resolved_verdict_on_proxy_evidence_is_rejected():
    """С заместителем вместо прямого показателя определённый ответ по вопросу не выводится."""
    def mutate(b):
        v = bf.rec(b, "vrd_cost_only")
        v.update(status="resolved_within_limits", answer="conduct_changed", what_would_suffice=None)
    assert "E_VERDICT_RULE" in codes(rebuilt(mutate, base="bundle_proxy"))


def _second_run(family_first, family_second, alpha_first=0.05):
    def f(b):
        live = bf.rec(b, "vrd_detector_fnr")
        first = deepcopy(live)
        first["id"] = "vrd_detector_fnr_first"
        first["error_control"].update(family_size=family_first, alpha=alpha_first)
        live["error_control"]["family_size"] = family_second
        live["supersedes"] = "vrd_detector_fnr_first"
        b["records"].append(first)
    return f


def test_s2_rerun_without_family_correction_is_rejected():
    text = "\n".join(messages(rebuilt(_second_run(1, 1), base="bundle_blindspot_supported")))
    assert "семейство прогонов" in text


def test_s2_rerun_with_shared_family_passes_the_family_rule():
    text = "\n".join(messages(rebuilt(_second_run(2, 2), base="bundle_blindspot_supported")))
    assert "семейство прогонов" not in text and "разные alpha" not in text


def test_s2_runs_with_different_alpha_are_rejected():
    text = "\n".join(messages(rebuilt(_second_run(2, 2, alpha_first=0.1), base="bundle_blindspot_supported")))
    assert "разные alpha" in text


def test_scope_two_adjacent_weeks_do_not_support_month_on_month_claim():
    """Наблюдения за последнюю неделю сентября и первую неделю октября не покрывают два месяца."""
    def mutate(b):
        bf.rec(b, "obs_price_a_sep")["observed_period"] = {"start": "2026-09-24", "end": "2026-09-30"}
        bf.rec(b, "obs_price_a_oct")["observed_period"] = {"start": "2026-10-01", "end": "2026-10-07"}
    b = rebuilt(mutate)
    assert "E_SCOPE" in codes(b)
    assert any("не покрывают" in m for m in messages(b))


def test_scope_weekly_observations_covering_whole_months_are_accepted():
    def mutate(b):
        bf.rec(b, "clm_price_rise")["formal"]["scope"].update(
            period={"start": "2026-10-01", "end": "2026-10-07"}, base_period={"start": "2026-09-24", "end": "2026-09-30"})
        bf.rec(b, "obs_price_a_sep")["observed_period"] = {"start": "2026-09-24", "end": "2026-09-30"}
        bf.rec(b, "obs_price_a_oct")["observed_period"] = {"start": "2026-10-01", "end": "2026-10-07"}
    assert "E_SCOPE" not in codes(rebuilt(mutate))


def test_scope_is_required_for_refutation_by_recomputation():
    def mutate(b):
        bf.rec(b, "clm_price_rise")["formal"].update(value=30.0, scope=None)
        bf.rec(b, "vrd_price_rise")["status"] = "refuted"
    assert "E_SCOPE" in codes(rebuilt(mutate))


def test_refutation_with_failed_formula_axis_still_needs_scope():
    """0.3.1: проваленная ось расчёта не освобождает опровержение от проверки области."""
    def mutate(b):
        bf.rec(b, "clm_price_rise")["formal"].update(value=30.0, scope=None)
        v = bf.rec(b, "vrd_price_rise")
        v["status"] = "refuted"
        v["axes"]["formula_correctness"] = dict(v["axes"]["formula_correctness"], result="fail")
    assert codes(rebuilt(mutate)) == {"E_SCOPE"}


def test_refutation_through_failed_coverage_axis_needs_no_scope():
    def mutate(b):
        bf.rec(b, "clm_price_rise")["formal"]["scope"] = None
        v = bf.rec(b, "vrd_price_rise")
        v["status"] = "refuted"
        v["axes"]["coverage_match"] = dict(v["axes"]["coverage_match"], result="fail")
    assert codes(rebuilt(mutate)) == set()


def test_handoff_declaring_stop_while_r3_requires_measurement_is_premature():
    """0.3.2, находка W7 Q59: в передаче без журнала объявленная остановка при R3 — E_STOP."""
    doc = deepcopy(bf.build_streams()[0]["w3.out.joint_pair"])
    for r in doc["records"]:
        if r["id"] in ("msr_sales_volume", "msr_firm_margin"):
            r.update(availability="available_public", status="candidate")
    doc["records"] = [bf.seal(r) for r in doc["records"] if r["id"] != "vrd_cost_only"]
    assert codes(doc) == {"E_STOP"}
    doc.pop("stop_condition")
    assert codes(doc) == set()
