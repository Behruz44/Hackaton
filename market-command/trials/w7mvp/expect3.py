"""W7, T-W7-3, шаг 1: ожидания для F4 (расследование) и страницы рабочего места. Пишутся ДО вызова проверяемых функций.

Не импортирует mc_mvp и пакеты mc_*. Результат — evidence/w7/mvp/expectations3/*.json и манифест с sha256.

ОБЪЯВЛЕННОЕ ПРАВИЛО ИСХОДА (записано здесь до вызова; источник — документация ядра mc_contracts/CALC.md, mc_model/declared.py,
mc_model/real_pairs.json, docstring mc_mvp/investigate.py):
  изменение цены товара и цены входа за окно  x = (v1 - v0) / v0 * 100  (процент; v0 — месяц начала, v1 — месяц конца окна),
  по значениям сырого файла (нуль в файле = «цены нет»);
  порог (dead_zone) d = 1.0 п.п., полуширина шума e = 1.0 п.п. (real_pairs.json, объявлены до прогона);
  исход — множество: down, если x - e < -d;  flat, если x - e <= d и x + e >= -d;  up, если x + e > d.
  При d = e = 1 это: x > 2 -> {up};  0 < x <= 2 -> {flat, up};  x = 0 -> {flat};  -2 <= x < 0 -> {down, flat};  x < -2 -> {down}.
  Арифметика точная (Fraction по десятичной записи значения); число в ответе = float(Fraction).
  Введённые специалистом числа (values): объём и издержки — тот же процент, d = 1.0, e = 1.0;
  доля маржи — разность долей x = v1 - v0, d = 0.005, e = 0 (объявлена погрешность ноль): down, если x < -d; flat, если |x| <= d; up, если x > d.
Окно: start..end, длина в месяцах = разность индексов месяцев; допускается 1..60; окно полное, если у товара и входа есть цена в start и end.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from fractions import Fraction
from pathlib import Path


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
EXP3 = L.EVID / "expectations3"
RULES_VERSION = "w7-expect-3"
DECLARED = "mc_model/real_pairs.json"
ECON_PAIRS = "mc_mvp/econ/pairs.json"
D_PCT, E_PCT = Fraction(1), Fraction(1)
D_SHARE, E_SHARE = Fraction("0.005"), Fraction(0)
COST = {"msr_retail_price": 0, "msr_upstream_cost": 2, "msr_sales_volume": 5, "msr_margin_share": 8}
DATA_MSR = {"cost": "msr_upstream_cost", "volume": "msr_sales_volume", "margin": "msr_margin_share"}
BUDGET = Fraction(7)
LENGTHS = (3, 6, 12, 24)


def rj(p):
    return json.loads((L.REPO / p).read_text(encoding="utf-8"))


def mask_labels(x: Fraction, d: Fraction, e: Fraction):
    out = []
    if x - e < -d:
        out.append("down")
    if x - e <= d and x + e >= -d:
        out.append("flat")
    if x + e > d:
        out.append("up")
    return out


def pct(v1, v0):
    return (v1 - v0) / v0 * 100


def mi(m: str) -> int:
    return int(m[:4]) * 12 + int(m[5:]) - 1


def shift(m: str, back: int) -> str:
    k = mi(m) - back
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def pairs_all():
    dec = rj(DECLARED)["pairs"]
    econ = rj(ECON_PAIRS)["pairs"]
    return [dict(id=p["id"], product=p["product"], input=p["input"], declared=True) for p in dec] + \
           [dict(id=p["id"], product=p["product"], input=p["input"], declared=False) for p in econ]


def complete_ends(data, pr, L_):
    """Концы полных окон длины L_ у пары: цена товара и входа есть в обоих концах."""
    ps, ins = data[pr["product"]]["vals"], data[pr["input"]]["vals"]
    out = []
    for m in sorted(ps):
        s = shift(m, L_)
        if all(d.get(k) is not None for d in (ps, ins) for k in (m, s)):
            out.append(m)
    return out


def expected_window(data, pr, start, end):
    ps, ins = data[pr["product"]]["vals"], data[pr["input"]]["vals"]
    x_p, x_i = pct(ps[end], ps[start]), pct(ins[end], ins[start])
    return {"price": {"v0": str(ps[start]), "v1": str(ps[end]), "pct": x_p, "labels": mask_labels(x_p, D_PCT, E_PCT)},
            "input": {"v0": str(ins[start]), "v1": str(ins[end]), "pct": x_i, "labels": mask_labels(x_i, D_PCT, E_PCT)}}


def jnum(f: Fraction):
    return {"fraction": f"{f.numerator}/{f.denominator}", "float": float(f)}


def ser_window(e):
    return {k: {"v0": v["v0"], "v1": v["v1"], "pct": jnum(v["pct"]), "labels": v["labels"]} for k, v in e.items()}


def boundary_dist(x: Fraction):
    return min(abs(x - t) for t in (Fraction(0), Fraction(2), Fraction(-2)))


def build():
    meta, data, order = L.load_raw()
    pairs = pairs_all()
    windows, seen = [], set()

    def add(pr, Lm, end, why):
        start = shift(end, Lm)
        key = (pr["id"], start, end)
        if key in seen:
            return
        seen.add(key)
        e = expected_window(data, pr, start, end)
        windows.append({"pair_id": pr["id"], "declared": pr["declared"], "start": start, "end": end, "months": Lm, "why": why,
                        "expected": ser_window(e), "product": pr["product"], "input": pr["input"]})

    # 1. сетка: все пары x 4 длины; у объявленных две конца (позиции 1/4 и 3/4 списка полных окон), у экономиста один (середина)
    cand = {}
    for pr in pairs:
        for Lm in LENGTHS:
            ends = complete_ends(data, pr, Lm)
            cand[(pr["id"], Lm)] = ends
            if not ends:
                continue
            pos = [len(ends) // 4, (3 * len(ends)) // 4] if pr["declared"] else [len(ends) // 2]
            for p in pos:
                add(pr, Lm, ends[min(p, len(ends) - 1)], "grid")
    # 2. у порогов: по 3 окна с наименьшим расстоянием изменения (цены товара или входа) до 0, +2, -2
    allw = []
    for pr in pairs:
        for Lm in LENGTHS:
            for end in cand[(pr["id"], Lm)]:
                e = expected_window(data, pr, shift(end, Lm), end)
                for k in ("price", "input"):
                    allw.append((pr, Lm, end, k, e[k]["pct"]))
    for t in (Fraction(0), Fraction(2), Fraction(-2)):
        best = sorted(allw, key=lambda r: (abs(r[4] - t), r[0]["id"], r[1], r[2], r[3]))[:3]
        for pr, Lm, end, k, x in best:
            add(pr, Lm, end, f"threshold:{k}:{t}")
    # 3. редкие исходы: по одному окну с исходом {up}, {down}, {flat,up}, {down,flat}, {flat}, если такие есть
    for want in (["up"], ["down"], ["flat", "up"], ["down", "flat"], ["flat"]):
        for pr, Lm, end, k, x in allw:
            if mask_labels(x, D_PCT, E_PCT) == want:
                add(pr, Lm, end, f"outcome:{'+'.join(want)}")
                break
    # 4. окно в 5 лет (граница 60)
    pr0 = pairs[0]
    e60 = [m for m in complete_ends(data, pr0, 60)]
    if e60:
        add(pr0, 60, e60[-1], "max_window_60")

    # ---- с введёнными числами (values)
    base = next(w for w in windows if w["pair_id"] == "bread_flour1" and w["months"] == 12)
    entered_cases = []

    def ent(name, pair_id, start, end, available, values):
        exp = {}
        for k, (v0, v1) in values.items():
            a, b = Fraction(str(v0)), Fraction(str(v1))
            if k == "margin":
                x, d, e = b - a, D_SHARE, E_SHARE
            else:
                x, d, e = pct(b, a), D_PCT, E_PCT
            exp[k] = {"measurement": DATA_MSR[k], "x": jnum(x), "labels": mask_labels(x, d, e)}
        entered_cases.append({"name": name, "pair_id": pair_id, "start": start, "end": end, "available": available,
                              "values": values, "expected": exp})
    s, e_ = base["start"], base["end"]
    ent("cost_up3", "bread_flour1", s, e_, ["cost"], {"cost": [100.0, 103.0]})
    ent("cost_flat_up", "bread_flour1", s, e_, ["cost"], {"cost": [100.0, 101.0]})
    ent("cost_zero", "bread_flour1", s, e_, ["cost"], {"cost": [100.0, 100.0]})
    ent("cost_minus2", "bread_flour1", s, e_, ["cost"], {"cost": [100.0, 98.0]})
    ent("volume_down", "bread_flour1", s, e_, ["volume"], {"volume": [1200.0, 1100.0]})
    ent("volume_up_edge", "bread_flour1", s, e_, ["volume"], {"volume": [1000.0, 1020.0]})
    ent("margin_up", "bread_flour1", s, e_, ["margin"], {"margin": [0.2, 0.3]})
    ent("margin_boundary_flat", "bread_flour1", s, e_, ["margin"], {"margin": [0.2, 0.205]})
    ent("margin_just_up", "bread_flour1", s, e_, ["margin"], {"margin": [0.2, 0.2051]})
    ent("margin_down", "bread_flour1", s, e_, ["margin"], {"margin": [0.3, 0.2]})
    ent("volume_margin", "bread_flour1", s, e_, ["volume", "margin"], {"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]})
    ent("all_three", "bread_flour1", s, e_, ["cost", "volume", "margin"],
        {"cost": [100.0, 110.0], "volume": [1200.0, 1100.0], "margin": [0.2, 0.2]})

    # ---- отметки без чисел: «могу получить» (вход ядра не меняется, план учитывает отметку)
    marks = [{"name": f"mark_{'_'.join(a) or 'none'}", "available": a} for a in ([], ["volume"], ["margin"], ["volume", "margin"], ["cost", "volume", "margin"])]

    # ---- отказы
    ps = data["Мука пшеничная первого сорта"]["vals"]
    gaps = {}
    for pr in pairs:
        for nm in (pr["product"], pr["input"]):
            for m in sorted(data[nm]["vals"]):
                if data[nm]["vals"][m] is None:
                    gaps.setdefault(pr["id"], []).append((nm, m))
    gap_case = None
    for pid, lst in gaps.items():
        pr = next(p for p in pairs if p["id"] == pid)
        nm, m = lst[0]
        if mi(m) - 12 >= mi("2021-01"):
            gap_case = (pid, nm, m)
            break
    refusals = [
        {"name": "unknown_pair", "args": ["no_such_pair", "2021-10", "2022-10", []], "kind": "input"},
        {"name": "pair_not_string", "args": [None, "2021-10", "2022-10", []], "kind": "input"},
        {"name": "start_equals_end", "args": ["bread_flour1", "2022-10", "2022-10", []], "kind": "input"},
        {"name": "start_after_end", "args": ["bread_flour1", "2022-10", "2021-10", []], "kind": "input"},
        {"name": "over_60_months", "args": ["bread_flour1", "2021-01", "2026-10", []], "kind": "input", "note": "формально 69 месяцев: больше 60"},
        {"name": "bad_month_13", "args": ["bread_flour1", "2021-13", "2022-10", []], "kind": "input"},
        {"name": "bad_month_format", "args": ["bread_flour1", "21-10", "2022-10", []], "kind": "input"},
        {"name": "month_number", "args": ["bread_flour1", 202110, "2022-10", []], "kind": "input"},
        {"name": "available_unknown", "args": ["bread_flour1", "2021-10", "2022-10", ["price"]], "kind": "input"},
        {"name": "available_duplicate", "args": ["bread_flour1", "2021-10", "2022-10", ["volume", "volume"]], "kind": "input"},
        {"name": "available_not_list", "args": ["bread_flour1", "2021-10", "2022-10", "volume"], "kind": "input"},
        {"name": "available_none", "args": ["bread_flour1", "2021-10", "2022-10", None], "kind": "input"},
        {"name": "number_without_mark", "args": ["bread_flour1", "2021-10", "2022-10", []], "values": {"volume": [1200.0, 1100.0]}, "kind": "input"},
        {"name": "number_other_mark", "args": ["bread_flour1", "2021-10", "2022-10", ["margin"]], "values": {"volume": [1200.0, 1100.0]}, "kind": "input"},
        {"name": "one_number_of_two", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": {"volume": [1200.0]}, "kind": "input"},
        {"name": "three_numbers", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": {"volume": [1.0, 2.0, 3.0]}, "kind": "input"},
        {"name": "number_null", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": {"volume": [1200.0, None]}, "kind": "input"},
        {"name": "number_string", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": {"volume": ["1200", "1100"]}, "kind": "input"},
        {"name": "number_bool", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": {"volume": [True, 5.0]}, "kind": "input"},
        {"name": "volume_zero", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": {"volume": [0.0, 5.0]}, "kind": "input", "note": "диапазон объёма (0; 1e12]"},
        {"name": "volume_negative", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": {"volume": [-1.0, 5.0]}, "kind": "input"},
        {"name": "margin_one", "args": ["bread_flour1", "2021-10", "2022-10", ["margin"]], "values": {"margin": [0.2, 1.0]}, "kind": "input", "note": "диапазон доли [0; 1)"},
        {"name": "margin_above_one", "args": ["bread_flour1", "2021-10", "2022-10", ["margin"]], "values": {"margin": [0.2, 1.5]}, "kind": "input"},
        {"name": "cost_huge", "args": ["bread_flour1", "2021-10", "2022-10", ["cost"]], "values": {"cost": [1.0, 2e9]}, "kind": "input"},
        {"name": "values_unknown_key", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": {"price": [1.0, 2.0]}, "kind": "input"},
        {"name": "values_not_dict", "args": ["bread_flour1", "2021-10", "2022-10", ["volume"]], "values": [1.0, 2.0], "kind": "input"},
        {"name": "window_before_data", "args": ["bread_flour1", "2010-01", "2011-01", []], "kind": "window_incomplete"},
        {"name": "window_after_data", "args": ["bread_flour1", "2030-01", "2031-01", []], "kind": "window_incomplete"},
        {"name": "window_start_before_data", "args": ["bread_flour1", "2020-06", "2021-06", []], "kind": "window_incomplete"},
        {"name": "window_end_after_data", "args": ["bread_flour1", "2025-12", "2026-12", []], "kind": "window_incomplete"},
    ]
    refusals += [
        {"name": "start_month_without_input_price", "args": ["flour1_wheat", "2021-05", "2022-05", []], "kind": "window_incomplete",
         "note": "в сыром файле у «Пшеница» в 2021-05 нуль (цены нет)"},
        {"name": "short_window_start_in_gap", "args": ["poultry_feed", "2021-03", "2021-06", []], "kind": "window_incomplete",
         "note": "в сыром файле у «Комбикорм» в 2021-03 нуль (цены нет)"},
    ]
    if gap_case:
        pid, nm, m = gap_case
        pr = next(p for p in pairs if p["id"] == pid)
        refusals.append({"name": "end_month_without_price", "args": [pid, shift(m, 12), m, []], "kind": "window_incomplete",
                         "note": f"в сыром файле у ряда «{nm}» в {m} нуль (цены нет)"})
    # --- страница: 5 окон (пара, длина, конец) — разные пары и длины
    page = []
    picks = [("bread_flour1", 12), ("flour_high_wheat", 6), ("poultry_feed", 3), ("milk_feed", 24), ("feed_corn", 12)]
    for pid, Lm in picks:
        pr = next((p for p in pairs if p["id"] == pid), None)
        if pr is None:
            continue
        ends = complete_ends(data, pr, Lm)
        if ends:
            end = ends[(2 * len(ends)) // 3]
            e = expected_window(data, pr, shift(end, Lm), end)
            page.append({"pair_id": pid, "len": Lm, "end": end, "start": shift(end, Lm), "expected": ser_window(e),
                         "decimals_note": "число на странице = float(мой пересчёт), допуск половина последнего показанного знака"})
    doc = {
        "rules_version": RULES_VERSION, "rule_text": __doc__.strip(),
        "windows": windows, "entered": entered_cases, "marks": marks, "refusals": refusals, "page": page,
        "pair_checks": {"observations_in_core_output": "значения retail_price и upstream_cost t0/t1 в записях выхода ядра = сырой файл; период = календарный месяц",
                        "window": "window.months = индекс(end) - индекс(start); declared_rule = (months == 12)",
                        "plan_arithmetic": "cost_to_obtain набора = сумма объявленных стоимостей неотмеченных элементов (2, 5, 8); within_remaining_budget = cost_to_obtain <= 7 - потрачено; потрачено = сумма стоимостей выполненных (0 + 2 для двух открытых, введённые числа стоимость 0)"},
        "n_windows": len(windows), "n_pairs": len({w["pair_id"] for w in windows}),
        "months_by_length": {str(l): sum(1 for w in windows if w["months"] == l) for l in sorted({w["months"] for w in windows})},
    }
    return doc


def main():
    EXP3.mkdir(parents=True, exist_ok=True)
    doc = build()
    p = EXP3 / "f4.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = {"rules_version": RULES_VERSION, "raw_sha256": L.sha256_file(L.RAW), "files": {"f4.json": L.sha256_file(p)},
           "mc_modules_loaded": sorted(m for m in sys.modules if m.startswith("mc_"))}
    (EXP3 / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("окон:", doc["n_windows"], "пар:", doc["n_pairs"], "по длинам:", doc["months_by_length"], "введённых:", len(doc["entered"]),
          "отказов:", len(doc["refusals"]), "страница:", len(doc["page"]))
    print("mc_* загружено:", man["mc_modules_loaded"])
    print(json.dumps(man["files"], indent=1))


if __name__ == "__main__":
    main()
