"""Входы, построенные через mc_model: каждый выход проходит валидатор, определённый ответ совпадает с истиной."""
from __future__ import annotations

import collections
import copy
import random

from mc_contracts.validate import validate
from mc_core.engine import run_case, verdict_of
from mc_model import declared
from mc_model.scenario import build_input

from .helpers import ALL_PUBLIC, records
from .inputs import DEFAULT_SEED, NOISE_FACTORS, make_inputs, random_world, scenario, shifted

RESOLVED = "resolved_within_limits"


def check(doc: dict, truth: dict) -> dict:
    out = run_case(doc, self_check=False)          # выход проверяется валидатором здесь же, один раз
    assert [str(i) for i in validate(out)] == [], truth["scenario_id"]
    v = verdict_of(out)
    assert v["status"] != "model_rejected", f"ложная тревога при истине внутри семейств: {truth['scenario_id']}"
    if v["status"] == RESOLVED:
        assert v["answer"] == truth["true_answer"], truth["scenario_id"]
    # истинная гипотеза не исключается, пока шум в пределах объявленной полуширины
    assert records(out, "hypothesis")[truth["hypothesis"]]["state"] != "eliminated", truth["scenario_id"]
    budget = doc["case"]["budget"]
    spent = sum(m["cost"]["amount"] for m in records(out, "measurement").values() if m["status"] == "executed")
    assert budget is None or spent <= budget["amount"]
    return out


def test_300_generated_inputs_pass_validator_and_determinate_answers_are_true():
    items = make_inputs(300, DEFAULT_SEED)
    statuses, seen = collections.Counter(), collections.defaultdict(set)
    for _, doc, truth in items:
        out = check(doc, truth)
        statuses[(verdict_of(out)["status"], out["stop_condition"])] += 1
        seen["family"].add(truth["family"])
        seen["hypothesis"].add(truth["hypothesis"])
        seen["noise"].add(truth["noise_level"])
        seen["budget"].add(None if doc["case"]["budget"] is None else doc["case"]["budget"]["amount"])
        seen["availability"] |= {m["availability"] for m in records(doc, "measurement").values()}
        seen["costs"].add(tuple(m["cost"]["amount"] for m in records(doc, "measurement").values()))
    # входы действительно разные
    assert seen["family"] == set(declared.FAMILIES) and seen["hypothesis"] == set(declared.HYPOTHESES)
    assert seen["noise"] == {0, 1, 2} and len(seen["budget"]) >= 6 and len(seen["availability"]) == 4
    assert len(seen["costs"]) > 20
    # и результаты разные: есть определённые ответы и все четыре вида отказа
    assert statuses[(RESOLVED, "protocol_complete")] >= 10
    assert {stop for _, stop in statuses} == {"protocol_complete", "budget_exhausted", "noise_limited",
                                              "data_unavailable", "non_identifiable"}


def test_300_worlds_without_shocks_are_never_answered_conduct_changed():
    """Находка оценщика на собственных входах: мир без шоков при случайных доступностях, бюджете, стоимостях и шуме.

    Определённый ответ допустим только conduct_unchanged, тревога недопустима, hyp_none не исключается:
    всё это проверяет check(). Входы строит тот же генератор, что и для остальных тестов; набор оценщика не используется.
    """
    rng = random.Random(DEFAULT_SEED + 6)
    statuses = collections.Counter()
    for i in range(300):
        name = f"none{i:03d}"
        doc, truth = scenario(name, rng, random_world(rng, hypothesis="hyp_none"))
        assert truth["shocks"] == {} and truth["true_answer"] == "conduct_unchanged"
        out = check(doc, truth)
        v = verdict_of(out)
        assert v["answer"] in (None, "conduct_unchanged")
        statuses[v["status"]] += 1
    assert statuses[RESOLVED] >= 50 and sum(statuses[s] for s in ("insufficient_evidence", "non_identifiable")) >= 50


def test_300_fully_observable_noisy_worlds_resolve_only_to_true_answer():
    """Все измерения открыты, бюджет не ограничен: больше определённых ответов и все проверки перед ответом."""
    rng = random.Random(DEFAULT_SEED + 4)
    resolved = collections.Counter()
    for i in range(300):
        world = random_world(rng)
        values = declared.observables(world["family"], world["params"], world["shocks"])
        noise, observed = {}, {}
        for m in declared.MEASUREMENTS:
            half = NOISE_FACTORS[i % 3] * m["dead_zone"]
            v0, v1 = values[m["variable"]]
            noise[m["id"]] = half
            observed[m["variable"]] = (v0, shifted(m, v0, v1, rng.uniform(-0.95, 0.95) * half))
        doc = copy.deepcopy(build_input(f"open{i:03d}", observed, ALL_PUBLIC, noise, None))
        out = check(doc, dict(world, scenario_id=f"open{i:03d}"))
        v = verdict_of(out)
        if v["status"] == RESOLVED:
            resolved[v["answer"]] += 1
    assert resolved["conduct_changed"] >= 20 and resolved["conduct_unchanged"] >= 8      # проверка не пустая
