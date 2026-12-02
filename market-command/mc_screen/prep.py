"""Проверка входа mc_screen.input/0.1 и подготовка рядов (SPEC, разделы 2–4)."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from jsonschema import Draft202012Validator

SCHEMA_DIR = Path(__file__).with_name("schema")
INPUT_SCHEMA = json.loads((SCHEMA_DIR / "input.schema.json").read_text(encoding="utf-8"))
_INPUT_VALIDATOR = Draft202012Validator(INPUT_SCHEMA)
_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


class InputError(ValueError):
    """Вход не соответствует mc_screen.input/0.1."""


def month_number(label: str) -> int:
    m = _MONTH.match(label)
    if not m:
        raise InputError(f"месяц записан не как ГГГГ-ММ: {label!r}")
    return int(m.group(1)) * 12 + int(m.group(2)) - 1


def _non_finite(obj, path="$"):
    if isinstance(obj, float) and not math.isfinite(obj):
        yield path
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _non_finite(v, f"{path}/{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _non_finite(v, f"{path}[{i}]")


def validate_input(doc) -> None:
    """Поднимает InputError с перечнем нарушений; ничего не исправляет и не пропускает молча."""
    bad = list(_non_finite(doc))
    if bad:
        raise InputError("NaN и бесконечность не допускаются: " + ", ".join(bad[:5]))
    errors = sorted(_INPUT_VALIDATOR.iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    if errors:
        raise InputError("; ".join(f"{'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}" for e in errors[:10]))
    seen = set()
    for i, pair in enumerate(doc["pairs"]):
        pid = pair["pair_id"]
        if pid in seen:
            raise InputError(f"pairs[{i}]: повтор pair_id {pid!r}")
        seen.add(pid)
        n = len(pair["months"])
        if len(pair["output_price"]) != n or len(pair["input_price"]) != n:
            raise InputError(f"pairs[{i}] ({pid}): длины months, output_price и input_price различаются")
        numbers = [month_number(m) for m in pair["months"]]
        for a, b in zip(numbers, numbers[1:]):
            if b != a + 1:
                raise InputError(f"pairs[{i}] ({pid}): месяцы идут не подряд")


@dataclass(frozen=True)
class Series:
    """Подготовленные ряды одной пары. Индекс списков — номер месяца во входе (с нуля)."""
    months: list[str]
    lp: list[float | None]      # ln цены товара
    lc: list[float | None]      # ln цены входа
    dp: list[float | None]      # прирост ln цены товара; dp[0] всегда None
    dc: list[float | None]      # прирост ln цены входа
    rows: list[int]             # пригодные месяцы t по возрастанию
    lag_k: int


def _log(v):
    return None if v is None else math.log(v)


def _diff(x: list[float | None]) -> list[float | None]:
    out: list[float | None] = [None]
    for prev, cur in zip(x, x[1:]):
        out.append(None if prev is None or cur is None else cur - prev)
    return out


def prepare(pair: dict, lag_k: int) -> Series:
    lp = [_log(v) for v in pair["output_price"]]
    lc = [_log(v) for v in pair["input_price"]]
    dp, dc = _diff(lp), _diff(lc)
    rows = [t for t in range(lag_k + 1, len(lp))
            if dp[t] is not None and all(dc[t - k] is not None for k in range(lag_k + 1))]
    return Series(months=list(pair["months"]), lp=lp, lc=lc, dp=dp, dc=dc, rows=rows, lag_k=lag_k)
