"""F4. Расследование: пара «вход → товар» и окно на реальных данных; специалист отмечает, какие данные у него есть.

    from mc_mvp import investigate
    investigate.run("bread_flour1", "2021-10", "2022-10", [])                       # только открытые данные
    investigate.run("bread_flour1", "2021-10", "2022-10", ["volume", "margin"])     # есть объём и маржа (без чисел)
    investigate.run("bread_flour1", "2021-10", "2022-10", ["volume"],
                    values={"volume": [1200.0, 1100.0]})                             # объём введён специалистом

Вход ядра строит замороженный сборщик `mc_model.real_case.build_case` по объявленному соответствию
`mc_model/real_pairs.json` и наблюдениям W1; вердикт выдаёт замороженное ядро `mc_core.engine` (freeze-core-1.0).
Здесь ничего не вычисляется заново: модуль только собирает вход из выбора специалиста, вызывает ядро и
переписывает его анализ («какие наборы измерений достаточны и при каких исходах») в план с объявленными
стоимостями. Ошибка пользователя — отказ с причиной (`status = "refused"`), не исключение.

Что значит «данные есть» (available):
  cost    прямые издержки производителя (не розничная цена входа-заместителя);
  volume  объём продаж товара в окне;
  margin  доля маржи в цене товара.
Отметка без чисел — «могу получить»: вход ядра не меняется (данных нет — выполнить нечего), отметка учитывается в
плане: какие достаточные наборы целиком в силах специалиста и сколько стоит недостающее. Числа (values) — значения
в начале и в конце окна; тогда измерение выполняет ядро: наблюдения записываются как ввод специалиста
(method = manual_entry, epistemic_status = unverified), стоимость получения уже имеющихся сведений — ноль.

Если ядро отказало (например, not_expressible: сведения достаточны, но определённого ответа по несинтетическим
данным оно не даёт), введённые числа не пропадают: `entered_changes` — по каждому числу начало, конец, изменение
(теми же функциями реестра, что у ядра), исход и пометка «ядро на этом наборе ответа не даёт: …». Статус, вердикт,
итог и план при этом остаются пустыми: их даёт только ядро. Рядом с ними `observed_changes` — наблюдённые снимком
цена товара и цена входа за окно: значения в начале и в конце, изменение и исход теми же функциями реестра, номера
наблюдений-источников; в них нет введённого специалистом (даже если введены издержки, наблюдённая цена входа остаётся
из снимка). Поле `entered` по-прежнему список отмеченных ключей.

Границы (записаны в результате): на несинтетических данных ядро freeze-core-1.0 определённого ответа не выдаёт —
ось подлинности источника оно не оценивает, а определённый вердикт с неоценённой осью контракт запрещает; цена
входа — показатель-заместитель издержек, его исход — сигнал, а не свидетельство (правило P1). Сигнал — не
доказательство нарушения.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path

from mc_contracts import calc
from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate
from mc_core import CORE_VERSION
from mc_core import engine, signatures
from mc_core.files import dump
from mc_model import real_case

from . import CORE_TAG, VERSION
from .provenance import ROOT, provenance, sha256_obj

FUNCTION = "F4"
OBSERVATIONS = "handoffs/w1/siat_1329_observations.json"
PAIRS = "mc_model/real_pairs.json"
# Время создания кейса фиксировано: тот же вход даёт побайтно тот же выход ядра (часы ядра идут от created_at).
# Это время записанных реальных окон handoffs/w3/real_*.json — с ним они воспроизводятся побайтно.
CREATED_AT = "2026-11-25T19:10:00Z"
MAX_WINDOW_MONTHS = 60
MONTH_RE = re.compile(r"(\d{4})-(\d{2})")

# что специалист может отметить -> объявленное измерение модели, переменная наблюдений, единица
DATA = {
    "cost": {"measurement": "msr_upstream_cost", "variable": "upstream_cost"},
    "volume": {"measurement": "msr_sales_volume", "variable": "sales_volume", "unit": "тонн"},
    "margin": {"measurement": "msr_margin_share", "variable": "margin_share", "unit": "доля"},
}
BY_MEASUREMENT = {v["measurement"]: k for k, v in DATA.items()}
# объявленные диапазоны чисел ввода (границы: (нижняя, включена ли), (верхняя, включена ли))
RANGES = {
    "cost": ((0.0, False), (1e9, True)),       # сум за единицу товара
    "volume": ((0.0, False), (1e12, True)),    # тонн
    "margin": ((0.0, True), (1.0, False)),     # доля маржи в цене
}
MANUAL_SOURCE = "сведения специалиста (введены в рабочем месте MARKET COMMAND; подлинность не проверялась)"
REAL_NOTE = ("на несинтетических данных ядро freeze-core-1.0 определённого ответа не выдаёт: ось подлинности источника "
             "оно не оценивает, а определённый вердикт с неоценённой осью контракт запрещает; достаточный набор делает "
             "ответ достижимым в объявленной модели, а итогом остаётся отказ с указанием, что ответ определился бы")
PLAN_NOTE = ("условия — на данные, которых сейчас нет, а не вывод; сигнал показателя-заместителя — не свидетельство и "
             "не доказательство нарушения")


class _Refusal(Exception):
    def __init__(self, kind: str, reason: str):
        super().__init__(reason)
        self.kind, self.reason = kind, reason


# ---------- данные ----------

@lru_cache(maxsize=4)
def _default_observations() -> tuple[dict, str]:
    raw = (ROOT / OBSERVATIONS).read_bytes()
    return real_case.index_observations(json.loads(raw.decode("utf-8"))), hashlib.sha256(raw).hexdigest()


def _config() -> dict:
    return real_case.load_pairs(ROOT / PAIRS)


def pair_registry() -> dict[str, dict]:
    """Пары, для которых строится расследование: объявленные (real_pairs.json) и допустимые пары каталога F1.

    Пары каталога, которых нет в real_pairs.json, помечены declared = False: соответствие «вход → товар» для них
    объявлено командой экономистов (F8), а не до первого просмотра рядов."""
    out = {p["id"]: {"id": p["id"], "product": p["product"], "input": p["input"], "declared": True,
                     "origin": PAIRS} for p in _config()["pairs"]}
    try:
        from . import catalog
        extra = catalog.pairs()
    except Exception:   # каталог F1 не обязателен для F4: без него остаются объявленные пары
        extra = []
    for p in extra:
        if isinstance(p, dict) and isinstance(p.get("id"), str) and p["id"] not in out \
                and isinstance(p.get("output_name_ru"), str) and isinstance(p.get("input_name_ru"), str):
            out[p["id"]] = {"id": p["id"], "product": p["output_name_ru"], "input": p["input_name_ru"],
                            "declared": False, "origin": p.get("origin")}
    return out


def _month_index(text, field: str) -> int:
    if not isinstance(text, str):
        raise _Refusal("input", f"{field}: месяц задаётся строкой ГГГГ-ММ")
    m = MONTH_RE.fullmatch(text)
    if not m or not 1 <= int(m.group(2)) <= 12 or not 1990 <= int(m.group(1)) <= 2100:
        raise _Refusal("input", f"{field}: месяц задаётся как ГГГГ-ММ (месяц от 01 до 12), получено {text!r}")
    return int(m.group(1)) * 12 + int(m.group(2)) - 1


def _number(x, key: str, i: int) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise _Refusal("input", f"values.{key}[{i}]: ожидается конечное число")
    (lo, lo_in), (hi, hi_in) = RANGES[key]
    if x < lo or (x == lo and not lo_in) or x > hi or (x == hi and not hi_in):
        raise _Refusal("input", f"values.{key}[{i}]: число вне объявленного диапазона "
                                f"{'[' if lo_in else '('}{lo:g}; {hi:g}{']' if hi_in else ')'}")
    return float(x)


def _check_available(available) -> list[str]:
    if not isinstance(available, (list, tuple)):
        raise _Refusal("input", "available: ожидается список из cost, volume, margin")
    for x in available:
        if not isinstance(x, str) or x not in DATA:
            raise _Refusal("input", f"available: значение вне списка cost, volume, margin: {x!r}")
    if len(set(available)) != len(available):
        raise _Refusal("input", "available: значение повторяется")
    return sorted(available)


def _check_values(values, available: list[str]) -> dict[str, tuple[float, float]]:
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise _Refusal("input", "values: ожидается словарь {данные: [начало окна, конец окна]}")
    out = {}
    for key, pair in sorted(values.items()):
        if key not in DATA:
            raise _Refusal("input", f"values: данные вне списка cost, volume, margin: {key!r}")
        if key not in available:
            raise _Refusal("input", f"values.{key}: числа введены, но данные не отмечены как имеющиеся (available)")
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise _Refusal("input", f"values.{key}: ожидаются два числа — начало и конец окна")
        out[key] = (_number(pair[0], key, 0), _number(pair[1], key, 1))
    return out


def _observations(source) -> tuple[dict, dict]:
    """Индекс наблюдений и запись о файле для происхождения. source: None — передача W1 в репозитории;
    dict — передача того же формата (например, синтетика испытаний W2); str/Path — путь к такой передаче."""
    if source is None:
        index, sha = _default_observations()
        return index, {"path": OBSERVATIONS, "sha256": sha}
    try:
        if isinstance(source, dict):
            doc, where, sha = source, "передано вызовом (словарь)", sha256_obj(source)
        else:
            raw = Path(source).read_bytes()
            doc, where, sha = json.loads(raw.decode("utf-8")), Path(source).name, hashlib.sha256(raw).hexdigest()
        return real_case.index_observations(doc), {"path": where, "sha256": sha}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise _Refusal("observations", f"передача наблюдений не разобрана: {type(exc).__name__}: {exc}") from exc


# ---------- вход ядра ----------

def _seal(rec: dict) -> dict:
    rec["content_hash"] = content_hash(rec)
    return rec


def _manual_observation(case: dict, variable: str, period: str, value: float, unit: str, key: str, i: int,
                        entry_sha: str) -> dict:
    month = (case["period"]["start"][:7], case["period"]["end"][:7])[i]      # t0 — начало окна, t1 — конец
    first, last = real_case._bounds(month)
    obj = case["market_object"]
    return _seal({
        "type": "observation", "id": f"obs_{variable}_{period}", "variable": variable,
        "entity": {"product": obj["product"], "region": obj["regions"][0]},
        "value": value, "category": None, "unit": unit,
        "observed_period": {"start": first, "end": last},
        "source": {"name": MANUAL_SOURCE, "ref": f"ввод специалиста: values.{key}[{i}]", "license": None},
        "published_at": None, "retrieved_at": case["created_at"], "available_at": case["created_at"],
        "availability_basis": "retrieved_at", "declared_lag_days": None, "revision": 0, "supersedes": None,
        "method": "manual_entry", "raw_ref": {"sha256": "sha256:" + entry_sha, "locator": f"values.{key}[{i}]"},
        "uncertainty": None, "epistemic_status": "unverified", "synthetic": bool(case["synthetic"]),
    })


def _apply_entered(doc: dict, entered: dict, noise: float, entry_sha: str) -> None:
    """Сведения специалиста в записи входа: наблюдения t0/t1 и открытое измерение, стоимость получения — ноль."""
    case = doc["case"]
    unit_price = case["market_object"]["unit"]
    product = case["market_object"]["product"]
    texts = {
        "cost": f"Изменение издержек производства «{product}» по сведениям специалиста (введены вручную, подлинность "
                f"не проверялась), конец окна к началу, в процентах. Прямой показатель, не заместитель. Объявленная "
                f"полуширина шума {noise} п.п. — допущение.",
        "volume": f"Изменение объёма продаж «{product}» по сведениям специалиста (введены вручную, подлинность не "
                  f"проверялась), конец окна к началу, в процентах. Объявленная полуширина шума {noise} п.п. — допущение.",
        "margin": f"Изменение доли маржи в цене «{product}» по сведениям специалиста (введены вручную, подлинность не "
                  f"проверялась), конец окна к началу, разность долей. Погрешность сведений не объявлена: принята "
                  f"равной нулю — допущение.",
    }
    for key, (v0, v1) in entered.items():
        spec = DATA[key]
        var, mid = spec["variable"], spec["measurement"]
        unit = spec.get("unit", unit_price)
        doc["records"] = [r for r in doc["records"] if not (r["type"] == "observation" and r["variable"] == var)]
        doc["records"][:0] = [_manual_observation(case, var, "t0", v0, unit, key, 0, entry_sha),
                              _manual_observation(case, var, "t1", v1, unit, key, 1, entry_sha)]
        for r in doc["records"]:
            if r["type"] == "measurement" and r["id"] == mid:
                r.pop("indicator", None)
                r.pop("content_hash", None)
                r["description"] = texts[key]
                r["availability"] = "available_public"
                r["status"] = "candidate"
                r["legal_note"] = None
                r["cost"] = {"amount": 0, "unit": r["cost"]["unit"],
                             "basis": "сведения уже у специалиста: стоимость получения не учитывается"}
                r["resolution"] = dict(r["resolution"], noise_halfwidth=0.0 if key == "margin" else noise)
                _seal(r)
    doc["note"] += "; часть измерений — по сведениям специалиста: " + ", ".join(sorted(entered))


def _mark_synthetic(doc: dict, index: dict, pair: dict, t0: str, t1: str) -> None:
    """Сборщик W0 пишет synthetic = false; для передачи с синтетическими наблюдениями флаг берётся из источника."""
    flags = {"retail_price": {p: index[(pair["product"], m)]["synthetic"] for p, m in (("t0", t0), ("t1", t1))},
             "upstream_cost": {p: index[(pair["input"], m)]["synthetic"] for p, m in (("t0", t0), ("t1", t1))}}
    if not any(v for f in flags.values() for v in f.values()):
        return
    doc["case"]["synthetic"] = True
    for r in doc["records"]:
        if r["type"] == "observation" and r["variable"] in flags:
            r["synthetic"] = bool(flags[r["variable"]][r["id"].rsplit("_", 1)[1]])
            r.pop("content_hash", None)
            _seal(r)


# ---------- план «что может помочь» ----------

def _plan(run: engine._Run, out: dict, available: list[str], entered: dict) -> dict:
    msrs = {r["id"]: r for r in out["records"] if r["type"] == "measurement"}
    budget = out["case"]["budget"]["amount"] if out["case"].get("budget") else None
    spent = sum(msrs[m]["cost"]["amount"] for m in sorted(msrs) if msrs[m]["status"] == "executed")
    remaining = None if budget is None else budget - spent
    base = {"budget": budget, "spent": spent, "remaining": remaining,
            "unit": out["case"]["budget"]["unit"] if out["case"].get("budget") else None,
            "determinate_possible_on_this_data": bool(out["case"]["synthetic"]), "note": PLAN_NOTE,
            "real_data_note": None if out["case"]["synthetic"] else REAL_NOTE}
    alive = run._alive()
    if not alive:
        return dict(base, attainable=False, sets=[], reason="гипотез, согласованных с наблюдениями, не осталось")
    analysis = run._analysis(alive)
    if len(analysis.classes) <= 1:
        return dict(base, attainable=True, sets=[], reason="неисключённые гипотезы дают один ответ")
    sets = []
    for subset in analysis.minimal:
        items, missing_cost = [], 0
        for mid in subset:
            key = BY_MEASUREMENT.get(mid)
            kind = analysis.kind[mid]
            have = key in available and key not in entered
            cost = msrs[mid]["cost"]["amount"]
            if not have:
                missing_cost += cost
            items.append({"measurement": mid, "data": key, "kind": kind,
                          "obstacle": ("proxy" if kind == "proxy" else "noisy" if kind == "noisy"
                                       else msrs[mid]["availability"]),
                          "declared_cost": cost, "marked_available": have})
        conditions = [{"when": {m: o for m, o in cond}, "answer": answer}
                      for cond, answer in analysis.conditions if tuple(m for m, _ in cond) == subset]
        sets.append({"measurements": list(subset), "items": items, "cost_to_obtain": missing_cost,
                     "within_remaining_budget": None if remaining is None else missing_cost <= remaining,
                     "all_marked_available": all(i["marked_available"] for i in items),
                     "conditions": conditions})
    sets.sort(key=lambda s: (not s["all_marked_available"], s["cost_to_obtain"], s["measurements"]))
    return dict(base, attainable=bool(sets), m_star=list(analysis.m_star), sets=sets,
                reason=None if sets else "ни один набор открытых измерений не достаточен (вопрос неразрешим "
                                         "объявленными измерениями)")


def _summary(out: dict) -> dict:
    v = engine.verdict_of(out)
    msrs = [r for r in out["records"] if r["type"] == "measurement"]
    calcs = {r["id"]: r for r in out["records"] if r["type"] == "calculation"}
    executed = [m["id"] for m in msrs if m["status"] == "executed"]
    changes = {}
    for m in msrs:
        if m["status"] == "executed":
            cid = m["outcome"]["calculation_id"]
            change = calcs[calcs[cid]["inputs"][0]]
            changes[m["id"]] = {"calculation_id": change["id"], "value": change["output"]["value"],
                                "unit": change["output"]["unit"], "labels": m["outcome"]["labels"],
                                "proxy": m.get("indicator") == "proxy"}
    wws = v.get("what_would_suffice") or {}
    return {"status": v["status"], "stop_condition": out["stop_condition"], "answer": v["answer"],
            "executed": executed, "changes": changes,
            "signals": {m: c["labels"] for m, c in changes.items() if c["proxy"]},
            "alive_hypotheses": sum(1 for r in out["records"] if r["type"] == "hypothesis" and r["state"] != "eliminated"),
            "measurement_ids": list(wws.get("measurement_ids") or v.get("measurements_that_would_identify") or []),
            "data_basis": v["data_basis"]}


# ---------- введённые числа при отказе (W7-D10) ----------

DATA_LABELS = {"cost": "издержки производства", "volume": "объём продаж", "margin": "доля маржи в цене"}
ENTERED_NOTE = "ядро на этом наборе ответа не даёт: "


def _entered_changes(core: engine._Run, doc: dict, entered: dict, short: str) -> list[dict]:
    """Введённые специалистом числа и их изменения (конец окна к началу) для случая, когда ядро отказало.

    Изменение и исход считают те же функции реестра, что и ядро (`calc.compute` и `outcome_set_sign` с объявленными
    допусками измерения); статус, вердикт и план остаются только из ядра — здесь они не выводятся."""
    msrs = {r["id"]: r for r in doc["records"] if r["type"] == "measurement"}
    unit_price = doc["case"]["market_object"]["unit"]
    out = []
    for key in sorted(entered):
        v0, v1 = entered[key]
        spec = DATA[key]
        m = msrs[spec["measurement"]]
        unit_in = spec.get("unit", unit_price)
        item = {"data": key, "label_ru": DATA_LABELS[key], "measurement": spec["measurement"], "start_value": v0,
                "end_value": v1, "unit": unit_in, "change": None, "outcome": None,
                "dead_zone": m["resolution"]["dead_zone"], "note": ENTERED_NOTE + short}
        try:
            fn, change_unit = core._change_function(m, unit_in)
            change = calc.compute(fn, calc.VERSION, [v1, v0], {})
            mask = calc.compute("outcome_set_sign", calc.VERSION, [change],
                                {"dead_zone": m["resolution"]["dead_zone"], "noise_halfwidth": m["resolution"]["noise_halfwidth"]})
            item["change"] = {"function": fn, "value": change, "unit": change_unit}
            item["outcome"] = signatures.ordered(calc.decode_sign_mask(mask))
        except (calc.CalcError, ArithmeticError, engine.CoreError) as exc:
            item["change_error"] = f"{type(exc).__name__}: {exc}"
        out.append(item)
    return out


# ---------- наблюдённые цены при отказе (W7-D22) ----------

OBSERVED = (("price", "retail_price", "msr_retail_price", "цена товара"),
            ("input_price", "upstream_cost", "msr_upstream_cost", "цена входа (заместитель издержек)"))


def _observed_snapshot(doc: dict) -> dict:
    """Наблюдения цены товара и цены входа и их измерения до подстановки введённых специалистом чисел."""
    obs = {(r["variable"], r["id"].rsplit("_", 1)[-1]): copy.deepcopy(r) for r in doc["records"]
           if r["type"] == "observation" and r["variable"] in {v for _, v, _, _ in OBSERVED}}
    msrs = {r["id"]: copy.deepcopy(r) for r in doc["records"] if r["type"] == "measurement"}
    return {"obs": obs, "msrs": msrs, "unit": doc["case"]["market_object"]["unit"]}


def _observed_changes(core, snap: dict, short: str) -> list[dict]:
    """Цена товара и цена входа за окно по наблюдениям снимка: значения, изменение, исход (те же функции реестра)."""
    out = []
    for key, var, mid, label in OBSERVED:
        o0, o1, m = snap["obs"].get((var, "t0")), snap["obs"].get((var, "t1")), snap["msrs"].get(mid)
        if o0 is None or o1 is None or m is None:
            continue
        item = {"data": key, "label_ru": label, "measurement": mid, "proxy": bool(m.get("proxy") or m.get("indicator")),
                "start_value": o0["value"], "end_value": o1["value"], "unit": o0.get("unit") or snap["unit"],
                "start_observation": o0["id"], "end_observation": o1["id"],
                "start_period": o0["observed_period"], "end_period": o1["observed_period"],
                "source": o0.get("source"), "change": None, "outcome": None,
                "dead_zone": m["resolution"]["dead_zone"], "note": "наблюдение снимка данных; " + ENTERED_NOTE + short}
        try:
            fn, change_unit = core._change_function(m, item["unit"])
            change = calc.compute(fn, calc.VERSION, [o1["value"], o0["value"]], {})
            mask = calc.compute("outcome_set_sign", calc.VERSION, [change],
                                {"dead_zone": m["resolution"]["dead_zone"], "noise_halfwidth": m["resolution"]["noise_halfwidth"]})
            item["change"] = {"function": fn, "value": change, "unit": change_unit}
            item["outcome"] = signatures.ordered(calc.decode_sign_mask(mask))
        except (calc.CalcError, ArithmeticError, engine.CoreError) as exc:
            item["change_error"] = f"{type(exc).__name__}: {exc}"
        out.append(item)
    return out


# ---------- функция специалиста ----------

def run(pair_id, start, end, available, *, values: dict | None = None, observations=None,
        created_at: str = CREATED_AT) -> dict:
    """Расследование по паре и окну. Возвращает словарь; ошибка ввода — status = "refused" с refusal_reason."""
    params = {"pair_id": pair_id, "start": start, "end": end, "available": available, "values": values,
              "created_at": created_at, "observations": "W1" if observations is None else "передано вызовом"}
    result = {"function": FUNCTION, "mvp_version": VERSION, "core_tag": CORE_TAG, "core_version": CORE_VERSION,
              "status": "refused", "refusal_kind": None, "refusal_reason": None, "pair": None, "window": None,
              "available": None, "entered": [], "entered_changes": [], "entered_note": None, "observed_changes": [], "verdict": None, "summary": None, "plan": None,
              "core_input_sha256": None, "core_output_sha256": None, "output": None,
              "limits": [PLAN_NOTE, REAL_NOTE]}
    obs_meta = None
    try:
        registry = pair_registry()
        if not isinstance(pair_id, str) or pair_id not in registry:
            raise _Refusal("input", f"pair_id: пары нет в каталоге: {pair_id!r}")
        pair = registry[pair_id]
        i0, i1 = _month_index(start, "start"), _month_index(end, "end")
        if i0 >= i1:
            raise _Refusal("input", "окно: начало должно быть раньше конца")
        months = i1 - i0
        if months > MAX_WINDOW_MONTHS:
            raise _Refusal("input", f"окно длиннее {MAX_WINDOW_MONTHS} месяцев")
        avail = _check_available(available)
        entered = _check_values(values, avail)
        if not isinstance(created_at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", created_at):
            raise _Refusal("input", "created_at: ожидается ГГГГ-ММ-ДДТЧЧ:ММ:ССZ")
        config = _config()
        result.update(pair=pair, available=avail, entered=sorted(entered),
                      window={"start": start, "end": end, "months": months,
                              "declared_rule": months == int(config["window_months"]),
                              "rule": config["window_rule"]})
        index, obs_meta = _observations(observations)
        missing = [f"«{name}» за {m}" for name in (pair["product"], pair["input"]) for m in (start, end)
                   if (name, m) not in index]
        if missing:
            raise _Refusal("window_incomplete", "окно неполное: нет наблюдений " + ", ".join(missing))
        cfg = dict(copy.deepcopy(config), window_months=months)
        try:
            doc = real_case.build_case(index, {"id": pair_id, "product": pair["product"], "input": pair["input"]},
                                       end, created_at, cfg)
        except ValueError as exc:
            raise _Refusal("input", f"вход ядра не собран: {exc}") from exc
        if doc is None:   # наличие четырёх цен проверено выше; сюда попасть нельзя, но молчать не будем
            raise _Refusal("window_incomplete", "окно неполное")
        _mark_synthetic(doc, index, pair, start, end)
        snapshot = _observed_snapshot(doc)
        if entered:
            _apply_entered(doc, entered, float(config["noise_halfwidth_percent"]),
                           sha256_obj({k: list(v) for k, v in entered.items()}))
        result["core_input_sha256"] = hashlib.sha256(dump(doc).encode("utf-8")).hexdigest()
        try:
            core = engine._Run(doc, None, True)
            out = core.run()
            issues = validate(out)        # та же самопроверка, что в engine.run_case
            if issues:
                raise engine.SelfCheckError("выход не проходит валидатор контрактов: "
                                            + "; ".join(str(i) for i in issues[:8]))
        except engine.NotExpressibleError as exc:
            reason = ("все неисключённые гипотезы дают один ответ, но определённый вердикт по несинтетическим данным "
                      "контракт не допускает (ось подлинности источника ядро не оценивает): вердикт не выдаётся; "
                      f"сообщение ядра: {exc}")
            result["entered_changes"] = _entered_changes(
                core, doc, entered, "определённый вердикт по несинтетическим данным не выдаётся (причина — в refusal_reason)")
            result["observed_changes"] = _observed_changes(
                core, snapshot, "определённый вердикт по несинтетическим данным не выдаётся (причина — в refusal_reason)")
            result["entered_note"] = ENTERED_NOTE + reason
            raise _Refusal("not_expressible", reason) from exc
        except engine.CoreError as exc:
            reason = f"ядро отказало: {exc}"
            result["observed_changes"] = _observed_changes(core, snapshot, "ядро отказало (причина — в refusal_reason)")
            if entered:
                result["entered_changes"] = _entered_changes(core, doc, entered, "ядро отказало (причина — в refusal_reason)")
                result["entered_note"] = ENTERED_NOTE + reason
            raise _Refusal(f"core_{exc.kind}", reason) from exc
        result.update(status="ok", verdict=engine.verdict_of(out), summary=_summary(out),
                      plan=_plan(core, out, avail, entered), output=out,
                      core_output_sha256=hashlib.sha256(dump(out).encode("utf-8")).hexdigest())
    except _Refusal as r:
        result.update(refusal_kind=r.kind, refusal_reason=r.reason)
    prov = provenance({"pairs": PAIRS}, _jsonable(params))
    prov["inputs"]["observations"] = obs_meta or {
        "path": OBSERVATIONS if observations is None else "передано вызовом", "sha256": None, "read": False,
        "note": ("передача наблюдений не разобрана: хеш не вычислен (причина — в refusal_reason)"
                 if result["refusal_kind"] == "observations" else "не читался: отказ раньше, чем функция открыла наблюдения")}
    result["provenance"] = prov
    return result


def _jsonable(x):
    """Параметры вызова для записи происхождения: только JSON-значения, остальное — строкой с типом."""
    try:
        json.dumps(x, allow_nan=False)
        return x
    except (TypeError, ValueError):
        if isinstance(x, dict):
            return {str(k): _jsonable(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [_jsonable(v) for v in x]
        return f"<{type(x).__name__}>"


def windows(pair_id: str, months: int = 12, observations=None) -> list[str]:
    """Последние месяцы полных окон пары заданной длины (по возрастанию): для белого списка формы."""
    registry = pair_registry()
    if pair_id not in registry or isinstance(months, bool) or not isinstance(months, int) \
            or not 1 <= months <= MAX_WINDOW_MONTHS:
        return []
    index, _ = _observations(observations)
    pair = registry[pair_id]
    have = sorted({m for _, m in index})
    return [t1 for t1 in have if all((name, m) in index for name in (pair["product"], pair["input"])
                                     for m in (t1, real_case._shift(t1, months)))]
