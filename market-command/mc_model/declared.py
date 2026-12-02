"""Объявленная модель рынка, версия 0.3.0.

Это допущение исследования, а не утверждение о реальных рынках. «Истина внутри
объявленных семейств» означает: мир порождён функциями этого модуля с параметрами
из RANGES и шоками из SHOCK_RANGES. Ядро (W3) выводит следствия гипотез перебором
этих же функций; генератор (W2) использует их для сценариев внутри семейств.
Семейства вне модели сюда не входят и ядру не раскрываются.

Рынок однородного товара, два периода t0 и t1, постоянные предельные издержки c,
параметр поведения theta из [0, 1]: 0 — конкуренция, 1 — согласованная монополия.
Условие первого порядка: P + theta * Q * P'(Q) = c.

fam_linear_conduct — линейный спрос P = a - b*Q:
    Q = (a - c) / (b * (1 + theta)),  P = (a*theta + c) / (1 + theta)
fam_ces — спрос с постоянной эластичностью Q = A * P**(-eps), eps > 1:
    P = c * eps / (eps - theta),      Q = A * P**(-eps)
Доля маржи в цене (индекс Лернера): L = (P - c) / P.

Шоки между t0 и t1. Каждый из трёх факторов (издержки, поведение, спрос) либо не менялся, либо вырос,
либо снизился; гипотеза — одно из 27 сочетаний, включая «ничего не менялось». Величина d всегда положительна:
    cost_up:      c1 = c0 * (1 + d)          cost_down:    c1 = c0 * (1 - d)
    conduct_up:   theta1 = theta0 + d        conduct_down: theta1 = theta0 - d
    demand_up:    a1 = a0 * (1 + d)          demand_down:  a1 = a0 * (1 - d)      (для CES — то же с A)
Точка вне области модели (theta1 < 0, theta1 > 1 или рынок исчезает: a1 <= c1) в объявленную модель не входит;
проверка — функция valid().

Версия 0.3.0: шоки обоих знаков. Версии 0.1.0–0.2.0 допускали только рост издержек, усиление рыночной власти
и рост спроса. На реальных ценах Статкомитета (набор 1329, годовые окна по семи парам «товар — прямой вход»)
цена или вход снижались в 122 окнах из 334: модель 0.2.0 объявляла бы их миром вне модели.

Версия 0.2.0: добавлена нулевая гипотеза hyp_none (шоков нет). В версии 0.1.0 мир без
изменений не входил в модель, и после исключения остальных гипотез оставалась
hyp_conduct_demand, поэтому ядро отвечало «поведение изменилось» там, где ничего не
менялось (находка оценщика W2: 20 из 148 определённых ответов в мирах без шока).
"""
from __future__ import annotations

FAMILIES = ("fam_linear_conduct", "fam_ces")
FACTORS = ("cost", "conduct", "demand")
SHOCKS = tuple(f"{f}_{d}" for f in FACTORS for d in ("up", "down"))
VERSION = "0.3.0"


def _hypotheses() -> dict:
    out = {"hyp_none": ()}
    for cost in ("", "up", "down"):
        for conduct in ("", "up", "down"):
            for demand in ("", "up", "down"):
                shocks = tuple(f"{f}_{d}" for f, d in zip(FACTORS, (cost, conduct, demand)) if d)
                if shocks:
                    out["hyp_" + "_".join(shocks)] = shocks
    return out


# имя гипотезы -> кортеж шоков со знаком; не больше одного шока на фактор
HYPOTHESES = _hypotheses()

# Области параметров в периоде t0 (границы включены).
RANGES = {
    "fam_linear_conduct": {"a": (80.0, 120.0), "b": (0.5, 2.0), "c": (20.0, 50.0), "theta": (0.0, 0.5)},
    "fam_ces": {"A": (500.0, 2000.0), "eps": (1.5, 4.0), "c": (20.0, 50.0), "theta": (0.0, 0.5)},
}
# Величины шоков d > 0 (границы включены). Шока в гипотезе нет — величина равна нулю.
_MAGNITUDE = {"cost": (0.05, 0.40), "conduct": (0.10, 0.50), "demand": (0.05, 0.40)}
SHOCK_RANGES = {s: _MAGNITUDE[s.rsplit("_", 1)[0]] for s in SHOCKS}

# Измерения: переменная, как считается изменение между t0 и t1, порог перевода в исход, базовая стоимость.
# Изменение считается функцией реестра (pct_change или difference) по наблюдениям [t1, t0],
# исход — функцией outcome_set_sign с порогами из записи измерения.
MEASUREMENTS = (
    {"id": "msr_retail_price", "variable": "retail_price", "change": "pct_change", "dead_zone": 1.0,
     "unit": "UZS/кг", "change_unit": "процент", "cost": 0},
    {"id": "msr_upstream_cost", "variable": "upstream_cost", "change": "pct_change", "dead_zone": 1.0,
     "unit": "UZS/кг", "change_unit": "процент", "cost": 2},
    {"id": "msr_sales_volume", "variable": "sales_volume", "change": "pct_change", "dead_zone": 1.0,
     "unit": "тонн", "change_unit": "процент", "cost": 5},
    {"id": "msr_margin_share", "variable": "margin_share", "change": "difference", "dead_zone": 0.005,
     "unit": "доля", "change_unit": "доля", "cost": 8},
)

# Единственный вопрос учебных и оценочных сценариев.
QUESTION = {
    "id": "q_conduct",
    "text": "Изменилось ли поведение продавцов между периодами?",
    "answers": [
        {"label": "conduct_changed", "text": "Поведение продавцов изменилось",
         "hypothesis_ids": [h for h, s in HYPOTHESES.items() if any(x.startswith("conduct_") for x in s)]},
        {"label": "conduct_unchanged", "text": "Поведение продавцов не менялось",
         "hypothesis_ids": [h for h, s in HYPOTHESES.items() if not any(x.startswith("conduct_") for x in s)]},
    ],
}


def equilibrium(family: str, p: dict) -> dict:
    """Равновесие периода: цена, объём, издержки, доля маржи."""
    c, theta = p["c"], p["theta"]
    if not 0.0 <= theta <= 1.0 or c <= 0:
        raise ValueError("параметры вне области модели")
    if family == "fam_linear_conduct":
        a, b = p["a"], p["b"]
        if a <= c or b <= 0:
            raise ValueError("линейное семейство требует a > c и b > 0")
        price = (a * theta + c) / (1.0 + theta)
        volume = (a - c) / (b * (1.0 + theta))
    elif family == "fam_ces":
        big_a, eps = p["A"], p["eps"]
        if eps <= 1.0 or big_a <= 0:
            raise ValueError("семейство CES требует eps > 1 и A > 0")
        price = c * eps / (eps - theta)
        volume = big_a * price ** (-eps)
    else:
        raise ValueError(f"семейство не объявлено: {family}")
    return {"retail_price": price, "upstream_cost": c, "sales_volume": volume, "margin_share": (price - c) / price}


def _signed(shocks: dict) -> dict:
    """Знаковая величина каждого фактора: {'cost': +d или -d, ...}. Величины шоков неотрицательны."""
    unknown = set(shocks) - set(SHOCKS)
    if unknown:
        raise ValueError(f"шок не объявлен: {sorted(unknown)}")
    if any(d < 0 for d in shocks.values()):
        raise ValueError("величина шока задаётся неотрицательным числом; направление — в имени шока")
    out = {}
    for f in FACTORS:
        up, down = shocks.get(f"{f}_up", 0.0), shocks.get(f"{f}_down", 0.0)
        if up and down:
            raise ValueError(f"фактор {f} не может одновременно расти и снижаться")
        out[f] = up - down
    return out


def apply_shocks(family: str, p: dict, shocks: dict) -> dict:
    """Параметры периода t1. shocks: {'cost_up': d, 'demand_down': d, ...}; отсутствующий шок равен нулю."""
    d = _signed(shocks)
    q = dict(p)
    q["c"] = p["c"] * (1.0 + d["cost"])
    q["theta"] = p["theta"] + d["conduct"]
    key = "a" if family == "fam_linear_conduct" else "A"
    q[key] = p[key] * (1.0 + d["demand"])
    return q


def valid(family: str, p0: dict, shocks: dict) -> bool:
    """Входит ли мир в объявленную модель: равновесие существует в обоих периодах."""
    try:
        equilibrium(family, p0)
        equilibrium(family, apply_shocks(family, p0, shocks))
    except ValueError:
        return False
    return True


def observables(family: str, p0: dict, shocks: dict) -> dict:
    """Значения каждой переменной в t0 и t1: {'retail_price': (v0, v1), ...}."""
    e0, e1 = equilibrium(family, p0), equilibrium(family, apply_shocks(family, p0, shocks))
    return {k: (e0[k], e1[k]) for k in e0}


def true_answer(shocks: dict) -> str:
    """Истинный ответ на вопрос q_conduct для мира с заданными шоками."""
    return "conduct_changed" if _signed(shocks)["conduct"] != 0.0 else "conduct_unchanged"
