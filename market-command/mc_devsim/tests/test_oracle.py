"""Оракул против ручного разбора (модель 0.3.0: шоки обоих знаков, 27 гипотез).

Ручной разбор знаков одиночных шоков (вывод из формул mc_model/declared.py, без перебора):
- upstream_cost = c: рост издержек на 5..40 % → up; снижение → down; без шока → flat.
- retail_price: линейное P = a − (a − c)/(1 + theta), CES P = c·eps/(eps − theta) — P растёт по c и theta.
  Спрос двигает P только в линейном семействе и только при theta > 0 (dP/da = theta/(1 + theta)), в CES P от A
  не зависит. Наименьшее изменение цены от шока издержек или поведения больше 1 %: издержки — ≈1,25 % (a = 120,
  c = 20, theta = 0,5, шок 5 %); рост поведения — ≈2,1 % (a − c = 30, theta 0,5 → 0,6); снижение поведения —
  ≈2,4 % (theta 0,5 → 0,4) в линейном и ≈2,8 % в CES (eps = 4). Отсюда: cost_up, conduct_up → {up};
  cost_down, conduct_down → {down}; demand_up → {flat, up}; demand_down → {down, flat}.
- sales_volume: издержки и поведение действуют против объёма, спрос — по направлению (не меньше 5 %).
  cost_up → {down, flat}: в линейном Q падает на c·d/(a − c) ≥ 1 % ровно с равенством в углу a = 120, c = 20,
  d = 5 % (у порога засчитываются обе стороны); симметрично cost_down → {flat, up}.
  conduct_up → {down}, conduct_down → {up}, demand_up → {up}, demand_down → {down}.
- margin_share: CES L = theta/eps — издержки и спрос её не меняют, поведение меняет не меньше чем на
  0,1/4 = 0,025 > 0,005; линейное L = theta(a − c)/(a·theta + c) растёт по theta и a, падает по c, равно 0 при
  theta = 0. Отсюда: cost_up → {down, flat}; cost_down → {flat, up}; conduct_up → {up}; conduct_down → {down};
  demand_up → {flat, up}; demand_down → {down, flat}.
- hyp_none: шоков нет, t1 = t0, все изменения 0 → {flat} везде.
"""
from __future__ import annotations

import itertools
import random

import pytest

from mc_devsim import oracle
from mc_model.declared import FAMILIES, HYPOTHESES, RANGES, SHOCK_RANGES, observables, valid

COSTS = {"msr_retail_price": 0, "msr_upstream_cost": 2, "msr_sales_volume": 5, "msr_margin_share": 8}
M = list(oracle.MSR)
F = frozenset


def row(r, c, v, m):
    return dict(zip(M, (F(r.split()), F(c.split()), F(v.split()), F(m.split()))))


def vec(r, c, v, m):
    return dict(zip(M, ({r}, {c}, {v}, {m})))


HAND_SINGLE = {
    "hyp_none": row("flat", "flat", "flat", "flat"),
    "hyp_cost_up": row("up", "up", "down flat", "down flat"),
    "hyp_cost_down": row("down", "down", "flat up", "flat up"),
    "hyp_conduct_up": row("up", "flat", "down", "up"),
    "hyp_conduct_down": row("down", "flat", "up", "down"),
    "hyp_demand_up": row("flat up", "flat", "up", "flat up"),
    "hyp_demand_down": row("down flat", "flat", "down", "down flat"),
}


def test_hand_derived_single_shocks_match_enumeration():
    t = oracle.implied_sets()
    assert len(t) == 27
    for h, want in HAND_SINGLE.items():
        assert t[h] == want, h


def test_hand_derived_identical_pairs():
    """Пары, неразличимые по построению: третий шок меняет только то, что первые два уже допускают в любом знаке.

    cost_up + demand_up против cost_up + conduct_up + demand_up: цена up (все три её поднимают); издержки up;
    объём — рост издержек снижает, рост спроса повышает → любой знак у обеих; маржа — рост издержек снижает, спрос
    (линейное) повышает → любой знак у обеих, рост поведения его не сужает. Зеркальная пара:
    (cost_down + demand_down | + conduct_down). Эти две пары разноответные — отсюда недостижимость ответа.
    Ещё две пары отличаются шоком спроса, а не поведения, и дают один ответ («изменилось»):
    (cost_down + conduct_up | + demand_up) и (cost_up + conduct_down | + demand_down): у обеих цена и объём —
    любой знак (издержки и поведение тянут в разные стороны), маржа — знак поведения; спрос того же направления,
    что и эффект поведения на маржу, этого не сужает.
    """
    t = oracle.implied_sets()
    assert t["hyp_cost_up_demand_up"] == t["hyp_cost_up_conduct_up_demand_up"] == row(
        "up", "up", "down flat up", "down flat up")
    want = [["hyp_cost_down_conduct_down_demand_down", "hyp_cost_down_demand_down"],
            ["hyp_cost_down_conduct_up", "hyp_cost_down_conduct_up_demand_up"],
            ["hyp_cost_up_conduct_down", "hyp_cost_up_conduct_down_demand_down"],
            ["hyp_cost_up_conduct_up_demand_up", "hyp_cost_up_demand_up"]]
    assert oracle.indistinguishable_groups() == want
    cross = [g for g in want if oracle.ANSWER_OF[g[0]] != oracle.ANSWER_OF[g[1]]]
    assert cross == [want[0], want[3]]


def test_contradicting_vectors_hand_derived():
    """По отдельным множествам (правило 0.2.x). Издержки flat → остаются 9 гипотез без шока издержек. Объём flat
    исключает тех, у кого объём строго up или down (demand_up, demand_down, conduct_up, conduct_down,
    conduct_up_demand_down, conduct_down_demand_up); остаются none (цена flat, маржа flat), conduct_up_demand_up
    (up, up), conduct_down_demand_down (down, down). Значит при издержках и объёме flat противоречат 6 из 9 пар."""
    marg = oracle.implied_sets()
    flat_flat = {(r, m) for r in oracle.OUTCOMES for m in oracle.OUTCOMES
                 if not oracle.consistent(vec(r, "flat", "flat", m), marg)}
    assert flat_flat == {(r, m) for r in oracle.OUTCOMES for m in oracle.OUTCOMES} - {
        ("flat", "flat"), ("up", "up"), ("down", "down")}
    bad_marg = [v for v in itertools.product(oracle.OUTCOMES, repeat=4) if not oracle.consistent(vec(*v), marg)]
    assert len(bad_marg) == 6 and all(v[1] == "flat" and v[2] == "flat" for v in bad_marg)
    # по совместным множествам противоречащих сочетаний не меньше: совместная согласованность влечёт
    # согласованность по каждой переменной
    bad_joint = [v for v in itertools.product(oracle.OUTCOMES, repeat=4) if not oracle.consistent(vec(*v))]
    assert set(bad_marg) <= set(bad_joint)


def test_joint_sets_hand_derived():
    """Совместные множества (mc_devsim.joint) против вывода из формул.

    cost_up: цена и издержки up. CES: L = theta/eps не меняется (маржа flat), Q = A·P^(−eps) падает (объём down).
    Линейное: Q падает на c·d/(a − c) ≥ 0,05·20/100 = 1 % — ровно порог в углу a = 120, c = 20, d = 5 % (у порога
    засчитываются обе стороны, объём flat только там); L = theta(a − c)/(a·theta + c) падает по c при theta > 0
    (на меньше или больше 0,005 — маржа flat или down), при theta = 0 L = 0 (flat). Итого {up}×{up}×{down, flat}×{down, flat}.
    conduct_up: каждая переменная одиночного шока однозначна — одно сочетание (up, flat, down, up).
    (up, up, down, up) — только гипотезы с ростом поведения: в CES при неизменной theta L постоянна; в линейном
    объём down означает, что a − c упало, а рост a и c поднимает a·theta + c, значит L падает; снижение theta
    уменьшает L. Поэтому рост маржи при росте издержек и падении объёма требует роста поведения.
    """
    from mc_devsim import joint
    t = joint.table()
    assert t["hyp_none"] == {("flat",) * 4}
    assert t["hyp_cost_up"] == set(itertools.product(["up"], ["up"], ["down", "flat"], ["down", "flat"]))
    assert t["hyp_conduct_up"] == {("up", "flat", "down", "up")}
    cons = oracle.consistent(vec("up", "up", "down", "up"))
    assert cons and all("conduct_up" in HYPOTHESES[h] for h in cons)
    # маргинальные проекции совместной таблицы совпадают с таблицей отдельных множеств
    assert joint.marginals() == oracle.implied_sets()


def test_all_flat_resolves_with_price_cost_volume():
    # издержки flat оставляют 9 гипотез без шока издержек; объём flat — none, conduct_up_demand_up (цена up),
    # conduct_down_demand_down (цена down); цена flat оставляет только none. Маржа не нужна: стоимость 0 + 2 + 5.
    a = oracle.analyse(vec("flat", "flat", "flat", "flat"), COSTS, None)
    assert a["consistent_all_public"] == ["hyp_none"]
    assert a["resolvable"] and a["answer_if_resolvable"] == "conduct_unchanged" and a["min_cost_to_resolve"] == 7
    # бюджет 5: без объёма цена и издержки flat оставляют, например, none и conduct_up_demand_down → оба ответа
    assert not oracle.analyse(vec("flat", "flat", "flat", "flat"), COSTS, 5.0)["resolvable"]


def test_conduct_up_world():
    # цена up, издержки flat, объём down, маржа up. Без шока издержек; цена up исключает none, demand_down,
    # conduct_down, conduct_down_demand_down; объём down исключает demand_up, conduct_down_demand_up.
    # Остаются conduct_up, conduct_up_demand_up, conduct_up_demand_down — все «изменилось».
    out = vec("up", "flat", "down", "up")
    a = oracle.analyse(out, COSTS, 7.0)
    assert sorted(a["consistent_all_public"]) == ["hyp_conduct_up", "hyp_conduct_up_demand_down",
                                                  "hyp_conduct_up_demand_up"]
    assert a["resolvable"] and a["answer_if_resolvable"] == "conduct_changed" and a["min_cost_to_resolve"] == 7
    # бюджет 5: без издержек остаются гипотезы с ростом издержек (cost_up: цена up, объём down) → оба ответа
    assert not oracle.analyse(out, COSTS, 5.0)["resolvable"]


def test_real_profile_never_resolvable():
    """Открыты только цена и издержки. При любой паре исходов остаются гипотезы с обоими ответами:
    издержки flat — (up: demand_up, conduct_up), (flat: none, conduct_up_demand_down), (down: demand_down,
    conduct_down); издержки up — (up: cost_up, cost_up_conduct_up), (flat/down: cost_up_demand_down,
    cost_up_conduct_down); издержки down — зеркально."""
    for r in oracle.OUTCOMES:
        for c in oracle.OUTCOMES:
            a = oracle.analyse({M[0]: {r}, M[1]: {c}}, COSTS, None)
            assert not a["resolvable"], (r, c)
            assert len(oracle.answers_of(a["consistent_all_public"])) == 2, (r, c)


def test_attainability():
    marg = oracle.implied_sets()
    # по отдельным множествам (0.2.x): после «цена up, издержки up» остаются cost_up_demand_up и
    # cost_up_conduct_up_demand_up с одинаковыми отдельными множествами и разными ответами → недостижимо
    assert not oracle.attainable({M[0]: {"up"}, M[1]: {"up"}}, marg)
    # по совместным множествам (0.3.0): сочетание (up, up, down, up) оставляет только гипотезы с ростом
    # поведения (вывод — test_joint_sets_hand_derived) → ответ достижим
    assert oracle.attainable({M[0]: {"up"}, M[1]: {"up"}})
    assert oracle.attainable({M[1]: {"flat"}})
    assert oracle.attainable({})


def test_no_public_measurement():
    a = oracle.analyse({}, COSTS, 7.0)
    assert not a["resolvable"] and sorted(a["consistent_all_public"]) == sorted(HYPOTHESES)


def test_misleading_is_not_resolvable():
    a = oracle.analyse(vec("flat", "flat", "flat", "flat"), COSTS, None)
    w = oracle.with_truth(a, "conduct_changed")          # например, малый шок поведения ниже порогов
    assert w["misleading"] and not w["resolvable"] and w["declared_model_answer"] == "conduct_unchanged"


def test_boundary_counts_both_sides():
    assert oracle._grid_outcomes(1.0, 1.0) == {"flat", "up"}
    assert oracle._grid_outcomes(-1.0 + 1e-12, 1.0) == {"flat", "down"}
    assert oracle._grid_outcomes(0.0, 1.0) == {"flat"}


def test_cheapest_first_baseline():
    out = vec("up", "flat", "down", "up")
    b = oracle.cheapest_first(out, COSTS, 7.0)
    assert b["executed"] == ["msr_retail_price", "msr_upstream_cost", "msr_sales_volume"]
    assert b["cost"] == 7 and b["status"] == "resolved_within_limits" and b["answer"] == "conduct_changed"
    b4 = oracle.cheapest_first(out, COSTS, 4.0)
    assert b4["status"] == "refusal" and b4["cost"] == 2


@pytest.mark.parametrize("family", FAMILIES)
def test_random_worlds_inside_implied_sets(family):
    """Случайные миры внутри области (не на сетке): исход истинной гипотезы всегда во множестве."""
    t = oracle.implied_sets()
    rng = random.Random(20261125)
    n = 0
    while n < 3000:
        h = rng.choice(sorted(HYPOTHESES))
        p0 = {k: rng.uniform(*r) for k, r in RANGES[family].items()}
        sh = {s: rng.uniform(*SHOCK_RANGES[s]) for s in HYPOTHESES[h]}
        if not valid(family, p0, sh):
            continue
        n += 1
        ob = observables(family, p0, sh)
        for m, spec in oracle.MSR.items():
            v0, v1 = ob[spec["variable"]]
            got = oracle.registry_outcomes(oracle.registry_change(spec, v0, v1), spec["dead_zone"], 0.0)
            assert got <= t[h][m], (h, m, got)


def test_coarser_grid_gives_same_table():
    assert oracle.implied_sets(4, 4) == oracle.implied_sets()


def test_cached_table_matches_recomputation():
    import json
    doc = json.loads(oracle.TABLE_FILE.read_text(encoding="utf-8"))
    assert doc["header"] == oracle.table_header()
    assert oracle.implied_sets(recompute=True) == oracle.implied_sets()
