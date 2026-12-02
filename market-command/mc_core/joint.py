"""Совместные следствия объявленных гипотез: какие сочетания знаков четырёх переменных возможны вместе.

    python -m mc_core.joint --freeze [--grid 33] [--jobs N] [--evidence файл.json]   # пересоздать mc_core/joint_table.json
    python -m mc_core.joint --check                                                 # сверить таблицу с моделью и свидетелями

Зачем. Таблица знаков по отдельным переменным (mc_core/signatures.py) теряет совместную структуру: гипотеза
может допускать «объём up» и «маржа up» по отдельности, но не вместе. Контракты 0.3.0 (определения D1, D3)
требуют согласованности по совместным исходам. Здесь для каждой пары (семейство, гипотеза) выводится
множество сочетаний исходов по (retail_price, upstream_cost, sales_volume, margin_share).

Требование. Таблица обязана быть НАДМНОЖЕСТВОМ достижимых сочетаний: пропущенное сочетание означает, что ядро
исключит верную гипотезу. Лишнее сочетание стоит только различающей силы. Поэтому при сомнении сочетание
включается. Метод, доводы и остаточный риск описаны в mc_core/JOINT.md; коротко:

1. Приведение размерности (аналитически, проверяется тестом на случайных мирах полной модели). Изменения
   цены, объёма и маржи зависят не от всех параметров:
     линейное семейство — только от r = c/a и theta (b сокращается, a и c входят только отношением);
     CES — только от eps и theta (A и c сокращаются).
   Перебор идёт по приведённым координатам и величинам шоков гипотезы.
2. Сетка с концами областей (нижняя оценка): в каждом допустимом узле считаются изменения; узел даёт все
   сочетания, совместимые с отрезками [x − g, x + g], g = GUARD_FRACTION * dead_zone (то же расширение, что в
   таблице знаков: исход у порога включается). Сетки вложены (n = 5, 9, 17, 33, ...), для каждого удвоения
   записано, сколько новых сочетаний оно дало.
3. Покрытие с доказательством (верхняя оценка): область рекурсивно делится на бруски; для бруска считается
   гарантированная оболочка изменений (интервальные оценки по монотонности формул). Брусок закрыт, если каждое
   сочетание, которое допускает оболочка, уже подтверждено точкой; иначе берётся центр бруска (он может
   подтвердить новое сочетание) и брусок делится. Если деление дошло до предела, а сочетание не подтверждено,
   оно включается «из осторожности» и считается отдельно. Когда покрытие закончилось, таблица — надмножество
   достижимых сочетаний для формул этого модуля; совпадение формул с mc_model.declared проверяют тесты.

Множество гипотезы для дела — объединение по семействам, объявленным в case.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from functools import lru_cache
from pathlib import Path

from mc_contracts.hashing import sha256_hex
from mc_model import declared

from . import signatures
from .signatures import LABELS, VARIABLES, SignatureError

FROZEN_PATH = Path(__file__).with_name("joint_table.json")
GUARD_FRACTION = signatures.GUARD_FRACTION
GRIDS = (5, 9, 17, 33)             # вложенные сетки: каждая следующая содержит узлы предыдущей
PAD = 1e-9                         # запас на округление при сравнении оболочки с порогом (доля от max(1, |x|))
MAX_SPLITS = 90                    # предел глубины деления бруска; дальше сочетание включается из осторожности
BIT = {"down": 1, "flat": 2, "up": 4}
FREE = ("retail_price", "sales_volume", "margin_share")      # знак издержек задан гипотезой, перебирать нечего
DEAD = {m["variable"]: m["dead_zone"] for m in declared.MEASUREMENTS}
GUARD = {m["variable"]: signatures.guard(m, GUARD_FRACTION) for m in declared.MEASUREMENTS}
COST_SIGN = {"cost_up": "up", "cost_down": "down"}

# произведение множеств исходов по трём свободным переменным -> маска сочетаний (27 бит: цена*9 + объём*3 + маржа)
_PRODUCT = [[[sum(1 << (ip * 9 + iv * 3 + im)
                  for ip in range(3) if mp >> ip & 1 for iv in range(3) if mv >> iv & 1 for im in range(3) if mm >> im & 1)
              for mm in range(8)] for mv in range(8)] for mp in range(8)]


class JointError(SignatureError):
    """Совместная таблица отсутствует, повреждена или выведена для другой объявленной модели."""


# ---------- приведённые координаты ----------

def base_axes(family: str) -> tuple:
    """Приведённые координаты семейства и их области (из declared.RANGES)."""
    r = declared.RANGES[family]
    if family == "fam_linear_conduct":
        return (("r", r["c"][0] / r["a"][1], r["c"][1] / r["a"][0]), ("theta", *r["theta"]))
    if family == "fam_ces":
        return (("eps", *r["eps"]), ("theta", *r["theta"]))
    raise JointError(f"семейство не объявлено: {family}")


def signed_ranges(hypothesis: str) -> list[tuple[float, float]]:
    """Области знаковых величин шоков в порядке (издержки, поведение, спрос); шока нет — (0, 0)."""
    out = []
    for factor in declared.FACTORS:
        lo = hi = 0.0
        for shock in declared.HYPOTHESES[hypothesis]:
            if shock == f"{factor}_up":
                lo, hi = declared.SHOCK_RANGES[shock]
            elif shock == f"{factor}_down":
                a, b = declared.SHOCK_RANGES[shock]
                lo, hi = -b, -a
        out.append((lo, hi))
    return out


def domain(family: str, hypothesis: str) -> list[tuple[float, float]]:
    """Брусок приведённых координат: (b1, theta, d_cost, d_conduct, d_demand), шоки со знаком."""
    return [(lo, hi) for _, lo, hi in base_axes(family)] + signed_ranges(hypothesis)


def world(family: str, x) -> tuple[dict, dict]:
    """Мир полной объявленной модели с теми же изменениями, что у приведённой точки x: (параметры t0, шоки)."""
    b1, theta, dc, dh, dd = x
    r = declared.RANGES[family]
    if family == "fam_linear_conduct":
        a = r["a"][0] if b1 * r["a"][0] >= r["c"][0] else r["a"][1]      # c = r*a должно попасть в свою область
        params = {"a": a, "b": 1.0, "c": b1 * a, "theta": theta}
    else:
        params = {"A": 1000.0, "eps": b1, "c": 30.0, "theta": theta}
    shocks = {}
    for factor, d in zip(declared.FACTORS, (dc, dh, dd)):
        if d:
            shocks[f"{factor}_{'up' if d > 0 else 'down'}"] = abs(d)
    return params, shocks


def changes(family: str, x) -> tuple[float, float, float] | None:
    """Изменения цены (%), объёма (%) и доли маржи (разность) в приведённой точке; None — точка вне модели."""
    b1, t0, dc, dh, dd = x
    t1 = t0 + dh
    if not 0.0 <= t1 <= 1.0:
        return None
    if family == "fam_linear_conduct":
        a1, c1 = 1.0 + dd, b1 * (1.0 + dc)
        if a1 <= c1:
            return None
        p0, p1 = (t0 + b1) / (1.0 + t0), (a1 * t1 + c1) / (1.0 + t1)
        q0, q1 = (1.0 - b1) / (1.0 + t0), (a1 - c1) / (1.0 + t1)
        return (p1 - p0) / p0 * 100.0, (q1 - q0) / q0 * 100.0, (p1 - c1) / p1 - (p0 - b1) / p0
    p0, p1 = b1 / (b1 - t0), (1.0 + dc) * b1 / (b1 - t1)
    q0, q1 = p0 ** (-b1), (1.0 + dd) * p1 ** (-b1)
    return (p1 - p0) / p0 * 100.0, (q1 - q0) / q0 * 100.0, (p1 - (1.0 + dc)) / p1 - (p0 - 1.0) / p0


def _mask(lo: float, hi: float, d: float) -> int:
    """Исходы, возможные для истинного значения из [lo, hi]: правило N1 (outcome_set_sign) для отрезка."""
    return (1 if lo < -d else 0) | (2 if lo <= d and hi >= -d else 0) | (4 if hi > d else 0)


_DP, _DV, _DM = (DEAD[v] for v in FREE)
_GP, _GV, _GM = (GUARD[v] for v in FREE)


def point_masks(ch: tuple[float, float, float]) -> tuple[int, int]:
    """(точное сочетание, сочетания с расширением на g) как маски из 27 бит."""
    p, v, m = ch
    exact = _PRODUCT[_mask(p, p, _DP)][_mask(v, v, _DV)][_mask(m, m, _DM)]
    wide = _PRODUCT[_mask(p - _GP, p + _GP, _DP)][_mask(v - _GV, v + _GV, _DV)][_mask(m - _GM, m + _GM, _DM)]
    return exact, wide


# ---------- гарантированная оболочка изменений на бруске ----------

def _pad(lo: float, hi: float) -> tuple[float, float]:
    return lo - PAD * max(1.0, abs(lo)), hi + PAD * max(1.0, abs(hi))


def enclose(family: str, box) -> tuple | None:
    """Отрезки, содержащие изменения цены, объёма и маржи во всех допустимых точках бруска; None — допустимых точек нет.

    Оценки опираются на монотонность формул по каждой координате (доводы — mc_core/JOINT.md, раздел «Оболочка»).
    Переменная, которая входит в выражение дважды и по которой монотонности нет, берётся как две независимые:
    это расширяет отрезок, но не сужает его.
    """
    (b_lo, b_hi), (t_lo, t_hi), (c_lo, c_hi), (h_lo, h_hi), (d_lo, d_hi) = box
    th_lo, th_hi = max(0.0, t_lo + h_lo), min(1.0, t_hi + h_hi)       # theta в периоде t1 на допустимой части бруска
    if th_lo > th_hi:
        return None
    if family == "fam_linear_conduct":
        a_lo, a_hi = 1.0 + d_lo, 1.0 + d_hi
        if a_hi - b_lo * (1.0 + c_lo) <= 0.0:                         # рынок исчезает во всём бруске
            return None
        p_lo, p_hi = math.inf, -math.inf
        for r in (b_lo, b_hi):                                        # по r отношение цен монотонно: крайние значения на концах
            k_lo, k_hi = r * (1.0 + c_lo), r * (1.0 + c_hi)
            p1_lo = min((a_lo * th + k_lo) / (1.0 + th) for th in (th_lo, th_hi))
            p1_hi = max((a_hi * th + k_hi) / (1.0 + th) for th in (th_lo, th_hi))
            p0_lo, p0_hi = (t_lo + r) / (1.0 + t_lo), (t_hi + r) / (1.0 + t_hi)
            p_lo, p_hi = min(p_lo, p1_lo / p0_hi), max(p_hi, p1_hi / p0_lo)
        f1 = lambda r, c, d: (1.0 + d - r * (1.0 + c)) / (1.0 - r)
        f1_lo = max(0.0, min(f1(b_lo, c_hi, d_lo), f1(b_hi, c_hi, d_lo)))
        f1_hi = max(f1(b_lo, c_lo, d_hi), f1(b_hi, c_lo, d_hi))
        f2 = lambda t, h: (1.0 + t) / (1.0 + t + h)
        f2_lo = max((1.0 + t_lo) / (1.0 + th_hi), min(f2(t_lo, h_hi), f2(t_hi, h_hi)))
        f2_hi = min((1.0 + t_hi) / (1.0 + th_lo), max(f2(t_lo, h_lo), f2(t_hi, h_lo)))
        q_lo, q_hi = f1_lo * f2_lo, f1_hi * f2_hi
        k_lo, k_hi = b_lo * (1.0 + c_lo), b_hi * (1.0 + c_hi)
        l1 = lambda a, k, th: th * (a - k) / (a * th + k)
        l1_lo = max(0.0, min(l1(a_lo, k_hi, th_lo), l1(a_lo, k_hi, th_hi)))
        l1_hi = max(l1(a_hi, k_lo, th_lo), l1(a_hi, k_lo, th_hi))
        l0 = lambda r, t: t * (1.0 - r) / (t + r)
        m_lo, m_hi = l1_lo - l0(b_lo, t_hi), l1_hi - l0(b_hi, t_lo)
    else:
        xs = [(e - t) / (e - t - h) for e in (b_lo, b_hi) for t in (t_lo, t_hi) for h in (h_lo, h_hi)]
        p_lo, p_hi = (1.0 + c_lo) * min(xs), (1.0 + c_hi) * max(xs)
        logs = (math.log(p_lo), math.log(p_hi))
        prods = [e * g for e in (b_lo, b_hi) for g in logs]           # показатель степени и основание — как независимые
        q_lo, q_hi = (1.0 + d_lo) * math.exp(-max(prods)), (1.0 + d_hi) * math.exp(-min(prods))
        ms = [h / e for h in (h_lo, h_hi) for e in (b_lo, b_hi)]
        m_lo, m_hi = min(ms), max(ms)
    return (_pad((p_lo - 1.0) * 100.0, (p_hi - 1.0) * 100.0), _pad((q_lo - 1.0) * 100.0, (q_hi - 1.0) * 100.0),
            _pad(m_lo, m_hi))


def box_mask(enclosure: tuple) -> int:
    (p_lo, p_hi), (v_lo, v_hi), (m_lo, m_hi) = enclosure
    return _PRODUCT[_mask(p_lo, p_hi, _DP)][_mask(v_lo, v_hi, _DV)][_mask(m_lo, m_hi, _DM)]


# ---------- сетка и покрытие ----------

def _axis(lo: float, hi: float, n: int) -> list[float]:
    return [lo] if lo == hi else signatures._axis(lo, hi, n)


class _Found:
    """Подтверждённые сочетания пары (семейство, гипотеза) и по одной точке-свидетелю на каждое."""

    def __init__(self, family: str):
        self.family = family
        self.exact = 0                   # сочетания, полученные в точке без расширения
        self.wide = 0                    # сочетания с расширением на g
        self.witness: dict[int, tuple] = {}

    def add(self, x) -> bool:
        ch = changes(self.family, x)
        if ch is None:
            return False
        exact, wide = point_masks(ch)
        if exact & ~self.exact:
            self.exact |= exact
            self.witness[exact.bit_length() - 1] = (tuple(x), ch, "point")
        new = wide & ~self.wide
        if new:
            self.wide |= wide
            for bit in range(27):
                if new >> bit & 1 and bit not in self.witness:
                    self.witness[bit] = (tuple(x), ch, "guard")
        return True


def grid_pass(found: _Found, box, n: int) -> tuple[int, int]:
    """Сетка n точек на невырожденную ось; возвращает (узлов всего, узлов вне модели)."""
    nodes = skipped = 0
    for x in itertools.product(*(_axis(lo, hi, n) for lo, hi in box)):
        nodes += 1
        skipped += not found.add(x)
    return nodes, skipped


def cover(found: _Found, box, max_splits: int = MAX_SPLITS) -> dict:
    """Покрытие области брусками с гарантированной оболочкой. Возвращает счётчики и сочетания «из осторожности»."""
    widths = [hi - lo for lo, hi in box]
    stack, boxes, proved, new_by_centers, caution, deepest = [(list(box), 0)], 0, 0, 0, 0, 0
    while stack:
        cur, depth = stack.pop()
        boxes += 1
        enclosure = enclose(found.family, cur)
        if enclosure is None:
            continue
        need = box_mask(enclosure)
        if need & ~found.wide:
            before = found.wide
            found.add([(lo + hi) / 2 for lo, hi in cur])
            new_by_centers += bin(found.wide & ~before).count("1")
        if not need & ~found.wide:
            proved += 1
            continue
        if depth >= max_splits:
            caution |= need & ~found.wide
            continue
        deepest = max(deepest, depth + 1)
        axis = max(range(5), key=lambda i: (cur[i][1] - cur[i][0]) / widths[i] if widths[i] else -1.0)
        lo, hi = cur[axis]
        mid = (lo + hi) / 2
        for part in ((lo, mid), (mid, hi)):
            child = list(cur)
            child[axis] = part
            stack.append((child, depth + 1))
    return {"boxes": boxes, "boxes_proved": proved, "new_combinations_from_box_centers": new_by_centers,
            "max_depth": deepest, "caution_mask": caution}


def combination(hypothesis: str, bit: int) -> tuple[str, str, str, str]:
    """Сочетание исходов в порядке VARIABLES по номеру бита."""
    cost = "flat"
    for shock in declared.HYPOTHESES[hypothesis]:
        cost = COST_SIGN.get(shock, cost)
    return LABELS[bit // 9], cost, LABELS[bit // 3 % 3], LABELS[bit % 3]


def derive_pair(family: str, hypothesis: str, grids=GRIDS, max_splits: int = MAX_SPLITS) -> dict:
    """Совместные исходы одной пары (семейство, гипотеза) и трасса вывода."""
    box = domain(family, hypothesis)
    found = _Found(family)
    steps, nodes_total = [], 0
    for n in grids:
        before_exact, before_wide = found.exact, found.wide
        nodes, skipped = grid_pass(found, box, n)
        nodes_total += nodes
        steps.append({"points_per_axis": n, "nodes": nodes, "nodes_outside_model": skipped,
                      "combinations_found": bin(found.wide).count("1"),
                      "new_combinations": bin(found.wide & ~before_wide).count("1"),
                      "new_combinations_without_guard": bin(found.exact & ~before_exact).count("1")})
    after_grid = found.wide
    proof = cover(found, box, max_splits)
    caution = proof.pop("caution_mask")
    rows = []
    for bit in range(27):
        if (found.wide | caution) >> bit & 1:
            row = {"outcomes": list(combination(hypothesis, bit))}
            if bit in found.witness:
                x, ch, kind = found.witness[bit]
                params, shocks = world(family, x)
                row.update({"confirmed_by": kind, "witness": {"params": params, "shocks": shocks},
                            "changes": dict(zip(FREE, ch))})
            else:
                row.update({"confirmed_by": "caution", "witness": None, "changes": None})
            rows.append(row)
    return {"family": family, "hypothesis": hypothesis, "box": [list(b) for b in box], "combinations": rows,
            "grid": steps, "grid_nodes": nodes_total,
            "cover": dict(proof, new_combinations_after_grid=bin(found.wide & ~after_grid).count("1"),
                          combinations_by_caution=bin(caution & ~found.wide).count("1"))}


def _task(task: tuple) -> dict:
    return derive_pair(*task)


def derive(grids=GRIDS, jobs: int = 1, max_splits: int = MAX_SPLITS) -> dict:
    tasks = [(f, h, tuple(grids), max_splits) for f in declared.FAMILIES for h in declared.HYPOTHESES]
    if jobs > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(jobs) as pool:
            done = list(pool.map(_task, tasks, chunksize=1))
    else:
        done = [_task(t) for t in tasks]
    return {"grids": list(grids), "max_splits": max_splits, "pairs": done}


# ---------- зафиксированная таблица ----------

def frozen_document(result: dict) -> dict:
    table = {f: {} for f in declared.FAMILIES}
    for pair in result["pairs"]:
        table[pair["family"]][pair["hypothesis"]] = [row["outcomes"] for row in pair["combinations"]]
    return {
        "what": "совместные исходы объявленных гипотез по (retail_price, upstream_cost, sales_volume, margin_share); "
                "надмножество достижимых сочетаний для формул mc_core/joint.py; получено командой "
                "python -m mc_core.joint --freeze",
        "model_fingerprint": signatures.model_fingerprint(), "model_version": signatures.DECLARED_VERSION,
        "variables": list(VARIABLES), "guard_fraction": GUARD_FRACTION, "grids": result["grids"],
        "max_splits": result["max_splits"],
        "grid_nodes": sum(p["grid_nodes"] for p in result["pairs"]),
        "cover_boxes": sum(p["cover"]["boxes"] for p in result["pairs"]),
        "combinations": sum(len(p["combinations"]) for p in result["pairs"]),
        "combinations_by_caution": sum(p["cover"]["combinations_by_caution"] for p in result["pairs"]),
        "table": table,
    }


def evidence_document(result: dict) -> dict:
    last = result["grids"][-1]
    return {
        "what": "трасса вывода совместной таблицы: сетки, покрытие, точки-свидетели",
        "command": "python -m mc_core.joint --freeze --evidence <этот файл>",
        "model_fingerprint": signatures.model_fingerprint(), "guard_fraction": GUARD_FRACTION,
        "grids": result["grids"], "max_splits": result["max_splits"],
        "totals": {
            "pairs": len(result["pairs"]),
            "grid_nodes": sum(p["grid_nodes"] for p in result["pairs"]),
            "grid_nodes_outside_model": sum(s["nodes_outside_model"] for p in result["pairs"] for s in p["grid"]),
            "combinations": sum(len(p["combinations"]) for p in result["pairs"]),
            "new_combinations_in_last_doubling": sum(s["new_combinations"] for p in result["pairs"] for s in p["grid"]
                                                     if s["points_per_axis"] == last),
            "new_combinations_without_guard_in_last_doubling": sum(
                s["new_combinations_without_guard"] for p in result["pairs"] for s in p["grid"] if s["points_per_axis"] == last),
            "cover_boxes": sum(p["cover"]["boxes"] for p in result["pairs"]),
            "new_combinations_found_by_cover": sum(p["cover"]["new_combinations_after_grid"] for p in result["pairs"]),
            "combinations_by_caution": sum(p["cover"]["combinations_by_caution"] for p in result["pairs"]),
            "combinations_confirmed_only_with_guard": sum(row["confirmed_by"] == "guard" for p in result["pairs"]
                                                          for row in p["combinations"]),
        },
        "pairs": result["pairs"],
    }


@lru_cache(maxsize=1)
def load_frozen() -> dict:
    """Зафиксированная совместная таблица: {семейство: {гипотеза: [сочетания]}}; отпечаток модели обязан совпасть."""
    if not FROZEN_PATH.exists():
        raise JointError(f"нет файла {FROZEN_PATH.name}: выполните python -m mc_core.joint --freeze")
    try:
        doc = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))
        fingerprint, table = doc["model_fingerprint"], doc["table"]
    except (ValueError, KeyError, TypeError) as exc:
        raise JointError(f"файл {FROZEN_PATH.name} повреждён: {exc}") from exc
    if fingerprint != signatures.model_fingerprint():
        raise JointError(f"{FROZEN_PATH.name} выведен для другой объявленной модели: пересоздайте таблицу")
    if tuple(doc.get("variables", ())) != VARIABLES:
        raise JointError(f"{FROZEN_PATH.name}: порядок переменных не совпадает с объявленным")
    return table


@lru_cache(maxsize=None)
def _union(families: tuple) -> dict:
    table = load_frozen()
    out = {}
    for h in declared.HYPOTHESES:
        rows = {tuple(row) for f in families for row in table[f][h]}
        if not rows:
            raise JointError(f"у гипотезы {h} нет ни одного совместного исхода в семействах {list(families)}")
        out[h] = sorted(rows, key=lambda row: tuple(LABELS.index(x) for x in row))
    return out


def clear_cache() -> None:
    load_frozen.cache_clear()
    _union.cache_clear()


def allowed(hypothesis: str, families) -> list[tuple[str, str, str, str]]:
    """Совместные исходы гипотезы (в порядке VARIABLES) для набора объявленных семейств, в каноническом порядке."""
    return _union(tuple(f for f in declared.FAMILIES if f in set(families)))[hypothesis]


def projections(rows) -> list[tuple[str, list[str]]]:
    """Проекции совместных исходов на переменные: [(переменная, исходы), ...] в порядке VARIABLES."""
    return [(v, signatures.ordered({row[i] for row in rows})) for i, v in enumerate(VARIABLES)]


def table_sha256() -> str:
    return "sha256:" + sha256_hex(FROZEN_PATH.read_bytes())


def _dump(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"


EVIDENCE_PATH = Path(__file__).resolve().parents[1] / "evidence" / "w3" / "joint" / "table.json"
ROUNDING = 1e-9
WITNESSES_AT_ROUNDING: list[str] = []     # заполняет check(): свидетели «point», верные лишь с запасом на округление


def check(evidence_path: Path | None = EVIDENCE_PATH) -> list[str]:
    """Сверка зафиксированной таблицы.

    1. Отпечаток модели и порядок переменных (load_frozen), у каждой пары есть хотя бы одно сочетание.
    2. Если есть трасса вывода (evidence/w3/joint/table.json): она относится к этой таблице (те же сочетания), а каждое
       сочетание со свидетелем пересчитывается функциями объявленной модели (declared.observables) и реестра
       (pct_change / difference, outcome_set_sign) — независимо от приведённых формул этого модуля. Свидетель
       «point» обязан дать ровно это сочетание без шума; «guard» — с полушириной guard = GUARD_FRACTION * dead_zone.
    """
    problems = []
    table = load_frozen()
    for f in declared.FAMILIES:
        for h in declared.HYPOTHESES:
            if not table[f][h]:
                problems.append(f"{f} / {h}: нет ни одного сочетания")
    if evidence_path is None or not Path(evidence_path).exists():
        return problems
    trace = json.loads(Path(evidence_path).read_text(encoding="utf-8"))
    if trace.get("model_fingerprint") != signatures.model_fingerprint():
        return problems + ["трасса вывода выведена для другой объявленной модели"]
    specs = {m["variable"]: m for m in declared.MEASUREMENTS}
    at_rounding = WITNESSES_AT_ROUNDING
    at_rounding.clear()
    for pair in trace["pairs"]:
        f, h = pair["family"], pair["hypothesis"]
        rows = [row["outcomes"] for row in pair["combinations"]]
        if rows != table[f][h]:
            problems.append(f"{f} / {h}: трасса вывода не совпадает с таблицей")
            continue
        for row in pair["combinations"]:
            if row["witness"] is None:
                continue
            params, shocks = row["witness"]["params"], row["witness"]["shocks"]
            if not declared.valid(f, params, shocks):
                problems.append(f"{f} / {h} / {row['outcomes']}: свидетель вне области модели")
                continue
            obs = declared.observables(f, params, shocks)
            for v, label in zip(VARIABLES, row["outcomes"]):
                spec = specs[v]
                x = signatures.registry_change(spec, *obs[v])
                # «point»: без шума, но с запасом ROUNDING на округление — приведённые формулы и формулы модели
                # считают одно и то же разными путями, у точек ровно на пороге (например, θ = 0 или d на конце
                # области) результат расходится в последних разрядах; такие свидетели считаются отдельно
                half = ROUNDING * max(1.0, abs(x)) if row["confirmed_by"] == "point" else GUARD[v]
                got = signatures.registry_outcomes(x, spec["dead_zone"], half)
                if label not in got:
                    problems.append(f"{f} / {h} / {row['outcomes']}: свидетель не даёт исход {label} по {v}")
                elif row["confirmed_by"] == "point" and label not in signatures.registry_outcomes(x, spec["dead_zone"], 0.0):
                    at_rounding.append(f"{f} / {h} / {row['outcomes']} / {v}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.joint", description="Совместные исходы объявленных гипотез")
    ap.add_argument("--freeze", action="store_true", help="пересчитать и записать mc_core/joint_table.json")
    ap.add_argument("--check", action="store_true", help="проверить зафиксированную таблицу")
    ap.add_argument("--evidence", help="записать трассу вывода в файл")
    ap.add_argument("--grid", type=int, default=GRIDS[-1], help="наибольшая сетка (точек на ось): 5, 9, 17, 33, 65, ...")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--max-splits", type=int, default=MAX_SPLITS)
    a = ap.parse_args(argv)
    if a.check:
        problems = check()
        for line in problems:
            print(line)
        print(f"свидетелей «point», верных только с запасом {ROUNDING} на округление: {len(WITNESSES_AT_ROUNDING)}")
        for line in WITNESSES_AT_ROUNDING:
            print("  " + line)
        print("совместная таблица: " + ("нарушения есть" if problems else "сверка пройдена") + f"; {table_sha256()}")
        return 1 if problems else 0
    if not a.freeze:
        ap.print_help()
        return 2
    grids, n = [], 5
    while n <= a.grid:
        grids.append(n)
        n = 2 * n - 1
    if not grids or grids[-1] != a.grid:
        ap.error("--grid должно быть из ряда 5, 9, 17, 33, 65, ...")
    result = derive(grids, a.jobs, a.max_splits)
    FROZEN_PATH.write_text(_dump(frozen_document(result)), encoding="utf-8")
    clear_cache()
    if a.evidence:
        Path(a.evidence).write_text(_dump(evidence_document(result)), encoding="utf-8")
    totals = evidence_document(result)["totals"]
    print(json.dumps(totals, ensure_ascii=False))
    print(f"записано: {FROZEN_PATH.name} {table_sha256()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
