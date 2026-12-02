"""Входы для собственных тестов ядра, построенные через mc_model. Это не учебный набор W2.

    python -m mc_core.tests.inputs <каталог> [--n 300] [--seed 20261119]

Каждый вход — отдельный мир из объявленных семейств: случайные семейство, гипотеза, параметры и шоки
из объявленных областей, случайные доступности измерений, бюджет, стоимости и объявленный шум.
Шум вносится в значение t1 так, чтобы наблюдаемое изменение отличалось от истинного меньше, чем на
объявленную полуширину noise_halfwidth. Файлы истины рядом со входами не пишутся.
"""
from __future__ import annotations

import argparse
import copy
import json
import random
from pathlib import Path

from mc_contracts.hashing import content_hash
from mc_model import declared
from mc_model.scenario import AVAILABILITY, build_input

DEFAULT_SEED = 20261119
NOISE_FACTORS = (0.0, 0.5, 2.0)          # объявленная полуширина в долях dead_zone
NOISE_USED = 0.95                        # какая доля полуширины может быть использована сдвигом
BUDGETS = (None, 0.0, 2.0, 7.0, 7.0, 7.0, 10.0, 15.0, 20.0)


def _draw(rng: random.Random, lo: float, hi: float) -> float:
    """Точка отрезка; с вероятностью 0.1 — один из концов (границы области тоже проверяются)."""
    r = rng.random()
    return lo if r < 0.05 else hi if r < 0.10 else rng.uniform(lo, hi)


def random_world(rng: random.Random, family: str | None = None, hypothesis: str | None = None) -> dict:
    """Случайный мир объявленной модели. Точка вне области модели (declared.valid ложна) отбрасывается,
    а не исправляется: параметры и шоки разыгрываются заново, семейство и гипотеза остаются."""
    family = family or rng.choice(declared.FAMILIES)
    hypothesis = hypothesis or rng.choice(list(declared.HYPOTHESES))
    for _ in range(10_000):
        params = {k: _draw(rng, *r) for k, r in declared.RANGES[family].items()}
        shocks = {s: _draw(rng, *declared.SHOCK_RANGES[s]) for s in declared.HYPOTHESES[hypothesis]}
        if declared.valid(family, params, shocks):
            return {"family": family, "hypothesis": hypothesis, "params": params, "shocks": shocks,
                    "true_answer": declared.true_answer(shocks)}
    raise RuntimeError(f"не найдено допустимой точки для {family}/{hypothesis}")


def shifted(spec: dict, v0: float, v1: float, shift: float) -> float:
    """Значение t1, при котором изменение (pct_change или difference) сдвинуто на shift единиц изменения."""
    return v1 + (v0 * shift / 100.0 if spec["change"] == "pct_change" else shift)


def scenario(name: str, rng: random.Random, world: dict | None = None) -> tuple[dict, dict]:
    """Вход сценария и его истина (истина остаётся у теста, во вход не попадает)."""
    world = world or random_world(rng)
    values = declared.observables(world["family"], world["params"], world["shocks"])
    availability = {m["id"]: rng.choices(AVAILABILITY, weights=(70, 12, 8, 10))[0] for m in declared.MEASUREMENTS}
    budget = rng.choice(BUDGETS)
    costs = {m["id"]: float(rng.randint(0, 9)) for m in declared.MEASUREMENTS} if rng.random() < 0.2 else None
    level = rng.choice((0, 0, 1, 2))
    noise, observed, shifts = {}, {}, {}
    for m in declared.MEASUREMENTS:
        half = NOISE_FACTORS[level] * m["dead_zone"]
        shift = rng.uniform(-NOISE_USED * half, NOISE_USED * half) if half else 0.0
        v0, v1 = values[m["variable"]]
        noise[m["id"]], shifts[m["id"]] = half, shift
        observed[m["variable"]] = (v0, shifted(m, v0, v1, shift))
    # копия: build_input кладёт в case общий объект declared.QUESTION, вход не должен делить его с моделью
    doc = copy.deepcopy(build_input(name, observed, availability, noise, budget, costs))
    truth = dict(world, scenario_id=name, noise_level=level, shifts=shifts, true_values=values)
    return doc, truth


def make_inputs(n: int, seed: int = DEFAULT_SEED) -> list[tuple[str, dict, dict]]:
    rng = random.Random(seed)
    return [(name, *scenario(name, rng)) for name in (f"s{i:04d}" for i in range(n))]


def random_table_input(rng: random.Random, name: str) -> dict:
    """Вход с заданными гипотезами: случайные следствия, разбиение по ответам, исходы у порогов, шум, бюджет.

    Экономического смысла у таких таблиц нет: вход нужен, чтобы пройти все ветви R1–R7 и сверить
    каждый выход с валидатором контрактов.
    """
    labels = ["down", "flat", "up"]
    observed, noise = {}, {}
    for m in declared.MEASUREMENTS:
        x = rng.choice((-5, -1.2, -1.0, -0.5, 0, 0.5, 1.0, 1.2, 5)) * m["dead_zone"]
        observed[m["variable"]] = (100.0, 100.0 + x) if m["change"] == "pct_change" else (0.5, 0.5 + x)
        noise[m["id"]] = rng.choice((0, 0, 0.3, 1.0, 2.5)) * m["dead_zone"]
    availability = {m["id"]: rng.choices(AVAILABILITY, weights=(60, 15, 10, 15))[0] for m in declared.MEASUREMENTS}
    costs = {m["id"]: float(rng.choice((0, 0, 1, 2, 3, 5, 8))) for m in declared.MEASUREMENTS}
    doc = copy.deepcopy(build_input(name, observed, availability, noise, rng.choice((None, 0.0, 3.0, 7.0, 20.0)), costs))
    count = rng.randint(2, 6)
    hyps = []
    for k in range(count):
        variables = rng.sample([m["variable"] for m in declared.MEASUREMENTS], rng.randint(1, 4))
        rec = {"type": "hypothesis", "id": f"hyp_h{k}", "label": f"гипотеза {k}", "description": "случайная таблица следствий",
               "mechanism": ["x"], "model_family_ids": [declared.FAMILIES[0]],
               "implications": [{"variable": v, "predicted": rng.sample(labels, rng.randint(1, 3)),
                                 "derived_by": "expert_declared"} for v in variables],
               "state": "open", "eliminated_by": None}
        rec["content_hash"] = content_hash(rec)
        hyps.append(rec)
    ids = [h["id"] for h in hyps]
    rng.shuffle(ids)
    answers = rng.randint(2, min(3, count))
    groups = [[ids[j]] for j in range(answers)]
    if rng.random() < 0.8:                       # иначе часть гипотез остаётся вне вопроса
        for hid in ids[answers:]:
            rng.choice(groups).append(hid)
    doc["case"]["questions"] = [{"id": "q_random", "text": "случайный вопрос",
                                 "answers": [{"label": f"a{j}", "text": f"ответ {j}", "hypothesis_ids": g}
                                             for j, g in enumerate(groups)]}]
    doc["records"] += hyps
    rng.shuffle(doc["records"])
    return doc


def with_families(doc: dict, families) -> dict:
    """Копия входа, в которой case объявляет только перечисленные семейства модели."""
    out = json.loads(json.dumps(doc))
    out["case"]["declared_families"] = [f for f in out["case"]["declared_families"] if f["id"] in families]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.tests.inputs", description="Входы для тестов ядра")
    ap.add_argument("out_dir")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    a = ap.parse_args(argv)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, doc, _ in make_inputs(a.n, a.seed):
        (out / f"{name}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"записано входов: {a.n}, зерно {a.seed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
