"""Правила 0.3.0: совместные исходы, M*, кандидаты продолжения K, заместитель (P1/RP), приоритет остановок.

Ручные случаи — по одному на каждое новое правило. Сверка с переборным эталоном (mc_core/tests/reference.py)
идёт на случайных малых делах; число дел и зерно записаны в mc_core/tests/reference_seed.json.
"""
from __future__ import annotations

import copy
import json
import random
from itertools import product
from pathlib import Path

import pytest

from mc_contracts.hashing import content_hash
from mc_core import rules
from mc_core.engine import run_case, verdict_of
from mc_model import declared
from mc_model.scenario import AVAILABILITY, build_input

from . import reference
from .helpers import executed, records

SEED_FILE = Path(__file__).with_name("reference_seed.json")
VARS = [m["variable"] for m in declared.MEASUREMENTS]
MID = {m["variable"]: m["id"] for m in declared.MEASUREMENTS}
SHIFT = {"down": -5.0, "flat": 0.0, "up": 5.0}


def _seal(rec: dict) -> dict:
    rec["content_hash"] = content_hash(rec)
    return rec


def custom(hyps: list, observed: dict | None = None, *, availability: dict | None = None, noise: dict | None = None,
           costs: dict | None = None, budget: float | None = None, proxy=(), name: str = "r") -> dict:
    """Вход с заданными гипотезами.

    hyps      [(id, ответ, {переменная: predicted} или None, совместные строки [{переменная: исход}] или None)];
              если predicted не задано, оно равно проекциям строк
    observed  {переменная: изменение в долях dead_zone}; переменные без значения — по запросу (если не задано иначе)
    """
    observed = observed or {}
    avail = {m["id"]: "available_public" if m["variable"] in observed else "requires_request" for m in declared.MEASUREMENTS}
    avail.update(availability or {})
    values = {}
    for m in declared.MEASUREMENTS:
        x = observed.get(m["variable"], 0.0) * m["dead_zone"]
        values[m["variable"]] = (100.0, 100.0 + x) if m["change"] == "pct_change" else (0.5, 0.5 + x)
    doc = copy.deepcopy(build_input(name, values, avail, noise, budget, costs))
    for r in doc["records"]:
        if r["type"] == "measurement" and r["id"] in proxy:
            r["indicator"] = "proxy"
            _seal(r)
    groups: dict = {}
    for hid, answer, predicted, rows in hyps:
        variables = list(predicted) if predicted else list(rows[0])
        if predicted is None:
            predicted = {v: sorted({row[v] for row in rows}, key=["down", "flat", "up"].index) for v in variables}
        rec = {"type": "hypothesis", "id": hid, "label": hid, "description": "тестовая гипотеза", "mechanism": ["x"],
               "model_family_ids": [declared.FAMILIES[0]],
               "implications": [{"variable": v, "predicted": list(predicted[v]), "derived_by": "expert_declared"}
                                for v in variables],
               "state": "open", "eliminated_by": None}
        if rows is not None:
            rec["joint_implications"] = {"variables": variables, "allowed": [[row[v] for v in variables] for row in rows],
                                         "derived_by": "analytic"}
        doc["records"].append(_seal(rec))
        groups.setdefault(answer, []).append(hid)
    doc["case"]["questions"] = [{"id": "q_t", "text": "тестовый вопрос",
                                 "answers": [{"label": a, "text": a, "hypothesis_ids": ids} for a, ids in groups.items()]}]
    return doc


def run(doc: dict) -> dict:
    return run_case(doc)          # собственная проверка выхода валидатором включена


def verdict(out: dict) -> dict:
    return verdict_of(out)


def listed(out: dict) -> list:
    return reference.observed(out)["list"]


# ---------- исключение только совместными исходами ----------

def test_elimination_by_joint_outcomes_only_has_null_implication_index():
    # h_joint допускает price up и volume up по отдельности, но не вместе; наблюдено (up, up)
    rows = [{"retail_price": "up", "sales_volume": "down"}, {"retail_price": "flat", "sales_volume": "up"}]
    hyps = [("hyp_joint", "a", None, rows),
            ("hyp_other", "b", {"retail_price": ["up"], "sales_volume": ["up"]}, None)]
    out = run(custom(hyps, {"retail_price": 5, "sales_volume": 5}))
    h = records(out, "hypothesis")["hyp_joint"]
    assert h["state"] == "eliminated"
    assert h["eliminated_by"]["implication_index"] is None
    obs = {o["id"]: o for o in records(out, "observation").values()}
    assert set(h["eliminated_by"]["observation_ids"]) <= set(obs)
    assert {obs[o]["variable"] for o in h["eliminated_by"]["observation_ids"]} == {"retail_price", "sales_volume"}
    assert verdict(out)["status"] == "resolved_within_limits" and verdict(out)["answer"] == "b"
    # проекции не исключили бы: по каждой переменной исход в predicted
    pred = {imp["variable"]: imp["predicted"] for imp in h["implications"]}
    assert "up" in pred["retail_price"] and "up" in pred["sales_volume"]


def test_single_implication_violation_still_cites_index():
    hyps = [("hyp_a", "a", {"retail_price": ["down"]}, None), ("hyp_b", "b", {"retail_price": ["up"]}, None)]
    out = run(custom(hyps, {"retail_price": 5}))
    h = records(out, "hypothesis")["hyp_a"]
    assert h["state"] == "eliminated" and h["eliminated_by"]["implication_index"] == 0


# ---------- XOR: ни одно измерение в одиночку не информативно, вдвоём дают ответ ----------

XOR = [("hyp_same", "same", None, [{"retail_price": "up", "sales_volume": "up"},
                                   {"retail_price": "down", "sales_volume": "down"}]),
       ("hyp_diff", "diff", None, [{"retail_price": "up", "sales_volume": "down"},
                                   {"retail_price": "down", "sales_volume": "up"}])]


def test_xor_rules_level():
    hyps = {h: rules.joint_rows([{"variable": v, "predicted": ["down", "up"]} for v in rows[0]],
                                {"variables": list(rows[0]), "allowed": [list(r.values()) for r in rows]})
            for h, _, _, rows in XOR}
    a = rules.Analysis(hyps, {"hyp_same": "same", "hyp_diff": "diff"}, {},
                       {"m_p": ("retail_price", ("down", "flat", "up"), "unexecuted"),
                        "m_v": ("sales_volume", ("down", "flat", "up"), "unexecuted")})
    assert a.informative == []
    assert a.minimal == [("m_p", "m_v")] and a.m_star == ["m_p", "m_v"]


def test_xor_r3_continues_and_resolves():
    out = run(custom(XOR, {"retail_price": 5, "sales_volume": -5}))
    assert set(executed(out)) == {"msr_retail_price", "msr_sales_volume"}
    assert verdict(out)["status"] == "resolved_within_limits" and verdict(out)["answer"] == "diff"


def test_xor_one_side_closed_gives_data_unavailable_with_both():
    out = run(custom(XOR, {"retail_price": 5}, availability={"msr_sales_volume": "requires_request"}))
    assert out["stop_condition"] == "data_unavailable"
    assert executed(out) == ["msr_retail_price"]           # входит в M*, хотя в одиночку не информативно
    assert listed(out) == ["msr_sales_volume"]


# ---------- M* из двух разных минимальных наборов ----------

def test_m_star_is_union_of_two_minimal_sets():
    # ответ определяется либо объёмом, либо маржой (каждым в одиночку); оба по запросу
    hyps = [("hyp_x", "x", {"sales_volume": ["up"], "margin_share": ["up"]}, None),
            ("hyp_y", "y", {"sales_volume": ["down"], "margin_share": ["down"]}, None)]
    out = run(custom(hyps, {}))
    assert out["stop_condition"] == "data_unavailable"
    assert listed(out) == ["msr_margin_share", "msr_sales_volume"]
    exp = reference.expected(out)
    assert exp["minimal"] == [["msr_margin_share"], ["msr_sales_volume"]]


def test_list_is_m_star_not_only_cheapest_or_necessary():
    # один минимальный набор — {volume}, второй — {price, margin} (XOR-подобный)
    rows_x = [{"retail_price": "up", "sales_volume": "up", "margin_share": "up"},
              {"retail_price": "down", "sales_volume": "up", "margin_share": "down"}]
    rows_y = [{"retail_price": "up", "sales_volume": "down", "margin_share": "down"},
              {"retail_price": "down", "sales_volume": "down", "margin_share": "up"}]
    out = run(custom([("hyp_x", "x", None, rows_x), ("hyp_y", "y", None, rows_y)], {}))
    assert reference.expected(out)["minimal"] == [["msr_margin_share", "msr_retail_price"], ["msr_sales_volume"]]
    assert listed(out) == ["msr_margin_share", "msr_retail_price", "msr_sales_volume"]


# ---------- приоритет остановок R4 → R5 → RP → R6 ----------

PRIORITY = [("hyp_x", "x", {"retail_price": ["up"], "upstream_cost": ["up"], "sales_volume": ["up"], "margin_share": ["up"]}, None),
            ("hyp_y", "y", {"retail_price": ["down"], "upstream_cost": ["down"], "sales_volume": ["down"], "margin_share": ["down"]}, None)]


def _priority_case(budget_blocked: bool, noisy: bool, proxied: bool):
    observed = {"upstream_cost": 5.0}                                # заместитель (если proxied) — исход однозначен
    noise = {}
    if noisy:
        observed["retail_price"] = 0.0                               # у нуля с шумом 3 dead_zone: все три исхода
        noise["msr_retail_price"] = 3.0 * declared.MEASUREMENTS[0]["dead_zone"]
    availability = {"msr_sales_volume": "available_public" if budget_blocked else "requires_request",
                    "msr_margin_share": "requires_request"}
    if budget_blocked:
        observed["sales_volume"] = 5.0
    costs = {"msr_retail_price": 0.0, "msr_upstream_cost": 0.0, "msr_sales_volume": 9.0, "msr_margin_share": 9.0}
    proxy = ("msr_upstream_cost",) if proxied else ()
    if not proxied:
        availability["msr_upstream_cost"] = "requires_request"
        observed.pop("upstream_cost")
    if not noisy:
        availability["msr_retail_price"] = "requires_request"
    return custom(PRIORITY, observed, availability=availability, noise=noise, costs=costs, budget=1.0, proxy=proxy)


@pytest.mark.parametrize("budget_blocked,noisy,proxied,stop", [
    (True, True, True, "budget_exhausted"),
    (False, True, True, "noise_limited"),
    (False, False, True, "proxy_limited"),
    (False, False, False, "data_unavailable"),
])
def test_stop_priority(budget_blocked, noisy, proxied, stop):
    out = run(_priority_case(budget_blocked, noisy, proxied))
    assert out["stop_condition"] == stop
    exp = reference.expected(out)
    assert listed(out) == exp["m_star"]
    # в каждом случае каждое измерение в одиночку достаточно: M* — все открытые измерения
    assert exp["minimal"] == [[m] for m in exp["m_star"]]


def test_proxy_does_not_eliminate_and_is_shown_as_signal():
    out = run(_priority_case(False, False, True))
    assert all(h["state"] != "eliminated" for h in records(out, "hypothesis").values())
    v = verdict(out)
    assert v["status"] == "insufficient_evidence"
    assert "msr_upstream_cost" in v["what_would_suffice"]["measurement_ids"]
    assert "Сигнал показателя-заместителя" in v["what_would_suffice"]["description"]
    assert any("заместител" in x for x in v["limits"])


def test_proxy_alone_cannot_resolve():
    # прямой исход издержек дал бы ответ; заместитель — нет
    hyps = [("hyp_x", "x", {"upstream_cost": ["up"]}, None), ("hyp_y", "y", {"upstream_cost": ["down"]}, None)]
    direct = run(custom(hyps, {"upstream_cost": 5}))
    proxied = run(custom(hyps, {"upstream_cost": 5}, proxy=("msr_upstream_cost",)))
    assert verdict(direct)["status"] == "resolved_within_limits"
    assert verdict(proxied)["status"] == "insufficient_evidence" and proxied["stop_condition"] == "proxy_limited"
    assert listed(proxied) == ["msr_upstream_cost"]


# ---------- сверка с переборным эталоном на случайных малых делах ----------

LABELS = ["down", "flat", "up"]


def random_case(rng: random.Random, name: str) -> dict:
    """Малое случайное дело: 2–5 гипотез на 1–4 переменных, совместные строки у части гипотез, заместители,
    исходы у порогов, шум, бюджет, стоимости, доступности."""
    observed, noise = {}, {}
    for m in declared.MEASUREMENTS:
        x = rng.choice((-5, -1.2, -1.0, -0.5, 0, 0.5, 1.0, 1.2, 5)) * m["dead_zone"]
        observed[m["variable"]] = (100.0, 100.0 + x) if m["change"] == "pct_change" else (0.5, 0.5 + x)
        noise[m["id"]] = rng.choice((0, 0, 0.3, 1.0, 2.5)) * m["dead_zone"]
    availability = {m["id"]: rng.choices(AVAILABILITY, weights=(60, 15, 10, 15))[0] for m in declared.MEASUREMENTS}
    costs = {m["id"]: float(rng.choice((0, 0, 1, 2, 3, 5, 8))) for m in declared.MEASUREMENTS}
    doc = copy.deepcopy(build_input(name, observed, availability, noise, rng.choice((None, 0.0, 3.0, 7.0, 20.0)), costs))
    for r in doc["records"]:
        if r["type"] == "measurement" and rng.random() < 0.25:
            r["indicator"] = rng.choice(("proxy", "proxy", "direct"))
            _seal(r)
    count = rng.randint(2, 5)
    hyps = []
    for k in range(count):
        variables = rng.sample(VARS, rng.randint(1, 4))
        full = list(product(LABELS, repeat=len(variables)))
        if len(variables) >= 2 and rng.random() < 0.6:
            rows = rng.sample(full, rng.randint(1, min(len(full), 6)))
        else:
            sets = [rng.sample(LABELS, rng.randint(1, 3)) for _ in variables]
            rows = list(product(*sets))
        predicted = {v: [x for x in LABELS if any(row[i] == x for row in rows)] for i, v in enumerate(variables)}
        rec = {"type": "hypothesis", "id": f"hyp_h{k}", "label": f"гипотеза {k}", "description": "случайная",
               "mechanism": ["x"], "model_family_ids": [declared.FAMILIES[0]],
               "implications": [{"variable": v, "predicted": predicted[v], "derived_by": "expert_declared"} for v in variables],
               "state": "open", "eliminated_by": None}
        # схема: joint_implications.variables — не меньше двух переменных
        if len(variables) >= 2 and (len(rows) < len(list(product(*predicted.values()))) or rng.random() < 0.3):
            order = variables[:]
            rng.shuffle(order)
            rec["joint_implications"] = {"variables": order,
                                         "allowed": [[dict(zip(variables, row))[v] for v in order] for row in rows],
                                         "derived_by": "analytic"}
        hyps.append(_seal(rec))
    ids = [h["id"] for h in hyps]
    rng.shuffle(ids)
    n_answers = rng.randint(2, min(3, count))
    groups = [[ids[j]] for j in range(n_answers)]
    for hid in ids[n_answers:]:
        rng.choice(groups).append(hid)
    doc["case"]["questions"] = [{"id": "q_random", "text": "случайный вопрос",
                                 "answers": [{"label": f"a{j}", "text": f"ответ {j}", "hypothesis_ids": g}
                                             for j, g in enumerate(groups)]}]
    doc["records"] += hyps
    rng.shuffle(doc["records"])
    return doc


def compare(out: dict) -> list[str]:
    """Расхождения выхода ядра с эталоном; пустой список — совпадение."""
    exp, got = reference.expected(out), reference.observed(out)
    problems = []
    if exp["rule"] == "R3":
        problems.append(f"ядро остановилось при непустом K = {exp['K']}")
    for key in ("status", "stop", "answer", "alive"):
        if exp[key] != got[key]:
            problems.append(f"{key}: эталон {exp[key]!r}, ядро {got[key]!r}")
    if exp["list"] is not None and sorted(exp["list"]) != got["list"]:
        problems.append(f"список: эталон {exp['list']}, ядро {got['list']}")
    return problems


def test_reference_comparison_on_random_small_cases():
    cfg = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    assert cfg["cases"] >= 2000
    rng = random.Random(cfg["seed"])
    rules_seen, bad = {}, []
    for i in range(cfg["cases"]):
        doc = random_case(rng, f"x{i:05d}")
        out = run_case(doc)                                   # выход проверен валидатором 0.3.0
        exp = reference.expected(out)
        rules_seen[exp["rule"]] = rules_seen.get(exp["rule"], 0) + 1
        problems = compare(out)
        if problems:
            bad.append((i, problems))
    assert not bad, bad[:5]
    # все ветви правил встретились (иначе сверка ничего не говорит о пропущенной ветви)
    assert set(rules_seen) >= {"R1", "R2", "R4", "R5", "RP", "R6", "R7"}, rules_seen


def test_permutation_of_joint_variables_does_not_change_result():
    rng = random.Random(7)
    for i in range(50):
        doc = random_case(rng, f"p{i:03d}")
        a = run_case(doc)
        doc2 = copy.deepcopy(doc)
        for r in doc2["records"]:
            if r["type"] == "hypothesis" and r.get("joint_implications"):
                j = r["joint_implications"]
                perm = list(reversed(range(len(j["variables"]))))
                j["variables"] = [j["variables"][p] for p in perm]
                j["allowed"] = list(reversed([[row[p] for p in perm] for row in j["allowed"]]))
                _seal(r)
        b = run_case(doc2)
        assert reference.observed(a) == reference.observed(b)
        assert executed(a) == executed(b)
