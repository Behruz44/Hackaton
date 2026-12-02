"""Проверка правила 0.2.5 «достижимость ответа»: приведение пакета к выводу mc_verify, края правила, мутации.

conform(doc) пересчитывает расчёты, исходы, разделимость, состояния гипотез и приводит вердикт по вопросу и
условие остановки к выводу mc_verify. Если после этого чёрный ящик сообщает нарушение — реализации расходятся
в выводе R1–R7 на этом пакете.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from . import calc as C
from .canon import rechain_journal, rehash_records
from .checker import Checker

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "fixtures" / "valid"


def _rec(d, rid):
    return next(r for r in d["records"] if r["id"] == rid)


def _load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _recompute(d):
    ch = Checker(d)
    ch.index()
    ch.recompute_all()
    for cid, c in ch.calcs.items():
        v = ch.value.get(cid)
        if v is not None:
            c["output"]["value"] = int(v) if isinstance(v, int) else float(v)
    ch = Checker(d)
    ch.index()
    ch.recompute_all()
    for m in ch.msrs.values():
        if m["outcome"]:
            v = ch.value.get(m["outcome"]["calculation_id"])
            if isinstance(v, int):
                m["outcome"]["labels"] = [x for x in ("up", "flat", "down") if x in C.mask_to_labels(v)]
    return ch


def conform(d, question="q_cost_only"):
    """Привести пакет к выводу mc_verify. Возвращает вывод R1–R7 по вопросу или None, если привести нельзя."""
    ch = _recompute(d)
    for m in ch.msrs.values():
        for dsc in m["discriminates"]:
            a, b = dsc["pair"]
            if a in ch.hyps and b in ch.hyps:
                dsc["separable"] = ch.separability(ch.hyps[a], ch.hyps[b], m)
    elim = ch.eliminated_set()
    for hid, h in ch.hyps.items():
        if hid in elim:
            m = ch.msrs[elim[hid][0]]
            idx = next(i for i, im in enumerate(h["implications"]) if im["variable"] == m["variable"])
            h["state"] = "eliminated"
            h["eliminated_by"] = {"observation_ids": list(m["result_observation_ids"]), "implication_index": idx,
                                  "reason": f"исход {m['id']} вне предсказанного множества"}
        else:
            h["state"], h["eliminated_by"] = "consistent", None
    if "journal" in d:
        ents = [e for e in d["journal"] if e["action"] == "hypothesis_eliminated"]
        if elim and not ents:
            return None
        for e in ents:
            e["refs"] = sorted(elim)
        if not elim:
            d["journal"] = [e for e in d["journal"] if e["action"] != "hypothesis_eliminated"]
            for n, e in enumerate(d["journal"]):
                e["seq"] = n + 1
    rehash_records(d)
    ch = Checker(d)
    ch.index()
    ch.recompute_all()
    der = ch.derive_question(question)
    if der["rule"] in ("R2", "R3"):
        return None
    v = next(r for r in d["records"] if r["type"] == "verdict" and r["subject"] == {"type": "question", "id": question}
             and not any(x.get("supersedes") == r["id"] for x in d["records"] if x["type"] == "verdict"))
    v["status"], v["answer"] = der["status"], None
    v["measurements_that_would_identify"] = sorted(der["named"]) if der["rule"] == "R6" else []
    if der["rule"] in ("R4", "R5"):
        v["blocking_reason"] = None
        v["what_would_suffice"] = {"description": "назвать измерения по правилу", "measurement_ids": sorted(der["named"]),
                                   "required_n": None, "required_n_calculation_id": None}
        v["axes"]["causal_interpretation"] = {"result": "not_assessed", "note": "не оценивается"}
    else:
        v["what_would_suffice"] = None
        v["blocking_reason"] = f"вывод mc_verify: {der['rule']}"
        v["axes"]["causal_interpretation"] = {"result": "fail", "note": "ответ не выводится"}
    if "journal" in d:
        for e in d["journal"]:
            if e["action"] == "stopped" and question in e["refs"]:
                e["stop_condition"] = der["stop"]
    else:
        d["stop_condition"] = der["stop"]
    rehash_records(d)
    if "journal" in d:
        rechain_journal(d)
    return der


# --------------------------------------------------------------------------- края правила (пробы)
def _set_impl(d, hid, var, pred):
    h = _rec(d, hid)
    h["implications"] = [i for i in h["implications"] if i["variable"] != var]
    if pred is not None:
        h["implications"].append({"variable": var, "predicted": list(pred), "derived_by": "analytic"})


def probe_no_implication():
    """Гипотеза без следствия для переменной: bundle_valid, у hyp_cost удалено следствие по марже → обе гипотезы допускают всё."""
    d = _load("bundle_valid.json")
    _set_impl(d, "hyp_cost", "firm_unit_margin_share", None)
    return d


def probe_explicit_full_set():
    """То же, но следствие явно задано всеми тремя исходами — должно вести себя так же, как отсутствие следствия."""
    d = _load("bundle_valid.json")
    _set_impl(d, "hyp_cost", "firm_unit_margin_share", ["up", "flat", "down"])
    return d


def probe_noisy_only_unobtained_resolves():
    """Шумное выполненное измерение: разрешил бы только исход, которого нет среди полученных.
    bundle_noise_limited: wholesale дал {flat, up}; hyp_cost допускает {up, flat, down}, остальные — {up, flat};
    продажи и маржа ничего не различают. Исход down оставил бы одну hyp_cost, но он не получен."""
    d = _load("bundle_noise_limited.json")
    _set_impl(d, "hyp_cost", "wholesale_cost", ["up", "flat", "down"])
    for h in ("hyp_cost_and_conduct", "hyp_conduct", "hyp_demand"):
        _set_impl(d, h, "wholesale_cost", ["up", "flat"])
    for h in ("hyp_cost", "hyp_cost_and_conduct", "hyp_conduct", "hyp_demand"):
        _set_impl(d, h, "sales_volume", ["down"])
        _set_impl(d, h, "firm_unit_margin_share", ["up", "flat", "down"])
    return d


def probe_noisy_obtained_resolves():
    """Контроль к предыдущему: разрешает полученный исход up (hyp_cost допускает только up среди {flat, up})."""
    d = probe_noisy_only_unobtained_resolves()
    _set_impl(d, "hyp_cost", "wholesale_cost", ["up", "down"])
    for h in ("hyp_cost_and_conduct", "hyp_conduct", "hyp_demand"):
        _set_impl(d, h, "wholesale_cost", ["flat", "down"])
    return d


def probe_count_measurement():
    """Измерение типа count без объявленных исходов, но со следствиями гипотез по его переменной.
    bundle_unattainable: hyp_cost → zero, hyp_cost_and_conduct → positive по audit_reference_positive.
    Вместе с маржой (down) это оставляет одну hyp_cost — ответ достижим, если исходы count берутся из следствий."""
    d = _load("bundle_unattainable.json")
    _set_impl(d, "hyp_cost", "audit_reference_positive", ["zero"])
    _set_impl(d, "hyp_cost_and_conduct", "audit_reference_positive", ["positive"])
    return d


def probe_empty_consistent_only():
    """Единственное «разрешающее» сочетание исходов — то, при котором не остаётся ни одной гипотезы.
    bundle_unattainable как есть: продажи up исключают все три гипотезы C. Пустое множество не считается ответом."""
    return _load("bundle_unattainable.json")


def probe_two_questions():
    """Два вопроса в одном кейсе: q_cost_only недостижим (R7), q_cost_role — достижим (R6, маржа down оставит
    hyp_cost и hyp_cost_and_conduct, оба в классе cost_involved)."""
    d = _load("bundle_unattainable.json")
    q2 = {"id": "q_cost_role", "text": "Участвует ли рост издержек в объяснении?",
          "answers": [{"label": "cost_involved", "text": "да", "hypothesis_ids": ["hyp_cost", "hyp_cost_and_conduct"]},
                      {"label": "cost_not_involved", "text": "нет", "hypothesis_ids": ["hyp_demand", "hyp_conduct"]}]}
    d["case"]["questions"].append(q2)
    v = copy.deepcopy(_rec(d, "vrd_cost_only"))
    v["id"], v["subject"] = "vrd_cost_role", {"type": "question", "id": "q_cost_role"}
    d["records"].append(v)
    j = d["journal"]
    j[0]["refs"].append("q_cost_role")
    k = next(i for i, e in enumerate(j) if e["action"] == "verdict_issued" and "vrd_cost_only" in e["refs"])
    j[k]["refs"].append("vrd_cost_role")
    # остановка только по q_cost_only; по q_cost_role исследование продолжается (остановки нет)
    return d


def probe_two_questions_one_stop():
    """Два вопроса с разными условиями остановки (R7 и R6) и одной записью stopped на оба: одно поле stop_condition
    не может выразить два условия, а вторая запись stopped нарушила бы «stopped — последняя» (Q5)."""
    d = probe_two_questions()
    st = next(e for e in d["journal"] if e["action"] == "stopped")
    st["refs"] = ["q_cost_only", "q_cost_role"]
    return d


PROBES = {
    "attain_no_implication": (probe_no_implication, "q_cost_only"),
    "attain_explicit_full_set": (probe_explicit_full_set, "q_cost_only"),
    "attain_noisy_only_unobtained_resolves": (probe_noisy_only_unobtained_resolves, "q_cost_only"),
    "attain_noisy_obtained_resolves": (probe_noisy_obtained_resolves, "q_cost_only"),
    "attain_count_measurement": (probe_count_measurement, "q_cost_only"),
    "attain_empty_consistent_only": (probe_empty_consistent_only, "q_cost_only"),
    "attain_two_questions": (probe_two_questions, ("q_cost_only", "q_cost_role")),
    "attain_two_questions_one_stop": (probe_two_questions_one_stop, ("q_cost_only", "q_cost_role")),
}


def build_probe(name):
    fn, qs = PROBES[name]
    d = fn()
    ders = {}
    for q in (qs if isinstance(qs, tuple) else (qs,)):
        der = conform(d, q)
        ders[q] = None if der is None else {k: (sorted(v) if isinstance(v, set) else v) for k, v in der.items()}
    return d, ders


# ------------------------------------------------------------------------------------- мутации
def attain_mutations():
    """Мутации на правило 0.2.5: (описание, документ, ожидание mc_verify). Каждая — пара: пакет, приведённый к выводу
    mc_verify (обе реализации должны его принять), и тот же пакет с исходным вердиктом (должны отклонить, если вывод изменился)."""
    out = []

    def pair(base, desc, edit, q="q_cost_only"):
        d0 = _load(base)
        orig_rule = Checker(copy.deepcopy(d0))
        orig_rule.run()
        orig = orig_rule.derive_question(q)["rule"]
        raw = copy.deepcopy(d0)
        edit(raw)
        conf = copy.deepcopy(raw)
        der = conform(conf, q)
        if der is None:
            return
        out.append((base, f"{desc} → вывод {der['rule']} (был {orig}); вердикт приведён", conf, "conformed", der["rule"]))
        # тот же пакет без приведения вердикта: только пересчёт и состояния
        stale = copy.deepcopy(raw)
        _recompute(stale)
        rehash_records(stale)
        if "journal" in stale:
            rechain_journal(stale)
        if der["rule"] != orig:
            out.append((base, f"{desc} → вывод {der['rule']} (был {orig}); вердикт прежний", stale, "stale", der["rule"]))

    U, V, B = "bundle_unattainable.json", "bundle_valid.json", "bundle_budget_exhausted.json"
    M = "firm_unit_margin_share"
    # недостижимое → достижимое правкой следствий
    pair(U, "hyp_demand: маржа {up}", lambda d: _set_impl(d, "hyp_demand", M, ["up"]))
    pair(U, "hyp_cost_and_conduct: маржа {up}", lambda d: _set_impl(d, "hyp_cost_and_conduct", M, ["up"]))
    pair(U, "hyp_cost: маржа {down}, hyp_cost_and_conduct: маржа {up, flat}",
         lambda d: (_set_impl(d, "hyp_cost", M, ["down"]), _set_impl(d, "hyp_cost_and_conduct", M, ["up", "flat"])))
    pair(U, "hyp_demand: продажи {up}", lambda d: _set_impl(d, "hyp_demand", "sales_volume", ["up"]))
    pair(U, "hyp_demand: маржа без следствия", lambda d: _set_impl(d, "hyp_demand", M, None))
    pair(U, "hyp_cost: продажи {flat}", lambda d: _set_impl(d, "hyp_cost", "sales_volume", ["flat"]))
    # достижимое → недостижимое правкой следствий
    pair(V, "hyp_cost: маржа без следствия", lambda d: _set_impl(d, "hyp_cost", M, None))
    pair(V, "hyp_cost: маржа {up, flat, down}", lambda d: _set_impl(d, "hyp_cost", M, ["up", "flat", "down"]))
    pair(V, "hyp_cost_and_conduct: маржа {flat, down}", lambda d: _set_impl(d, "hyp_cost_and_conduct", M, ["flat", "down"]))
    pair(B, "hyp_cost: маржа {up, flat, down}", lambda d: _set_impl(d, "hyp_cost", M, ["up", "flat", "down"]))
    pair(B, "hyp_cost_and_conduct: маржа {flat, down}", lambda d: _set_impl(d, "hyp_cost_and_conduct", M, ["flat", "down"]))
    # доступность и стоимость не влияют на достижимость
    for av in ("available_public", "requires_audit", "unavailable"):
        def f(d, av=av):
            m = _rec(d, "msr_firm_margin")
            m["availability"] = av
            m["status"] = "unavailable" if av == "unavailable" else "candidate"
        pair(U, f"msr_firm_margin.availability → {av}", f)
    pair(U, "msr_firm_margin.cost → 100", lambda d: _rec(d, "msr_firm_margin")["cost"].__setitem__("amount", 100))
    # исходы выполненного измерения: шум расширяет или сужает множество полученных исходов
    for nh in (1.5, 30.0):
        def f(d, nh=nh):
            m = _rec(d, "msr_wholesale_cost")
            m["resolution"]["noise_halfwidth"] = nh
            _rec(d, m["outcome"]["calculation_id"])["params"]["noise_halfwidth"] = nh
        pair(U, f"msr_wholesale_cost.noise_halfwidth → {nh}", f)
        pair(V, f"msr_wholesale_cost.noise_halfwidth → {nh}", f)
    for base in (U, V):
        def f(d):
            for o in ("obs_cost_a_oct",):
                _rec(d, o)["value"] = 15200
        pair(base, "obs_cost_a_oct 19000 → 15200 (изменение +1.3 %, исход flat)", f)
        def g(d):
            _rec(d, "obs_cost_a_oct")["value"] = 15200
            m = _rec(d, "msr_wholesale_cost")
            m["resolution"]["noise_halfwidth"] = 1.5
            _rec(d, m["outcome"]["calculation_id"])["params"]["noise_halfwidth"] = 1.5
        pair(base, "obs_cost_a_oct → 15200 и noise_halfwidth 1.5 (исходы {flat, up})", g)
    # count-измерение со следствиями
    pair(U, "count-измерение: hyp_cost → zero, hyp_cost_and_conduct → positive",
         lambda d: (_set_impl(d, "hyp_cost", "audit_reference_positive", ["zero"]),
                    _set_impl(d, "hyp_cost_and_conduct", "audit_reference_positive", ["positive"])))
    return out
