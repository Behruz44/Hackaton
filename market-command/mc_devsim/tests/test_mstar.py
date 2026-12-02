"""Независимый вывод M* и статуса по спецификации 0.3.0 на малых случаях, разобранных вручную."""
from __future__ import annotations

import itertools

from mc_devsim import joint, mstar
from mc_model.declared import HYPOTHESES, MEASUREMENTS, QUESTION

VARS = [m["variable"] for m in MEASUREMENTS]


def doc(executed: dict, availability: dict | None = None, budget=None, proxy=(), joint_hyps=True, costs=None):
    """Минимальная передача: 27 гипотез (с joint_implications из таблицы W2 или без них), четыре измерения."""
    availability = availability or {}
    costs = costs or {}
    t = joint.table()
    recs = []
    for h in HYPOTHESES:
        marg = [sorted({x[i] for x in t[h]}) for i in range(4)]
        rec = {"type": "hypothesis", "id": h,
               "implications": [{"variable": v, "predicted": p} for v, p in zip(VARS, marg)]}
        if joint_hyps:
            rec["joint_implications"] = {"variables": VARS, "allowed": sorted(list(x) for x in t[h])}
        else:
            rec["joint_implications"] = None
        recs.append(rec)
    for m in MEASUREMENTS:
        ex = m["id"] in executed
        recs.append({"type": "measurement", "id": m["id"], "variable": m["variable"],
                     "status": "executed" if ex else "candidate",
                     "availability": availability.get(m["id"], "available_public"),
                     "cost": {"amount": costs.get(m["id"], m["cost"])},
                     "resolution": {"type": "sign", "outcomes": ["down", "flat", "up"]},
                     **({"indicator": "proxy"} if m["id"] in proxy else {}),
                     "outcome": {"calculation_id": None, "labels": executed[m["id"]]} if ex else None})
    return {"case": {"questions": [QUESTION], "budget": None if budget is None else {"amount": budget}},
            "records": recs}


P, C, V, M = (m["id"] for m in MEASUREMENTS)


def test_price_and_cost_up_needs_volume_and_margin():
    """Цена up, издержки up. Совместно: margin up оставляет cost_up_demand_up (сочетание up, up, up, up) —
    не хватает одной маржи; volume down оставляет cost_up и др. — не хватает одного объёма; volume down и
    margin up оставляют только гипотезы с ростом поведения (test_oracle.test_joint_sets_hand_derived).
    Минимальный достаточный набор — {объём, маржа}; оба по запросу → R6, data_unavailable."""
    d = doc({P: ["up"], C: ["up"]}, availability={V: "requires_request", M: "requires_request"})
    r = mstar.derive(d, "spec")
    assert r["M_star"] == sorted([V, M]) and r["minimal_sets"] == [sorted([M, V])]
    assert r["status"] == "non_identifiable" and r["stop"] == "data_unavailable"
    # та же картина без совместных множеств (0.2.x): cost_up_demand_up и cost_up_conduct_up_demand_up
    # неразличимы по отдельным множествам → M* пуст → R7
    r0 = mstar.derive(doc({P: ["up"], C: ["up"]}, availability={V: "requires_request", M: "requires_request"},
                          joint_hyps=False), "spec")
    assert r0["M_star"] == [] and r0["stop"] == "non_identifiable"


def test_budget_and_continue():
    # объём и маржа открыты, но бюджет исчерпан (0 после 0 + 2): R4, список = M*, хотя маржа и объём «дороже»
    d = doc({P: ["up"], C: ["up"]}, budget=2)
    r = mstar.derive(d, "spec")
    assert r["status"] == "insufficient_evidence" and r["stop"] == "budget_exhausted" and r["M_star"] == sorted([V, M])
    # бюджет хватает на объём — объём входит в M*, R3 запрещает остановку
    r2 = mstar.derive(doc({P: ["up"], C: ["up"]}, budget=7), "spec")
    assert r2["status"] == "continue" and V in r2["K"]


def test_proxy_cost_is_not_evidence():
    """Издержки — заместитель: их исход гипотез не исключает (P1). Цена up: остаются все гипотезы с ценой up,
    оба ответа. Издержки входят в O; объём, маржа — по запросу. M* непуст; если в M* есть заместитель — RP."""
    d = doc({P: ["up"], C: ["up"]}, availability={V: "requires_request", M: "requires_request"}, proxy=(C,))
    r = mstar.derive(d, "spec")
    assert C in r["O"]
    assert r["status"] == "insufficient_evidence" and r["stop"] == "proxy_limited"
    assert C in r["M_star"]


def test_resolved_and_rejected():
    r = mstar.derive(doc({P: ["up"], C: ["flat"], V: ["down"], M: ["up"]}), "spec")
    assert r["status"] == "resolved_within_limits" and r["answer"] == "conduct_changed"
    # цена up, издержки flat, объём flat, маржа flat — по совместным множествам противоречие
    # (по отдельным: none исключена ценой, conduct_up_demand_up — маржой flat)
    r2 = mstar.derive(doc({P: ["up"], C: ["flat"], V: ["flat"], M: ["flat"]}), "spec")
    assert r2["status"] == "model_rejected" and r2["C"] == []


def test_truth_mode_equals_spec_mode_with_w2_joint():
    for v in itertools.product(("down", "flat", "up"), repeat=2):
        d = doc({P: [v[0]], C: [v[1]]}, availability={V: "requires_request", M: "requires_request"})
        assert mstar.derive(d, "spec") == mstar.derive(d, "truth")
