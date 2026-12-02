"""Ручные примеры редакции 0.3.0 с ожиданиями, выведенными на бумаге (до валидатора 0.3.0).

python -m mc_verify.adversarial030 expectations   → evidence/w7/expectations_0_3_0.json (только ожидания, без проверки)
python -m mc_verify.adversarial030 build <каталог> → пакеты *.json для сравнения
python -m mc_verify.adversarial030 run [--blackbox] → сравнение mc_verify (и чёрного ящика 0.3.0) с ожиданиями

Ожидания записаны в EXPECT как данные, а не вычисляются кодом mc_verify: каждое выведено вручную по тексту README 0.3.0,
вывод — в поле derivation. Пакеты строятся так, чтобы записи (состояния гипотез, вердикт, условие остановки) совпадали
с ручным выводом; вариант «wrong» нарушает одно место.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

from .canon import canonical, rehash_records

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "evidence" / "w7" / "expectations_0_3_0.json"
UNIT = "условных единиц"

# ------------------------------------------------------------------------------------- ожидания
EXPECT = {
    "xor_request": {
        "derivation": "h1(A) J={(x,y)=(up,up),(down,down)}; h2(B) J={(up,down),(down,up)}; проекции {up,down}. mx, my не выполнены, "
                      "requires_request. {mx}: up/down → обе гипотезы, flat → ни одной: не достаточен; {my} так же; {mx,my}: (up,up) → только h1. "
                      "M*={x,y}; D7: A(h1,mx)=A(h2,mx)={up,down} — ни одно не информативно. K пуст. → R6.",
        "rule": "R6", "status": "non_identifiable", "stop": "data_unavailable", "list": ["msr_x", "msr_y"], "codes": []},
    "xor_public_cheap": {
        "derivation": "как xor_request, но mx, my available_public, стоимость 1, бюджет 10: не информативны, но входят в M* → K≠∅ → R3; "
                      "в пакете вердикт R6 и остановка → нарушение.",
        "rule": "R3", "status": None, "stop": None, "list": ["msr_x", "msr_y"], "codes": ["E_STOP", "E_VERDICT_RULE"]},
    "xor_public_expensive": {
        "derivation": "как xor_request, available_public, стоимость 11 при бюджете 10: K пуст; M*={x,y}; в M* невыполненное открытое → R4.",
        "rule": "R4", "status": "insufficient_evidence", "stop": "budget_exhausted", "list": ["msr_x", "msr_y"], "codes": []},
    "xor_public_split_budget": {
        "derivation": "available_public, стоимость 6 и 6 при бюджете 10: каждое в отдельности в пределах остатка → K={x,y} → R3, хотя "
                      "единственный достаточный набор {x,y} стоит 12 > 10. В пакете вердикт R4 → нарушение (см. Q41).",
        "rule": "R3", "status": None, "stop": None, "list": ["msr_x", "msr_y"], "codes": ["E_STOP", "E_VERDICT_RULE"]},
    "xor_without_joint": {
        "derivation": "те же гипотезы без joint_implications: J — произведение {up,down}², у h1 и h2 одинаковы → ни при каком профиле один "
                      "ответ → M*=∅ → R7, список пуст.",
        "rule": "R7", "status": "non_identifiable", "stop": "non_identifiable", "list": [], "codes": []},
    "two_minimal_sets": {
        "derivation": "h1(A) J={(x,y,z)=(up,up,up),(up,down,down)}; h2(B) J={(down,up,down),(down,down,up)}. {mx}: up→h1 — достаточен. "
                      "{my},{mz} — нет (оба исхода оставляют обе). {my,mz}: (up,up)→h1. Минимальные {x} и {y,z}; M*={x,y,z} (не наименьший {x}). → R6.",
        "rule": "R6", "status": "non_identifiable", "stop": "data_unavailable", "list": ["msr_x", "msr_y", "msr_z"], "codes": []},
    "two_minimal_sets_smallest_listed": {
        "derivation": "как two_minimal_sets, но в measurements_that_would_identify только [msr_x] (наименьший набор) → не равно M*.",
        "rule": "R6", "status": "non_identifiable", "stop": "data_unavailable", "list": ["msr_x", "msr_y", "msr_z"], "codes": ["E_VERDICT_RULE"]},
    "priority_budget": {
        "derivation": "h1(A): x,y,z = up; h2(B): x,y,z = down (произведения). x невыполнено, public, стоимость 11; бюджет 12, выполнены y и z по 1 → остаток 10 < 11; y выполнено шумно "
                      "L={down,flat,up}; z — заместитель с исходом down. C={h1,h2} (y совместимо с обеими, z не свидетельство). Каждое из x,y,z "
                      "в одиночку достаточно → M*={x,y,z}. Первое препятствие по порядку — R4.",
        "rule": "R4", "status": "insufficient_evidence", "stop": "budget_exhausted", "list": ["msr_x", "msr_y", "msr_z"], "codes": []},
    "priority_noise": {
        "derivation": "как priority_budget, но x requires_request → R4 нет; в M* шумное y → R5.",
        "rule": "R5", "status": "insufficient_evidence", "stop": "noise_limited", "list": ["msr_x", "msr_y", "msr_z"], "codes": []},
    "priority_proxy": {
        "derivation": "x requires_request, y нет, z — заместитель (исход down): M*={x,z}; R4, R5 нет; есть заместитель → RP.",
        "rule": "RP", "status": "insufficient_evidence", "stop": "proxy_limited", "list": ["msr_x", "msr_z"], "codes": []},
    "proxy_eliminates_wrongly": {
        "derivation": "как priority_proxy, но h1 записана исключённой по наблюдениям заместителя z (implication_index 2). По P1 заместитель "
                      "не исключает → E_HYP_STATE; статус по-прежнему RP.",
        "rule": "RP", "status": "insufficient_evidence", "stop": "proxy_limited", "list": ["msr_x", "msr_z"], "codes": ["E_HYP_STATE"]},
    "request_only": {
        "derivation": "только x (requires_request), h1 x=up, h2 x=down: M*={x} → R6.",
        "rule": "R6", "status": "non_identifiable", "stop": "data_unavailable", "list": ["msr_x"], "codes": []},
    "joint_elimination": {
        "derivation": "h1(A) J={(x,y)=(up,up),(down,down)}; h2(B) x{up},y{down}; h3(A) x{down}, y{up,flat,down}. Выполнены чисто x=up, y=down. "
                      "h1: каждое следствие в одиночку выполнено, совместно (up,down)∉J → исключена, implication_index=null. "
                      "h3: x=up ∉ {down} → исключена, implication_index=0. C={h2} → R2, ответ B.",
        "rule": "R2", "status": "resolved_within_limits", "stop": "protocol_complete", "list": [], "codes": []},
    "joint_elimination_index_given": {
        "derivation": "как joint_elimination, но у h1 implication_index=0 (следствие x в одиночку не нарушено) → E_HYP_STATE.",
        "rule": "R2", "status": "resolved_within_limits", "stop": "protocol_complete", "list": [], "codes": ["E_HYP_STATE"]},
    "single_violation_index_null": {
        "derivation": "как joint_elimination, но у h3 implication_index=null при нарушении в одиночку → E_HYP_STATE.",
        "rule": "R2", "status": "resolved_within_limits", "stop": "protocol_complete", "list": [], "codes": ["E_HYP_STATE"]},
    "joint_projection_mismatch": {
        "derivation": "у h1 allowed={(up,up)}, а predicted x,y={up,down}: проекция не равна predicted → E_HYP_STATE (D1). Что считать J(h) при "
                      "нарушении, README не говорит — ожидается не меньше E_HYP_STATE.",
        "rule": None, "status": None, "stop": None, "list": None, "codes": ["E_HYP_STATE"], "codes_at_least": True},
    "scope_ok_months": {
        "derivation": "утверждение о pct_change: наблюдения region_a, сентябрь и октябрь 2026 целиком; scope.period = октябрь, base = сентябрь → C1 выполнено.",
        "codes": []},
    "scope_two_weeks_vs_two_months": {
        "derivation": "наблюдения 2026-10-01…07 и 2026-10-08…14, scope.period = 2026-09-01…2026-10-31, base null: обе лежат в периоде, но "
                      "покрытия дней нет → E_SCOPE.",
        "codes": ["E_SCOPE"]},
    "scope_foreign_region": {
        "derivation": "наблюдения region_b, scope.regions=[region_a] → E_SCOPE (и регион region_a не покрыт).",
        "codes": ["E_SCOPE"]},
    "scope_foreign_base": {
        "derivation": "база — сентябрь 2025, scope.base_period — сентябрь 2026 → наблюдение вне области, base_period не покрыт → E_SCOPE.",
        "codes": ["E_SCOPE"]},
    "scope_missing": {
        "derivation": "formal.scope = null при supported_within_limits → E_SCOPE.",
        "codes": ["E_SCOPE"]},
    "scope_basket_two_regions_ok": {
        "derivation": "индекс Джевонса по region_a и region_b, product = null, оба региона за сентябрь и октябрь → C1 выполнено.",
        "codes": []},
    "scope_basket_region_uncovered": {
        "derivation": "scope.regions=[region_a, region_b], наблюдения только region_a → region_b не покрыт → E_SCOPE.",
        "codes": ["E_SCOPE"]},
    "scope_refuted_by_recomputation_no_scope": {
        "derivation": "refuted, ни одна ось не провалена (опровержение пересчётом), scope = null → E_SCOPE.",
        "codes": ["E_SCOPE"]},
    "s2_family_of_two_ok": {
        "derivation": "два прогона exact_hypergeometric, alpha 0.05, family_size 2 и 2: Σ1/f = 1 ≤ 1 → без нарушения.",
        "codes": []},
    "s2_first_run_family_one": {
        "derivation": "family_size первого прогона 1, второго 2: Σ1/f = 1.5 > 1 → E_VERDICT_RULE.",
        "codes": ["E_VERDICT_RULE"]},
    "s2_alpha_differs": {
        "derivation": "alpha второго прогона 0.04, первого 0.05 → E_VERDICT_RULE (S2; при 0.04/2 = 0.02 < p = 0.0250 статус S1 тоже не следует).",
        "codes": ["E_VERDICT_RULE"]},
}


# --------------------------------------------------------------------------------------- построение
def _ts(h, m=0):
    return f"2026-11-12T{h:02d}:{m:02d}:00Z"


def _obs(oid, var, value, start, end, region="region_a", product="товар X (синтетика)"):
    return {"type": "observation", "id": oid, "variable": var, "entity": {"product": product, "region": region},
            "value": value, "category": None, "unit": "сум/кг", "observed_period": {"start": start, "end": end},
            "source": {"name": "synthetic_fixture", "ref": f"w7/adversarial/{oid}", "license": None},
            "published_at": None, "retrieved_at": _ts(9), "available_at": _ts(9), "availability_basis": "retrieved_at",
            "declared_lag_days": None, "revision": 0, "supersedes": None, "method": "synthetic_generator",
            "raw_ref": {"sha256": "sha256:" + hashlib.sha256(oid.encode()).hexdigest(), "locator": f"w7/adversarial/{oid}"},
            "uncertainty": None, "epistemic_status": "observed", "synthetic": True}


def _calc(cid, fn, inputs, params, value, unit):
    return {"type": "calculation", "id": cid, "function": {"name": fn, "version": "0.2.0"}, "inputs": inputs, "params": params,
            "as_of": _ts(10), "output": {"value": value, "unit": unit}}


T1_VALUE = {"up": 110.0, "down": 90.0, "flat": 100.0}
MASK = {"down": 1, "flat": 2, "up": 4}


def _msr(var, availability="requires_request", cost=1, executed=None, proxy=False, noise=0.0):
    """executed: None или исход/список исходов; при списке — шумное (изменение 0, полуширина 2 → все три)."""
    mid = f"msr_{var}"
    m = {"type": "measurement", "id": mid, "variable": var, "description": f"измерение {var} (W7, синтетика)",
         "cost": {"amount": cost, "unit": UNIT, "basis": "объявлено в примере"}, "availability": availability,
         "legal_note": None, "resolution": {"type": "sign", "outcomes": ["up", "flat", "down"], "dead_zone": 1.0, "noise_halfwidth": noise},
         "discriminates": [], "status": "unavailable" if availability == "unavailable" else "candidate",
         "selection_basis": None, "result_observation_ids": [], "outcome": None}
    if proxy:
        m["indicator"] = "proxy"
    recs = []
    if executed is not None:
        labels = executed if isinstance(executed, list) else [executed]
        if len(labels) > 1:
            m["resolution"]["noise_halfwidth"] = 2.0
            v1 = 100.0
        else:
            v1 = T1_VALUE[labels[0]]
        nh = m["resolution"]["noise_halfwidth"]
        o0, o1 = _obs(f"obs_{var}_t0", var, 100.0, "2026-09-01", "2026-09-30"), _obs(f"obs_{var}_t1", var, v1, "2026-10-01", "2026-10-31")
        ch = (v1 - 100.0) / 100.0 * 100
        mask = sum(MASK[x] for x in labels)
        recs += [o0, o1, _calc(f"calc_{var}_change", "pct_change", [o1["id"], o0["id"]], {}, ch, "процент"),
                 _calc(f"calc_{var}_outcome", "outcome_set_sign", [f"calc_{var}_change"], {"dead_zone": 1.0, "noise_halfwidth": nh}, mask, "маска исходов")]
        m.update(status="executed", result_observation_ids=[o0["id"], o1["id"]],
                 selection_basis={"rule": "w7_example", "reason": "пример W7", "alternatives": []},
                 outcome={"calculation_id": f"calc_{var}_outcome", "labels": sorted(labels)})
    return m, recs


def _hyp(hid, preds, joint=None, state="consistent", eliminated_by=None):
    h = {"type": "hypothesis", "id": hid, "label": hid, "description": f"гипотеза {hid} (пример W7)", "mechanism": ["w7"],
         "model_family_ids": ["fam_w7"], "implications": [{"variable": v, "predicted": p, "derived_by": "expert_declared"} for v, p in preds],
         "state": state, "eliminated_by": eliminated_by}
    if joint is not None:
        h["joint_implications"] = {"variables": [v for v, _ in preds], "allowed": joint, "derived_by": "expert_declared"}
    return h


def _case(answers, budget=10):
    return {"id": "case_w7_adversarial", "title": "Пример W7 к редакции 0.3.0 (синтетика)",
            "questions": [{"id": "q_w7", "text": "Какой ответ?", "answers": [
                {"label": lab, "text": lab, "hypothesis_ids": ids} for lab, ids in answers]}],
            "market_object": {"product": "товар X (синтетика)", "regions": ["region_a"], "unit": "сум/кг"},
            "period": {"start": "2026-09-01", "end": "2026-10-31"},
            "declared_families": [{"id": "fam_w7", "name": "пример", "description": "семейство примера W7"}],
            "budget": None if budget is None else {"amount": budget, "unit": UNIT}, "created_at": _ts(8), "synthetic": True}


AXES_PASS = {k: {"result": "pass", "note": "пример"} for k in ("data_quality", "formula_correctness", "coverage_match")}


def _axes(causal):
    a = {"source_authenticity": {"result": "not_applicable", "note": "синтетика"},
         "statistical_sufficiency": {"result": "not_applicable", "note": "нет выборки"},
         "causal_interpretation": {"result": causal, "note": "пример"}}
    a.update(copy.deepcopy(AXES_PASS))
    return a


def _q_verdict(rule, lst, calc_ids, answer=None):
    status = {"R1": "model_rejected", "R2": "resolved_within_limits", "R4": "insufficient_evidence", "R5": "insufficient_evidence",
              "RP": "insufficient_evidence", "R6": "non_identifiable", "R7": "non_identifiable"}[rule]
    v = {"type": "verdict", "id": "vrd_w7", "subject": {"type": "question", "id": "q_w7"}, "status": status, "answer": answer,
         "axes": _axes("pass" if rule == "R2" else "not_assessed" if rule in ("R4", "R5", "RP") else "fail"),
         "error_control": {"method": "set_consistency", "alpha": None, "prespecified": True, "family_size": 1, "stopping_rule": "по правилам 0.3.0", "preconditions": []},
         "computed_by": {"engine": "discrimination", "version": "w7-example"}, "calculation_ids": calc_ids, "evidence_ids": [],
         "assumptions": ["пример W7"], "limits": ["синтетический пример W7"], "what_would_suffice": None, "blocking_reason": None,
         "measurements_that_would_identify": [], "data_basis": "synthetic" if calc_ids else "none", "supersedes": None,
         "issued_at": _ts(14), "not_a_legal_finding": True}
    if rule in ("R4", "R5", "RP"):
        v["what_would_suffice"] = {"description": "измерения из M*", "measurement_ids": lst, "required_n": None, "required_n_calculation_id": None}
    if rule in ("R6", "R7"):
        v["measurements_that_would_identify"] = lst
        v["blocking_reason"] = "ответ не определяется выполненными измерениями"
    if rule == "R1":
        v["blocking_reason"] = "наблюдения противоречат всем гипотезам"
    return v


STOP = {"R1": "model_rejected", "R2": "protocol_complete", "R4": "budget_exhausted", "R5": "noise_limited", "RP": "proxy_limited",
        "R6": "data_unavailable", "R7": "non_identifiable"}


def _question_doc(hyps, answers, msrs, rule, lst, budget=10, answer=None):
    recs = list(hyps)
    calc_ids = []
    for m, extra in msrs:
        recs += extra
        calc_ids += [r["id"] for r in extra if r["type"] == "calculation"]
        recs.append(m)
    recs.append(_q_verdict(rule, lst, calc_ids, answer))
    doc = {"schema_version": "0.3.0", "stream": "w3", "direction": "out", "note": "пример W7 к редакции 0.3.0 (синтетика)",
           "case": _case(answers, budget), "stop_condition": STOP[rule], "records": recs}
    rehash_records(doc)
    return doc


XOR = ([("x", ["up", "down"]), ("y", ["up", "down"])],)


def _xor_hyps(joint=True):
    return [_hyp("hyp_h1", [("x", ["up", "down"]), ("y", ["up", "down"])], [["up", "up"], ["down", "down"]] if joint else None),
            _hyp("hyp_h2", [("x", ["up", "down"]), ("y", ["up", "down"])], [["up", "down"], ["down", "up"]] if joint else None)]


AB2 = [("ans_a", ["hyp_h1"]), ("ans_b", ["hyp_h2"])]


def _el(obs, idx, why="пример W7"):
    return {"observation_ids": obs, "implication_index": idx, "reason": why}


def build_question_cases():
    out = {}
    out["xor_request"] = _question_doc(_xor_hyps(), AB2, [_msr("x"), _msr("y")], "R6", ["msr_x", "msr_y"])
    out["xor_public_cheap"] = _question_doc(_xor_hyps(), AB2, [_msr("x", "available_public", 1), _msr("y", "available_public", 1)], "R6", ["msr_x", "msr_y"])
    out["xor_public_expensive"] = _question_doc(_xor_hyps(), AB2, [_msr("x", "available_public", 11), _msr("y", "available_public", 11)], "R4", ["msr_x", "msr_y"])
    out["xor_public_split_budget"] = _question_doc(_xor_hyps(), AB2, [_msr("x", "available_public", 6), _msr("y", "available_public", 6)], "R4", ["msr_x", "msr_y"])
    out["xor_without_joint"] = _question_doc(_xor_hyps(False), AB2, [_msr("x"), _msr("y")], "R7", [])
    tm = [_hyp("hyp_h1", [("x", ["up"]), ("y", ["up", "down"]), ("z", ["up", "down"])], [["up", "up", "up"], ["up", "down", "down"]]),
          _hyp("hyp_h2", [("x", ["down"]), ("y", ["up", "down"]), ("z", ["up", "down"])], [["down", "up", "down"], ["down", "down", "up"]])]
    out["two_minimal_sets"] = _question_doc(tm, AB2, [_msr("x"), _msr("y"), _msr("z")], "R6", ["msr_x", "msr_y", "msr_z"])
    out["two_minimal_sets_smallest_listed"] = _question_doc(copy.deepcopy(tm), AB2, [_msr("x"), _msr("y"), _msr("z")], "R6", ["msr_x"])
    pr = [_hyp("hyp_h1", [("x", ["up"]), ("y", ["up"]), ("z", ["up"])]), _hyp("hyp_h2", [("x", ["down"]), ("y", ["down"]), ("z", ["down"])])]
    noisy = _msr("y", "available_public", 1, executed=["down", "flat", "up"])
    proxy = _msr("z", "available_public", 1, executed="down", proxy=True)
    out["priority_budget"] = _question_doc(copy.deepcopy(pr), AB2, [_msr("x", "available_public", 11), copy.deepcopy(noisy), copy.deepcopy(proxy)],
                                           "R4", ["msr_x", "msr_y", "msr_z"], budget=12)
    out["priority_noise"] = _question_doc(copy.deepcopy(pr), AB2, [_msr("x"), copy.deepcopy(noisy), copy.deepcopy(proxy)], "R5", ["msr_x", "msr_y", "msr_z"])
    pr2 = [_hyp("hyp_h1", [("x", ["up"]), ("z", ["up"])]), _hyp("hyp_h2", [("x", ["down"]), ("z", ["down"])])]
    out["priority_proxy"] = _question_doc(copy.deepcopy(pr2), AB2, [_msr("x"), copy.deepcopy(proxy)], "RP", ["msr_x", "msr_z"])
    pr3 = copy.deepcopy(pr2)
    pr3[0]["state"], pr3[0]["eliminated_by"] = "eliminated", _el(["obs_z_t0", "obs_z_t1"], 1, "исход заместителя down")
    out["proxy_eliminates_wrongly"] = _question_doc(pr3, AB2, [_msr("x"), copy.deepcopy(proxy)], "RP", ["msr_x", "msr_z"])
    out["request_only"] = _question_doc([_hyp("hyp_h1", [("x", ["up"])]), _hyp("hyp_h2", [("x", ["down"])])], AB2, [_msr("x")], "R6", ["msr_x"])
    obs_xy = ["obs_x_t0", "obs_x_t1", "obs_y_t0", "obs_y_t1"]

    def je(idx1=None, idx3=0, proj_bad=False):
        h1 = _hyp("hyp_h1", [("x", ["up", "down"]), ("y", ["up", "down"])], [["up", "up"]] if proj_bad else [["up", "up"], ["down", "down"]],
                  "eliminated", _el(obs_xy, idx1, "сочетание (up, down) не допускается"))
        h2 = _hyp("hyp_h2", [("x", ["up"]), ("y", ["down"])])
        h3 = _hyp("hyp_h3", [("x", ["down"]), ("y", ["up", "flat", "down"])], None, "eliminated", _el(["obs_x_t0", "obs_x_t1"], idx3, "x = up"))
        return _question_doc([h1, h2, h3], [("ans_a", ["hyp_h1", "hyp_h3"]), ("ans_b", ["hyp_h2"])],
                             [_msr("x", "available_public", 1, executed="up"), _msr("y", "available_public", 1, executed="down")], "R2", [], answer="ans_b")
    out["joint_elimination"] = je()
    out["joint_elimination_index_given"] = je(idx1=0)
    out["single_violation_index_null"] = je(idx3=None)
    out["joint_projection_mismatch"] = je(proj_bad=True)
    return out


# ------------------------------------------------------------------------------------------- C1
def _claim_doc(obs, calc, scope, claim_value=25.0, status="supported_within_limits", fn="pct_change"):
    ev = {"type": "evidence", "id": "ev_w7", "items": [o["id"] for o in obs] + [calc["id"]],
          "coverage": {"product": "товар X (синтетика)", "regions": sorted({o["entity"]["region"] for o in obs}),
                       "period": {"start": min(o["observed_period"]["start"] for o in obs), "end": max(o["observed_period"]["end"] for o in obs)}},
          "provenance": {"independence_group": "w7", "attestation": "none", "attested_by": None}}
    formal = {"metric": fn, "population": "пример W7", "unit": calc["output"]["unit"], "operator": "eq", "value": claim_value,
              "interval": None, "tolerance": 0.05, "scope": scope}
    cl = {"type": "claim", "id": "clm_w7", "text": "Пример утверждения W7", "claim_type": "descriptive_quantity", "quantitative": True,
          "formal": formal, "calculation_id": calc["id"], "evidence_ids": ["ev_w7"], "hypothesis_ids": [], "epistemic_status": "computed",
          "stated_by": {"kind": "external", "name": "пример"}, "stated_at": _ts(8), "readings": []}
    v = {"type": "verdict", "id": "vrd_w7", "subject": {"type": "claim", "id": "clm_w7"}, "status": status, "answer": None,
         "axes": {"source_authenticity": {"result": "not_applicable", "note": "синтетика"}, **copy.deepcopy(AXES_PASS),
                  "statistical_sufficiency": {"result": "not_applicable", "note": "нет выборки"},
                  "causal_interpretation": {"result": "not_applicable", "note": "нет причинного вывода"}},
         "error_control": {"method": "recomputation", "alpha": None, "prespecified": True, "family_size": 1, "stopping_rule": None, "preconditions": []},
         "computed_by": {"engine": "proof_engine", "version": "w7-example"}, "calculation_ids": [calc["id"]], "evidence_ids": ["ev_w7"],
         "assumptions": [], "limits": ["синтетический пример W7"], "what_would_suffice": None, "blocking_reason": None,
         "measurements_that_would_identify": [], "data_basis": "synthetic", "supersedes": None, "issued_at": _ts(14), "not_a_legal_finding": True}
    doc = {"schema_version": "0.3.0", "stream": "w4", "direction": "out", "note": "пример W7 к C1 (синтетика)", "records": obs + [calc, ev, cl, v]}
    rehash_records(doc)
    return doc


def _scope(period, base, regions=("region_a",), product="товар X (синтетика)"):
    return {"variable": "retail_price", "product": product, "regions": list(regions),
            "period": {"start": period[0], "end": period[1]}, "base_period": None if base is None else {"start": base[0], "end": base[1]}}


SEP, OCT = ("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-10-31")


def build_scope_cases():
    out = {}

    def pair(p0, p1, region="region_a"):
        o0 = _obs(f"obs_p0_{region}", "retail_price", 20000.0, *p0, region=region)
        o1 = _obs(f"obs_p1_{region}", "retail_price", 25000.0, *p1, region=region)
        return [o0, o1], _calc("calc_w7_pct", "pct_change", [o1["id"], o0["id"]], {}, 25.0, "процент")

    obs, c = pair(SEP, OCT)
    out["scope_ok_months"] = _claim_doc(obs, c, _scope(OCT, SEP))
    obs, c = pair(("2026-10-01", "2026-10-07"), ("2026-10-08", "2026-10-14"))
    out["scope_two_weeks_vs_two_months"] = _claim_doc(obs, c, _scope(("2026-09-01", "2026-10-31"), None))
    obs, c = pair(SEP, OCT, region="region_b")
    out["scope_foreign_region"] = _claim_doc(obs, c, _scope(OCT, SEP))
    obs, c = pair(("2025-09-01", "2025-09-30"), OCT)
    out["scope_foreign_base"] = _claim_doc(obs, c, _scope(OCT, SEP))
    obs, c = pair(SEP, OCT)
    out["scope_missing"] = _claim_doc(obs, c, None)
    oa, _ = pair(SEP, OCT, "region_a")
    ob, _ = pair(SEP, OCT, "region_b")
    ob[1]["value"] = 21000.0
    jev = _calc("calc_w7_jev", "jevons_index", [oa[1]["id"], oa[0]["id"], ob[1]["id"], ob[0]["id"]], {"base": 100},
                100 * ((25000 / 20000) * (21000 / 20000)) ** 0.5, "индекс")
    d = _claim_doc(oa + ob, jev, _scope(OCT, SEP, ("region_a", "region_b"), None), claim_value=jev["output"]["value"], fn="jevons_index")
    out["scope_basket_two_regions_ok"] = d
    obs, c = pair(SEP, OCT)
    out["scope_basket_region_uncovered"] = _claim_doc(obs, c, _scope(OCT, SEP, ("region_a", "region_b"), None))
    obs, c = pair(SEP, OCT)
    out["scope_refuted_by_recomputation_no_scope"] = _claim_doc(obs, c, None, claim_value=30.0, status="refuted")
    return out


# ------------------------------------------------------------------------------------------- S2
def build_s2_cases():
    p = ROOT / "handoffs_real" / "w5" / "detector_supported.json"
    if not p.exists():
        return {}
    base = json.loads(p.read_text(encoding="utf-8"))
    base["schema_version"] = "0.3.0"
    out = {}

    def var(fn):
        d = copy.deepcopy(base)
        fn(d)
        rehash_records(d)
        return d
    rec = lambda d, i: next(r for r in d["records"] if r["id"] == i)
    out["s2_family_of_two_ok"] = var(lambda d: None)
    out["s2_first_run_family_one"] = var(lambda d: rec(d, "vrd_detector_fnr")["error_control"].__setitem__("family_size", 1))
    out["s2_alpha_differs"] = var(lambda d: rec(d, "vrd_detector_fnr_r2")["error_control"].__setitem__("alpha", 0.04))
    return out


def build_all():
    out = {}
    out.update(build_question_cases())
    out.update(build_scope_cases())
    out.update(build_s2_cases())
    return out


def write_expectations():
    body = {"what": "ожидания W7 к редакции 0.3.0, выведенные вручную по тексту README до запуска валидатора 0.3.0",
            "readme_sha256": hashlib.sha256((ROOT / "mc_contracts" / "README.md").read_bytes()).hexdigest(),
            "schema_sha256": hashlib.sha256((ROOT / "mc_contracts" / "contracts.schema.json").read_bytes()).hexdigest(),
            "written_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "blackbox_0_3_0_present_when_written": (ROOT / "mc_contracts" / "VERSION_0_3_0_BLACKBOX").exists(),
            "expectations": EXPECT}
    body["expectations_sha256"] = "sha256:" + hashlib.sha256(canonical(EXPECT)).hexdigest()
    OUT.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    return body


def run(use_blackbox=False, outdir=None):
    from .checker import check_document
    docs = build_all()
    rows = []
    for name, doc in docs.items():
        e = EXPECT[name]
        ch = check_document(doc)
        codes = sorted({f.code for f in ch.findings})
        row = {"case": name, "expected_codes": e["codes"], "mc_verify_codes": codes, "mc_verify_findings": [f.line() for f in ch.findings]}
        if e.get("rule") is not None and getattr(ch, "case", None):
            der = ch.derive_question("q_w7")
            row["mc_verify_rule"], row["mc_verify_list"] = der["rule"], sorted(der["named"])
            row["rule_matches_expectation"] = der["rule"] == e["rule"] and sorted(der["named"]) == e["list"]
        row["codes_match_expectation"] = set(e["codes"]) <= set(codes) if e.get("codes_at_least") else codes == sorted(e["codes"])
        if use_blackbox:
            from .blackbox import run_validator_doc
            rc, bb, lines = run_validator_doc(doc)
            row["validator_codes"], row["validator_output"] = sorted(bb), lines
            row["validator_matches_expectation"] = set(e["codes"]) <= bb if e.get("codes_at_least") else sorted(bb) == sorted(e["codes"])
        rows.append(row)
        if outdir:
            Path(outdir).mkdir(parents=True, exist_ok=True)
            (Path(outdir) / f"{name}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return rows


def main(argv=None):
    a = (argv if argv is not None else sys.argv[1:]) or ["run"]
    if a[0] == "expectations":
        b = write_expectations()
        print(b["expectations_sha256"], b["written_at_utc"])
        return 0
    if a[0] == "build":
        run(outdir=a[1])
        return 0
    rows = run(use_blackbox="--blackbox" in a)
    for r in rows:
        print(r["case"], "ожидание:", r["expected_codes"], "mc_verify:", r["mc_verify_codes"], r.get("mc_verify_rule"),
              "OK" if r["codes_match_expectation"] and r.get("rule_matches_expectation", True) else "РАСХОЖДЕНИЕ",
              ("| ЧЯ: " + str(r["validator_codes"])) if "validator_codes" in r else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
