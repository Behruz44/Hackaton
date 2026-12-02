"""Область утверждения (claim.formal.scope) и её сверка с наблюдениями. Контракт 0.3.0, правило C1.

Область записывает человек по тексту утверждения: переменная, товар, регионы, период и базовый период.
Модуль отвечает на три вопроса простыми словами: что заявлено, что на самом деле покрывают данные набора,
каких данных не хватает. Текст утверждения модуль не читает.

Функции чистые: результат зависит только от переданных области и наблюдений.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

NEAR_MISSES_SHOWN = 4   # сколько наблюдений вне области называть поимённо


def _d(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def span(period: dict) -> str:
    return f"{period['start']}..{period['end']}"


def days(period: dict) -> int:
    return (_d(period["end"]) - _d(period["start"])).days + 1


def inside(inner: dict, outer: dict) -> bool:
    """Период inner целиком лежит в периоде outer."""
    return _d(outer["start"]) <= _d(inner["start"]) and _d(inner["end"]) <= _d(outer["end"])


def overlap(a: dict, b: dict) -> bool:
    return _d(a["start"]) <= _d(b["end"]) and _d(b["start"]) <= _d(a["end"])


def gaps(period: dict, observed: list[dict]) -> list[dict]:
    """Отрезки дней периода, не покрытые объединением наблюдаемых периодов (каждый лежит внутри period)."""
    out, cursor, end = [], _d(period["start"]), _d(period["end"])
    for p in sorted(observed, key=lambda q: (q["start"], q["end"])):
        start, stop = _d(p["start"]), _d(p["end"])
        if start > cursor:
            out.append({"start": cursor.isoformat(), "end": (start - timedelta(days=1)).isoformat()})
        cursor = max(cursor, stop + timedelta(days=1))
    if cursor <= end:
        out.append({"start": cursor.isoformat(), "end": end.isoformat()})
    return out


def problems(scope: dict) -> list[str]:
    """Чем область непригодна для сравнения двух периодов одного ряда (метрики pct_change, difference)."""
    out = []
    if scope["product"] is None:
        out.append("товар не назван (product = null): для сравнения двух периодов одного ряда нужен один товар")
    if len(scope["regions"]) != 1:
        out.append(f"регионов в области {len(scope['regions'])}: правило задано для одного региона")
    if scope["base_period"] is None:
        out.append("базовый период не задан")
    valid = True
    for label, period in (("период", scope["period"]), ("базовый период", scope["base_period"])):
        if period is not None and _d(period["start"]) > _d(period["end"]):
            out.append(f"{label}: начало {period['start']} позже конца {period['end']}")
            valid = False
    if valid and scope["base_period"] is not None and overlap(scope["period"], scope["base_period"]):
        out.append(f"период {span(scope['period'])} и базовый период {span(scope['base_period'])} пересекаются")
    return out


def entity_mismatches(obs: dict, scope: dict) -> list[str]:
    """Чем наблюдение не подходит под область по переменной, товару и региону."""
    out = []
    if obs["variable"] != scope["variable"]:
        out.append(f"переменная {obs['variable']} вместо {scope['variable']}")
    if scope["product"] is not None and obs["entity"]["product"] != scope["product"]:
        out.append(f"товар «{obs['entity']['product']}» вместо «{scope['product']}»")
    if obs["entity"]["region"] not in scope["regions"]:
        out.append(f"регион {obs['entity']['region']} вместо {', '.join(scope['regions'])}")
    return out


@dataclass
class Selection:
    """Наблюдения набора относительно области утверждения."""
    scope: dict
    problems: list[str] = field(default_factory=list)
    current: list[dict] = field(default_factory=list)       # лежат в периоде области
    base: list[dict] = field(default_factory=list)          # лежат в базовом периоде области
    outside: list[tuple[dict, list[str]]] = field(default_factory=list)   # (наблюдение, чем не подходит)
    gaps_current: list[dict] = field(default_factory=list)  # непокрытые дни периода
    gaps_base: list[dict] = field(default_factory=list)     # непокрытые дни базового периода

    @property
    def covered(self) -> bool:
        return not self.problems and not self.gaps_current and not self.gaps_base

    @property
    def single(self) -> bool:
        """В каждом периоде ровно одно наблюдение, и оно покрывает период целиком."""
        return self.covered and len(self.current) == 1 and len(self.base) == 1


def select(scope: dict, observations: list[dict]) -> Selection:
    """Раскладывает наблюдения: в периоде области, в базовом периоде, вне области (с причиной)."""
    sel = Selection(scope=scope, problems=problems(scope))
    if sel.problems:
        return sel
    period, base = scope["period"], scope["base_period"]
    for obs in sorted(observations, key=lambda o: (o["observed_period"]["start"], o["observed_period"]["end"], o["id"])):
        why = entity_mismatches(obs, scope)
        seen = obs["observed_period"]
        if not why and inside(seen, period):
            sel.current.append(obs)
        elif not why and inside(seen, base):
            sel.base.append(obs)
        else:
            if not inside(seen, period) and not inside(seen, base):
                why.append(f"период {span(seen)} не лежит целиком ни в периоде {span(period)}, ни в базовом периоде {span(base)}")
            sel.outside.append((obs, why))
    sel.gaps_current = gaps(period, [o["observed_period"] for o in sel.current])
    sel.gaps_base = gaps(base, [o["observed_period"] for o in sel.base])
    return sel


# ---------- простыми словами ----------

def claimed(scope: dict) -> str:
    product = f"товар «{scope['product']}»" if scope["product"] is not None else "товар не назван"
    base = f" к базовому периоду {span(scope['base_period'])}" if scope["base_period"] is not None else ", базовый период не задан"
    return f"{scope['variable']}, {product}, регион {', '.join(scope['regions'])}, период {span(scope['period'])}{base}"


def _part(label: str, period: dict, found: list[dict], missing: list[dict]) -> str:
    if not found:
        return f"{label} {span(period)} — наблюдений нет"
    listed = ", ".join(f"{o['id']} ({span(o['observed_period'])})" for o in found)
    if not missing:
        return f"{label} {span(period)} — {listed}"
    lost = sum(days(g) for g in missing)
    return f"{label} {span(period)} — {listed}: покрыто {days(period) - lost} из {days(period)} дней"


def covered_text(sel: Selection) -> str:
    scope = sel.scope
    return "; ".join([_part("период", scope["period"], sel.current, sel.gaps_current),
                      _part("базовый период", scope["base_period"], sel.base, sel.gaps_base)])


def missing_text(sel: Selection) -> str:
    scope = sel.scope
    parts = []
    for label, missing in (("период", sel.gaps_current), ("базовый период", sel.gaps_base)):
        if missing:
            parts.append(f"{label}: дни {', '.join(span(g) for g in missing)}")
    if not parts:
        return ""
    return (f"наблюдений {scope['variable']} по товару «{scope['product']}», регион {', '.join(scope['regions'])}, "
            + "; ".join(parts))


def outside_text(sel: Selection) -> str:
    """Наблюдения вне области: ближайшие по числу расхождений названы, остальные посчитаны."""
    if not sel.outside:
        return ""
    ranked = sorted(sel.outside, key=lambda item: (len(item[1]), item[0]["id"]))
    shown = "; ".join(f"{obs['id']}: {', '.join(why)}" for obs, why in ranked[:NEAR_MISSES_SHOWN])
    rest = len(ranked) - NEAR_MISSES_SHOWN
    return shown + (f"; и ещё {rest}" if rest > 0 else "")


def story(sel: Selection) -> str:
    """Три ответа одним абзацем: что заявлено, что покрывают данные, чего не хватает."""
    text = f"Заявлено: {claimed(sel.scope)}. Данные набора в области: {covered_text(sel)}."
    missing = missing_text(sel)
    if missing:
        text += f" Не хватает: {missing}."
    unused = outside_text(sel)
    if unused:
        text += f" В наборе есть наблюдения вне области, в расчёт они не входят ({len(sel.outside)}): {unused}."
    return text
