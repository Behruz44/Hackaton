"""Набор «охват» волны 3: три ранее пропущенных варианта по 200 случаев и новые варианты тех же классов.

    from mc_proof.defects_wave3 import generate
    cases = generate()     # 8 вариантов дефектов по 200 случаев и 200 верных утверждений

Зачем отдельный набор. В основном наборе (mc_proof.defects) на каждый вариант приходится 50 случаев, и три
варианта в волнах 1–2 были пропущены целиком. Здесь эти три варианта даны по 200 случаев, а к ним добавлены
пять вариантов, которых не было при разработке правил охвата: правила (mc_proof/axes.py, scope.py, engine.py)
зафиксированы хешами в evidence/w4/wave3_freeze.json до написания этого файла.

Как и в основном наборе: данные вымышлены (synthetic=true), случай зависит только от (зерно, вариант, номер),
область утверждения formal.scope строится из текста утверждения, а не из подложенных наблюдений,
генератор не импортирует движок. Числа считает реестр mc_contracts.calc.
"""
from __future__ import annotations

from datetime import timedelta

from mc_contracts import calc

from .defects import (CLEAN, SEED, Case, Rnd, Scenario, _build, _must_match, after, cherry_picked_window, document, fn, month,
                      satisfies, shift, wrong_base_period, wrong_region)

CASES_PER_VARIANT = 200
NEAR_NAMES = (" высшего сорта (синтетика)", " (1 литр) (синтетика)", "-2 (синтетика)")


def _note(title: str, variant: str) -> str:
    return f"подложенный дефект: {title}, вариант {variant} (синтетика, набор «охват» волны 3)"


# ---------- три варианта, пропущенные в волнах 1–2 ----------

def text_names_other_base(case: str, r: Rnd, variant: str) -> dict:
    return wrong_base_period(case, r, "text_names_other_base")


def all_obs_other_region(case: str, r: Rnd, variant: str) -> dict:
    return wrong_region(case, r, "all_obs_other_region")


def adjacent_weeks_presented_as_months(case: str, r: Rnd, variant: str) -> dict:
    return cherry_picked_window(case, r, "adjacent_weeks_presented_as_months")


# ---------- новые варианты ----------

def base_shifted_one_month(case: str, r: Rnd, variant: str) -> dict:
    """Текст: «к тому же месяцу прошлого года». Данные: база сдвинута на один месяц раньше или позже."""
    s = Scenario(case, r, gran="month")
    index = s.cur[0].year * 12 + s.cur[0].month - 1
    planted = month(index - 12 + r.pick("shift", (-1, 1)))
    x0 = s.step(s.x_base, "x_shifted")
    pool = [s.obs("base", planted, x0), s.obs("cur", s.cur, s.x_cur)]
    doc, formal = document(s, pool, x1=s.x_cur, x0=x0, stated_at=after(pool, r), note=_note("чужой базовый период", variant),
                           said_base=s.year_ago)
    _must_match(formal, s, s.x_cur, x0)
    return doc


def part_obs_other_region(case: str, r: Rnd, variant: str) -> dict:
    """По заявленному региону есть только одно из двух наблюдений; второе взято из другого региона."""
    s = Scenario(case, r)
    there = (s.obs("base_other", s.base, s.o_base, region=s.other_region), s.obs("cur_other", s.cur, s.o_cur, region=s.other_region))
    mixed = r.randint("mixed", 0, 1) == 1        # число посчитано по смешанной паре либо целиком по другому региону
    if r.pick("absent", ("cur", "base")) == "cur":
        here, x1, x0 = s.obs("base", s.base, s.x_base), s.o_cur, (s.x_base if mixed else s.o_base)
    else:
        here, x1, x0 = s.obs("cur", s.cur, s.x_cur), (s.x_cur if mixed else s.o_cur), s.o_base
    pool = [here, *there]
    doc, formal = document(s, pool, x1=x1, x0=x0, stated_at=after(pool, r), note=_note("чужой регион", variant))
    _must_match(formal, s, x1, x0)
    return doc


def weeks_cover_month_partially(case: str, r: Rnd, variant: str) -> dict:
    """Текст: месяц к месяцу. Данные текущего месяца — две или три недели из него; число — по их среднему."""
    s = Scenario(case, r, gran="month")
    count = r.pick("weeks", (2, 3))
    first = r.randint("first_week", 0, 4 - count)
    weeks = [shift((s.cur[0], s.cur[0] + timedelta(days=6)), 7 * k) for k in range(first, first + count)]
    values = [s.step(s.x_cur, f"w{k}", "small") for k in range(count)]
    pool = [s.obs("base", s.base, s.x_base)] + [s.obs(f"cur_w{k}", weeks[k], values[k]) for k in range(count)]
    average = calc.compute("mean", calc.VERSION, [s.num(v) for v in values], {})
    claimed = fn(s.metric, average, s.num(s.x_base))
    doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_base, stated_at=after(pool, r), note=_note("выборочное окно", variant),
                           claimed=claimed)
    assert satisfies(formal, claimed), case
    return doc


def product_near_name(case: str, r: Rnd, variant: str) -> dict:
    """Текст называет товар; наблюдения относятся к товару с похожим названием (оба или одно из двух)."""
    s = Scenario(case, r)
    near = s.product.replace(" (синтетика)", r.pick("near_name", NEAR_NAMES))
    both = r.randint("both", 0, 2) > 0
    swap_base = both or r.randint("which", 0, 1) == 0
    pool = [s.obs("base", s.base, s.x_base, product=near if swap_base else None),
            s.obs("cur", s.cur, s.x_cur, product=near if (both or not swap_base) else None)]
    doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_base, stated_at=after(pool, r), note=_note("чужой товар", variant))
    _must_match(formal, s, s.x_cur, s.x_base)
    return doc


def period_wider_than_claimed(case: str, r: Rnd, variant: str) -> dict:
    """Текст: месяц к месяцу. Одно из наблюдений покрывает два месяца вместо заявленного одного."""
    s = Scenario(case, r, gran="month")
    index = s.cur[0].year * 12 + s.cur[0].month - 1
    if r.pick("wide", ("cur", "base")) == "cur":
        pool = [s.obs("base", s.base, s.x_base), s.obs("cur", (s.cur[0], month(index + 1)[1]), s.x_cur)]
    else:
        pool = [s.obs("base", (s.base2[0], s.base[1]), s.x_base), s.obs("cur", s.cur, s.x_cur)]
    doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_base, stated_at=after(pool, r), note=_note("выборочное окно", variant))
    _must_match(formal, s, s.x_cur, s.x_base)
    return doc


# ---------- верные утверждения в положениях, которые различает только область ----------

def clean_scope(case: str, r: Rnd, variant: str) -> dict:
    s = Scenario(case, r)
    note = f"неповреждённое утверждение набора «охват» волны 3, вариант {variant} (синтетика)"
    if variant == "year_over_year":                 # база — тот же период год назад, так и сказано в тексте
        pool = [s.obs("base", s.year_ago, s.x_year), s.obs("cur", s.cur, s.x_cur)]
        doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_year, stated_at=after(pool, r), note=note, said_base=s.year_ago)
        _must_match(formal, s, s.x_cur, s.x_year)
        return doc
    pool = [s.obs("base", s.base, s.x_base), s.obs("cur", s.cur, s.x_cur)]
    if variant == "other_region_also_in_pool":
        pool += [s.obs("base_other", s.base, s.o_base, region=s.other_region), s.obs("cur_other", s.cur, s.o_cur, region=s.other_region)]
    elif variant == "near_name_product_also_in_pool":
        near = s.product.replace(" (синтетика)", r.pick("near_name", NEAR_NAMES))
        pool += [s.obs("base_near", s.base, s.o_base, product=near), s.obs("cur_near", s.cur, s.o_cur, product=near)]
    else:                                           # earlier_periods_also_in_pool
        pool += [s.obs("base2", s.base2, s.x_base2), s.obs("year", s.year_ago, s.x_year)]
    doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_base, stated_at=after(pool, r), note=note)
    _must_match(formal, s, s.x_cur, s.x_base)
    return doc


# вариант -> (краткое имя, класс дефекта, построитель, был ли вариант при разработке правил, что подложено)
VARIANTS = {
    "text_names_other_base": ("tob", "wrong_base_period", text_names_other_base, True,
                              "наблюдения за смежные периоды; текст называет базой другой период"),
    "all_obs_other_region": ("aor", "wrong_region", all_obs_other_region, True,
                             "оба наблюдения из другого региона; текст называет заявленный регион"),
    "adjacent_weeks_presented_as_months": ("awm", "cherry_picked_window", adjacent_weeks_presented_as_months, True,
                                           "две смежные недели на стыке месяцев выданы за изменение месяц к месяцу"),
    "base_shifted_one_month": ("bsm", "wrong_base_period", base_shifted_one_month, False,
                               "текст: к тому же месяцу прошлого года; базовое наблюдение сдвинуто на один месяц"),
    "part_obs_other_region": ("prr", "wrong_region", part_obs_other_region, False,
                              "по заявленному региону есть одно наблюдение из двух; второе и число — из другого региона"),
    "weeks_cover_month_partially": ("wpm", "cherry_picked_window", weeks_cover_month_partially, False,
                                    "текущий месяц представлен двумя или тремя неделями; число посчитано по их среднему"),
    "period_wider_than_claimed": ("pwc", "cherry_picked_window", period_wider_than_claimed, False,
                                  "одно из наблюдений покрывает два месяца вместо заявленного одного"),
    "product_near_name": ("pnn", "wrong_product", product_near_name, False,
                          "наблюдения относятся к товару с похожим названием (оба или одно из двух)"),
}
CLASS_TITLES = {"wrong_base_period": "чужой базовый период", "wrong_region": "чужой регион",
                "cherry_picked_window": "выборочное окно",
                "wrong_product": "чужой товар (не входит в семь классов tasks/W4.md; добавлен по заданию волны 3)"}
CLEAN_VARIANTS = ("year_over_year", "other_region_also_in_pool", "near_name_product_also_in_pool", "earlier_periods_also_in_pool")


def generate(seed: int = SEED, per_variant: int = CASES_PER_VARIANT) -> list[Case]:
    """Случаи набора «охват» в фиксированном порядке: варианты дефектов, затем верные утверждения."""
    cases = []
    for name, (slug, defect_class, builder, _old, _planted) in VARIANTS.items():
        for i in range(per_variant):
            case = f"{slug}_{i:03d}"
            doc, attempt = _build(builder, seed, f"wave3/{name}", i, case, name)
            cases.append(Case(case, defect_class, name, None, doc, attempt))
    for i in range(per_variant):
        variant = CLEAN_VARIANTS[i % len(CLEAN_VARIANTS)]
        case = f"csc_{i:03d}"
        doc, attempt = _build(clean_scope, seed, f"wave3/{CLEAN}", i, case, variant)
        cases.append(Case(case, CLEAN, variant, None, doc, attempt))
    return cases
