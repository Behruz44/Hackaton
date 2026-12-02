"""Следствия объявленных гипотез (declared.HYPOTHESES) для четырёх объявленных измерений.

    python -m mc_core.signatures --freeze [--jobs N]      # пересоздать mc_core/signature_table.json
    python -m mc_core.signatures --evidence <файл.json>   # таблица и трасса вывода
    python -m mc_core.signatures --check [--grid N]       # пересчитать и сравнить с зафиксированной таблицей

Что выводится. Для клетки (семейство, гипотеза, переменная) — множество исходов знакового измерения
(down, flat, up), которые возможны при нулевом шуме хотя бы в одной точке объявленной области:
параметры из declared.RANGES, шоки гипотезы из declared.SHOCK_RANGES, остальные шоки равны нулю,
порог dead_zone из declared.MEASUREMENTS. Множество гипотезы — объединение по объявленным семействам.
У нулевой гипотезы (шоков нет) осей шоков нет: сетка идёт только по параметрам семейства.

Область модели. Точка входит в модель, только если declared.valid() истинна (равновесие существует в
обоих периодах). Узлы сетки вне области пропускаются и не исправляются; число пропущенных узлов по
каждой паре (семейство, гипотеза) записывается в таблицу и в трассу. Если у пары нет ни одного
допустимого узла, её клетки пусты и пара названа в поле no_valid_points — это находка, а не ошибка счёта.

Как выводится (метод один для всех клеток):

1. Сетка. По каждой оси (четыре параметра семейства и шоки гипотезы) берётся grid_n равноотстоящих
   точек, концы области включены. В каждом допустимом узле мир считается функцией declared.observables.
2. Уточнение крайних значений. От узлов с наименьшим и наибольшим изменением запускается
   детерминированный поиск внутри области: шаги по одной координате и по парам координат (чтобы идти
   вдоль наклонной границы области), шаг от шага сетки с делением пополам; шаг, выводящий из области,
   укорачивается, а не исправляется.
3. Крайние значения изменения пересчитываются функцией реестра (pct_change или difference).
4. Допустимая область связна: уменьшение величины любого шока не выводит точку из области, поэтому
   из любой допустимой точки есть путь к точке с наименьшими шоками, а множество таких точек выпукло.
   Функции модели на области непрерывны, поэтому изменение принимает все значения между наименьшим и
   наибольшим. Множество исходов клетки — все исходы, с которыми пересекается отрезок [min − g, max + g],
   где g = guard_fraction * dead_zone. Расширение на g считается функцией реестра outcome_set_sign с
   noise_halfwidth = g: исход у порога включается, даже если ни один узел сетки его не дал.
   При сомнении исход включается.

Чего метод не доказывает. Сетка и локальный поиск не гарантируют нахождение глобального экстремума
произвольной функции; связность допустимой области обоснована рассуждением, а не проверена счётом.
Таблица выведена для объявленных формул; при любой правке mc_model/declared.py отпечаток модели не
совпадёт и загрузка зафиксированной таблицы завершится ошибкой.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from mc_contracts import calc
from mc_contracts.hashing import canonical, sha256_hex
from mc_model import MODEL_VERSION, declared

LABELS = ("down", "flat", "up")
# версия объявленной модели: с 0.2.0 она записана в declared.VERSION; у модели 0.1.0 этого поля не было
DECLARED_VERSION = getattr(declared, "VERSION", MODEL_VERSION)
GRID_N = 9
GUARD_FRACTION = 0.05
POLISH_ROUNDS = 60
POLISH_MIN_GAIN = 1e-9      # улучшение меньше этой доли от max(1, |значение|) считается шумом округления
POLISH_BACKOFF = 6          # сколько раз укоротить вдвое шаг, который вывел точку из области модели
FROZEN_PATH = Path(__file__).with_name("signature_table.json")
VARIABLES = tuple(m["variable"] for m in declared.MEASUREMENTS)


class SignatureError(RuntimeError):
    """Таблица следствий отсутствует, повреждена или выведена для другой объявленной модели."""


def model_fingerprint() -> str:
    """Отпечаток всего, от чего зависит таблица: текст declared.py (формулы), области, шоки, гипотезы, пороги, версия реестра.

    Текст модуля входит целиком: любая правка объявленной модели, включая формулы без смены версии,
    требует пересоздать таблицу. Переводы строк приводятся к одному виду.
    """
    source = Path(declared.__file__).read_bytes().replace(b"\r\n", b"\n")
    body = {
        "declared_source_sha256": sha256_hex(source),
        "model_version": DECLARED_VERSION,
        "families": list(declared.FAMILIES),
        "hypotheses": {h: list(s) for h, s in declared.HYPOTHESES.items()},
        "ranges": {f: {k: list(v) for k, v in r.items()} for f, r in declared.RANGES.items()},
        "shock_ranges": {k: list(v) for k, v in declared.SHOCK_RANGES.items()},
        "measurements": [{k: m[k] for k in ("id", "variable", "change", "dead_zone")} for m in declared.MEASUREMENTS],
        "calc_registry": calc.VERSION,
    }
    return "sha256:" + sha256_hex(canonical(body))


def ordered(labels) -> list[str]:
    """Исходы в каноническом порядке down, flat, up."""
    return [x for x in LABELS if x in labels]


def registry_change(spec: dict, v0: float, v1: float) -> float:
    """Изменение между t0 и t1 функцией реестра из поля change объявленного измерения."""
    return calc.compute(spec["change"], calc.VERSION, [v1, v0], {})


def registry_outcomes(x: float, dead_zone: float, noise_halfwidth: float) -> list[str]:
    """Множество исходов функцией реестра outcome_set_sign."""
    mask = calc.compute("outcome_set_sign", calc.VERSION, [x],
                        {"dead_zone": dead_zone, "noise_halfwidth": noise_halfwidth})
    return ordered(calc.decode_sign_mask(mask))


def guard(spec: dict, guard_fraction: float) -> float:
    """Ширина осторожного расширения в единицах изменения: guard_fraction * dead_zone, точная арифметика."""
    return float(Fraction(str(guard_fraction)) * Fraction(str(spec["dead_zone"])))


def _axis(lo: float, hi: float, n: int) -> list[float]:
    if n < 2:
        raise ValueError("на оси сетки нужно не меньше двух точек")
    return [lo] + [lo + (hi - lo) * i / (n - 1) for i in range(1, n - 1)] + [hi]


def _float_change(spec: dict, v0: float, v1: float) -> float:
    """Изменение в арифметике с плавающей точкой — только для поиска крайних точек, в отчёт не идёт."""
    return (v1 - v0) / v0 * 100.0 if spec["change"] == "pct_change" else v1 - v0


def _label0(x: float, d: float) -> str:
    return "down" if x < -d else "up" if x > d else "flat"


def _near_thresholds(x_min: float, x_max: float, d: float, g: float) -> list[str]:
    """Какие крайние значения лежат не дальше g от порога: здесь расширение на g может менять множество."""
    q = lambda v: Fraction(str(v))
    out = []
    for name, x in (("min", x_min), ("max", x_max)):
        for sign, threshold in (("-", -q(d)), ("+", q(d))):
            if abs(q(x) - threshold) <= q(g):
                out.append(f"{name} у порога {sign}dead_zone")
    return out


def _in_model(family: str, p0: dict, shocks: dict) -> bool:
    """Входит ли точка в объявленную модель. У модели без функции valid() областью считается весь прямоугольник."""
    check = getattr(declared, "valid", None)
    return True if check is None else bool(check(family, p0, shocks))


def _polish(family: str, names: list[str], shocks: tuple, bounds: list, spec: dict,
            start: tuple, sign: float, grid_n: int) -> tuple:
    """Поиск допустимой точки с меньшим значением sign * изменение; детерминирован.

    Шаги: по одной координате и по парам координат. Шаг, который вывел точку из области модели,
    укорачивается вдвое (не больше POLISH_BACKOFF раз); недопустимая точка никогда не принимается.
    """
    k = len(names)

    def f(pt):
        p0, sh = dict(zip(names, pt[:k])), dict(zip(shocks, pt[k:]))
        if not _in_model(family, p0, sh):
            return None
        v0, v1 = declared.observables(family, p0, sh)[spec["variable"]]
        return sign * _float_change(spec, v0, v1)

    dims = range(len(bounds))
    moves = [((i, d),) for i in dims for d in (1.0, -1.0)]
    moves += [((i, di), (j, dj)) for i in dims for j in dims if i < j for di in (1.0, -1.0) for dj in (1.0, -1.0)]
    steps = [(hi - lo) / (grid_n - 1) for lo, hi in bounds]
    pt, best = list(start), f(start)
    for _ in range(POLISH_ROUNDS):
        improved = False
        for move in moves:
            q = list(pt)
            for i, direction in move:
                lo, hi = bounds[i]
                q[i] = min(hi, max(lo, pt[i] + direction * steps[i]))
            if q == pt:
                continue
            v = f(q)
            shrunk = 0
            while v is None and shrunk < POLISH_BACKOFF:
                q = [(a + b) / 2.0 for a, b in zip(pt, q)]
                v = f(q)
                shrunk += 1
            if v is not None and v < best - POLISH_MIN_GAIN * max(1.0, abs(best)):
                pt, best, improved = q, v, True
        if not improved:
            steps = [x / 2.0 for x in steps]
    return tuple(pt)


def derive_pair(family: str, hypothesis: str, grid_n: int = GRID_N, guard_fraction: float = GUARD_FRACTION) -> dict:
    """Клетки одной пары (семейство, гипотеза): {переменная: запись клетки с трассой}.

    В каждой клетке записано, сколько узлов сетки проверено, сколько из них допустимо и сколько пропущено.
    """
    names = list(declared.RANGES[family])
    shocks = declared.HYPOTHESES[hypothesis]
    bounds = [declared.RANGES[family][n] for n in names] + [declared.SHOCK_RANGES[s] for s in shocks]
    axes = [_axis(lo, hi, grid_n) for lo, hi in bounds]
    k = len(names)
    specs = declared.MEASUREMENTS
    lo_v = [float("inf")] * len(specs)
    hi_v = [float("-inf")] * len(specs)
    lo_at: list = [None] * len(specs)
    hi_at: list = [None] * len(specs)
    seen = [set() for _ in specs]
    nodes = skipped = 0
    observables = declared.observables
    for pt in itertools.product(*axes):
        nodes += 1
        p0, sh = dict(zip(names, pt[:k])), dict(zip(shocks, pt[k:]))
        if not _in_model(family, p0, sh):
            skipped += 1                      # точка вне области модели: пропускается, не исправляется
            continue
        obs = observables(family, p0, sh)
        for j, spec in enumerate(specs):
            v0, v1 = obs[spec["variable"]]
            x = _float_change(spec, v0, v1)
            if x < lo_v[j]:
                lo_v[j], lo_at[j] = x, pt
            if x > hi_v[j]:
                hi_v[j], hi_at[j] = x, pt
            seen[j].add(_label0(x, spec["dead_zone"]))
    domain = {"grid_nodes": nodes, "valid_nodes": nodes - skipped, "skipped_nodes": skipped}

    def point_record(pt) -> dict:
        return {"params": dict(zip(names, pt[:k])), "shocks": dict(zip(shocks, pt[k:]))}

    def reg_at(spec, pt) -> float:
        obs = observables(family, dict(zip(names, pt[:k])), dict(zip(shocks, pt[k:])))
        return registry_change(spec, *obs[spec["variable"]])

    cells = {}
    for j, spec in enumerate(specs):
        head = {"family": family, "hypothesis": hypothesis, "variable": spec["variable"],
                "change": spec["change"], "dead_zone": spec["dead_zone"], "guard": guard(spec, guard_fraction)}
        if nodes == skipped:                  # у пары нет допустимых точек на сетке: множество пусто, это находка
            cells[spec["variable"]] = {**head, "min": None, "max": None, "at_min": None, "at_max": None,
                                       "min_moved_off_grid": False, "max_moved_off_grid": False,
                                       "grid_labels": [], "labels": [], "added_by_caution": [],
                                       "extremes_within_guard_of_threshold": [], **domain}
            continue
        at_min = _polish(family, names, shocks, bounds, spec, lo_at[j], 1.0, grid_n)
        at_max = _polish(family, names, shocks, bounds, spec, hi_at[j], -1.0, grid_n)
        x_min, x_max = reg_at(spec, at_min), reg_at(spec, at_max)
        g = head["guard"]
        labels = set(registry_outcomes(x_min, spec["dead_zone"], g)) | set(registry_outcomes(x_max, spec["dead_zone"], g))
        if "down" in labels and "up" in labels:
            labels.add("flat")     # непрерывность: между down и up изменение проходит зону нечувствительности
        if not seen[j] <= labels:
            raise SignatureError(f"{family}/{hypothesis}/{spec['variable']}: исход узла сетки {sorted(seen[j])} "
                                 f"не вошёл в множество {sorted(labels)}")
        cells[spec["variable"]] = {
            **head, "min": x_min, "max": x_max,
            "at_min": point_record(at_min), "at_max": point_record(at_max),
            "min_moved_off_grid": at_min != lo_at[j], "max_moved_off_grid": at_max != hi_at[j],
            "grid_labels": ordered(seen[j]), "labels": ordered(labels),
            "added_by_caution": ordered(labels - seen[j]),
            "extremes_within_guard_of_threshold": _near_thresholds(x_min, x_max, spec["dead_zone"], g),
            **domain,
        }
    return cells


def _derive_task(task: tuple) -> dict:
    return derive_pair(*task)


def derive(grid_n: int = GRID_N, guard_fraction: float = GUARD_FRACTION, jobs: int = 1) -> dict:
    """Полный вывод: таблица по семействам, область модели по парам и трасса по клеткам.

    jobs > 1 считает пары (семейство, гипотеза) в нескольких процессах; результат от числа процессов не зависит.
    """
    tasks = [(family, hypothesis, grid_n, guard_fraction) for family in declared.FAMILIES for hypothesis in declared.HYPOTHESES]
    if jobs > 1:
        import multiprocessing
        with multiprocessing.Pool(jobs) as pool:
            pairs = pool.map(_derive_task, tasks, chunksize=1)
    else:
        pairs = [_derive_task(t) for t in tasks]
    table: dict = {f: {} for f in declared.FAMILIES}
    domain: dict = {f: {} for f in declared.FAMILIES}
    cells: list = []
    for (family, hypothesis, _, _), pair in zip(tasks, pairs):
        table[family][hypothesis] = {v: pair[v]["labels"] for v in VARIABLES}
        first = pair[VARIABLES[0]]
        domain[family][hypothesis] = {key: first[key] for key in ("grid_nodes", "valid_nodes", "skipped_nodes")}
        cells += [pair[v] for v in VARIABLES]
    empty = [f"{f}/{h}" for f in declared.FAMILIES for h in declared.HYPOTHESES if not domain[f][h]["valid_nodes"]]
    return {"grid_n": grid_n, "guard_fraction": guard_fraction,
            "nodes_evaluated": sum(d["grid_nodes"] for f in domain.values() for d in f.values()),
            "nodes_skipped": sum(d["skipped_nodes"] for f in domain.values() for d in f.values()),
            "table": table, "domain": domain, "no_valid_points": empty, "cells": cells}


def union(table: dict, families) -> dict:
    """Множества гипотез для набора семейств: объединение по семействам. {гипотеза: {переменная: исходы}}."""
    families = list(families)
    if not families:
        raise SignatureError("объединение по пустому набору семейств не определено")
    unknown = [f for f in families if f not in table]
    if unknown:
        raise SignatureError(f"семейство не объявлено в модели: {unknown}")
    out = {h: {v: ordered({x for f in families for x in table[f][h][v]}) for v in VARIABLES}
           for h in declared.HYPOTHESES}
    hollow = sorted(h for h, row in out.items() if not all(row.values()))
    if hollow:
        raise SignatureError(f"у гипотез {hollow} нет допустимых точек ни в одном из семейств {families}")
    return out


def frozen_document(result: dict) -> dict:
    """Содержимое mc_core/signature_table.json по результату derive()."""
    return {
        "note": "Следствия объявленных гипотез по семействам; создаётся командой python -m mc_core.signatures --freeze",
        "model_version": DECLARED_VERSION, "model_fingerprint": model_fingerprint(),
        "calc_registry": calc.VERSION, "grid_n": result["grid_n"], "guard_fraction": result["guard_fraction"],
        "measurements": {m["variable"]: {"id": m["id"], "change": m["change"], "dead_zone": m["dead_zone"]}
                         for m in declared.MEASUREMENTS},
        "nodes_evaluated": result["nodes_evaluated"], "nodes_skipped_outside_model": result["nodes_skipped"],
        "no_valid_points": result["no_valid_points"],
        "domain": result["domain"],
        "table": result["table"],
    }


@lru_cache(maxsize=1)
def load_frozen() -> dict:
    """Зафиксированная таблица {семейство: {гипотеза: {переменная: исходы}}}; проверяет отпечаток модели."""
    if not FROZEN_PATH.exists():
        raise SignatureError("нет mc_core/signature_table.json: выполните python -m mc_core.signatures --freeze")
    doc = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))
    if doc.get("model_fingerprint") != model_fingerprint():
        raise SignatureError("таблица следствий выведена для другой объявленной модели или версии реестра: "
                             "пересоздайте её командой python -m mc_core.signatures --freeze")
    table = doc["table"]
    for family in declared.FAMILIES:
        for hypothesis in declared.HYPOTHESES:
            for variable in VARIABLES:
                labels = table[family][hypothesis][variable]
                hollow = f"{family}/{hypothesis}" in doc.get("no_valid_points", [])
                if ordered(labels) != labels or (not labels and not hollow):
                    raise SignatureError(f"повреждена клетка {family}/{hypothesis}/{variable}")
    return table


@lru_cache(maxsize=8)
def _rows(families: tuple) -> dict:
    """Объединение зафиксированной таблицы по набору семейств; считается один раз на набор."""
    return union(load_frozen(), families)


def clear_cache() -> None:
    """Забыть загруженную таблицу и её объединения (после пересоздания таблицы или смены объявленной модели)."""
    load_frozen.cache_clear()
    _rows.cache_clear()


def implications(hypothesis: str, families) -> list[tuple[str, list[str]]]:
    """Следствия гипотезы для набора объявленных семейств: [(переменная, исходы)] в порядке MEASUREMENTS."""
    if hypothesis not in declared.HYPOTHESES:
        raise SignatureError(f"гипотеза не объявлена в модели: {hypothesis}")
    row = _rows(tuple(families))[hypothesis]
    return [(v, list(row[v])) for v in VARIABLES]


def identical_groups(rows: dict) -> list[list[str]]:
    """Группы гипотез с одинаковыми множествами исходов по всем переменным: измерениями они неразличимы."""
    groups: dict = {}
    for hypothesis, row in rows.items():
        groups.setdefault(tuple(tuple(row[v]) for v in VARIABLES), []).append(hypothesis)
    return [members for members in groups.values() if len(members) > 1]


def evidence_document(result: dict) -> dict:
    """Таблица и трасса вывода для evidence/w3/signatures/table.json."""
    both = union(result["table"], declared.FAMILIES)
    grid_union = {h: {v: ordered({x for c in result["cells"] if c["hypothesis"] == h and c["variable"] == v
                                  for x in c["grid_labels"]}) for v in VARIABLES} for h in declared.HYPOTHESES}
    return {
        "what": "Следствия объявленных гипотез: множества допустимых исходов знаковых измерений при нулевом шуме",
        "command": "python -m mc_core.signatures --evidence evidence/w3/signatures/table.json",
        "method": [
            "сетка: grid_n равноотстоящих точек по каждой оси области, концы включены; мир считает declared.observables",
            "узлы вне области модели (declared.valid ложна) пропускаются и не исправляются; их число записано по каждой паре",
            "крайние значения уточняются поиском по одной и по двум координатам от лучших допустимых узлов сетки "
            "и пересчитываются функцией реестра",
            "множество клетки: исходы, с которыми пересекается отрезок [min - guard, max + guard]; "
            "расширение считает outcome_set_sign с noise_halfwidth = guard",
            "множество гипотезы: объединение по объявленным семействам",
        ],
        "model_version": DECLARED_VERSION, "model_fingerprint": model_fingerprint(), "calc_registry": calc.VERSION,
        "grid": {"points_per_axis": result["grid_n"], "nodes_evaluated": result["nodes_evaluated"],
                 "nodes_skipped_outside_model": result["nodes_skipped"],
                 "axes": "четыре параметра семейства и по одной оси на каждый шок гипотезы"},
        "domain_by_family_and_hypothesis": result["domain"],
        "pairs_without_valid_points": result["no_valid_points"],
        "guard": {"fraction_of_dead_zone": result["guard_fraction"],
                  "by_variable": {m["variable"]: guard(m, result["guard_fraction"]) for m in declared.MEASUREMENTS}},
        "frozen_table_sha256": ("sha256:" + sha256_hex(FROZEN_PATH.read_bytes())) if FROZEN_PATH.exists() else None,
        "frozen_table_matches": FROZEN_PATH.exists() and json.loads(
            FROZEN_PATH.read_text(encoding="utf-8"))["table"] == result["table"],
        "table_union_of_declared_families": both,
        "groups_with_identical_sets_in_union": identical_groups(both),
        "table_by_family": result["table"],
        "added_by_caution": [
            {"hypothesis": h, "variable": v, "labels": ordered(set(both[h][v]) - set(grid_union[h][v]))}
            for h in declared.HYPOTHESES for v in VARIABLES if set(both[h][v]) - set(grid_union[h][v])],
        "added_by_caution_note": "исходы, которых не дал ни один узел сетки ни в одном семействе; пустой список "
                                 "означает, что расширение на guard не изменило ни одного множества",
        "cells_with_extreme_within_guard_of_threshold": [
            {"family": c["family"], "hypothesis": c["hypothesis"], "variable": c["variable"],
             "where": c["extremes_within_guard_of_threshold"], "labels": c["labels"]}
            for c in result["cells"] if c["extremes_within_guard_of_threshold"]],
        "cells": [{k: c[k] for k in c if k not in ("grid_nodes", "valid_nodes", "skipped_nodes")} for c in result["cells"]],
        "not_proven": "сетка и локальный поиск не гарантируют глобальный экстремум произвольной функции; "
                      "покрытие области проверяется отдельно тестом на случайных точках и на углах области",
    }


def _dump(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.signatures", description="Следствия объявленных гипотез")
    ap.add_argument("--freeze", action="store_true", help="пересоздать mc_core/signature_table.json")
    ap.add_argument("--evidence", metavar="ФАЙЛ", help="записать таблицу и трассу вывода")
    ap.add_argument("--check", action="store_true", help="пересчитать и сравнить с зафиксированной таблицей")
    ap.add_argument("--grid", type=int, default=GRID_N, help=f"точек на ось, по умолчанию {GRID_N}")
    ap.add_argument("--jobs", type=int, default=1, help="число процессов счёта; на результат не влияет")
    a = ap.parse_args(argv)
    if not (a.freeze or a.evidence or a.check):
        ap.print_help()
        return 2
    result = derive(a.grid, GUARD_FRACTION, jobs=max(1, a.jobs))
    for pair in result["no_valid_points"]:
        print(f"НАХОДКА: у пары {pair} нет допустимых точек на сетке")
    if a.freeze:
        FROZEN_PATH.write_text(_dump(frozen_document(result)), encoding="utf-8")
        clear_cache()
        print(f"записано: mc_core/{FROZEN_PATH.name}, узлов сетки {result['nodes_evaluated']}, "
              f"из них вне области модели {result['nodes_skipped']}")
    if a.evidence:
        out = Path(a.evidence)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_dump(evidence_document(result)), encoding="utf-8")
        print(f"записано: {a.evidence}")
    if a.check:
        same = load_frozen() == result["table"]
        print("совпадает с зафиксированной таблицей" if same else "НЕ совпадает с зафиксированной таблицей")
        return 0 if same else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
