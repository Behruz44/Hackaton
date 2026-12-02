"""Генератор фикстур контрактов v0.

    python -m mc_contracts.build_fixtures

Все данные вымышлены и помечены synthetic=true. Следствия гипотез в фикстурах
иллюстративны: рабочие следствия выводит поток W3 перебором объявленных семейств.

Создаёт:
    fixtures/valid/*.json                 — шесть корректных пакетов (см. VALID)
    fixtures/invalid/*.json, expected.json — по одному нарушению на файл
    fixtures/streams/*.json, expected.json — передачи потоков и ожидаемые статусы W3
"""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from . import SCHEMA_VERSION, calc
from .hashing import GENESIS, content_hash, entry_hash, sha256_hex

ROOT = Path(__file__).resolve().parent.parent / "fixtures"
PRODUCT = "товар X (синтетика)"
ACTOR = {"kind": "system", "name": "journal_writer"}
FAMS = ["fam_linear_conduct", "fam_ces"]
SYN_LIMIT = "синтетические данные: вердикт относится к фикстуре, а не к реальному рынку"
SEP = ("2026-09-01", "2026-09-30")
OCT = ("2026-10-01", "2026-10-31")
RETR = "2026-11-12T09:00:00Z"
CU = "условных единиц"
HYPS = ["hyp_cost", "hyp_cost_and_conduct", "hyp_conduct", "hyp_demand"]
COST_OBS = ["obs_cost_a_sep", "obs_cost_a_oct"]
PROTOCOL_CHECK = "fixtures/raw/sampling_protocol_check.json"


# ---------- конструкторы записей ----------

def seal(rec: dict) -> dict:
    r = {k: v for k, v in rec.items() if k != "content_hash"}
    r["content_hash"] = content_hash(r)
    return r


def obs(oid, variable, region, value, unit, start, end, *, basis, available_at, retrieved_at,
        published_at=None, lag=None, method="synthetic_generator"):
    return seal({
        "type": "observation", "id": oid, "variable": variable,
        "entity": {"product": PRODUCT, "region": region},
        "value": value, "category": None, "unit": unit,
        "observed_period": {"start": start, "end": end},
        "source": {"name": "synthetic_fixture", "ref": f"fixtures/raw/{oid}.json", "license": None},
        "published_at": published_at, "retrieved_at": retrieved_at, "available_at": available_at,
        "availability_basis": basis, "declared_lag_days": lag,
        "revision": 0, "supersedes": None, "method": method,
        "raw_ref": {"sha256": "sha256:" + sha256_hex(oid.encode()), "locator": f"fixtures/raw/{oid}.json"},
        "uncertainty": None, "epistemic_status": "observed", "synthetic": True,
    })


def calc_rec(cid, fn, inputs, params, as_of, unit, pool):
    vals = [pool[i]["value"] if pool[i]["type"] == "observation" else pool[i]["output"]["value"] for i in inputs]
    out = calc.compute(fn, calc.VERSION, vals, params)
    return seal({
        "type": "calculation", "id": cid, "function": {"name": fn, "version": calc.VERSION},
        "inputs": inputs, "params": params, "as_of": as_of, "output": {"value": out, "unit": unit},
    })


def evidence(eid, items, regions, start, end, group):
    return seal({
        "type": "evidence", "id": eid, "items": items,
        "coverage": {"product": PRODUCT, "regions": regions, "period": {"start": start, "end": end}},
        "provenance": {"independence_group": group, "attestation": "none", "attested_by": None},
    })


def claim(cid, text, ctype, *, quantitative, formal, calculation_id, evidence_ids, hypothesis_ids,
          epistemic, by, at):
    return seal({
        "type": "claim", "id": cid, "text": text, "claim_type": ctype, "quantitative": quantitative,
        "formal": formal, "calculation_id": calculation_id, "evidence_ids": evidence_ids,
        "hypothesis_ids": hypothesis_ids, "epistemic_status": epistemic, "stated_by": by,
        "stated_at": at, "readings": [],
    })


def formal(metric, population, unit, operator, value, tolerance, scope=None):
    out = {"metric": metric, "population": population, "unit": unit, "operator": operator,
           "value": value, "interval": None, "tolerance": tolerance}
    if scope is not None:
        out["scope"] = scope
    return out


def scope(variable, regions, period, base_period, product=None):
    def span(per):
        return None if per is None else {"start": per[0], "end": per[1]}
    return {"variable": variable, "product": product, "regions": list(regions),
            "period": span(period), "base_period": span(base_period)}


def hypothesis(hid, label, description, mechanism, implications, state="consistent", eliminated_by=None, joint=None):
    rec = {
        "type": "hypothesis", "id": hid, "label": label, "description": description,
        "mechanism": mechanism, "model_family_ids": FAMS,
        "implications": [{"variable": v, "predicted": p, "derived_by": "analytic"} for v, p in implications],
        "state": state, "eliminated_by": eliminated_by,
    }
    if joint is not None:
        rec["joint_implications"] = {"variables": [v for v, _ in implications], "allowed": [list(row) for row in joint],
                                     "derived_by": "analytic"}
    return seal(rec)


def measurement(mid, variable, description, amount, cost_unit, basis, availability, outcomes, discriminates,
                *, rtype="sign", dead_zone=None, noise=None, status="candidate", selection_basis=None,
                results=(), outcome=None, legal_note=None, indicator=None):
    rec = {
        "type": "measurement", "id": mid, "variable": variable, "description": description,
        "cost": {"amount": amount, "unit": cost_unit, "basis": basis},
        "availability": availability, "legal_note": legal_note,
        "resolution": {"type": rtype, "outcomes": outcomes, "dead_zone": dead_zone, "noise_halfwidth": noise},
        "discriminates": [{"pair": list(p), "separable": s} for p, s in discriminates],
        "status": status, "selection_basis": selection_basis, "result_observation_ids": list(results),
        "outcome": outcome,
    }
    if indicator is not None:
        rec["indicator"] = indicator
    return seal(rec)


def outcome_of(calc_record: dict) -> dict:
    labels = sorted(calc.decode_sign_mask(calc_record["output"]["value"]))
    return {"calculation_id": calc_record["id"], "labels": labels}


def axes(**over):
    base = {
        "source_authenticity": ("not_applicable", "синтетическая фикстура, внешнего источника нет"),
        "data_quality": ("pass", "значения в допустимых диапазонах, пропусков нет"),
        "formula_correctness": ("pass", "расчёт воспроизведён реестром функций"),
        "statistical_sufficiency": ("not_applicable", "выборочный вывод не используется"),
        "coverage_match": ("pass", "охват доказательств совпадает с предметом"),
        "causal_interpretation": ("not_applicable", "причинный вывод не делается"),
    }
    base.update(over)
    return {k: {"result": r, "note": n} for k, (r, n) in base.items()}


def preconditions(sample_status="verified"):
    """Предпосылки точной гипергеометрической гарантии (S1)."""
    def item(name, status):
        return {"name": name, "status": status, "evidence_ref": PROTOCOL_CHECK if status == "verified" else None}
    return [item("frame_committed_before_seed", "verified"),
            item("sample_matches_committed_draw", sample_status),
            item("fixed_n_no_interim_looks", "verified"),
            item("reference_procedure_error_free", "declared")]


def verdict(vid, subject_type, subject_id, status, *, axes_, method, engine, calculation_ids, evidence_ids,
            assumptions, limits, issued_at, alpha=None, stopping_rule=None, answer=None, pre=(),
            what_would_suffice=None, blocking_reason=None, would_identify=(), supersedes=None):
    return seal({
        "type": "verdict", "id": vid, "subject": {"type": subject_type, "id": subject_id},
        "status": status, "answer": answer, "axes": axes_,
        "error_control": {"method": method, "alpha": alpha, "prespecified": True, "family_size": 1,
                          "stopping_rule": stopping_rule, "preconditions": list(pre)},
        "computed_by": {"engine": engine, "version": "0.0.0-fixture"},
        "calculation_ids": calculation_ids, "evidence_ids": evidence_ids,
        "assumptions": assumptions, "limits": limits,
        "what_would_suffice": what_would_suffice, "blocking_reason": blocking_reason,
        "measurements_that_would_identify": list(would_identify),
        "data_basis": "synthetic", "supersedes": supersedes, "issued_at": issued_at,
        "not_a_legal_finding": True,
    })


def chain(entries: list[dict], renumber: bool = True) -> list[dict]:
    out, prev = [], GENESIS
    for i, e in enumerate(entries, 1):
        j = {
            "id": e.get("id", f"jrn_{i:03d}"),
            "seq": i if renumber else e.get("seq", i),
            "at": e["at"], "actor": e.get("actor", ACTOR), "action": e["action"],
            "refs": e["refs"], "reason": e["reason"], "stop_condition": e.get("stop_condition"),
            "prev_hash": prev,
        }
        j["entry_hash"] = entry_hash(j)
        prev = j["entry_hash"]
        out.append(j)
    return out


def case_record(budget: float | None) -> dict:
    return {
        "id": "case_demo_synthetic_01",
        "title": "Синтетический пример: рост розничной цены товара X в регионе A",
        "questions": [{
            "id": "q_cost_only",
            "text": "Достаточно ли роста издержек, чтобы объяснить рост цены, или изменилось поведение продавцов?",
            "answers": [
                {"label": "cost_sufficient", "text": "Роста издержек достаточно", "hypothesis_ids": ["hyp_cost"]},
                {"label": "conduct_changed", "text": "Изменилось поведение продавцов",
                 "hypothesis_ids": ["hyp_cost_and_conduct", "hyp_conduct"]},
                {"label": "demand_driven", "text": "Рост цены вызван спросом", "hypothesis_ids": ["hyp_demand"]},
            ],
        }],
        "market_object": {"product": PRODUCT, "regions": ["region_a", "region_b"], "unit": "UZS/кг"},
        "period": {"start": SEP[0], "end": OCT[1]},
        "declared_families": [
            {"id": "fam_linear_conduct", "name": "Линейный спрос с параметром поведения",
             "description": "Линейный спрос, постоянные предельные издержки, параметр поведения theta."},
            {"id": "fam_ces", "name": "Спрос с постоянной эластичностью",
             "description": "CES-спрос, постоянная относительная наценка при неизменном поведении."},
        ],
        "budget": None if budget is None else {"amount": budget, "unit": CU},
        "created_at": "2026-11-12T08:00:00Z",
        "synthetic": True,
    }


# ---------- корректные пакеты ----------

# имя -> параметры сценария и ожидаемый исход по вопросу (статус, условие остановки)
VALID = {
    "bundle_valid":             dict(expect=("non_identifiable", "data_unavailable")),
    "bundle_model_rejected":    dict(cost_oct=14000, expect=("model_rejected", "model_rejected")),
    "bundle_noise_limited":     dict(cost_oct=15200, cost_noise=1.5, expect=("insufficient_evidence", "noise_limited")),
    "bundle_budget_exhausted":  dict(margin_availability="available_public", budget=4,
                                     expect=("insufficient_evidence", "budget_exhausted")),
    "bundle_blindspot_supported": dict(audit_n=1033, expect=("non_identifiable", "data_unavailable")),
    # R7: измерение маржи различает пары, но ни при каком его исходе оставшиеся гипотезы не дают один ответ
    "bundle_unattainable":      dict(demand_like_cost=True, expect=("non_identifiable", "non_identifiable")),
    # 0.3.0, D1/D3: тот же набор, что bundle_unattainable, но гипотеза спроса объявляет совместные исходы —
    # рост издержек у неё совместим только с неизменной маржей. Ответ становится достижимым (маржа «up»).
    "bundle_joint":             dict(demand_like_cost=True, demand_joint=True, expect=("non_identifiable", "data_unavailable")),
    # 0.3.0, D5/D6: ни объём, ни маржа в одиночку не различают две оставшиеся гипотезы, вместе — различают.
    "bundle_joint_pair":        dict(pair_joint=True, expect=("non_identifiable", "data_unavailable")),
    # 0.3.0, P1/RP: показатель издержек — заместитель; гипотезы по нему не исключаются.
    "bundle_proxy":             dict(cost_proxy=True, expect=("insufficient_evidence", "proxy_limited")),
}


def build_valid(*, cost_oct=19000, cost_noise=0.0, margin_availability="requires_request", budget=8,
                audit_n=300, sample_status="verified", demand_like_cost=False, demand_joint=False,
                pair_joint=False, cost_proxy=False, expect=None) -> dict:
    R: dict[str, dict] = {}

    def put(rec):
        R[rec["id"]] = rec
        return rec

    # --- цены: регион A (доступность по объявленному лагу), регион B (по дате публикации)
    put(obs("obs_price_a_sep", "retail_price", "region_a", 20000, "UZS/кг", *SEP,
            basis="declared_lag", lag=10, available_at="2026-10-10T00:00:00Z", retrieved_at=RETR))
    put(obs("obs_price_a_oct", "retail_price", "region_a", 25000, "UZS/кг", *OCT,
            basis="declared_lag", lag=10, available_at="2026-11-10T00:00:00Z", retrieved_at=RETR))
    put(obs("obs_price_b_sep", "retail_price", "region_b", 20000, "UZS/кг", *SEP,
            basis="published_at", published_at="2026-10-08T06:00:00Z",
            available_at="2026-10-08T06:00:00Z", retrieved_at=RETR))
    put(obs("obs_price_b_oct", "retail_price", "region_b", 21000, "UZS/кг", *OCT,
            basis="published_at", published_at="2026-11-09T06:00:00Z",
            available_at="2026-11-09T06:00:00Z", retrieved_at=RETR))
    # --- издержки: даты публикации нет, доказуема только дата получения
    T_COST = "2026-11-12T12:00:00Z"
    put(obs("obs_cost_a_sep", "wholesale_cost", "region_a", 15000, "UZS/кг", *SEP,
            basis="retrieved_at", available_at=T_COST, retrieved_at=T_COST))
    put(obs("obs_cost_a_oct", "wholesale_cost", "region_a", cost_oct, "UZS/кг", *OCT,
            basis="retrieved_at", available_at=T_COST, retrieved_at=T_COST))
    # --- аудит неотобранного сегмента детектора аномалий
    T_AUD = "2026-11-13T09:00:00Z"
    for oid, var, val in (("obs_audit_frame_n0", "unflagged_records", 9500),
                          ("obs_flagged_positive_t1", "flagged_reference_positive", 100),
                          ("obs_audit_sample_n", "audit_sample_size", audit_n),
                          ("obs_audit_positive_k", "audit_reference_positive", 0)):
        put(obs(oid, var, "region_a", val, "записей", *OCT, basis="retrieved_at",
                available_at=T_AUD, retrieved_at=T_AUD, method="audit_sample"))

    # --- расчёты
    T1, T2, T3 = "2026-11-12T10:00:00Z", "2026-11-12T13:00:00Z", "2026-11-13T10:00:00Z"
    put(calc_rec("calc_price_change_a", "pct_change", ["obs_price_a_oct", "obs_price_a_sep"], {}, T1, "процент", R))
    put(calc_rec("calc_index_jevons", "jevons_index",
                 ["obs_price_a_oct", "obs_price_a_sep", "obs_price_b_oct", "obs_price_b_sep"],
                 {"base": 100}, T1, "индекс, сентябрь=100", R))
    put(calc_rec("calc_cost_change_a", "pct_change", ["obs_cost_a_oct", "obs_cost_a_sep"], {}, T2, "процент", R))
    put(calc_rec("calc_pass_through_a", "pass_through",
                 ["obs_price_a_oct", "obs_price_a_sep", "obs_cost_a_oct", "obs_cost_a_sep"], {}, T2, "доля", R))
    cost_outcome = put(calc_rec("calc_cost_outcome", "outcome_set_sign", ["calc_cost_change_a"],
                                {"dead_zone": 2.0, "noise_halfwidth": cost_noise}, T2, "маска исходов", R))
    audit_in = ["obs_audit_frame_n0", "obs_audit_sample_n", "obs_audit_positive_k"]
    put(calc_rec("calc_m_star", "fnr_threshold_count", ["obs_flagged_positive_t1"], {"tau": 0.2}, T3, "записей", R))
    put(calc_rec("calc_m_upper", "hypergeom_upper_bound", audit_in, {"alpha": 0.05}, T3, "записей", R))
    p_support = put(calc_rec("calc_support_pvalue", "hypergeom_support_pvalue", audit_in + ["calc_m_star"], {}, T3,
                             "вероятность", R))
    put(calc_rec("calc_refute_pvalue", "hypergeom_refute_pvalue", audit_in + ["calc_m_star"], {}, T3,
                 "вероятность", R))
    put(calc_rec("calc_required_n", "hypergeom_min_n_support", ["obs_audit_frame_n0", "calc_m_star"],
                 {"alpha": 0.05, "k": 0}, T3, "записей", R))

    # --- доказательства
    put(evidence("ev_prices_a", ["obs_price_a_sep", "obs_price_a_oct", "calc_price_change_a"],
                 ["region_a"], SEP[0], OCT[1], "synthetic_prices"))
    put(evidence("ev_prices_ab", ["obs_price_a_sep", "obs_price_a_oct", "obs_price_b_sep", "obs_price_b_oct",
                                  "calc_index_jevons"], ["region_a", "region_b"], SEP[0], OCT[1], "synthetic_prices"))
    put(evidence("ev_costs_a", [*COST_OBS, "calc_cost_change_a", "calc_pass_through_a", "calc_cost_outcome"],
                 ["region_a"], SEP[0], OCT[1], "synthetic_costs"))
    put(evidence("ev_audit", ["obs_audit_frame_n0", "obs_flagged_positive_t1", "obs_audit_sample_n",
                              "obs_audit_positive_k"], ["region_a"], OCT[0], OCT[1], "synthetic_audit"))

    # --- гипотезы: исключается та, чьё множество исходов не пересекается с наблюдённым
    seen = calc.decode_sign_mask(cost_outcome["output"]["value"])
    cost_pred = {"hyp_cost": ["up"], "hyp_cost_and_conduct": ["up"], "hyp_conduct": ["flat"],
                 "hyp_demand": ["up", "flat"] if demand_like_cost else ["flat"]}
    gone = [] if cost_proxy else [h for h in HYPS if not seen & set(cost_pred[h])]
    alive = [h for h in HYPS if h not in gone]
    why = {"observation_ids": COST_OBS, "implication_index": 0,
           "reason": f"исход по издержкам {sorted(seen)} вне предсказанного множества (calc_cost_outcome)"}

    def hyp(hid, label, description, mechanism, volume, margin, joint=None):
        put(hypothesis(hid, label, description, mechanism,
                       [("wholesale_cost", cost_pred[hid]), ("sales_volume", volume), ("firm_unit_margin_share", margin)],
                       state="eliminated" if hid in gone else "consistent",
                       eliminated_by=why if hid in gone else None, joint=joint))

    # совместные исходы (издержки, объём, маржа): по отдельным переменным пара неразличима, вместе — различима
    hyp("hyp_cost", "Только рост издержек", "Цена выросла из-за роста издержек при неизменном поведении продавцов.",
        ["cost"], ["down", "flat"] if pair_joint else ["down"], ["flat", "down"],
        joint=[("up", "down", "down"), ("up", "flat", "flat")] if pair_joint else None)
    hyp("hyp_cost_and_conduct", "Рост издержек и изменение поведения",
        "Рост издержек сопровождался ослаблением конкуренции.", ["cost", "conduct"],
        ["down", "flat"] if pair_joint else ["down"], ["flat", "down"] if pair_joint else ["up", "flat", "down"],
        joint=[("up", "down", "flat"), ("up", "flat", "down")] if pair_joint else None)
    hyp("hyp_conduct", "Только изменение поведения", "Издержки не менялись, выросла наценка.",
        ["conduct"], ["down"], ["up"])
    hyp("hyp_demand", "Только рост спроса", "Издержки не менялись, вырос спрос.", ["demand"],
        ["down"] if demand_like_cost else ["up"], ["up", "flat"],
        joint=[("up", "down", "flat"), ("flat", "down", "up")] if demand_joint else None)
    vs_demand = "outcome_dependent" if demand_like_cost else "yes"

    # --- измерения
    sign = ["up", "flat", "down"]
    put(measurement("msr_wholesale_cost", "wholesale_cost", "Оптовая цена как показатель издержек, открытые данные.",
                    2, CU, "трудозатраты на загрузку и проверку", "available_public", sign,
                    [(("hyp_cost", "hyp_conduct"), "yes"), (("hyp_cost", "hyp_demand"), vs_demand),
                     (("hyp_cost_and_conduct", "hyp_conduct"), "yes"), (("hyp_cost_and_conduct", "hyp_demand"), vs_demand),
                     (("hyp_cost", "hyp_cost_and_conduct"), "no")],
                    dead_zone=2.0, noise=cost_noise, status="executed",
                    selection_basis={"rule": "max_worst_case_pairs_per_cost",
                                     "reason": "единственное доступное измерение, разделяющее пары гипотез при любом исходе",
                                     "alternatives": ["msr_sales_volume", "msr_firm_margin"]},
                    results=COST_OBS, outcome=outcome_of(cost_outcome), indicator="proxy" if cost_proxy else None))
    put(measurement("msr_sales_volume", "sales_volume", "Объём продаж по региону.",
                    1, CU, "трудозатраты", "unavailable", sign,
                    [(("hyp_cost", "hyp_demand"), "no" if demand_like_cost else "yes")],
                    dead_zone=2.0, noise=0.0, status="unavailable"))
    put(measurement("msr_firm_margin", "firm_unit_margin_share",
                    "Доля маржи в цене по данным продавцов с полной структурой издержек.",
                    5, CU, "запрос и обработка ответов", margin_availability, sign,
                    [(("hyp_cost", "hyp_cost_and_conduct"), "no" if pair_joint else "outcome_dependent")],
                    dead_zone=0.005, noise=0.0,
                    legal_note="требуется правовое основание запроса; система его не оценивает"))
    put(measurement("msr_audit_extension", "audit_reference_positive",
                    "Новая простая случайная выборка неотобранного сегмента по новому зафиксированному протоколу.",
                    1033, "записей", "проверки эталонной процедурой; расширение прежней выборки было бы вторым просмотром",
                    "requires_audit",
                    [], [], rtype="count"))

    # --- утверждения
    supported = p_support["output"]["value"] <= 0.05 and sample_status == "verified"
    put(claim("clm_price_rise", "Розничная цена товара X в регионе A в октябре выросла на 25% к сентябрю.",
              "descriptive_quantity", quantitative=True,
              formal=formal("pct_change", "region_a, октябрь к сентябрю 2026", "процент", "eq", 25.0, 0.05,
                            scope=scope("retail_price", ["region_a"], OCT, SEP, product=PRODUCT)),
              calculation_id="calc_price_change_a", evidence_ids=["ev_prices_a"], hypothesis_ids=[],
              epistemic="computed", by={"kind": "external", "name": "вымышленный отчёт"}, at="2026-11-12T08:00:00Z"))
    put(claim("clm_index", "Индекс Джевонса по регионам A и B за октябрь равен 114,56 (сентябрь = 100).",
              "descriptive_quantity", quantitative=True,
              formal=formal("jevons_index", "region_a + region_b", "индекс", "eq", 114.56, 0.01,
                            scope=scope("retail_price", ["region_a", "region_b"], OCT, SEP, product=PRODUCT)),
              calculation_id="calc_index_jevons", evidence_ids=["ev_prices_ab"], hypothesis_ids=[],
              epistemic="computed", by={"kind": "system", "name": "market_command"}, at="2026-11-12T10:30:00Z"))
    cost_necessary = gone == ["hyp_conduct", "hyp_demand"]
    if cost_necessary:
        put(claim("clm_cost_necessary", "В объявленном наборе гипотез рост издержек — необходимая часть объяснения.",
                  "explanation_necessity", quantitative=False, formal=None, calculation_id=None,
                  evidence_ids=["ev_costs_a"], hypothesis_ids=["hyp_conduct", "hyp_demand"],
                  epistemic="model_estimate", by={"kind": "system", "name": "market_command"},
                  at="2026-11-12T13:30:00Z"))
    put(claim("clm_detector_fnr", "Доля пропусков детектора ценовых аномалий не превышает 20%.",
              "detector_performance", quantitative=True,
              formal=formal("fnr", "записи региона A за октябрь 2026", "доля", "le", 0.2, 0.0),
              calculation_id="calc_m_upper", evidence_ids=["ev_audit"], hypothesis_ids=[],
              epistemic="computed" if supported else "unverified",
              by={"kind": "external", "name": "вымышленный поставщик детектора"}, at="2026-11-12T08:00:00Z"))

    # --- вердикты
    put(verdict("vrd_price_rise", "claim", "clm_price_rise", "supported_within_limits",
                axes_=axes(), method="recomputation", engine="proof_engine",
                calculation_ids=["calc_price_change_a"], evidence_ids=["ev_prices_a"], assumptions=[],
                limits=[SYN_LIMIT, "проверено только соответствие заявленной величины наблюдениям региона A"],
                issued_at="2026-11-12T11:00:00Z"))

    status, stop = expect or VALID["bundle_valid"]["expect"]
    q_common = dict(
        method="set_consistency", engine="discrimination",
        calculation_ids=["calc_cost_change_a", "calc_pass_through_a", "calc_cost_outcome"],
        evidence_ids=["ev_prices_a", "ev_costs_a"],
        assumptions=["истинный механизм принадлежит объединению объявленных семейств",
                     "набор гипотез ограничен четырьмя объявленными"],
        limits=[SYN_LIMIT], issued_at="2026-11-12T14:00:00Z")
    if status == "model_rejected":                                       # R1
        put(verdict("vrd_cost_only", "question", "q_cost_only", "model_rejected",
                    axes_=axes(causal_interpretation=("fail", "наблюдения противоречат всем объявленным гипотезам")),
                    stopping_rule="остановка при пустом множестве согласованных гипотез",
                    blocking_reason="Наблюдённое снижение издержек не согласуется ни с одной объявленной гипотезой "
                                    "ни в одном объявленном семействе.", **q_common))
    elif stop == "noise_limited":                                        # R5
        put(verdict("vrd_cost_only", "question", "q_cost_only", "insufficient_evidence",
                    axes_=axes(statistical_sufficiency=("fail", "интервал шума перекрывает порог: исход неоднозначен"),
                               causal_interpretation=("not_assessed", "до однозначного исхода не оценивается")),
                    stopping_rule="остановка, когда неоднозначный исход не позволяет исключить ни одной гипотезы",
                    what_would_suffice={
                        "description": "Повторное измерение издержек с шумом меньше расстояния до порога "
                                       "(больше наблюдений или более точный источник).",
                        "measurement_ids": ["msr_wholesale_cost", "msr_sales_volume", "msr_firm_margin"],
                        "required_n": None, "required_n_calculation_id": None}, **q_common))
    elif stop == "proxy_limited":                                        # RP
        put(verdict("vrd_cost_only", "question", "q_cost_only", "insufficient_evidence",
                    axes_=axes(data_quality=("fail", "показатель издержек — заместитель, а не прямое измерение"),
                               causal_interpretation=("not_assessed", "по заместителю гипотезы не исключаются")),
                    stopping_rule="остановка, когда ответ достижим только с прямым измерением вместо заместителя",
                    what_would_suffice={
                        "description": "Прямые данные об издержках вместо заместителя вместе с долей маржи продавцов "
                                       "либо данные об объёме продаж.",
                        "measurement_ids": ["msr_wholesale_cost", "msr_sales_volume", "msr_firm_margin"],
                        "required_n": None, "required_n_calculation_id": None}, **q_common))
    elif stop == "budget_exhausted":                                     # R4
        put(verdict("vrd_cost_only", "question", "q_cost_only", "insufficient_evidence",
                    axes_=axes(causal_interpretation=("not_assessed", "различающее измерение не выполнено")),
                    stopping_rule="остановка, когда стоимость следующего информативного измерения превышает остаток бюджета",
                    what_would_suffice={
                        "description": "Измерение доли маржи продавцов; его стоимость превышает остаток бюджета.",
                        "measurement_ids": ["msr_firm_margin"], "required_n": None,
                        "required_n_calculation_id": None}, **q_common))
    elif stop == "non_identifiable":                                     # R7
        put(verdict("vrd_cost_only", "question", "q_cost_only", "non_identifiable",
                    axes_=axes(causal_interpretation=("fail", "ответ недостижим в объявленной модели")),
                    stopping_rule="остановка, когда ни при каком исходе оставшихся измерений ответ не определяется",
                    blocking_reason="Измерение доли маржи различает отдельные пары гипотез, но при любом его исходе "
                                    "остаются гипотезы с разными ответами: объявленными измерениями вопрос неразрешим.",
                    would_identify=[], **q_common))
    else:                                                                # R6
        put(verdict("vrd_cost_only", "question", "q_cost_only", "non_identifiable",
                    axes_=axes(causal_interpretation=("fail", "доступные наблюдения не разделяют оставшиеся гипотезы")),
                    stopping_rule="остановка, когда ни одно доступное измерение не разделяет оставшиеся гипотезы",
                    blocking_reason="Гипотезы hyp_cost и hyp_cost_and_conduct дают одинаковые следствия для всех "
                                    "общедоступных наблюдаемых в объединении объявленных семейств.",
                    would_identify=["msr_sales_volume", "msr_firm_margin"] if pair_joint else ["msr_firm_margin"],
                    **q_common))

    d_common = dict(
        method="exact_hypergeometric", alpha=0.05, engine="blindspot", pre=preconditions(sample_status),
        stopping_rule=f"фиксированный объём n = {audit_n}, промежуточных просмотров нет",
        calculation_ids=["calc_m_star", "calc_m_upper", "calc_support_pvalue", "calc_refute_pvalue", "calc_required_n"],
        evidence_ids=["ev_audit"],
        assumptions=["простая случайная выборка без возвращения из зафиксированной совокупности",
                     "эталонная процедура проверки безошибочна (заявлено, протоколом не проверяется)"],
        issued_at="2026-11-13T11:00:00Z")
    if supported:
        put(verdict("vrd_detector_fnr", "claim", "clm_detector_fnr", "supported_within_limits",
                    axes_=axes(statistical_sufficiency=("pass", "p-значение поддержки не выше 0,05 при точном расчёте")),
                    limits=[SYN_LIMIT, "гарантия действует при проверенном протоколе выборки и безошибочной эталонной процедуре",
                            "вывод относится к зафиксированной совокупности записей, не к будущим периодам"],
                    **d_common))
    else:
        put(verdict("vrd_detector_fnr", "claim", "clm_detector_fnr", "insufficient_evidence",
                    axes_=axes(statistical_sufficiency=("fail", "выборка 300 меньше требуемых 1033 при k = 0")),
                    limits=[SYN_LIMIT],
                    what_would_suffice={
                        "description": "Новая простая случайная выборка без возвращения не менее 1033 записей по новому "
                                       "зафиксированному протоколу при нуле положительных; при k > 0 объём больше. "
                                       "Дополнение прежней выборки не подходит: это второй просмотр.",
                        "measurement_ids": ["msr_audit_extension"],
                        "required_n": R["calc_required_n"]["output"]["value"],
                        "required_n_calculation_id": "calc_required_n"},
                    **d_common))

    entries = [
        {"at": "2026-11-12T08:05:00Z", "action": "question_opened", "refs": ["q_cost_only"],
         "reason": "открыт исследовательский вопрос"},
        {"at": "2026-11-12T09:05:00Z", "action": "observation_added",
         "refs": ["obs_price_a_sep", "obs_price_a_oct", "obs_price_b_sep", "obs_price_b_oct"],
         "reason": "загружены розничные цены"},
        {"at": "2026-11-12T10:30:00Z", "action": "claim_stated", "refs": ["clm_price_rise", "clm_index"],
         "reason": "зарегистрированы внешнее утверждение о росте цены и собственный расчёт индекса"},
        {"at": "2026-11-12T11:00:00Z", "action": "verdict_issued", "refs": ["vrd_price_rise"],
         "reason": "пересчёт подтвердил заявленную величину"},
        {"at": "2026-11-12T11:30:00Z", "action": "hypothesis_added", "refs": HYPS,
         "reason": "объявлены конкурирующие объяснения до получения данных об издержках"},
        {"at": "2026-11-12T11:40:00Z", "action": "measurement_selected", "refs": ["msr_wholesale_cost"],
         "reason": "правило max_worst_case_pairs_per_cost: разделяет четыре пары из пяти при любом исходе"},
        {"at": "2026-11-12T12:05:00Z", "action": "measurement_executed", "refs": ["msr_wholesale_cost"],
         "reason": "получены оптовые цены за два месяца"},
        {"at": "2026-11-12T12:05:00Z", "action": "observation_added", "refs": COST_OBS,
         "reason": "результаты выбранного измерения"},
    ]
    if gone:
        entries.append({"at": "2026-11-12T13:10:00Z", "action": "hypothesis_eliminated", "refs": gone,
                        "reason": "наблюдённый исход по издержкам вне множества предсказанных исходов"})
    if cost_necessary:
        entries.append({"at": "2026-11-12T13:30:00Z", "action": "claim_stated", "refs": ["clm_cost_necessary"],
                        "reason": "зафиксирован промежуточный вывод"})
    entries += [
        {"at": "2026-11-12T14:00:00Z", "action": "verdict_issued", "refs": ["vrd_cost_only"],
         "reason": f"по записям выводится статус {status}"},
        {"at": "2026-11-13T09:05:00Z", "action": "observation_added",
         "refs": ["obs_audit_frame_n0", "obs_flagged_positive_t1", "obs_audit_sample_n", "obs_audit_positive_k"],
         "reason": "результаты аудита неотобранного сегмента"},
        {"at": "2026-11-13T10:30:00Z", "action": "claim_stated", "refs": ["clm_detector_fnr"],
         "reason": "зарегистрировано заявление о качестве детектора"},
        {"at": "2026-11-13T11:00:00Z", "action": "verdict_issued", "refs": ["vrd_detector_fnr"],
         "reason": "статус выведен из точных p-значений и предпосылок"},
        {"at": "2026-11-13T11:05:00Z", "action": "stopped", "refs": ["q_cost_only"],
         "reason": "условие остановки выведено из гипотез, измерений и бюджета", "stop_condition": stop},
    ]
    assert alive or status == "model_rejected"
    return {"schema_version": SCHEMA_VERSION, "case": case_record(budget),
            "records": list(R.values()), "journal": chain(entries)}


def named(name: str) -> dict:
    if name == "bundle_with_revision":
        return build_revision(new_evidence=True)
    if name == "bundle_joint_resolved":
        return build_revision(new_evidence=True, base="bundle_joint")
    return build_valid(**VALID[name])


# ---------- операции над пакетом ----------

def rec(bundle: dict, rid: str) -> dict:
    return next(r for r in bundle["records"] if r["id"] == rid)


def reseal(bundle: dict) -> None:
    bundle["records"] = [seal(r) for r in bundle["records"]]


def rechain(bundle: dict, renumber: bool = True) -> None:
    bundle["journal"] = chain(bundle["journal"], renumber=renumber)


def drop_record(bundle: dict, rid: str) -> None:
    bundle["records"] = [r for r in bundle["records"] if r["id"] != rid]


def drop_entries(bundle: dict, action: str, rid: str) -> None:
    bundle["journal"] = [j for j in bundle["journal"] if not (j["action"] == action and rid in j["refs"])]


def add_entry(bundle: dict, at: str, action: str, refs: list[str], reason: str, stop=None) -> None:
    e = {"id": f"jrn_x{len(bundle['journal']) + 1:03d}", "at": at, "action": action, "refs": refs,
         "reason": reason, "stop_condition": stop, "actor": ACTOR}
    if bundle["journal"] and bundle["journal"][-1]["action"] == "stopped":
        bundle["journal"].insert(len(bundle["journal"]) - 1, e)
    else:
        bundle["journal"].append(e)


def build_revision(new_evidence: bool = True, base: str = "bundle_valid") -> dict:
    """Пересмотр вердикта по вопросу после нового измерения (R2).

    new_evidence=False: тот же статус перевыпущен без новых наблюдений — нарушение E_REVISION.
    base="bundle_joint": рост маржи исключает гипотезу спроса только совместно с ростом издержек (D3) —
    ни одно её следствие в одиночку не нарушено, implication_index = null.
    """
    joint = base == "bundle_joint"
    b = deepcopy(named(base))
    b["journal"] = [j for j in b["journal"] if j["action"] != "stopped"]
    R = {r["id"]: r for r in b["records"]}
    old = R["vrd_cost_only"]
    if not new_evidence:
        R["vrd_cost_only_v2"] = verdict(
            "vrd_cost_only_v2", "question", "q_cost_only", "non_identifiable",
            axes_=axes(causal_interpretation=("fail", "доступные наблюдения не разделяют оставшиеся гипотезы")),
            method="set_consistency", engine="discrimination", stopping_rule=old["error_control"]["stopping_rule"],
            calculation_ids=old["calculation_ids"], evidence_ids=old["evidence_ids"],
            assumptions=old["assumptions"], limits=old["limits"],
            blocking_reason="Формулировка причины изменена без новых данных.",
            would_identify=["msr_firm_margin"], supersedes="vrd_cost_only", issued_at="2026-11-13T12:00:00Z")
        b["records"] = list(R.values())
        b["journal"] += [
            {"id": "jrn_r05", "at": "2026-11-13T12:00:00Z", "action": "verdict_revised", "refs": ["vrd_cost_only_v2"],
             "reason": "пересмотр вердикта по вопросу", "actor": ACTOR},
            {"id": "jrn_r06", "at": "2026-11-13T12:05:00Z", "action": "stopped", "refs": ["q_cost_only"],
             "reason": "доступные измерения исчерпаны", "stop_condition": "data_unavailable", "actor": ACTOR},
        ]
        reseal(b)
        rechain(b)
        return b

    T_M = "2026-11-14T09:00:00Z"
    margin_obs = ["obs_margin_a_sep", "obs_margin_a_oct"]
    for oid, per, val in ((margin_obs[0], SEP, 0.12), (margin_obs[1], OCT, 0.136)):
        R[oid] = obs(oid, "firm_unit_margin_share", "region_a", val, "доля", *per, basis="retrieved_at",
                     available_at=T_M, retrieved_at=T_M, method="request_response")
    R["calc_margin_change"] = calc_rec("calc_margin_change", "difference", margin_obs[::-1], {},
                                       "2026-11-14T10:00:00Z", "доля", R)
    R["calc_margin_outcome"] = calc_rec("calc_margin_outcome", "outcome_set_sign", ["calc_margin_change"],
                                        {"dead_zone": 0.005, "noise_halfwidth": 0.0}, "2026-11-14T10:00:00Z",
                                        "маска исходов", R)
    R["ev_margin_a"] = evidence("ev_margin_a", [*margin_obs, "calc_margin_change", "calc_margin_outcome"],
                                ["region_a"], SEP[0], OCT[1], "synthetic_firm_reports")
    R["msr_firm_margin"].update(
        status="executed", result_observation_ids=margin_obs, outcome=outcome_of(R["calc_margin_outcome"]),
        selection_basis={"rule": "max_worst_case_pairs_per_cost",
                         "reason": "единственное измерение, способное разделить оставшуюся пару гипотез",
                         "alternatives": []})
    R["hyp_cost"].update(
        state="eliminated",
        eliminated_by={"observation_ids": margin_obs, "implication_index": 2,
                       "reason": "доля маржи выросла (calc_margin_outcome), гипотеза допускает только flat или down"})
    if joint:
        R["hyp_demand"].update(
            state="eliminated",
            eliminated_by={"observation_ids": [*COST_OBS, *margin_obs], "implication_index": None,
                           "reason": "рост издержек вместе с ростом доли маржи не входит в допустимые сочетания гипотезы, "
                                     "хотя каждое следствие в отдельности не нарушено"})
    R["vrd_cost_only_v2"] = verdict(
        "vrd_cost_only_v2", "question", "q_cost_only", "resolved_within_limits",
        axes_=axes(causal_interpretation=("pass", "в объявленных семействах осталась одна гипотеза")),
        method="set_consistency", engine="discrimination",
        stopping_rule="остановка, когда все согласованные гипотезы дают один ответ",
        answer="conduct_changed",
        calculation_ids=[*old["calculation_ids"], "calc_margin_change", "calc_margin_outcome"],
        evidence_ids=[*old["evidence_ids"], "ev_margin_a"], assumptions=old["assumptions"],
        limits=[SYN_LIMIT, "вывод верен только внутри объявленных семейств и набора гипотез",
                "вывод описывает согласованность с моделью и не является правовой оценкой поведения"],
        supersedes="vrd_cost_only", issued_at="2026-11-14T11:00:00Z")
    b["records"] = list(R.values())
    b["journal"] += [
        {"id": "jrn_r01", "at": "2026-11-13T12:00:00Z", "action": "measurement_selected", "refs": ["msr_firm_margin"],
         "reason": "получено основание для запроса; измерение может разделить оставшуюся пару", "actor": ACTOR},
        {"id": "jrn_r02", "at": "2026-11-14T09:05:00Z", "action": "measurement_executed", "refs": ["msr_firm_margin"],
         "reason": "получены ответы продавцов", "actor": ACTOR},
        {"id": "jrn_r03", "at": "2026-11-14T09:05:00Z", "action": "observation_added", "refs": margin_obs,
         "reason": "результаты запроса", "actor": ACTOR},
        {"id": "jrn_r04", "at": "2026-11-14T10:30:00Z", "action": "hypothesis_eliminated",
         "refs": ["hyp_cost", "hyp_demand"] if joint else ["hyp_cost"],
         "reason": "рост доли маржи вне множества предсказанных исходов", "actor": ACTOR},
        {"id": "jrn_r05", "at": "2026-11-14T11:00:00Z", "action": "verdict_revised", "refs": ["vrd_cost_only_v2"],
         "reason": "новое измерение исключило одну из двух оставшихся гипотез", "actor": ACTOR},
        {"id": "jrn_r06", "at": "2026-11-14T11:05:00Z", "action": "stopped", "refs": ["q_cost_only"],
         "reason": "все согласованные гипотезы дают один ответ", "stop_condition": "protocol_complete", "actor": ACTOR},
    ]
    reseal(b)
    rechain(b)
    return b


# ---------- нарушения: по одному на файл ----------

def _set(rid, path, value):
    def f(b):
        node = rec(b, rid)
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = value
    return f


def _many(*fs):
    def f(b):
        for g in fs:
            g(b)
    return f


def _del_field(rid, field):
    def f(b):
        del rec(b, rid)[field]
    return f


def _dup_record(b):
    b["records"].append(deepcopy(rec(b, "obs_price_b_sep")))


def _dangling(b):
    rec(b, "ev_prices_a")["items"].append("obs_missing_record")


def _two_live(b):
    v = deepcopy(rec(b, "vrd_price_rise"))
    v["id"] = "vrd_price_rise_second"
    b["records"].append(v)
    add_entry(b, "2026-11-13T11:02:00Z", "verdict_issued", ["vrd_price_rise_second"], "повторный вердикт без пересмотра")


def _seq_gap(b):
    b["journal"][5]["seq"] = 99


def _edit_reason(b):
    b["journal"][5]["reason"] = "причина выбора переписана задним числом"


def _swap_select_execute(b):
    j = b["journal"]
    i = next(k for k, e in enumerate(j) if e["action"] == "measurement_selected")
    k = next(k for k, e in enumerate(j) if e["action"] == "measurement_executed")
    j[i]["at"], j[k]["at"] = j[k]["at"], j[i]["at"]  # время остаётся неубывающим
    j[i], j[k] = j[k], j[i]


def _stop(value):
    def f(b):
        b["journal"][-1]["stop_condition"] = value
    return f


def _stop_no_verdict(b):
    drop_record(b, "vrd_cost_only")
    drop_entries(b, "verdict_issued", "vrd_cost_only")


def _unjournaled(b):
    drop_entries(b, "verdict_issued", "vrd_detector_fnr")


def _budget(amount):
    def f(b):
        b["case"]["budget"]["amount"] = amount
    return f


def _wrongly_eliminated(b):
    h = rec(b, "hyp_cost_and_conduct")
    h["state"] = "eliminated"
    h["eliminated_by"] = {"observation_ids": COST_OBS, "implication_index": 0,
                          "reason": "исключена, хотя исход up входит в предсказанное множество"}
    next(j for j in b["journal"] if j["action"] == "hypothesis_eliminated")["refs"].append("hyp_cost_and_conduct")


def _resolved_anyway(b):
    v = rec(b, "vrd_cost_only")
    v.update(status="resolved_within_limits", answer="cost_sufficient", blocking_reason=None,
             measurements_that_would_identify=[])
    v["axes"]["causal_interpretation"] = {"result": "pass", "note": "заявлено без различающего измерения"}


def _refuted_anyway(b):
    v = rec(b, "vrd_detector_fnr")
    v.update(status="refuted", what_would_suffice=None)


def _precondition(index, **change):
    def f(b):
        rec(b, "vrd_detector_fnr")["error_control"]["preconditions"][index].update(change)
    return f


def _two_implications(b):
    rec(b, "hyp_cost")["implications"].append({"variable": "wholesale_cost", "predicted": ["up"], "derived_by": "analytic"})


def _proxy_eliminates(b):
    rec(b, "hyp_conduct").update(state="eliminated", eliminated_by={
        "observation_ids": COST_OBS, "implication_index": 0, "reason": "исключено по показателю-заместителю"})
    add_entry(b, "2026-11-13T11:02:00Z", "hypothesis_eliminated", ["hyp_conduct"], "исключение по заместителю")


def _joint_extra_row(b):
    rec(b, "hyp_demand")["joint_implications"]["allowed"].append(["down", "down", "flat"])


def _joint_not_eliminated(b):
    rec(b, "hyp_demand").update(state="consistent", eliminated_by=None)
    for j in b["journal"]:
        if j["action"] == "hypothesis_eliminated" and "hyp_demand" in j["refs"]:
            j["refs"] = [x for x in j["refs"] if x != "hyp_demand"]


AUG = ("2026-08-01", "2026-08-31")
SPAN = lambda per: {"start": per[0], "end": per[1]}


def M(name, code, mutate, base="bundle_valid", seal_=True, chain_=True, renumber=True):
    codes = [code] if isinstance(code, str) else list(code)
    return dict(name=name, code=codes, mutate=mutate, base=base, seal=seal_, chain=chain_, renumber=renumber)


MUTATIONS = [
    M("E_SCHEMA__observation_without_available_at", "E_SCHEMA", _del_field("obs_price_a_oct", "available_at"), seal_=False, chain_=False),
    M("E_SCHEMA__verdict_marked_as_legal_finding", "E_SCHEMA", _set("vrd_price_rise", ["not_a_legal_finding"], False)),
    M("E_SCHEMA__unknown_verdict_status", "E_SCHEMA", _set("vrd_price_rise", ["status"], "proven")),
    M("E_DUP_ID__duplicate_observation", "E_DUP_ID", _dup_record),
    M("E_HASH__source_reference_tampered", "E_HASH", _set("obs_price_a_oct", ["source", "ref"], "fixtures/raw/other.json"), seal_=False),
    M("E_REF__evidence_item_missing", "E_REF", _dangling),
    M("E_AVAIL__available_before_period_end", "E_AVAIL", _set("obs_price_a_oct", ["available_at"], "2026-10-20T00:00:00Z")),
    M("E_PIT__calculation_uses_future_observation", "E_PIT", _set("calc_price_change_a", ["as_of"], "2026-11-05T00:00:00Z")),
    M("E_CALC_REQUIRED__quantitative_claim_without_calculation", "E_CALC_REQUIRED", _set("clm_index", ["calculation_id"], None)),
    M("E_CALC_REQUIRED__required_n_without_calculation", "E_CALC_REQUIRED", _set("vrd_detector_fnr", ["what_would_suffice", "required_n_calculation_id"], None)),
    M("E_CALC_UNKNOWN_FN__function_not_in_registry", "E_CALC_UNKNOWN_FN", _set("calc_index_jevons", ["function", "name"], "magic_index")),
    M("E_CALC_MISMATCH__declared_output_wrong", "E_CALC_MISMATCH", _set("calc_price_change_a", ["output", "value"], 30.0)),
    M("E_CALC_MISMATCH__system_claim_contradicts_calculation", "E_CALC_MISMATCH", _set("clm_index", ["formal", "value"], 120.0)),
    M("E_CALC_MISMATCH__required_n_differs_from_calculation", "E_CALC_MISMATCH", _set("vrd_detector_fnr", ["what_would_suffice", "required_n"], 500)),
    M("E_CALC_MISMATCH__outcome_labels_differ_from_calculation", "E_CALC_MISMATCH", _set("msr_wholesale_cost", ["outcome", "labels"], ["flat"])),
    M("E_CALC_MISMATCH__detector_claim_threshold_differs_from_calculation", "E_CALC_MISMATCH",
      _set("clm_detector_fnr", ["formal", "value"], 0.22), base="bundle_blindspot_supported"),
    M("E_EPISTEMIC__synthetic_presented_as_real", "E_EPISTEMIC", _set("vrd_price_rise", ["data_basis"], "real")),
    M("E_EPISTEMIC__assumption_marked_supported", "E_EPISTEMIC", _set("clm_price_rise", ["epistemic_status"], "assumption")),
    M("E_HYP_STATE__eliminated_without_observation", "E_HYP_STATE", _set("hyp_conduct", ["eliminated_by"], None)),
    M("E_HYP_STATE__consistent_with_elimination_record", "E_HYP_STATE", _set("hyp_cost", ["eliminated_by"], {"observation_ids": ["obs_cost_a_oct"], "implication_index": 0, "reason": "ошибочная запись"})),
    M("E_HYP_STATE__contradicted_but_not_eliminated", "E_HYP_STATE", _many(_set("hyp_demand", ["state"], "consistent"), _set("hyp_demand", ["eliminated_by"], None))),
    M("E_HYP_STATE__eliminated_by_non_contradicting_outcome", "E_HYP_STATE", _wrongly_eliminated),
    M("E_MSR_STATE__executed_without_result", "E_MSR_STATE", _set("msr_wholesale_cost", ["result_observation_ids"], [])),
    M("E_MSR_STATE__selected_without_basis", "E_MSR_STATE", _set("msr_wholesale_cost", ["selection_basis"], None)),
    M("E_MSR_STATE__executed_before_selected", "E_MSR_STATE", _swap_select_execute),
    M("E_MSR_STATE__separability_contradicts_implications", "E_MSR_STATE", _set("msr_wholesale_cost", ["discriminates", 4, "separable"], "yes")),
    M("E_MSR_STATE__dead_zone_changed_after_measurement", "E_MSR_STATE", _set("msr_wholesale_cost", ["resolution", "dead_zone"], 30.0)),
    M("E_VERDICT_RULE__insufficient_without_what_would_suffice", "E_VERDICT_RULE", _set("vrd_detector_fnr", ["what_would_suffice"], None)),
    M("E_VERDICT_RULE__insufficient_mixed_with_blocking_reason", "E_VERDICT_RULE", _set("vrd_detector_fnr", ["blocking_reason"], "данных нет")),
    M("E_VERDICT_RULE__non_identifiable_without_blocking_reason", "E_VERDICT_RULE", _set("vrd_cost_only", ["blocking_reason"], None)),
    M("E_VERDICT_RULE__supported_with_failed_axis", "E_VERDICT_RULE", _set("vrd_price_rise", ["axes", "data_quality", "result"], "fail")),
    M("E_VERDICT_RULE__supported_without_limits", "E_VERDICT_RULE", _set("vrd_price_rise", ["limits"], [])),
    M("E_VERDICT_RULE__supported_without_error_control", "E_VERDICT_RULE", _set("vrd_price_rise", ["error_control", "method"], "none")),
    M("E_VERDICT_RULE__supported_against_recomputation", "E_VERDICT_RULE", _set("clm_price_rise", ["formal", "value"], 30.0)),
    M("E_VERDICT_RULE__two_live_verdicts_for_one_claim", "E_VERDICT_RULE", _two_live),
    M("E_VERDICT_RULE__resolved_while_hypotheses_disagree", "E_VERDICT_RULE", _resolved_anyway),
    M("E_VERDICT_RULE__status_contradicts_pvalues", "E_VERDICT_RULE", _refuted_anyway),
    M("E_VERDICT_RULE__precondition_verified_without_evidence", "E_VERDICT_RULE", _precondition(0, evidence_ref=None)),
    M("E_VERDICT_RULE__supported_despite_violated_sampling_protocol", "E_VERDICT_RULE", _precondition(1, status="violated", evidence_ref=PROTOCOL_CHECK), base="bundle_blindspot_supported"),
    M("E_JOURNAL_SEQ__sequence_gap", "E_JOURNAL_SEQ", _seq_gap, renumber=False),
    M("E_JOURNAL_CHAIN__entry_edited_after_the_fact", "E_JOURNAL_CHAIN", _edit_reason, chain_=False),
    M("E_STOP__stopped_without_condition", "E_STOP", _stop(None)),
    M("E_STOP__stopped_without_verdict_for_question", "E_STOP", _stop_no_verdict),
    M("E_STOP__stop_condition_contradicts_records", "E_STOP", _stop("non_identifiable")),
    M("E_STOP__premature_stop_with_affordable_measurement", ["E_STOP", "E_VERDICT_RULE"], _set("msr_firm_margin", ["availability"], "available_public")),
    M("E_VERDICT_RULE__refuted_although_recomputation_confirms", "E_VERDICT_RULE", _set("vrd_price_rise", ["status"], "refuted")),
    M("E_VERDICT_RULE__names_measurement_although_answer_unattainable", "E_VERDICT_RULE",
      _set("vrd_cost_only", ["measurements_that_would_identify"], ["msr_firm_margin"]), base="bundle_unattainable"),
    M("E_VERDICT_RULE__superseded_verdict_did_not_follow_from_records", "E_VERDICT_RULE", _set("vrd_cost_only", ["status"], "model_rejected"), base="bundle_with_revision"),
    M("E_BUDGET__cost_unit_differs_from_budget_unit", "E_BUDGET", _set("msr_sales_volume", ["cost", "unit"], "часов")),
    M("E_HYP_STATE__two_implications_for_one_variable", "E_HYP_STATE", _two_implications),
    M("E_UNJOURNALED__verdict_missing_from_journal", "E_UNJOURNALED", _unjournaled),
    M("E_BUDGET__executed_measurements_exceed_budget", "E_BUDGET", _budget(1)),
    # --- 0.3.0: совместные исходы, канонический список, заместитель, область утверждения
    M("E_HYP_STATE__joint_projection_differs_from_predicted", "E_HYP_STATE", _joint_extra_row, base="bundle_joint"),
    M("E_HYP_STATE__joint_elimination_cites_single_implication", "E_HYP_STATE",
      _set("hyp_demand", ["eliminated_by", "implication_index"], 0), base="bundle_joint_resolved"),
    M("E_HYP_STATE__excluded_by_joint_outcomes_but_not_eliminated", "E_HYP_STATE", _joint_not_eliminated, base="bundle_joint_resolved"),
    M("E_HYP_STATE__eliminated_by_proxy_measurement", "E_HYP_STATE", _proxy_eliminates, base="bundle_proxy"),
    M("E_VERDICT_RULE__list_is_proper_subset_of_canonical", "E_VERDICT_RULE",
      _set("vrd_cost_only", ["measurements_that_would_identify"], ["msr_firm_margin"]), base="bundle_joint_pair"),
    M("E_VERDICT_RULE__list_names_measurement_outside_canonical", "E_VERDICT_RULE",
      _set("vrd_cost_only", ["measurements_that_would_identify"], ["msr_firm_margin", "msr_sales_volume"])),
    M("E_VERDICT_RULE__noise_list_omits_other_minimal_set", "E_VERDICT_RULE",
      _set("vrd_cost_only", ["what_would_suffice", "measurement_ids"], ["msr_wholesale_cost"]), base="bundle_noise_limited"),
    M("E_STOP__proxy_limit_reported_as_data_unavailable", "E_STOP", _stop("data_unavailable"), base="bundle_proxy"),
    M("E_SCOPE__supported_without_scope", "E_SCOPE", _set("clm_price_rise", ["formal", "scope"], None)),
    M("E_SCOPE__observations_from_other_region", "E_SCOPE", _set("clm_price_rise", ["formal", "scope", "regions"], ["region_b"])),
    M("E_SCOPE__claim_names_other_base_period", "E_SCOPE", _set("clm_price_rise", ["formal", "scope", "base_period"], SPAN(AUG))),
    M("E_SCOPE__observations_of_other_product", "E_SCOPE", _set("clm_price_rise", ["formal", "scope", "product"], "товар Y (синтетика)")),
    M("E_SCOPE__period_not_covered_by_observations", "E_SCOPE",
      _set("clm_price_rise", ["formal", "scope", "period"], {"start": "2026-10-01", "end": "2026-11-30"})),
    M("E_SCOPE__observations_of_other_variable", "E_SCOPE", _set("clm_price_rise", ["formal", "scope", "variable"], "wholesale_cost")),
]


def build_invalid() -> dict[str, tuple[list, dict]]:
    out = {}
    for m in MUTATIONS:
        b = deepcopy(named(m["base"]))
        m["mutate"](b)
        if m["seal"]:
            reseal(b)
        if m["chain"]:
            rechain(b, renumber=m["renumber"])
        out[m["name"]] = (m["code"], b)
    out["E_REVISION__verdict_revised_without_new_evidence"] = (["E_REVISION"], build_revision(new_evidence=False))
    broken = deepcopy(build_streams()[0]["w3.out.base"])
    broken["records"] = [r for r in broken["records"] if r["id"] != "obs_price_a_oct"]
    out["E_REF__handoff_references_missing_record"] = (["E_REF"], broken)
    return out


# ---------- передачи потоков ----------

def handoff(stream: str, direction: str, records: list[dict], note: str, case=None, stop=None) -> dict:
    doc = {"schema_version": SCHEMA_VERSION, "stream": stream, "direction": direction, "note": note}
    if case is not None:
        doc["case"] = case
    if stop is not None:
        doc["stop_condition"] = stop
    doc["records"] = [seal(r) for r in records]
    return doc


W3_CASES = {"base": "bundle_valid", "contradiction": "bundle_model_rejected",
            "noise": "bundle_noise_limited", "budget": "bundle_budget_exhausted",
            "unattainable": "bundle_unattainable", "joint": "bundle_joint", "joint_pair": "bundle_joint_pair",
            "proxy": "bundle_proxy"}
PRICES = ["obs_price_a_sep", "obs_price_a_oct", "obs_price_b_sep", "obs_price_b_oct"]
AUDIT = ["obs_audit_frame_n0", "obs_flagged_positive_t1", "obs_audit_sample_n", "obs_audit_positive_k"]
MSRS = ["msr_wholesale_cost", "msr_sales_volume", "msr_firm_margin"]
INCOMING = dict(calculation_id=None, evidence_ids=[], epistemic_status="unverified")


def build_streams() -> tuple[dict[str, dict], dict[str, dict]]:
    docs: dict[str, dict] = {}
    expected: dict[str, dict] = {}

    def view(bundle):
        R = {r["id"]: r for r in bundle["records"]}

        def pick(*ids):
            return [deepcopy(R[i]) for i in ids if i in R]

        def variant(rid, **over):
            r = deepcopy(R[rid])
            r.update(over)
            return r
        return R, pick, variant

    base = named("bundle_valid")
    R, pick, variant = view(base)
    docs["w1.out"] = handoff("w1", "out", pick(*PRICES, *COST_OBS), "наблюдения цен и издержек: образец формата выхода W1")
    docs["w4.in"] = handoff("w4", "in", pick("obs_price_a_sep", "obs_price_a_oct") + [variant("clm_price_rise", **INCOMING)],
                            "внешнее утверждение без расчёта и наблюдения для проверки")
    docs["w4.out"] = handoff("w4", "out", pick("obs_price_a_sep", "obs_price_a_oct", "calc_price_change_a", "ev_prices_a",
                                               "clm_price_rise", "vrd_price_rise"),
                             "расчёт, доказательство, утверждение со ссылкой на расчёт, вердикт")
    docs["w6.in"] = handoff("w6", "in", pick(*R.keys()), "записи всех потоков до сборки журнала", case=base["case"])

    for label, name in W3_CASES.items():
        b = named(name)
        R, pick, variant = view(b)
        docs[f"w3.in.{label}"] = handoff(
            "w3", "in",
            pick(*PRICES, *COST_OBS)
            + [variant(h, state="open", eliminated_by=None) for h in HYPS]
            + [variant("msr_wholesale_cost", status="candidate", selection_basis=None, result_observation_ids=[], outcome=None)]
            + pick("msr_sales_volume", "msr_firm_margin"),
            "наблюдения, открытые гипотезы, кандидаты измерений, вопрос и бюджет", case=b["case"])
        status, stop = VALID[name]["expect"]
        docs[f"w3.out.{label}"] = handoff(
            "w3", "out",
            pick(*PRICES, *COST_OBS, "calc_cost_change_a", "calc_pass_through_a", "calc_cost_outcome", "calc_price_change_a",
                 "ev_prices_a", "ev_costs_a", *HYPS, *MSRS, "vrd_cost_only"),
            "состояния гипотез, выполненное измерение, вердикт по вопросу", case=b["case"], stop=stop)
        expected[f"w3.in.{label}.json"] = {"reference_output": f"w3.out.{label}.json", "question": "q_cost_only",
                                           "status": status, "stop_condition": stop}

    for label, name in (("insufficient", "bundle_valid"), ("supported", "bundle_blindspot_supported")):
        b = named(name)
        R, pick, variant = view(b)
        docs[f"w5.in.{label}"] = handoff("w5", "in", pick(*AUDIT) + [variant("clm_detector_fnr", **INCOMING)],
                                         "результаты аудита и заявление о качестве детектора")
        docs[f"w5.out.{label}"] = handoff(
            "w5", "out",
            pick(*AUDIT, "calc_m_star", "calc_m_upper", "calc_support_pvalue", "calc_refute_pvalue", "calc_required_n",
                 "ev_audit", "msr_audit_extension", "clm_detector_fnr", "vrd_detector_fnr"),
            "p-значения, требуемый объём аудита, предпосылки гарантии, вердикт")
        expected[f"w5.in.{label}.json"] = {"reference_output": f"w5.out.{label}.json", "claim": "clm_detector_fnr",
                                           "status": R["vrd_detector_fnr"]["status"]}
    return docs, expected


def _write(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    for sub in ("valid", "invalid", "streams"):
        for old in (ROOT / sub).glob("*.json"):
            old.unlink()
    for name in VALID:
        _write(ROOT / "valid" / f"{name}.json", named(name))
    _write(ROOT / "valid" / "bundle_with_revision.json", build_revision(new_evidence=True))
    _write(ROOT / "valid" / "bundle_joint_resolved.json", named("bundle_joint_resolved"))
    expected = {}
    for name, (code, bundle) in build_invalid().items():
        _write(ROOT / "invalid" / f"{name}.json", bundle)
        expected[f"{name}.json"] = code
    _write(ROOT / "invalid" / "expected.json", expected)
    docs, stream_expected = build_streams()
    for name, doc in docs.items():
        _write(ROOT / "streams" / f"{name}.json", doc)
    _write(ROOT / "streams" / "expected.json", stream_expected)
    print(f"valid: {len(VALID) + 2}, invalid: {len(expected)}, streams: {len(docs)}")


if __name__ == "__main__":
    main()
