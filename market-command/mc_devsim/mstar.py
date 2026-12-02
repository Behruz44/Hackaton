"""Независимый вывод статуса по вопросу по тексту спецификации контрактов 0.3.0 (D1–D8, R1–R7, RP).

Реализация W2 по README спецификации; код валидатора не используется. Два режима:
- spec  — J(h) из записей гипотез выхода (joint_implications, иначе произведение predicted): проверяет, что
          статус, условие остановки и список измерений следуют из записей выхода;
- truth — J(h) из независимой таблицы W2 (mc_devsim.joint) для 27 объявленных гипотез: проверяет объяснение
          отказа относительно объявленной модели, а не относительно следствий, которые записало ядро.
"""
from __future__ import annotations

import itertools
from math import inf

from mc_contracts import calc

from . import joint

SIGN = ("down", "flat", "up")


def _labels(m: dict, recs: dict):
    out = m.get("outcome")
    if m.get("status") != "executed" or out is None:
        return None
    c = recs.get(out.get("calculation_id"))
    if c is not None and c.get("type") == "calculation" and c["function"]["name"] == "outcome_set_sign":
        try:
            vals = [recs[i]["output"]["value"] if recs[i]["type"] == "calculation" else recs[i]["value"]
                    for i in c["inputs"]]
            return frozenset(calc.decode_sign_mask(calc.compute("outcome_set_sign", c["function"]["version"],
                                                                 vals, c["params"])))
        except Exception:  # пересчёт невозможен — берём запись, как D2
            pass
    return frozenset(out["labels"])


def _J_spec(h: dict):
    vs = [i["variable"] for i in h["implications"]]
    ji = h.get("joint_implications")
    if isinstance(ji, dict):
        order = [ji["variables"].index(v) for v in vs]
        return vs, frozenset(tuple(row[i] for i in order) for row in ji["allowed"])
    return vs, frozenset(itertools.product(*[i["predicted"] for i in h["implications"]]))


def _J_truth(hid: str, msr_var: dict):
    vs = [msr_var[m] for m in joint.MSR_IDS]
    return vs, joint.table()[hid]


def derive(doc: dict, mode: str = "spec") -> dict:
    recs = {r["id"]: r for r in doc["records"] if isinstance(r, dict) and "id" in r}
    q = doc["case"]["questions"][0]
    cls = {h: a["label"] for a in q["answers"] for h in a["hypothesis_ids"]}
    msrs = [r for r in doc["records"] if r.get("type") == "measurement" and r["resolution"]["type"] == "sign"]
    var_of = {m["id"]: m["variable"] for m in msrs}
    J = {}
    for hid in cls:
        if mode == "truth":
            J[hid] = _J_truth(hid, var_of)
        elif hid in recs and recs[hid].get("type") == "hypothesis":
            J[hid] = _J_spec(recs[hid])
    budget = doc["case"].get("budget")
    spent = sum(m["cost"]["amount"] for m in msrs if m["status"] == "executed")
    remaining = inf if budget is None else budget["amount"] - spent

    direct_ev, O, P = {}, [], {}
    for m in msrs:
        proxy = m.get("indicator") == "proxy"
        lab = _labels(m, recs) if m["status"] == "executed" else None
        if m["status"] != "executed" or proxy:
            O.append(m["id"]); P[m["id"]] = tuple(m["resolution"]["outcomes"])
        else:
            direct_ev[m["id"]] = lab
            if lab is not None and len(lab) > 1:
                O.append(m["id"]); P[m["id"]] = tuple(sorted(lab))

    memo = {}

    def cons(hid, ev):
        key = (hid, tuple(sorted((mid, frozenset(s)) for mid, s in ev.items())))
        if key not in memo:
            vs, rows = J[hid]
            idx = [(vs.index(var_of[mid]), s) for mid, s in key[1] if var_of[mid] in vs]
            memo[key] = any(all(t[i] in s for i, s in idx) for t in rows)
        return memo[key]

    C = [h for h in J if cons(h, {k: v for k, v in direct_ev.items() if v is not None})]
    base = {k: v for k, v in direct_ev.items() if v is not None}

    def single_answer(ev):
        alive = [h for h in C if cons(h, ev)]
        return bool(alive) and len({cls[h] for h in alive}) == 1

    def sufficient(S):
        for prof in itertools.product(*[P[m] for m in S]):
            ev = dict(base)
            for m, o in zip(S, prof):
                ev[m] = {o}
            if single_answer(ev):
                return True
        return False

    suff = []
    for r in range(len(O) + 1):
        for S in itertools.combinations(O, r):
            fs = frozenset(S)
            # монотонность D5: надмножество достаточного достаточно
            if any(T <= fs for T in suff) or sufficient(S):
                suff.append(fs)
    minimal = [S for S in suff if not any(T < S for T in suff)]
    mstar = frozenset().union(*minimal) if minimal else frozenset()

    def A(h, m):
        return frozenset(o for o in P[m] if cons(h, dict(base, **{m: {o}})))

    pairs = [(a, b) for a, b in itertools.combinations(C, 2) if cls[a] != cls[b]]
    informative = {m for m in O if any(A(a, m) != A(b, m) for a, b in pairs)}
    by_id = {m["id"]: m for m in msrs}
    K = {m for m in O if by_id[m]["status"] != "executed" and by_id[m]["availability"] == "available_public"
         and by_id[m]["cost"]["amount"] <= remaining and (m in informative or m in mstar)}

    out = {"C": sorted(C), "O": sorted(O), "M_star": sorted(mstar), "minimal_sets": sorted(sorted(S) for S in minimal),
           "K": sorted(K)}
    if not C:
        out.update(status="model_rejected", stop="model_rejected")
    elif len({cls[h] for h in C}) == 1:
        out.update(status="resolved_within_limits", stop="protocol_complete", answer=cls[C[0]])
    elif K:
        out.update(status="continue", stop=None)
    elif not mstar:
        out.update(status="non_identifiable", stop="non_identifiable")
    else:
        ms = [by_id[m] for m in mstar]
        if any(m["status"] != "executed" and m["availability"] == "available_public" for m in ms):
            out.update(status="insufficient_evidence", stop="budget_exhausted")
        elif any(m["status"] == "executed" and m.get("indicator") != "proxy" for m in ms):
            out.update(status="insufficient_evidence", stop="noise_limited")
        elif any(m.get("indicator") == "proxy" for m in ms):
            out.update(status="insufficient_evidence", stop="proxy_limited")
        else:
            out.update(status="non_identifiable", stop="data_unavailable")
    return out


def listed_measurements(v: dict) -> list:
    if v.get("status") == "insufficient_evidence":
        return sorted((v.get("what_would_suffice") or {}).get("measurement_ids", []))
    return sorted(v.get("measurements_that_would_identify", []))


def explanation_check(doc: dict, verdict: dict, mode: str) -> dict:
    d = derive(doc, mode)
    listed = listed_measurements(verdict)
    return {"mode": mode, "derived_status": d["status"], "derived_stop": d["stop"], "M_star": d["M_star"],
            "listed": listed, "status_matches": verdict.get("status") == d["status"],
            "stop_matches": doc.get("stop_condition") == d["stop"],
            "list_equals_M_star": listed == d["M_star"] if d["status"] in ("insufficient_evidence", "non_identifiable") else None}
