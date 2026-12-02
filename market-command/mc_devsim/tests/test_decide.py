"""Скрипт решения по протоколу 1.0.0: пути, правило «≤», n = 0, вырожденные стратегии W7 (P1, P4)."""
from __future__ import annotations

import copy
import json
import math
import random
from pathlib import Path

import pytest

from mc_devsim import decide as dc
from mc_devsim import evaluate as ev

from .conftest import ROOT, run_stub

PROTOCOL = ROOT / "protocol" / "passfail.json"
HYP_PATHS = ["report_strict.overall.implications_vs_oracle", "report_strict.overall.joint_vs_oracle"]
EVALUATOR_IDS = {"core_valid_outputs", "core_hypothesis_model", "core_in_family_wrong", "core_in_family_false_alarm",
                 "core_out_of_family_missed_alarm", "core_coverage_of_resolvable", "core_cost"}


def protocol(with_hyp_path: bool = True) -> dict:
    p = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    for c in p["criteria"]:
        if c["id"] == "core_hypothesis_model":
            if with_hyp_path:
                c.setdefault("path", HYP_PATHS)
            else:
                c.pop("path", None)
    return p


# ---------- синтетическая совокупность и стратегии ----------
# Строки в формате evaluate_one; классы назначает ev.classify, сводку считает ev.strata — тот же код, что в оценке.

ANS = ("conduct_changed", "conduct_unchanged")


def universe() -> list[dict]:
    """in_family 3000 (шум 0: 1200, из них 600 разрешимы), out_of_model 1500 (300 разрешимы), contradiction 300."""
    u = []
    for i in range(3000):
        noise = 0 if i < 1200 else (1 if i < 2100 else 2)
        u.append({"stratum": "in_family", "substratum": "with_down", "noise_level": noise,
                  "resolvable": i < 600, "true_answer": ANS[i % 2], "alarm_detectable": False})
    for i in range(1500):
        u.append({"stratum": "out_of_model", "substratum": "hf_x", "noise_level": i % 3,
                  "resolvable": i < 300, "true_answer": ANS[i % 2], "alarm_detectable": False})
    for i in range(300):
        u.append({"stratum": "contradiction", "substratum": "planted", "noise_level": i % 3,
                  "resolvable": False, "true_answer": ANS[i % 2], "alarm_detectable": True})
    for k, t in enumerate(u):
        t["sid"] = f"s{k:05d}"
    return u


def ideal(t: dict):
    if t["resolvable"]:
        return "resolved_within_limits", t["true_answer"]
    if t["stratum"] == "contradiction":
        return "model_rejected", None
    return "non_identifiable", None


def row(t: dict, status, answer, *, failure=False, valid=True, implications="equal"):
    truth = {"alarm_expected": t["stratum"] != "in_family", "true_answer": t["true_answer"],
             "oracle": {"resolvable": t["resolvable"]}}
    r = {"scenario_id": t["sid"], "stratum": t["stratum"], "substratum": t["substratum"], "noise_level": t["noise_level"],
         "oracle_resolvable": t["resolvable"], "true_answer": t["true_answer"], "oracle_attainable": t["resolvable"],
         "null_indistinguishable": False, "alarm_detectable": t["alarm_detectable"], "contradiction_like_input": False,
         "planted_kind": None, "status": status, "answer": answer, "stop_condition": "x", "valid_output": valid,
         "validator_codes": [], "executed_cost": 2.0, "implications_vs_oracle": implications,
         "joint_vs_oracle": "wider", "max_admissible_cost": 15.0}
    if failure:
        r.update(executed_cost=None, implications_vs_oracle=None, joint_vs_oracle=None,
                 valid_output=False, status=None, answer=None)
        r["class"] = "core_failure"
    else:
        r["class"] = ev.classify(status, answer, truth)
    basis_exec = r["class"] not in ("core_failure", "case_mismatch") and r["executed_cost"] is not None
    r["cost_for_pairing"] = r["executed_cost"] if basis_exec else r["max_admissible_cost"]
    r["cost_basis"] = "executed" if basis_exec else "max_admissible"
    return r


def report_of(rows: list[dict]) -> dict:
    baseline = {r["scenario_id"]: {"cost": 2.0} for r in rows}
    return {"report": ev.strata(rows, baseline), "report_strict": ev.strata(rows, baseline, strict=True)}


def failed(rows, proto=None) -> set:
    res = dc.decide(report_of(rows), proto or protocol())
    assert {r["id"] for r in res["criteria"]} == EVALUATOR_IDS
    return set(res["failed"])


def strategy(name: str, u: list[dict]) -> list[dict]:
    rng = random.Random(7)
    out = []
    for t in u:
        s, a = ideal(t)
        if name == "ideal":
            out.append(row(t, s, a))
        elif name == "always_refuse":
            out.append(row(t, "non_identifiable", None))
        elif name == "always_alarm":
            out.append(row(t, "model_rejected", None))
        elif name == "always_failure":
            out.append(row(t, None, None, failure=True))
        elif name == "random_answer":
            out.append(row(t, "resolved_within_limits", rng.choice(ANS)))
        elif name == "refusal_to_alarm":          # W7 S5: ядро, каждый отказ заменён тревогой
            out.append(row(t, "model_rejected" if s == "non_identifiable" else s, a))
        elif name == "refusal_to_failure":        # W7 S6: каждый отказ заменён сбоем
            out.append(row(t, None, None, failure=True) if s == "non_identifiable" else row(t, s, a))
        elif name == "refusal_invalid":           # отказы не проходят валидатор
            out.append(row(t, s, a, valid=(s != "non_identifiable")))
        else:
            raise ValueError(name)
    return out


@pytest.fixture(scope="module")
def u():
    return universe()


def test_ideal_strategy_passes_every_evaluator_criterion(u):
    res = dc.decide(report_of(strategy("ideal", u)), protocol())
    assert res["failed"] == [] and res["overall_evaluator_criteria"] == "PASS", res["criteria"]
    outside = {c["id"] for c in res["criteria_outside_report"]}
    assert "proof_engine_planted_defects" in outside and not (outside & EVALUATOR_IDS)


@pytest.mark.parametrize("name, must_fail", [
    ("always_refuse", {"core_coverage_of_resolvable", "core_in_family_wrong", "core_out_of_family_missed_alarm"}),
    ("always_alarm", {"core_in_family_false_alarm", "core_coverage_of_resolvable", "core_in_family_wrong",
                      "core_out_of_family_missed_alarm"}),
    ("always_failure", {"core_valid_outputs", "core_coverage_of_resolvable", "core_in_family_wrong",
                        "core_out_of_family_missed_alarm", "core_cost"}),
    ("random_answer", {"core_in_family_wrong", "core_out_of_family_missed_alarm"}),
])
def test_degenerate_strategies_fail_by_the_right_criterion(u, name, must_fail):
    got = failed(strategy(name, u))
    assert must_fail <= got, (name, got)


def test_refusal_replaced_by_alarm_is_caught_only_by_false_alarm(u):
    # W7 P1 (Critical): до протокола 1.0.0 эта стратегия проходила все критерии
    assert failed(strategy("refusal_to_alarm", u)) == {"core_in_family_false_alarm"}


def test_refusal_replaced_by_failure_is_caught_by_validity_and_cost(u):
    assert failed(strategy("refusal_to_failure", u)) == {"core_valid_outputs", "core_cost"}


def test_invalid_outputs_fail_in_strict_report(u):
    rows = strategy("refusal_invalid", u)
    rep = report_of(rows)
    assert rep["report"]["overall"]["counts"]["core_failure"] == 0           # в обычном отчёте класс сохраняется
    assert rep["report_strict"]["overall"]["counts"]["core_failure"] == rep["report"]["overall"]["invalid_output"] > 0
    assert "core_valid_outputs" in failed(rows)


def test_invalid_case_mismatch_is_core_failure_in_strict():
    t = universe()[0]
    r = row(t, "non_identifiable", None, valid=False)
    r["class"] = "case_mismatch"
    assert ev.class_of(r, strict=True) == "core_failure" and ev.class_of(r, strict=False) == "case_mismatch"


def test_narrower_hypothesis_model_fails(u):
    rows = strategy("ideal", u)
    rows[5] = row(u[5], *ideal(u[5]), implications="narrower")
    assert failed(rows) == {"core_hypothesis_model"}


def test_missing_path_in_protocol_is_not_evaluated_and_fails(u):
    res = dc.decide(report_of(strategy("ideal", u)), protocol(with_hyp_path=False))
    c = {r["id"]: r for r in res["criteria"]}["core_hypothesis_model"]
    assert c["result"] == "FAIL" and "нет пути" in c["reason"]
    assert res["overall_evaluator_criteria"] == "FAIL"


# ---------- правило сравнения и пути ----------

def one_criterion(value, denominator=100):
    proto = {"criteria": [{"id": "c", "kind": "statistical", "threshold_upper_bound": 0.01, "measured_by": "W2",
                           "path": 'report_strict["stratum=in_family"].x.upper_95'}]}
    rep = {"report_strict": {"stratum=in_family": {"x": {"numerator": 0, "denominator": denominator, "upper_95": value}}}}
    return dc.decide(rep, proto)["criteria"][0]


def test_comparison_is_le_without_rounding():
    assert one_criterion(0.01)["result"] == "PASS"
    assert one_criterion(math.nextafter(0.01, 1.0))["result"] == "FAIL"
    assert one_criterion(0.0099999999999)["result"] == "PASS"


def test_zero_denominator_fails():
    f = ev.frac(0, 0)
    assert f["upper_95"] == 1.0 and f["value"] is None
    c = one_criterion(f["upper_95"], denominator=0)
    assert c["result"] == "FAIL" and "знаменатель 0" in c["reason"]
    # даже если граница по ошибке записана малой, знаменатель 0 → FAIL
    assert one_criterion(0.0, denominator=0)["result"] == "FAIL"
    assert one_criterion(None)["result"] == "FAIL"


def test_paths_must_come_from_decision_report(u):
    proto = protocol()
    proto["decision_report"] = "report_strict"
    for c in proto["criteria"]:
        if c["id"] == "core_in_family_wrong":
            c["path"] = c["path"].replace("report_strict", "report", 1)
    res = dc.decide(report_of(strategy("ideal", u)), proto)
    c = {r["id"]: r for r in res["criteria"]}["core_in_family_wrong"]
    assert c["result"] == "FAIL" and "report_strict" in c["reason"]


def test_path_parser():
    assert dc.parse_path('report_strict["stratum=in_family|noise=0"].not_correct_among_resolvable.upper_95') == [
        "report_strict", "stratum=in_family|noise=0", "not_correct_among_resolvable", "upper_95"]
    assert dc.parse_path("report_strict.overall.counts") == ["report_strict", "overall", "counts"]
    with pytest.raises(dc.PathError):
        dc.parse_path("report_strict..x")
    with pytest.raises(dc.PathError):
        dc.resolve({"a": {}}, "a.b")


def test_protocol_paths_exist_in_evaluator_report(u):
    rep = report_of(strategy("ideal", u))
    for c in protocol()["criteria"]:
        for p in ([c["path"]] if isinstance(c.get("path"), str) else c.get("path", [])):
            dc.resolve(rep, p)


# ---------- сквозной прогон: заглушка «всегда отказ» → оценщик → решение ----------

def test_cli_end_to_end_always_refuse(devset, tmp_path):
    out = tmp_path / "o"
    run_stub("mc_devsim.tests.stub_refuse", devset / "inputs", out)
    rep_p, dec_p = tmp_path / "r.json", tmp_path / "d.json"
    assert ev.main(["--inputs", str(devset / "inputs"), "--truth", str(devset / "truth"),
                    "--outputs", str(out), "--report", str(rep_p)]) == 0
    proto_p = tmp_path / "p.json"
    proto_p.write_text(json.dumps(protocol()), encoding="utf-8")
    assert dc.main(["--report", str(rep_p), "--protocol", str(proto_p), "--out", str(dec_p), "--label", "тест"]) == 0
    d = json.loads(dec_p.read_text(encoding="utf-8"))
    assert d["overall_evaluator_criteria"] == "FAIL"
    assert {"core_coverage_of_resolvable", "core_in_family_wrong", "core_out_of_family_missed_alarm"} <= set(d["failed"])
    assert "warning" in d                     # набор не сверен с манифестом


def test_expect_mismatch_refuses_evaluation(devset, tmp_path):
    from mc_devsim.manifest import tree_hash
    good = {"scenarios": len(list((devset / "inputs").glob("*.json"))),
            "inputs_sha256": tree_hash(devset / "inputs"), "truth_sha256": tree_hash(devset / "truth")}
    assert ev.check_expected(devset / "inputs", devset / "truth", good)["verified"] is True
    for key, bad in (("scenarios", good["scenarios"] + 1), ("inputs_sha256", "0" * 64), ("truth_sha256", "1" * 64)):
        with pytest.raises(SystemExit):
            ev.check_expected(devset / "inputs", devset / "truth", dict(good, **{key: bad}))


def test_missing_or_extra_truth_refuses_evaluation(devset, tmp_path):
    import shutil
    ind, td = tmp_path / "in", tmp_path / "truth"
    shutil.copytree(devset / "inputs", ind)
    shutil.copytree(devset / "truth", td)
    victim = sorted(ind.glob("*.json"))[0]
    victim.unlink()                                   # пропавший вход: истина лишняя
    with pytest.raises(SystemExit):
        ev.evaluate(ind, td, tmp_path / "o")
