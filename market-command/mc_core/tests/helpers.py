"""Общие функции собственных тестов ядра."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from mc_contracts.hashing import content_hash
from mc_core.engine import verdict_of
from mc_model import declared
from mc_model.scenario import build_input

ROOT = Path(__file__).resolve().parents[2]
STREAMS = ROOT / "fixtures" / "streams"
VECTORS = ("base", "contradiction", "noise", "budget", "unattainable", "joint", "joint_pair", "proxy")
IDS = [m["id"] for m in declared.MEASUREMENTS]
ALL_PUBLIC = {i: "available_public" for i in IDS}
REFUSALS = {"insufficient_evidence", "non_identifiable"}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def vector(name: str) -> dict:
    return load(STREAMS / f"w3.in.{name}.json")


def summary(out: dict) -> tuple:
    v = verdict_of(out)
    return v["status"], out["stop_condition"], v["answer"]


def records(out: dict, kind: str) -> dict:
    return {r["id"]: r for r in out["records"] if r["type"] == kind}


def executed(out: dict) -> list[str]:
    """Идентификаторы выполненных измерений в порядке выполнения (по порядку расчётов исхода в вердикте)."""
    by_calc = {m["outcome"]["calculation_id"]: m["id"] for m in records(out, "measurement").values() if m["outcome"]}
    return [by_calc[c] for c in verdict_of(out)["calculation_ids"] if c in by_calc]


def reseal(rec: dict) -> dict:
    rec["content_hash"] = content_hash(rec)
    return rec


def model_input(family: str, params: dict, shocks: dict, *, availability: dict | None = None,
                noise: dict | None = None, budget: float | None = 7.0, costs: dict | None = None,
                name: str = "t", override: dict | None = None) -> dict:
    """Вход сценария для мира объявленной модели; override подменяет наблюдаемые значения переменных.

    Возвращается независимая копия: build_input кладёт в case общий объект declared.QUESTION,
    и правка входа без копии изменила бы объявленную модель для остальных тестов.
    """
    values = dict(declared.observables(family, params, shocks))
    values.update(override or {})
    return copy.deepcopy(build_input(name, values, dict(ALL_PUBLIC, **(availability or {})), noise, budget, costs))


# наблюдаемое изменение в долях dead_zone, дающее при нулевом шуме ровно один исход
SHIFT = {"down": -5.0, "flat": 0.0, "up": 5.0}


def pattern_input(outcomes: dict, *, gated: str = "requires_request", budget: float | None = 7.0,
                  noise: dict | None = None, name: str = "p") -> dict:
    """Вход по рисунку исходов: измерения из outcomes открыты и дают заданный исход, остальные — с доступностью gated."""
    observed, availability = {}, {}
    for m in declared.MEASUREMENTS:
        label = outcomes.get(m["id"])
        availability[m["id"]] = "available_public" if label else gated
        if label:
            x = SHIFT[label] * m["dead_zone"]
            observed[m["variable"]] = (100.0, 100.0 + x) if m["change"] == "pct_change" else (0.5, 0.5 + x)
    return copy.deepcopy(build_input(name, observed, availability, noise, budget))


def alive(out: dict) -> list[str]:
    return sorted(h["id"] for h in records(out, "hypothesis").values() if h["state"] != "eliminated")


LINEAR = {"a": 100.0, "b": 1.0, "c": 30.0, "theta": 0.2}
CES = {"A": 1000.0, "eps": 2.0, "c": 30.0, "theta": 0.2}
