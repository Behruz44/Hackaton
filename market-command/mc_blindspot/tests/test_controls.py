"""Тесты отрицательных контролей и точного перебора BLINDSPOT для процедуры из двух прогонов.

Ожидаемые вероятности получены независимо от проверяемого кода: рациональной арифметикой
(helpers.pmf, helpers.family_wrong_probability) и расчётом через логарифмы гамма-функции.
"""
from __future__ import annotations

import json
from fractions import Fraction
from math import comb, exp, lgamma

import pytest

from mc_contracts import calc
from mc_contracts.validate import validate

from mc_blindspot import controls, protocol
from mc_blindspot.verdict import DEFINITE, FAMILY_COUNTED, stat_status, verdicts

from .helpers import ROOT, family_wrong_probability, pmf, statuses

EVIDENCE = ROOT / "evidence" / "w5"
N0, M_STAR = 9500, 25
HALF, FULL = Fraction(1, 40), Fraction(1, 20)          # alpha / 2 и alpha при alpha = 1/20
FAMILY_RUNS = {
    "family_of_two": [(300, HALF), (1255, HALF)],
    "first_run_at_full_alpha": [(300, FULL), (1255, HALF)],
    "both_runs_at_full_alpha": [(300, FULL), (1033, FULL)],
}


def dumped(doc) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def registry_calls(node):
    """Все числа отчёта, оформленные как вызовы функций реестра."""
    if isinstance(node, dict):
        if {"function", "inputs", "params", "output"} <= set(node):
            yield node
        for value in node.values():
            yield from registry_calls(value)
    elif isinstance(node, list):
        for value in node:
            yield from registry_calls(value)


def family(reports, variant):
    return next(f for f in reports["exact"]["families"] if f["variant"] == variant)


# ---------- нарушения, обнаружимые протоколом ----------

@pytest.mark.parametrize("kind", list(controls.KINDS))
def test_every_planted_violation_is_detected_and_no_definite_verdict_is_issued(reports, kind):
    block = reports["negative"]["detectable_by_protocol"][kind]
    target, variants = controls.KINDS[kind]
    assert block["cases"] >= 50
    assert block["detected"] == block["cases"]
    assert block["definite_verdicts"] == 0
    assert block["refused_with_new_sample_request"] == block["cases"]
    assert block["outputs_passed_validator"] == block["cases"]
    assert set(block["by_variant"]) == set(variants)
    for row in block["rows"]:
        assert row["target_violated"] and target in row["violated"]
        assert row["status"] == "insufficient_evidence" and row["new_sample_requested"]
        assert row["family_size"] == 2 and row["validator_issues"] == 0


@pytest.mark.parametrize("kind", list(controls.KINDS))
def test_violations_are_planted_in_both_runs_of_the_family(reports, kind):
    block = reports["negative"]["detectable_by_protocol"][kind]
    assert block["planted_in_first_run"] >= 25 and block["planted_in_repeat_run"] >= 25
    assert block["planted_in_first_run"] + block["planted_in_repeat_run"] == block["cases"]
    # Повторному прогону всегда предшествует честный первый прогон с отказом.
    assert block["first_run_refusals_before_repeat_run"] == block["planted_in_repeat_run"]
    by_variant_and_stage = {(row["variant"], row["stage"]) for row in block["rows"]}
    assert by_variant_and_stage == {(v, s) for v in controls.KINDS[kind][1] for s in (1, 2)}
    assert {(row["direction"], row["stage"]) for row in block["rows"]} == {
        (d, s) for d in ("support", "refute") for s in (1, 2)}


@pytest.mark.parametrize("kind", list(controls.KINDS))
def test_planted_cases_would_be_definite_without_the_violation(reports, kind):
    """Отказ вызван обнаруженным нарушением, а не нехваткой данных."""
    block = reports["negative"]["detectable_by_protocol"][kind]
    assert block["clean_protocol_all_verified_and_definite"] == block["cases"]
    assert block["definite_if_protocol_check_ignored"] == block["cases"]
    assert {row["direction"] for row in block["rows"]} == {"support", "refute"}


def test_family_rule_s2_violations_get_no_verdict_in_every_case(reports):
    """Правило S2: BLINDSPOT сам отказывается выдавать вердикт — выход не создаётся ни в одном случае."""
    block = reports["negative"]["detectable_with_prior_run"][controls.FAMILY_KIND]
    assert block["cases"] >= 50
    assert block["detected"] == block["refused_without_output"] == block["cases"]
    assert block["verdicts_issued"] == 0 and block["definite_verdicts"] == 0
    # Отказ вызван правилом семейства, а не нехваткой данных и не нарушением протокола.
    assert block["clean_family_all_verified_and_definite"] == block["cases"]
    assert block["definite_if_family_rule_ignored"] == block["cases"]
    assert block["protocol_check_of_refused_run_all_verified"] == block["cases"]
    assert block["prior_verdicts_all_refusals"] == block["cases"]
    assert set(block["by_variant"]) == set(controls.FAMILY_VARIANTS)
    assert min(block["by_variant"].values()) >= 12
    assert block["refusals_by_reason"] == {"level_spent": block["cases"] - block["by_variant"]["repeat_run_with_other_alpha"],
                                           "other_alpha": block["by_variant"]["repeat_run_with_other_alpha"]}
    assert block["issued_share_upper_bound"]["inputs"] == [0, block["cases"]]
    assert {row["direction"] for row in block["rows"]} == {"support", "refute"}
    for row in block["rows"]:
        assert row["refused"] is True and row["verdict_issued"] is False
        prior = row["prior_verdicts"]
        spent = sum(Fraction(1, v["family_size"]) for v in prior)       # независимый пересчёт суммы по S2
        design = row["design_of_refused_run"]
        if row["variant"] == "repeat_run_with_other_alpha":
            assert row["reason"] == "other_alpha" and design["alpha"] != prior[0]["alpha"] and spent < 1
        else:
            assert row["reason"] == "level_spent" and spent == 1 and design["alpha"] == prior[0]["alpha"]
            assert spent + Fraction(1, design["family_size"]) > 1
        assert len(prior) == (2 if row["variant"] == "third_run_without_recount" else 1)


def test_family_rule_case_refuses_through_the_same_entry_point_as_the_cli():
    """Один случай каждого варианта заново, без отчёта: отказ — это FamilyRuleError, подкласс ошибки входа."""
    from mc_blindspot.verdict import FamilyRuleError, InputError
    assert issubclass(FamilyRuleError, InputError)
    seen = set()
    for index in range(len(controls.FAMILY_VARIANTS)):
        row = controls.run_family_case(index)
        seen.add(row["variant"])
        assert row["refused"] and not row["verdict_issued"] and row["clean_family_status"] in DEFINITE
    assert seen == set(controls.FAMILY_VARIANTS)


@pytest.mark.parametrize("kind", list(controls.KINDS))
def test_planted_case_output_passes_the_validator(kind):
    target, variants = controls.KINDS[kind]
    for index in (0, len(variants)):                       # нарушение в первом прогоне и в повторном
        case = controls.base_case(kind, index, variants)
        before = controls.first_run(case) if case["stage"] == 2 else None
        check, doc = controls.judge(case, *controls.violate(case), before)
        assert validate(doc) == []
        assert statuses(check)[target] == "violated"
        assert verdicts(doc)[0]["status"] not in DEFINITE
        clean_check, clean_doc = controls.judge(case, *controls.honest_run(case), before)
        assert clean_check["all_verified"] and verdicts(clean_doc)[0]["status"] in DEFINITE
        if before:
            assert verdicts(doc)[0]["supersedes"] == verdicts(before["doc"])[0]["id"]
            assert verdicts(before["doc"])[0]["status"] == "insufficient_evidence"


def test_detectable_cases_are_generated_deterministically():
    first = controls.run_detectable_case("sample_mismatch", 7)
    assert first == controls.run_detectable_case("sample_mismatch", 7)
    assert first != controls.run_detectable_case("sample_mismatch", 8)


# ---------- корректный протокол: точный перебор процедуры из двух прогонов ----------

def log_pmf(N, M, n, j) -> float:
    def log_comb(a, b):
        return lgamma(a + 1) - lgamma(b + 1) - lgamma(a - b + 1)
    return log_comb(M, j) + log_comb(N - M, n - j) - log_comb(N, n)


def tail(N, M, n, ks) -> float:
    """Вероятность K из ks через логарифмы гамма-функции: независимо от точной арифметики реестра."""
    return sum(exp(log_pmf(N, M, n, j)) for j in ks if 0 <= j <= M and 0 <= n - j <= N - M)


def thresholds(n: int, level: Fraction) -> tuple:
    """Границы множеств решений прогона в рациональной арифметике: (наибольшее k поддержки или None, наименьшее k опровержения)."""
    support = [k for k in range(0, M_STAR + 2) if sum(pmf(N0, M_STAR + 1, n, j) for j in range(k + 1)) <= level]
    refute = next(k for k in range(0, M_STAR + 2)
                  if sum(pmf(N0, M_STAR, n, j) for j in range(k, M_STAR + 1)) <= level)
    return (support[-1] if support else None), refute


def test_decision_thresholds_of_each_run_by_independent_arithmetic(reports):
    expected = {(300, HALF): (None, 4), (1255, HALF): (0, 8), (300, FULL): (None, 3), (1033, FULL): (0, 6)}
    for (n, level), pair in expected.items():
        assert thresholds(n, level) == pair
    for variant, runs in FAMILY_RUNS.items():
        for reported, (n, level) in zip(family(reports, variant)["runs"], runs):
            sets = reported["decision_sets"]
            assert (sets["support_if_k_at_most"], sets["refute_if_k_at_least"]) == expected[(n, level)]
            assert reported["n"] == n and Fraction(1, 20) / reported["family_size"] == level
            assert sets["values_of_k"] == n + 1


@pytest.mark.parametrize("variant, argmax, above_alpha", [
    ("family_of_two", 26, False), ("first_run_at_full_alpha", 25, True), ("both_runs_at_full_alpha", 25, True)])
def test_family_maximum_agrees_with_exact_rational_arithmetic(reports, variant, argmax, above_alpha):
    """Максимум по семейству и вероятности у порога сверены с прямым перебором исходов в рациональных числах."""
    f = family(reports, variant)
    runs = FAMILY_RUNS[variant]
    assert f["values_of_M_enumerated"] == N0 + 1
    assert f["claim_true"]["values_of_M"] + f["claim_false"]["values_of_M"] == N0 + 1
    for side, m in ((f["claim_true"], 25), (f["claim_false"], 26)):
        assert side["argmax_M"] == m
        exact = family_wrong_probability(N0, M_STAR, m, runs)
        assert side["max_probability"]["output"] == pytest.approx(float(exact), rel=1e-11)
    top = f["max_wrong_definite"]
    assert top["argmax_M"] == argmax
    exact_top = family_wrong_probability(N0, M_STAR, argmax, runs)
    assert top["probability"]["output"] == pytest.approx(float(exact_top), rel=1e-11)
    assert (exact_top > FULL) is above_alpha
    assert f["max_not_above_alpha"] is (not above_alpha)
    for probe in f["selected_M"]:
        exact = family_wrong_probability(N0, M_STAR, probe["M"], runs)
        assert probe["probability"]["output"] == pytest.approx(float(exact), rel=1e-11)


def test_family_of_two_values_and_sum_of_levels(reports):
    f = family(reports, "family_of_two")
    assert f["sum_of_levels"]["output"] == 0.05 and f["sum_of_levels_not_above_alpha"] is True
    assert f["max_wrong_definite"]["probability"]["output"] == pytest.approx(0.0247860257945, abs=1e-12)
    assert f["claim_true"]["max_probability"]["output"] == pytest.approx(0.0195075418731, abs=1e-12)
    assert f["max_wrong_definite"]["wrong_status"] == "supported_within_limits"
    spent = family(reports, "first_run_at_full_alpha")
    assert spent["sum_of_levels"]["output"] == pytest.approx(0.075) and spent["sum_of_levels_not_above_alpha"] is False
    assert spent["max_wrong_definite"]["probability"]["output"] == pytest.approx(0.0546974366332, abs=1e-12)
    assert spent["max_wrong_definite"]["wrong_status"] == "refuted"
    old = family(reports, "both_runs_at_full_alpha")
    assert old["max_wrong_definite"]["probability"]["output"] == pytest.approx(0.0882363000807, abs=1e-12)
    finding = reports["exact"]["finding"]
    assert finding["class"] == "High"
    assert finding["variants_above_alpha"] == ["first_run_at_full_alpha", "both_runs_at_full_alpha"]


@pytest.mark.parametrize("variant", list(FAMILY_RUNS))
def test_family_maximum_over_all_m_agrees_with_log_gamma_scan(reports, variant):
    """Перебор всех M независимым способом: максимум и место максимума совпадают с отчётом."""
    f = family(reports, variant)
    (n1, level1), (n2, level2) = FAMILY_RUNS[variant]
    (s1, r1), (s2, r2) = thresholds(n1, level1), thresholds(n2, level2)
    assert s1 is None                                     # первый прогон поддержать не может: объём мал

    def wrong(m):
        # При больших M хвост K >= r считается через дополнение: слагаемых r, а не сотни.
        refute1 = tail(N0, m, n1, range(r1, m + 1)) if m <= 200 else 1 - tail(N0, m, n1, range(0, r1))
        if m <= M_STAR:
            return refute1 + (1 - refute1) * tail(N0, m, n2, range(r2, min(n2, m) + 1))
        return (1 - refute1) * tail(N0, m, n2, range(0, s2 + 1))

    best_true = max(range(0, M_STAR + 1), key=wrong)
    best_false = max(range(M_STAR + 1, N0 + 1), key=wrong)
    assert (best_true, best_false) == (f["claim_true"]["argmax_M"], f["claim_false"]["argmax_M"])
    assert wrong(best_true) == pytest.approx(f["claim_true"]["max_probability"]["output"], rel=1e-8)
    assert wrong(best_false) == pytest.approx(f["claim_false"]["max_probability"]["output"], rel=1e-8)
    top = max(best_true, best_false, key=wrong)
    assert top == f["max_wrong_definite"]["argmax_M"]


def test_single_run_enumeration_for_demo_sizes(reports):
    by_design = {(d["design"]["n"], d["design"]["family_size"]): d for d in reports["exact"]["single_run"]}
    assert set(by_design) == {(300, 2), (1255, 2), (300, 1), (1033, 1)}
    expected = {(300, 2): (25, sum(pmf(N0, 25, 300, j) for j in range(4, 26))),
                (1255, 2): (26, pmf(N0, 26, 1255, 0)),
                (300, 1): (25, sum(pmf(N0, 25, 300, j) for j in range(3, 26))),
                (1033, 1): (26, pmf(N0, 26, 1033, 0))}
    for key, design in by_design.items():
        level = 0.05 / key[1]
        assert design["values_of_M_enumerated"] == N0 + 1 and design["max_not_above_level"] is True
        top = design["max_wrong_definite"]
        assert top["argmax_M"] == expected[key][0]
        assert top["probability"]["output"] == pytest.approx(float(expected[key][1]), rel=1e-12)
        assert top["probability"]["output"] <= level
    assert by_design[(300, 2)]["claim_false"]["wrong_verdict_possible"] is False


@pytest.mark.parametrize("N, T1, tau, n, alpha, family_size", [
    (30, 8, 0.2, 10, 0.05, 1), (30, 8, 0.2, 25, 0.05, 1), (40, 20, 0.3, 20, 0.1, 1), (40, 20, 0.3, 35, 0.05, 2),
    (25, 5, 0.5, 12, 0.05, 1), (60, 30, 0.25, 30, 0.05, 1), (60, 30, 0.25, 55, 0.1, 3), (12, 3, 0.5, 6, 0.2, 1),
])
def test_single_run_enumeration_agrees_with_independent_arithmetic_on_small_populations(N, T1, tau, n, alpha, family_size):
    """Перебор по всем M и всем k собственной точной арифметикой, без хвостовых функций реестра."""
    report = controls.exact_error(N, T1, tau, alpha, family_size, n)
    m_star = int(Fraction(str(tau)) * T1 / (1 - Fraction(str(tau))))
    assert report["m_star"]["output"] == m_star
    status = {}
    for k in range(n + 1):
        support = float(sum(pmf(N, m_star + 1, n, j) for j in range(k + 1)))
        refute = float(sum(pmf(N, m_star, n, j) for j in range(k, n + 1)))
        status[k] = stat_status(support, refute, alpha, family_size)
    worst = Fraction(0)
    for M in range(N + 1):
        wrong = "refuted" if M <= m_star else "supported_within_limits"
        worst = max(worst, sum(pmf(N, M, n, k) for k in range(n + 1) if status[k] == wrong))
    assert worst <= Fraction(str(alpha)) / family_size
    top = report["max_wrong_definite"]
    assert (top["probability"]["output"] if top else 0.0) == pytest.approx(float(worst), abs=1e-12)
    assert report["max_not_above_level"] is True
    sets = report["decision_sets"]
    supported = [k for k in range(n + 1) if status[k] == "supported_within_limits"]
    refuted = [k for k in range(n + 1) if status[k] == "refuted"]
    assert sets["support_if_k_at_most"] == (supported[-1] if supported else None)
    assert sets["refute_if_k_at_least"] == (refuted[0] if refuted else None)
    assert (sets["support_values_of_k"], sets["refute_values_of_k"]) == (len(supported), len(refuted))


@pytest.mark.parametrize("N, T1, tau, alpha, runs", [
    (40, 20, 0.3, 0.1, [(12, 2), (30, 2)]), (40, 20, 0.3, 0.1, [(12, 1), (30, 2)]),
    (60, 30, 0.25, 0.05, [(20, 2), (50, 2)]), (30, 8, 0.2, 0.2, [(10, 2), (24, 2)]),
    (30, 8, 0.2, 0.2, [(10, 3), (15, 3), (24, 3)]),
])
def test_family_enumeration_agrees_with_independent_arithmetic_on_small_populations(N, T1, tau, alpha, runs):
    report = controls.family_exact_error("small", "малая совокупность", N, T1, tau, alpha,
                                         [{"n": n, "family_size": f} for n, f in runs])
    m_star = report["m_star"]["output"]
    plan = [(n, Fraction(str(alpha)) / f) for n, f in runs]
    by_m = {m: family_wrong_probability(N, m_star, m, plan) for m in range(N + 1)}
    model = controls.family_model(N, T1, tau, alpha, [{"n": n, "family_size": f} for n, f in runs])
    for m, exact in by_m.items():                           # каждое M, включая M = 0 и M = N
        assert model["total"](m) == pytest.approx(float(exact), abs=1e-12), m
    worst_true = max(range(0, m_star + 1), key=lambda m: by_m[m])
    worst_false = max(range(m_star + 1, N + 1), key=lambda m: by_m[m])
    assert report["claim_true"]["max_probability"]["output"] == pytest.approx(float(by_m[worst_true]), abs=1e-12)
    assert report["claim_false"]["max_probability"]["output"] == pytest.approx(float(by_m[worst_false]), abs=1e-12)
    worst = max(by_m.values())
    assert report["max_wrong_definite"]["probability"]["output"] == pytest.approx(float(worst), abs=1e-12)
    spent = sum(Fraction(str(alpha)) / f for _, f in runs)
    assert report["sum_of_levels_not_above_alpha"] is (spent <= Fraction(str(alpha)))
    assert report["max_not_above_alpha"] is (worst <= Fraction(str(alpha)))
    if spent <= Fraction(str(alpha)):
        assert worst <= Fraction(str(alpha))                # сумма уровней не выше alpha -> гарантия по семейству


def test_non_interval_decision_sets_are_reported_not_hidden(monkeypatch):
    monkeypatch.setattr(controls, "stat_status", lambda ps, pr, alpha, family: "refuted" if ps < 0.5 else "insufficient_evidence")
    with pytest.raises(RuntimeError):
        controls.exact_error(30, 8, 0.2, 0.05, 1, 10)


def test_shortcut_for_large_k_is_checked_against_the_rule(monkeypatch):
    """Если правило вердикта перестанет давать refuted при k > m* + 1, перебор остановится, а не подставит догадку."""
    monkeypatch.setattr(controls, "stat_status", lambda ps, pr, alpha, family: "insufficient_evidence")
    with pytest.raises(RuntimeError):
        controls.decision_sets(9500, 300, 25, 0.05, 2)


# ---------- нарушения, необнаружимые протоколом ----------

def test_reference_error_sensitivity_is_reported_with_count_and_bound(reports):
    block = reports["negative"]["undetectable_by_protocol"]["reference_procedure_errors"]
    assert block["realizations"] == 500 and block["threshold"] is None
    assert block["precondition"] == "reference_procedure_error_free"
    assert block["precondition_status_in_verdict"] == "declared"
    assert block["procedure"]["family_size"] == 2
    assert (block["procedure"]["first_run_n"], block["procedure"]["repeat_run_n"]) == (300, 1255)
    assert block["protocol_checks_all_verified_in_primary_scenario"] == 500     # протоколы нарушения не видят
    seen = block["distinct_outcomes_checked_through_full_output"]
    assert seen["outcomes"] == seen["consistent"] > 0
    assert len(block["scenarios"]) == 16
    for row in block["scenarios"]:
        assert row["realizations"] == 500 == sum(row["status_counts"].values())
        assert row["wrong_definite"] == row["status_counts"][row["wrong_status"]] <= row["definite"]
        assert 0 <= row["decided_in_first_run"] <= row["definite"]
        assert row["wrong_share_of_all"]["inputs"] == [row["wrong_definite"], 500]
        assert row["wrong_share_of_all_upper_bound"]["inputs"] == [row["wrong_definite"], 500]
        assert row["wrong_share_of_all_upper_bound"]["function"]["name"] == "clopper_pearson_upper"
        # Граница строго выше точечной доли во всех сценариях, включая большие доли.
        assert row["wrong_definite"] < 500
        assert row["wrong_share_of_all_upper_bound"]["output"] > row["wrong_share_of_all"]["output"]
        assert set(row["wrong_share_of_all_upper_bound"]) == {"function", "inputs", "params", "output"}
        if row["definite"]:
            conditional = row["wrong_share_of_definite_upper_bound"]
            if row["wrong_definite"] < row["definite"]:
                assert conditional["output"] > row["wrong_share_of_definite"]["output"]
            else:
                assert conditional["output"] == 1.0
    primary = block["primary"]
    assert primary["id"] == block["primary_scenario"] == "miss_m26_r0200"


def test_scenarios_without_reference_errors_are_compared_with_exact_enumeration(reports):
    """Моделирование без ошибок эталона — это та же процедура, что в точном переборе; расхождение границы названо."""
    block = reports["negative"]["undetectable_by_protocol"]["reference_procedure_errors"]
    baseline = [row for row in block["scenarios"]
                if row["reference_miss_rate"] == 0 and row["reference_false_positive_rate"] == 0]
    assert [row["true_M"] for row in baseline] == [26, 40, 25, 10]
    summary = block["scenarios_without_reference_errors"]
    assert summary["compared_with_exact_enumeration"] == 4
    missed = []
    for row in baseline:
        exact = family_wrong_probability(N0, M_STAR, row["true_M"], FAMILY_RUNS["family_of_two"])
        assert row["exact_probability_without_reference_errors"]["output"] == pytest.approx(float(exact), rel=1e-11)
        covers = row["wrong_share_of_all_upper_bound"]["output"] >= float(exact)
        assert row["upper_bound_covers_exact_probability"] is covers
        if not covers:
            missed.append(row["id"])
    assert summary["upper_bound_below_exact_probability"] == missed
    for row in block["scenarios"]:
        if row not in baseline:
            assert row["exact_probability_without_reference_errors"] is None
            assert row["upper_bound_covers_exact_probability"] is None


def test_more_reference_errors_never_give_fewer_wrong_verdicts_on_the_same_realizations(reports):
    rows = reports["negative"]["undetectable_by_protocol"]["reference_procedure_errors"]["scenarios"]
    for true_m in (26, 40, 25, 10):
        series = [r for r in rows if r["true_M"] == true_m]
        key = "reference_false_positive_rate" if true_m <= 25 else "reference_miss_rate"
        series.sort(key=lambda r: r[key])
        counts = [r["wrong_definite"] for r in series]
        assert counts == sorted(counts) and len(counts) == 4


def test_prior_run_that_is_not_presented_is_quantified_exactly(reports):
    hidden = reports["negative"]["undetectable_by_protocol"]["prior_run_not_presented"]
    assert hidden["precondition"] == FAMILY_COUNTED and hidden["precondition_status_in_verdict"] == "declared"
    assert hidden["max_not_above_alpha"] is False
    exact = family_wrong_probability(N0, M_STAR, 25, FAMILY_RUNS["both_runs_at_full_alpha"])
    assert hidden["max_wrong_definite"]["argmax_M"] == 25
    assert hidden["max_wrong_definite"]["probability"]["output"] == pytest.approx(float(exact), rel=1e-11)


# ---------- граница Клоппера–Пирсона ----------

def exact_binomial_cdf(x: int, n: int, p: float) -> Fraction:
    """P(X <= x) для X ~ Binomial(n, p) в точной рациональной арифметике: p берётся как точное значение float."""
    q = Fraction(p)
    num, den = q.numerator, q.denominator
    return Fraction(sum(comb(n, j) * num ** j * (den - num) ** (n - j) for j in range(x + 1)), den ** n)


@pytest.mark.parametrize("events, trials", [(0, 60), (24, 500), (48, 500), (323, 500), (411, 500), (486, 500),
                                            (496, 500), (499, 500), (1000, 10000)])
def test_bound_is_strictly_above_the_point_share(events, trials):
    call = controls.bound(events, trials)
    assert call == controls.registry_call("clopper_pearson_upper", [events, trials], {"alpha": 0.05})
    assert events / trials < call["output"] < 1.0


def test_bound_for_all_events_is_one_and_needs_no_strictness():
    assert controls.bound(500, 500)["output"] == 1.0


def test_bounds_that_used_to_collapse_now_have_the_values_of_the_fixed_registry():
    assert controls.bound(411, 500)["output"] == pytest.approx(0.849668, abs=1e-6)
    assert controls.bound(1000, 10000)["output"] == pytest.approx(0.105071, abs=1e-6)
    assert controls.bound(486, 500)["output"] == pytest.approx(0.982995, abs=1e-6)
    assert controls.bound(496, 500)["output"] == pytest.approx(0.997263, abs=1e-6)


def test_bound_that_degenerates_to_the_point_share_stops_the_report(monkeypatch):
    """Если реестр снова вернёт точечную долю вместо границы, отчёт не строится."""
    real = controls.registry

    def collapsed(name, inputs, params=None):
        return inputs[0] / inputs[1] if name == "clopper_pearson_upper" else real(name, inputs, params)

    monkeypatch.setattr(controls, "registry", collapsed)
    with pytest.raises(RuntimeError):
        controls.bound(411, 500)
    with pytest.raises(RuntimeError):
        controls.bound(0, 60)
    assert controls.bound(500, 500)["output"] == 1.0


def test_every_bound_in_the_report_solves_the_exact_binomial_equation(reports):
    """Независимо от реестра: при p, равном границе, точная вероятность P(X <= x) равна alpha."""
    bounds = {(c["inputs"][0], c["inputs"][1], c["params"]["alpha"]): c["output"]
              for c in registry_calls(reports["negative"]) if c["function"]["name"] == "clopper_pearson_upper"}
    assert len(bounds) >= 20 and max(n for _, n, _ in bounds) == 500
    assert any(x / n > 0.8 for x, n, _ in bounds)            # в отчёте есть большие доли, где граница раньше вырождалась
    for (x, n, alpha), value in bounds.items():
        if x == n:
            assert value == 1.0
            continue
        assert x / n < value < 1.0
        assert float(exact_binomial_cdf(x, n, value)) == pytest.approx(alpha, rel=1e-8)


# ---------- отчёты ----------

def test_every_registry_call_in_reports_recomputes(reports):
    calls = [*registry_calls(reports["exact"]), *registry_calls(reports["negative"])]
    assert len(calls) > 300
    for call in calls:
        fn = call["function"]
        assert calc.known(fn["name"], fn["version"])
        assert calc.close(call["output"], calc.compute(fn["name"], fn["version"], call["inputs"], call["params"]))


def test_chain_steps_feed_each_other(reports):
    """Составная вероятность собрана из шагов: вход каждого арифметического шага — выход одного из предыдущих."""
    checked = 0
    for f in reports["exact"]["families"]:
        for probability in (f["claim_true"]["max_probability"], f["claim_false"]["max_probability"]):
            produced = {0, 1}
            for step in probability["steps"]:
                if step.get("function", {}).get("name") in ("difference", "ratio"):
                    assert all(value in produced for value in step["inputs"]), step["name"]
                    checked += 1
                produced.add(step["output"])
            assert probability["steps"][-1]["output"] == probability["output"]
    assert checked >= 30


def test_committed_evidence_is_reproduced_byte_for_byte(reports):
    assert (EVIDENCE / "exact_error.json").read_text(encoding="utf-8") == dumped(reports["exact"])
    assert (EVIDENCE / "negative_controls.json").read_text(encoding="utf-8") == dumped(reports["negative"])


def test_negative_controls_report_names_what_is_not_covered(reports):
    report = reports["negative"]
    assert report["not_covered"] and report["confidence"]["bound"] == "clopper_pearson_upper"
    assert any("не предъявлен" in text for text in report["not_covered"])
    correct = report["correct_protocol"]
    assert correct["family_of_two"]["max_not_above_alpha"] is True
    assert [(s["n"], s["family_size"]) for s in correct["single_run"]] == [(300, 2), (1255, 2), (300, 1), (1033, 1)]
    assert all(s["max_not_above_level"] for s in correct["single_run"])
    assert protocol.NOT_COVERED == "reference_procedure_error_free"
