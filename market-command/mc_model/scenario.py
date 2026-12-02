"""Формат входа сценария для ядра (передача потока W3, направление in).

    python -m mc_model.scenario --example <файл.json>

Вход содержит: case с вопросом q_conduct, бюджетом и двумя объявленными семействами; записи
измерений-кандидатов; наблюдения t0 и t1 только для тех измерений, данные которых ядро может
получить (availability = available_public). Гипотез во входе нет: ядро создаёт 27 объявленных
гипотез со следствиями, которые выводит само.

Ядро обязано считать измерение выполненным, только если оно его выбрало и учло его стоимость;
наблюдения невыбранного измерения использовать нельзя.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from mc_contracts import SCHEMA_VERSION
from mc_contracts.hashing import content_hash, sha256_hex

from .declared import FAMILIES, MEASUREMENTS, QUESTION

PERIODS = {"t0": ("2026-09-01", "2026-09-30"), "t1": ("2026-10-01", "2026-10-31")}
CREATED_AT = "2026-11-12T08:00:00Z"
AVAILABLE_AT = "2026-11-12T09:00:00Z"
COST_UNIT = "условных единиц"
PRODUCT = "товар X (синтетика)"
REGION = "region_a"
AVAILABILITY = ("available_public", "requires_request", "requires_audit", "unavailable")


def _seal(rec: dict) -> dict:
    rec["content_hash"] = content_hash(rec)
    return rec


def observation(scenario_id: str, variable: str, period: str, value: float, unit: str) -> dict:
    oid = f"obs_{variable}_{period}"
    start, end = PERIODS[period]
    return _seal({
        "type": "observation", "id": oid, "variable": variable,
        "entity": {"product": PRODUCT, "region": REGION},
        "value": value, "category": None, "unit": unit,
        "observed_period": {"start": start, "end": end},
        "source": {"name": "synthetic_generator", "ref": f"scenario/{scenario_id}/{oid}", "license": None},
        "published_at": None, "retrieved_at": AVAILABLE_AT, "available_at": AVAILABLE_AT,
        "availability_basis": "retrieved_at", "declared_lag_days": None,
        "revision": 0, "supersedes": None, "method": "synthetic_generator",
        "raw_ref": {"sha256": "sha256:" + sha256_hex(f"{scenario_id}/{oid}/{value!r}".encode()),
                    "locator": f"scenario/{scenario_id}/{oid}"},
        "uncertainty": None, "epistemic_status": "observed", "synthetic": True,
    })


def measurement(spec: dict, availability: str, noise_halfwidth: float, cost: float | None = None) -> dict:
    return _seal({
        "type": "measurement", "id": spec["id"], "variable": spec["variable"],
        "description": f"Изменение переменной {spec['variable']} между t0 и t1 ({spec['change']}).",
        "cost": {"amount": spec["cost"] if cost is None else cost, "unit": COST_UNIT, "basis": "объявлено в сценарии"},
        "availability": availability, "legal_note": None,
        "resolution": {"type": "sign", "outcomes": ["down", "flat", "up"],
                       "dead_zone": spec["dead_zone"], "noise_halfwidth": noise_halfwidth},
        "discriminates": [], "status": "unavailable" if availability == "unavailable" else "candidate",
        "selection_basis": None, "result_observation_ids": [], "outcome": None,
    })


def build_input(scenario_id: str, observed: dict, availability: dict, noise_halfwidth: dict | None = None,
                budget: float | None = 7.0, costs: dict | None = None) -> dict:
    """Собирает вход сценария.

    scenario_id   строчные латинские буквы, цифры и подчёркивания
    observed      {переменная: (значение t0, значение t1)} — наблюдаемые значения, шум уже внесён
    availability  {id измерения: доступность}; наблюдения кладутся только для available_public
    noise_halfwidth {id измерения: объявленная полуширина шума в единицах изменения}; по умолчанию 0
    budget        бюджет измерений в условных единицах; None — без ограничения
    """
    noise_halfwidth = noise_halfwidth or {}
    costs = costs or {}
    records = []
    for spec in MEASUREMENTS:
        avail = availability[spec["id"]]
        if avail not in AVAILABILITY:
            raise ValueError(f"недопустимая доступность: {avail}")
        if avail == "available_public":
            v0, v1 = observed[spec["variable"]]
            records.append(observation(scenario_id, spec["variable"], "t0", v0, spec["unit"]))
            records.append(observation(scenario_id, spec["variable"], "t1", v1, spec["unit"]))
    for spec in MEASUREMENTS:
        records.append(measurement(spec, availability[spec["id"]], float(noise_halfwidth.get(spec["id"], 0.0)),
                                   costs.get(spec["id"])))
    return {
        "schema_version": SCHEMA_VERSION, "stream": "w3", "direction": "in",
        "note": f"сценарий {scenario_id}",
        "case": {
            "id": f"case_{scenario_id}",
            "title": f"Синтетический сценарий {scenario_id}",
            "questions": [QUESTION],
            "market_object": {"product": PRODUCT, "regions": [REGION], "unit": "UZS/кг"},
            "period": {"start": PERIODS["t0"][0], "end": PERIODS["t1"][1]},
            "declared_families": [
                {"id": FAMILIES[0], "name": "Линейный спрос с параметром поведения",
                 "description": "P = a - b*Q, постоянные предельные издержки, параметр поведения theta."},
                {"id": FAMILIES[1], "name": "Спрос с постоянной эластичностью",
                 "description": "Q = A*P**(-eps), постоянные предельные издержки, параметр поведения theta."},
            ],
            "budget": None if budget is None else {"amount": budget, "unit": COST_UNIT},
            "created_at": CREATED_AT, "synthetic": True,
        },
        "records": records,
    }


def example() -> dict:
    from .declared import observables
    values = observables("fam_linear_conduct", {"a": 100.0, "b": 1.0, "c": 30.0, "theta": 0.2}, {"conduct_up": 0.3})
    return build_input("example_conduct_only", values,
                       {"msr_retail_price": "available_public", "msr_upstream_cost": "available_public",
                        "msr_sales_volume": "available_public", "msr_margin_share": "requires_request"})


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--example":
        Path(sys.argv[2]).write_text(json.dumps(example(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        print(__doc__)
