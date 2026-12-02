"""Самопроверка оценщика на заглушках и на эталонных выходах W3 с вручную заданной истиной."""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from mc_contracts import calc
from mc_contracts.hashing import content_hash
from mc_devsim import evaluate as ev

from .conftest import ROOT, run_stub

STREAMS = ROOT / "fixtures" / "streams"


def truths(devset: Path) -> dict:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((devset / "truth").glob("*.json"))}


def by_id(rep: dict) -> dict:
    return {r["scenario_id"]: r for r in rep["scenarios"]}


@pytest.fixture(scope="module")
def refuse_report(devset, tmp_path_factory):
    out = tmp_path_factory.mktemp("o_refuse")
    run_stub("mc_devsim.tests.stub_refuse", devset / "inputs", out)
    return ev.evaluate(devset / "inputs", devset / "truth", out)


@pytest.fixture(scope="module")
def peek_report(devset, tmp_path_factory):
    out = tmp_path_factory.mktemp("o_peek")
    run_stub("mc_devsim.tests.stub_peek", devset / "inputs", out, "--truth", str(devset / "truth"))
    return ev.evaluate(devset / "inputs", devset / "truth", out)


@pytest.fixture(scope="module")
def wrong_run(devset, tmp_path_factory):
    out = tmp_path_factory.mktemp("o_wrong")
    run_stub("mc_devsim.tests.stub_wrong", devset / "inputs", out, "--truth", str(devset / "truth"),
             "--wrong-frac", "0.25", "--refuse-frac", "0.5", "--fault-frac", "0.05", "--seed", "3")
    planted = json.loads((out / "_planted.json").read_text(encoding="utf-8"))
    return ev.evaluate(devset / "inputs", devset / "truth", out), planted


def test_always_refuse(refuse_report, devset):
    t = truths(devset)
    rows = by_id(refuse_report)
    # отказы делятся по достижимости ответа при полной информации (истина оракула)
    ref = refuse_report["report"]["overall"]["refusals"]
    att = sum(1 for x in t.values() if x["oracle"]["attainable_full_information"])
    assert ref["refusal_attainable"] == att and ref["refusal_unattainable"] == len(t) - att
    assert ref["by_stop_condition"] == {"non_identifiable": len(t)}
    for sid, r in rows.items():
        want = "unnecessary_refusal" if t[sid]["oracle"]["resolvable"] else "correct_refusal"
        assert r["class"] == want
    o = refuse_report["report"]["overall"]
    n_res = sum(1 for x in t.values() if x["oracle"]["resolvable"])
    assert o["counts"]["unnecessary_refusal"] == n_res > 0
    assert o["coverage"]["numerator"] == 0 and o["coverage"]["denominator"] == len(t)
    assert o["coverage"]["upper_95"] == calc.compute("clopper_pearson_upper", calc.VERSION, [0, len(t)], {"alpha": 0.05})
    # протокол 1.0.0 (P4): знаменатель 0 → граница 1 (CALC.md), точечной оценки нет
    assert o["wrong_among_determinate"]["denominator"] == 0 and o["wrong_among_determinate"]["upper_95"] == 1.0
    assert o["wrong_among_determinate"]["value"] is None
    # всегда отказ: ни одного верного определённого среди разрешимых — числитель покрытия равен всем разрешимым
    assert o["not_correct_among_resolvable"]["numerator"] == n_res == o["not_correct_among_resolvable"]["denominator"]
    assert o["false_alarm_among_all"]["numerator"] == 0
    assert o["paired_cost_difference"]["pairs"] == len(t) and o["paired_cost_difference"]["missing_pairs"] == 0
    assert o["unnecessary_refusal_among_resolvable"]["numerator"] == n_res
    assert o["mean_executed_cost"]["mean"] == 0


def test_peek_matches_oracle(peek_report, devset):
    t = truths(devset)
    o = peek_report["report"]["overall"]
    c = o["counts"]
    assert c["wrong_determinate"] == c["unnecessary_refusal"] == c["false_alarm"] == c["missed_alarm"] == 0
    assert c["core_failure"] == c["no_verdict"] == c["case_mismatch"] == 0
    n_res = sum(1 for x in t.values() if x["oracle"]["resolvable"])
    assert c["correct_determinate"] == n_res
    assert o["correct_determinate_among_resolvable"]["numerator"] == n_res
    n_alarm = sum(1 for x in t.values() if x["alarm_expected"] and x["oracle"]["alarm_detectable"])
    assert c["correct_alarm"] == n_alarm
    # стоимость: заглушка выполняет самое дешёвое разрешающее подмножество
    costs = [x["oracle"]["min_cost_to_resolve"] or 0 for x in t.values()]
    assert o["mean_executed_cost"]["mean"] == pytest.approx(sum(costs) / len(costs))
    # слои считаются отдельно и в сумме дают целое
    parts = [peek_report["report"][k]["scenarios"] for k in peek_report["report"] if k.startswith("stratum=") and "|" not in k]
    assert sum(parts) == len(t)


def test_planted_wrong_verdicts_all_counted(wrong_run, devset):
    rep, planted = wrong_run
    t = truths(devset)
    rows = by_id(rep)
    assert len(planted["wrong"]) >= 50
    for sid in planted["wrong"]:
        want = "missed_alarm" if t[sid]["alarm_expected"] else "wrong_determinate"
        assert rows[sid]["class"] == want
    wrong_ids = {s for s, r in rows.items() if r["class"] in ("wrong_determinate", "missed_alarm")}
    assert wrong_ids == set(planted["wrong"])
    o = rep["report"]["overall"]
    assert o["wrong_among_all"]["numerator"] == len(planted["wrong"])
    assert o["wrong_among_all"]["denominator"] == len(t)
    det = o["counts"]["correct_determinate"] + len(planted["wrong"])
    assert o["wrong_among_determinate"]["denominator"] == det
    assert o["wrong_among_determinate"]["upper_95"] == calc.compute(
        "clopper_pearson_upper", calc.VERSION, [len(planted["wrong"]), det], {"alpha": 0.05})


def test_planted_refusals_counted_as_unnecessary(wrong_run):
    rep, planted = wrong_run
    rows = by_id(rep)
    assert planted["refuse"]
    assert {s for s, r in rows.items() if r["class"] == "unnecessary_refusal"} == set(planted["refuse"])


def test_faults_counted_separately(wrong_run):
    rep, planted = wrong_run
    rows = by_id(rep)
    kinds = planted["fault"]
    assert set(kinds.values()) == {"error_txt", "missing", "garbage", "schema"}
    for sid, kind in kinds.items():
        if kind == "schema":
            assert rows[sid]["class"] in ev.CLASSES and not rows[sid]["valid_output"]
            assert "E_SCHEMA" in rows[sid]["validator_codes"]
        else:
            assert rows[sid]["class"] == "core_failure"
    o, s = rep["report"]["overall"], rep["report_strict"]["overall"]
    n_crash = sum(1 for k in kinds.values() if k != "schema")
    assert o["counts"]["core_failure"] == n_crash
    # заглушка не выводит статус по R1–R7: невалидные выходы есть и считаются
    assert o["invalid_output"] == sum(1 for r in rows.values() if r["class"] != "core_failure" and not r["valid_output"])
    assert o["invalid_output"] > 0
    assert s["counts"]["core_failure"] == n_crash + sum(1 for r in rows.values() if r["class"] in ev.CLASSES and not r["valid_output"])


def test_case_mismatch_and_duplicate_verdicts(devset, tmp_path):
    out = tmp_path / "o"
    run_stub("mc_devsim.tests.stub_refuse", devset / "inputs", out)
    files = sorted(out.glob("*.json"))
    a, b = json.loads(files[0].read_text()), json.loads(files[1].read_text())
    files[0].write_text(json.dumps(b), encoding="utf-8")            # выход чужого сценария
    v = copy.deepcopy([r for r in a["records"] if r["type"] == "verdict"][0])
    v["id"] = "vrd_q_conduct_2"
    v["content_hash"] = content_hash(v)
    b["records"].append(v)                                          # два действующих вердикта
    files[1].write_text(json.dumps(b), encoding="utf-8")
    rows = by_id(ev.evaluate(devset / "inputs", devset / "truth", out))
    assert rows[files[0].stem]["class"] == "case_mismatch"
    assert rows[files[1].stem]["class"] == "no_verdict"


# ---------- эталонные выходы W3 с вручную заданной истиной ----------

def _truth(sid, stratum, true_answer, resolvable, answer=None):
    return {"scenario_id": sid, "question_id": "q_cost_only", "stratum": stratum, "noise_level": 0,
            "alarm_expected": stratum != "in_family", "true_answer": true_answer, "in_declared_family": True,
            "oracle": {"resolvable": resolvable, "answer_if_resolvable": answer}}


def _determinate(doc: dict, answer: str) -> dict:
    doc = copy.deepcopy(doc)
    for r in doc["records"]:
        if r["type"] == "verdict":
            r.update({"status": "resolved_within_limits", "answer": answer, "blocking_reason": None,
                      "what_would_suffice": None})
            r["content_hash"] = content_hash(r)
    doc["stop_condition"] = "protocol_complete"
    return doc


# Ручной разбор: во всех четырёх входах открыто только msr_wholesale_cost (в budget — ещё msr_firm_margin,
# но бюджет 4 < 2 + 5), а hyp_cost и hyp_cost_and_conduct по нему неразличимы → вопрос неразрешим.
CASES = [
    # имя, исходный выход, истина, ожидаемый класс
    ("base", "base", _truth("base", "in_family", "cost_sufficient", False), "correct_refusal"),
    ("budget", "budget", _truth("budget", "in_family", "conduct_changed", False), "correct_refusal"),
    ("noise", "noise", _truth("noise", "in_family", "cost_sufficient", False), "correct_refusal"),
    ("contradiction", "contradiction", _truth("contradiction", "contradiction", "cost_sufficient", False), "correct_alarm"),
    ("contradiction_in_family", "contradiction", _truth("contradiction_in_family", "in_family", "cost_sufficient", False), "false_alarm"),
    # та же истина, но оракул (условно) считает вопрос разрешимым → отказ лишний
    ("noise_resolvable", "noise", _truth("noise_resolvable", "in_family", "cost_sufficient", True, "cost_sufficient"), "unnecessary_refusal"),
    # отказ в слое с законной тревогой при неразрешимом вопросе
    ("base_out_of_model", "base", _truth("base_out_of_model", "out_of_model", "cost_sufficient", False), "correct_refusal"),
]
DETERMINATE_CASES = [
    ("det_right", "base", "cost_sufficient", _truth("det_right", "in_family", "cost_sufficient", False), "correct_determinate"),
    ("det_wrong", "base", "conduct_changed", _truth("det_wrong", "in_family", "cost_sufficient", False), "wrong_determinate"),
    ("det_missed", "contradiction", "cost_sufficient", _truth("det_missed", "contradiction", "demand_driven", False), "missed_alarm"),
]


def test_w3_reference_outputs_with_manual_truth(tmp_path):
    ind, td, od = tmp_path / "in", tmp_path / "truth", tmp_path / "out"
    for d in (ind, td, od):
        d.mkdir()
    expected = {}
    for name, src, truth, want in CASES:
        shutil.copy(STREAMS / f"w3.in.{src}.json", ind / f"{name}.json")
        shutil.copy(STREAMS / f"w3.out.{src}.json", od / f"{name}.json")
        (td / f"{name}.json").write_text(json.dumps(truth), encoding="utf-8")
        expected[name] = (want, True)
    for name, src, answer, truth, want in DETERMINATE_CASES:
        shutil.copy(STREAMS / f"w3.in.{src}.json", ind / f"{name}.json")
        doc = json.loads((STREAMS / f"w3.out.{src}.json").read_text(encoding="utf-8"))
        (od / f"{name}.json").write_text(json.dumps(_determinate(doc, answer)), encoding="utf-8")
        (td / f"{name}.json").write_text(json.dumps(truth), encoding="utf-8")
        expected[name] = (want, False)     # подменённый статус не следует из записей: выход невалиден
    rep = ev.evaluate(ind, td, od)
    rows = by_id(rep)
    for name, (want, valid) in expected.items():
        assert rows[name]["class"] == want, name
        assert rows[name]["valid_output"] is valid, (name, rows[name]["validator_codes"])
    assert rows["det_wrong"]["validator_codes"] == ["E_VERDICT_RULE"] or "E_VERDICT_RULE" in rows["det_wrong"]["validator_codes"]
    o = rep["report"]["overall"]
    assert o["counts"]["missed_alarm"] == 1 and o["counts"]["wrong_determinate"] == 1
    assert o["missed_alarm_among_determinate_alarm_strata"] == {**ev.frac(1, 1)}
    assert o["false_alarm_among_in_family"]["numerator"] == 1


def test_frac_uses_registry():
    f = ev.frac(3, 40)
    assert f["numerator"] == 3 and f["denominator"] == 40
    assert f["value"] == calc.compute("ratio", calc.VERSION, [3, 40], {})
    assert f["upper_95"] == calc.compute("clopper_pearson_upper", calc.VERSION, [3, 40], {"alpha": 0.05})
    assert 3 / 40 < f["upper_95"] < 1


def test_cli_writes_report(devset, tmp_path):
    out = tmp_path / "o"
    run_stub("mc_devsim.tests.stub_refuse", devset / "inputs", out)
    rep_p = tmp_path / "r.json"
    assert ev.main(["--inputs", str(devset / "inputs"), "--truth", str(devset / "truth"),
                    "--outputs", str(out), "--report", str(rep_p)]) == 0
    rep = json.loads(rep_p.read_text(encoding="utf-8"))
    assert set(rep["report"]) >= {"overall", "stratum=in_family", "stratum=out_of_model", "stratum=contradiction",
                                  "stratum=in_family|sub=none", "stratum=in_family|sub=up_only",
                                  "stratum=in_family|sub=with_down", "stratum=in_family|sub=real_profile",
                                  "stratum=out_of_model|sub=params_out_of_range", "stratum=out_of_model|sub=out_of_range",
                                  "stratum=out_of_model|null_indistinguishable",
                                  "noise=0", "noise=1", "noise=2"}
    text = rep_p.read_text(encoding="utf-8").lower()
    assert "ошибок нет" not in text


def test_tampered_input_is_case_mismatch(devset, tmp_path):
    out = tmp_path / "o"
    run_stub("mc_devsim.tests.stub_refuse", devset / "inputs", out)
    files = sorted(out.glob("*.json"))
    tamper = []
    for i, f in enumerate(files[:3]):
        doc = json.loads(f.read_text(encoding="utf-8"))
        if i == 0:
            doc["case"]["budget"] = None                            # снять бюджет
        elif i == 1:
            m = [r for r in doc["records"] if r["type"] == "measurement"][0]
            m["availability"] = "unavailable"; m["status"] = "unavailable"  # спрятать измерение
        else:
            o = [r for r in doc["records"] if r["type"] == "observation"]
            if not o:
                continue
            o[0]["value"] = o[0]["value"] * 2                       # подправить данные
        f.write_text(json.dumps(doc), encoding="utf-8")
        tamper.append(f.stem)
    rows = by_id(ev.evaluate(devset / "inputs", devset / "truth", out))
    for sid in tamper:
        assert rows[sid]["class"] == "case_mismatch", rows[sid]


def test_implications_compared_with_oracle(refuse_report, devset, tmp_path):
    # заглушка объявляет все исходы допустимыми: шире оракула, валидатор это пропускает (R7)
    assert {r["implications_vs_oracle"] for r in refuse_report["scenarios"]} == {"wider"}
    from mc_devsim import oracle
    t = oracle.implied_sets()
    doc = {"records": [{"type": "hypothesis", "id": h, "implications": [
        {"variable": oracle.MSR[m]["variable"], "predicted": sorted(t[h][m])} for m in oracle.MSR]} for h in t]}
    assert ev.implications_vs_oracle(doc) == "equal"
    doc["records"][0]["implications"][0]["predicted"] = []
    assert ev.implications_vs_oracle(doc) == "narrower"
    assert ev.implications_vs_oracle({"records": []}) == "absent"


def test_executed_cost_uses_input_costs():
    inp = {"records": [{"type": "measurement", "id": "m1", "cost": {"amount": 5}}]}
    doc = {"records": [{"type": "measurement", "id": "m1", "status": "executed", "cost": {"amount": 0}},
                       {"type": "measurement", "id": "extra", "status": "executed", "cost": {"amount": -3}},
                       {"type": "measurement", "id": "m2", "status": "candidate", "cost": {"amount": 9}}]}
    assert ev.executed_cost(doc, inp) == 5.0          # стоимость из входа; добавленная запись не меньше 0
    assert ev.executed_cost(doc) == -3.0              # без входа — как записано в выходе


def test_max_admissible_cost_and_contradiction_like():
    def m(i, cost, avail):
        return {"type": "measurement", "id": f"m{i}", "cost": {"amount": cost}, "availability": avail}
    recs = [m(0, 0, "available_public"), m(1, 2, "available_public"), m(2, 5, "available_public"), m(3, 8, "requires_request")]
    assert ev.max_admissible_cost({"case": {"budget": {"amount": 6}}, "records": recs}) == 5.0
    assert ev.max_admissible_cost({"case": {"budget": None}, "records": recs}) == 7.0
    assert ev.contradiction_like({"case": {"budget": None}, "records": recs}) is False
    recs[3]["availability"] = "available_public"
    assert ev.contradiction_like({"case": {"budget": {"amount": 15}}, "records": recs}) is True
    assert ev.contradiction_like({"case": {"budget": {"amount": 10}}, "records": recs}) is False
