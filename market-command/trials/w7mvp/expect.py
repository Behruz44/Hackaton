"""W7, шаг 1: ожидания. Пишутся ДО вызова проверяемых функций, только из сырого файла и правил ядра (docs).

Не импортирует mc_mvp и пакеты mc_*. Результат — файлы в evidence/w7/mvp/expectations/ и манифест с sha256.
Запуск: python3 trials/w7mvp/expect.py
"""
from __future__ import annotations

import copy
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import importlib.util


def _sib(name):
    """Соседний модуль W7 по пути файла (без import-инструкции: каталог trials/w7mvp не пакет)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

L = _sib("w7lib")

RULES_VERSION = "w7-expect-1"


def dec(x: Fraction) -> str:
    return repr(float(x))


def dump(path: Path, obj) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(data)
    return L.sha256_bytes(data)


# =====================================================================================================
# F1. Каталог
# =====================================================================================================

def unit_rule(name_ru: str) -> str:
    """Единица ряда: общая единица набора — «в сумах за кг» (метаданные), но в названии позиции единица названа
    прямо («(1 литр)», «(10 штук)») и она главнее."""
    if "(1 литр)" in name_ru:
        return "сум/л"
    if "(10 штук)" in name_ru:
        return "сум/10 шт"
    return "сум/кг"


def expect_f1(meta, data, order):
    series = []
    for name in order:
        vals = data[name]["vals"]
        months = sorted(vals)
        have = [m for m in months if vals[m] is not None]
        first, last = have[0], have[-1]
        inside = [m for m in L.month_range(first, last) if vals.get(m) is None]
        series.append({"name_ru": name, "name_uz_raw": data[name]["name_uz"], "unit": unit_rule(name),
                       "first": first, "last": last, "n_obs": len(have), "missing_inside": len(inside),
                       "missing_periods": inside, "months_in_file": len(months),
                       "values": {m: dec(vals[m]) for m in have}})
    return {"n_series": len(series), "series": series,
            "rules": ["значение 0 в файле = цены нет (сезонный пропуск)",
                      "periods = первый и последний месяц с положительным значением",
                      "missing = месяцы между первым и последним наблюдением без значения (ведущие и хвостовые нули не считаются)",
                      "единица берётся из названия позиции, иначе «сум/кг»"],
            "total_cells": sum(len(s["values"]) + s["missing_inside"] for s in series),
            "meta_unit_ru": next((e["value_ru"] for e in meta if e["name_ru"] == "Единица измерения"), None)}


# =====================================================================================================
# F5. Правило проверки утверждения (моё, из mc_proof/axes.md: FC-5, CM-3..CM-5, SEL; и подсказок формы)
# =====================================================================================================

SNAP_FIRST, SNAP_LAST = "2021-01", "2026-10"


def span(claim, a, b):
    lo = claim[a]
    hi = claim.get(b) or lo
    return lo, hi


def tolerance_of(claim, unit_kind) -> Fraction:
    if claim.get("tolerance") is not None:
        return L.fr(claim["tolerance"])
    q = claim.get("qualifier") or "about"
    if q != "about":
        return Fraction(0)
    d = L.decimals_of(claim["magnitude"]) if claim.get("magnitude") is not None else 0
    return Fraction(1, 2) / Fraction(10) ** d


def satisfied(claim, x: Fraction, tol: Fraction) -> bool:
    d = claim["direction"]
    q = claim.get("qualifier") or "about"
    mag = L.fr(claim["magnitude"]) if claim.get("magnitude") is not None else Fraction(0)
    signed = Fraction(0) if mag == 0 else (mag if d == "up" else -mag)
    if d == "same" or q == "about":
        return abs(x - signed) <= tol
    if q == "at_least":
        return x >= signed - tol if d == "up" else x <= signed + tol
    # at_most: направление то же, величина не больше названной
    lo, hi = (Fraction(0), mag) if d == "up" else (-mag, Fraction(0))
    return lo - tol <= x <= hi + tol


def f5_expected(claim: dict, data) -> dict:
    """Ожидаемый итог формы: {'final': refused|supported_within_limits|refuted|non_identifiable, 'x': число или None}."""
    a_lo, a_hi = span(claim, "period_a", "period_a_to")
    b_lo, b_hi = span(claim, "period_b", "period_b_to")
    prod = claim["product"]
    A, B = list(L.month_range(a_lo, a_hi)), list(L.month_range(b_lo, b_hi))
    covered = (prod in data and (claim.get("region") in (None, "Республика Узбекистан"))
               and len(A) == 1 and len(B) == 1
               and data[prod]["vals"].get(A[0]) is not None and data[prod]["vals"].get(B[0]) is not None)
    if not covered:
        return {"final": "non_identifiable", "x": None}
    a, b = data[prod]["vals"][A[0]], data[prod]["vals"][B[0]]
    kind = "percent" if claim["unit"] == "percent" else "absolute"
    x = (a - b) / b * 100 if kind == "percent" else a - b
    tol = tolerance_of(claim, kind)
    return {"final": "supported_within_limits" if satisfied(claim, x, tol) else "refuted", "x": dec(x),
            "x_exact": f"{x.numerator}/{x.denominator}", "tol": dec(tol)}


def exact_margin(claim, x: Fraction, tol: Fraction) -> Fraction:
    """Расстояние до границы допуска в точной арифметике (для пометки «граничных» случаев)."""
    d, q = claim["direction"], claim.get("qualifier") or "about"
    mag = L.fr(claim["magnitude"]) if claim.get("magnitude") is not None else Fraction(0)
    signed = Fraction(0) if mag == 0 else (mag if d == "up" else -mag)
    if d == "same" or q == "about":
        return abs(abs(x - signed) - tol)
    if q == "at_least":
        return abs(x - (signed - tol)) if d == "up" else abs(x - (signed + tol))
    lo, hi = (Fraction(0), mag) if d == "up" else (-mag, Fraction(0))
    return min(abs(x - (lo - tol)), abs(x - (hi + tol)))


def build_f5_cases(data):
    cases = []

    def add(group, cid, claim, expect=None, note=""):
        e = expect if expect is not None else f5_expected(claim, data)
        cases.append({"id": cid, "group": group, "claim": claim, "expect": e, "note": note})

    base = [
        ("Картофель", "2026-10", "2026-09"), ("Говядина", "2026-03", "2025-03"), ("Сахар песок", "2026-08", "2025-08"),
        ("Яйца (10 штук)", "2025-12", "2025-11"), ("Молоко свежее (1 литр)", "2026-06", "2026-05"),
        ("Рис", "2022-01", "2021-12"), ("Огурцы", "2026-06", "2026-05"), ("Помидоры", "2026-07", "2026-06"),
        ("Масло подсолнечное (1 литр)", "2026-10", "2025-10"), ("Хлеб пшеничный из муки 1-го сорта", "2026-10", "2026-09"),
        ("Лук репчатый", "2024-08", "2024-07"), ("Мука пшеничная высшего сорта", "2026-01", "2025-01"),
    ]
    unit_abs = {"сум/кг": "сум/кг", "сум/л": "сум/л", "сум/10 шт": "сум/10 шт"}
    for i, (p, a, b) in enumerate(base, 1):
        va, vb = data[p]["vals"][a], data[p]["vals"][b]
        x = (va - vb) / vb * 100
        diff = va - vb
        sign = "up" if x > 0 else "down"
        opp = "down" if x > 0 else "up"
        mag2 = f"{abs(float(x)):.2f}"
        mk = lambda **kw: {"product": p, "period_a": a, "period_b": b, **kw}  # noqa: E731
        t = f"F5-{i:02d}"
        add("percent_true", t + "a", mk(direction=sign, magnitude=mag2, unit="percent"), note="верное число, допуск по умолчанию")
        add("percent_dir_false", t + "b", mk(direction=opp, magnitude=mag2, unit="percent"), note="число верно, направление обратное")
        add("percent_mag_false", t + "c", mk(direction=sign, magnitude=f"{abs(float(x)) + 7:.1f}", unit="percent", tolerance=0.5),
            note="величина на 7 пунктов больше")
        add("percent_at_least", t + "d", mk(direction=sign, magnitude=int(abs(float(x))), unit="percent", qualifier="at_least"),
            note="порог ниже факта")
        add("percent_at_least_false", t + "e", mk(direction=sign, magnitude=int(abs(float(x))) + 3, unit="percent", qualifier="at_least"),
            note="порог выше факта")
        add("percent_at_most", t + "f", mk(direction=sign, magnitude=int(abs(float(x))) + 2, unit="percent", qualifier="at_most"),
            note="не более, факт внутри")
        add("percent_at_most_false", t + "g", mk(direction=sign, magnitude=max(0, int(abs(float(x))) - 2), unit="percent", qualifier="at_most"),
            note="не более, факт выше")
        add("absolute", t + "h", mk(direction="up" if diff > 0 else "down", magnitude=int(abs(round(float(diff)))), unit="absolute"),
            note="сумы, допуск по умолчанию 0,5")
        add("absolute_unit_text", t + "i", mk(direction="up" if diff > 0 else "down", magnitude=int(abs(round(float(diff)))) + 100,
                                              unit=unit_abs[{"Молоко свежее (1 литр)": "сум/л", "Яйца (10 штук)": "сум/10 шт",
                                                             "Масло подсолнечное (1 литр)": "сум/л"}.get(p, "сум/кг")]),
            note="сумы, единица названа текстом, величина заведомо мимо")
        add("same", t + "j", mk(direction="same", unit="percent"), note="«не изменилась»: допуск 0,5 при величине 0")
    # запятая как десятичный знак в строке
    add("string_comma", "F5-S1", {"product": "Картофель", "period_a": "2026-10", "period_b": "2026-09", "direction": "up",
                                  "magnitude": "3,2", "unit": "percent", "tolerance": "10"},
        note="величина и допуск строкой с запятой")

    # заведомо неопределённые
    add("non_identifiable", "F5-N1", {"product": "Арбуз", "period_a": "2026-03", "period_b": "2026-02", "direction": "down",
                                      "magnitude": 4, "unit": "percent"}, note="оба месяца пропущены")
    add("non_identifiable", "F5-N2", {"product": "Арбуз", "period_a": "2026-05", "period_b": "2026-04", "direction": "up",
                                      "magnitude": 4, "unit": "percent"}, note="база пропущена, период A есть")
    add("non_identifiable", "F5-N3", {"product": "Банан", "period_a": "2026-10", "period_b": "2026-09", "direction": "up",
                                      "magnitude": 5, "unit": "percent"}, note="товара нет в каталоге")
    add("non_identifiable", "F5-N4", {"product": "Картофель", "period_a": "2026-08", "period_a_to": "2026-10", "period_b": "2025-08",
                                      "period_b_to": "2025-10", "direction": "up", "magnitude": 5, "unit": "percent"},
        note="периоды из трёх месяцев: CM-5 (несколько наблюдений в периоде)")
    add("non_identifiable", "F5-N5", {"product": "Картофель", "period_a": "2026-10", "period_a_to": "2026-11", "period_b": "2026-09",
                                      "direction": "up", "magnitude": 5, "unit": "percent"}, note="период A частично вне снимка")
    add("non_identifiable", "F5-N6", {"product": "Ячмень", "period_a": "2021-06", "period_b": "2021-05", "direction": "up",
                                      "magnitude": 5, "unit": "percent"}, note="ряд начинается с 2022-01")
    add("non_identifiable", "F5-N7", {"product": "Крупа манная", "period_a": "2026-10", "period_b": "2026-09", "direction": "up",
                                      "magnitude": 5, "unit": "percent"}, note="хвостовой пропуск ряда")
    add("non_identifiable", "F5-N8", {"product": "Картофель", "region": "Самаркандская область", "period_a": "2026-10",
                                      "period_b": "2026-09", "direction": "up", "magnitude": 5, "unit": "percent"},
        note="региона нет в снимке")
    add("non_identifiable", "F5-N9", {"product": "картофель", "period_a": "2026-10", "period_b": "2026-09", "direction": "up",
                                      "magnitude": 5, "unit": "percent"}, note="название не из каталога (регистр)")
    add("non_identifiable", "F5-N10", {"product": "Картофель", "period_a": "2026-10", "period_b": "2025-09", "period_b_to": "2025-10",
                                       "direction": "up", "magnitude": 5, "unit": "percent"}, note="база из двух месяцев")

    # заведомо отказ (ошибка формы / период целиком вне снимка / пересечение)
    R = "refused"
    ok = {"product": "Картофель", "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 5, "unit": "percent"}
    for cid, patch, note in [
        ("F5-R1", {"foo": 1}, "неизвестное поле"),
        ("F5-R2", {"period_a": "2026-13"}, "несуществующий месяц"),
        ("F5-R3", {"period_a": "2027-01"}, "период A целиком вне снимка"),
        ("F5-R4", {"period_b": "2020-12"}, "период B целиком вне снимка"),
        ("F5-R5", {"period_b": "2026-10"}, "периоды совпадают"),
        ("F5-R6", {"magnitude": -5}, "отрицательная величина"),
        ("F5-R7", {"magnitude": 1001}, "величина больше 1000%"),
        ("F5-R8", {"direction": "down", "magnitude": 150}, "снижение больше 100%"),
        ("F5-R9", {"unit": "сум/л"}, "единица не подходит к товару"),
        ("F5-R10", {"direction": "sideways"}, "направление вне списка"),
        ("F5-R11", {"product": ""}, "товар не выбран"),
        ("F5-R12", {"tolerance": 11}, "допуск больше 10 процентных пунктов"),
        ("F5-R13", {"magnitude": "abc"}, "величина не число"),
        ("F5-R14", {"period_a": "2024-01", "period_a_to": "2025-02"}, "период длиннее 12 месяцев"),
        ("F5-R15", {"period_a": "2026-10", "period_a_to": "2026-08", "period_b": "2025-01"}, "конец раньше начала"),
        ("F5-R16", {"direction": "same", "magnitude": 5}, "«не изменилась» с величиной не 0"),
    ]:
        add("refused", cid, {**ok, **patch}, expect={"final": R, "x": None}, note=note)
    add("refused", "F5-R17", "не словарь", expect={"final": R, "x": None}, note="вход не словарь")

    # граничные случаи в точной десятичной арифметике (отдельная группа; см. правила в манифесте)
    for p, a, b in [("Картофель", "2026-10", "2026-09"), ("Мука пшеничная высшего сорта", "2026-01", "2025-01"),
                    ("Говядина", "2026-03", "2025-03")]:
        d = data[p]["vals"][a] - data[p]["vals"][b]
        sgn = "up" if d > 0 else "down"
        ad = abs(d)
        def S(v):  # десятичная строка
            return format(Decimal(v.numerator) / Decimal(v.denominator), "f")
        t = f"F5-B-{p[:4]}"
        cl = lambda **kw: {"product": p, "period_a": a, "period_b": b, "unit": "absolute", **kw}  # noqa: E731
        if abs(d) > 5:
            add("boundary", t + "1", cl(direction=sgn, magnitude=S(ad + Fraction(1, 10)), qualifier="about", tolerance="0.1"),
                note="|x-v| = допуск ровно")
            add("boundary", t + "2", cl(direction=sgn, magnitude=S(ad), qualifier="at_least", tolerance="0"), note="x = порогу ровно")
            add("boundary", t + "3", cl(direction=sgn, magnitude=S(ad), qualifier="at_most", tolerance="0"), note="x = верхней границе ровно")
            add("boundary", t + "4", cl(direction=sgn, magnitude=S(ad - Fraction(1, 10)), qualifier="about", tolerance="0.1"),
                note="|x-v| = допуск ровно, с другой стороны")
            add("boundary", t + "5", cl(direction=sgn, magnitude=S(ad + Fraction(1, 10)), qualifier="at_least", tolerance="0.1"),
                note="x = v - допуск ровно")
    return cases


# =====================================================================================================
# F5: тексты
# =====================================================================================================

def text_cases():
    T = []

    def t(cid, lang, text, fields, unparsed=(), note=""):
        T.append({"id": cid, "lang": lang, "text": text, "fields": fields, "unparsed": list(unparsed), "note": note})

    t("T01", "ru", "Цена картофеля в октябре 2026 года выросла на 5,2% по сравнению с сентябрём 2026 года.",
      {"product": "Картофель", "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 5.2, "unit": "percent"})
    t("T02", "ru", "Говядина в марте 2026 года подешевела на 3 процента относительно марта 2025 года.",
      {"product": "Говядина", "period_a": "2026-03", "period_b": "2025-03", "direction": "down", "magnitude": 3, "unit": "percent"})
    t("T03", "ru", "Сахар в августе 2026 года стоил примерно на 8% дороже, чем в августе 2025 года.",
      {"product": "Сахар песок", "period_a": "2026-08", "period_b": "2025-08", "direction": "up", "magnitude": 8, "unit": "percent",
       "qualifier": "about"})
    t("T04", "ru", "Цена на яйца в сентябре 2026 года не менее чем на 4% выше, чем в сентябре 2025 года.",
      {"product": "Яйца (10 штук)", "period_a": "2026-09", "period_b": "2025-09", "direction": "up", "magnitude": 4, "unit": "percent",
       "qualifier": "at_least"})
    t("T05", "ru", "Цена на молоко в июле 2026 года не изменилась по сравнению с июнем 2026 года.",
      {"product": "Молоко свежее (1 литр)", "period_a": "2026-07", "period_b": "2026-06", "direction": "same"},
      unparsed=["magnitude", "unit"], note="для «не изменилась» единица и величина не названы")
    t("T06", "ru", "Цена на картофель выросла на 10% по сравнению с сентябрём.",
      {"product": "Картофель", "direction": "up", "magnitude": 10, "unit": "percent"}, unparsed=["period_a", "period_b"],
      note="месяцы без года не угадываются")
    t("T07", "ru", "Цена на рис и пшеницу в октябре 2026 года выросла на 3% по сравнению с сентябрём 2026 года.",
      {"period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 3, "unit": "percent"}, unparsed=["product"],
      note="два товара: неоднозначно")
    t("T08", "ru", "Цена на хлеб пшеничный из муки 1-го сорта в октябре 2026 года снизилась не более чем на 2% по сравнению с октябрём 2025 года.",
      {"product": "Хлеб пшеничный из муки 1-го сорта", "period_a": "2026-10", "period_b": "2025-10", "direction": "down",
       "magnitude": 2, "unit": "percent", "qualifier": "at_most"})
    t("T09", "ru", "Цена огурцов в июне 2026 года выросла на 1200 сум за кг по сравнению с маем 2026 года.",
      {"product": "Огурцы", "period_a": "2026-06", "period_b": "2026-05", "direction": "up", "magnitude": 1200, "unit": "absolute"})
    t("T10", "ru", "Цена бананов в октябре 2026 года выросла на 5% по сравнению с сентябрём 2026 года.",
      {"period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 5, "unit": "percent"}, unparsed=["product"],
      note="товара нет в каталоге: не подставлять чужой")
    t("T11", "ru", "Цена на картофель в октябре 2026 года не выросла на 5% по сравнению с сентябрём 2026 года.",
      {"product": "Картофель", "period_a": "2026-10", "period_b": "2026-09", "magnitude": 5, "unit": "percent"}, unparsed=["direction"],
      note="отрицание не разрешается догадкой: направление пустое")
    t("T12", "ru", "Лук в январе 2026 года подорожал на 12,5% к январю 2025 года.",
      {"product": "Лук репчатый", "period_a": "2026-01", "period_b": "2025-01", "direction": "up", "magnitude": 12.5, "unit": "percent"})
    t("U01", "uz", "2026-yil oktyabrda kartoshka narxi 2026-yil sentyabrga nisbatan 5,2 foizga oshdi.",
      {"product": "Картофель", "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 5.2, "unit": "percent"})
    t("U02", "uz", "Piyoz narxi 2026-yil avgustda 2025-yil avgustga nisbatan taxminan 6 foizga kamaydi.",
      {"product": "Лук репчатый", "period_a": "2026-08", "period_b": "2025-08", "direction": "down", "magnitude": 6, "unit": "percent",
       "qualifier": "about"})
    t("U03", "uz", "Tuxum narxi 2026-yil iyunda 2026-yil mayga nisbatan kamida 3 foizga oshdi.",
      {"product": "Яйца (10 штук)", "period_a": "2026-06", "period_b": "2026-05", "direction": "up", "magnitude": 3, "unit": "percent",
       "qualifier": "at_least"})
    t("U04", "uz", "Guruch narxi 2026-yil martda 2026-yil fevralga nisbatan oʻzgarmadi.",
      {"product": "Рис", "period_a": "2026-03", "period_b": "2026-02", "direction": "same"}, unparsed=["magnitude", "unit"])
    t("U05", "uz", "Sut narxi sentyabrda oshdi.",
      {"product": "Молоко свежее (1 литр)", "direction": "up"}, unparsed=["period_a", "period_b", "magnitude", "unit"],
      note="месяц без года, второго периода и величины нет")
    t("U06", "uz", "Shakar narxi 2026-yil oktyabrda 2026-yil sentyabrga nisbatan koʻpi bilan 2 foizga oshdi.",
      {"product": "Сахар песок", "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 2, "unit": "percent",
       "qualifier": "at_most"})
    t("U07", "uz", "Goʻsht narxi 2026-yil oktyabrda 2026-yil sentyabrga nisbatan 4 foizga oshdi.",
      {"period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 4, "unit": "percent"}, unparsed=["product"],
      note="«goʻsht» (мясо) без вида: неоднозначно")
    t("U08", "uz", "Sabzi narxi 2026-yil iyulda 2026-yil iyunga nisbatan 15 foizga arzonlashdi.",
      {"product": "Морковь", "period_a": "2026-07", "period_b": "2026-06", "direction": "down", "magnitude": 15, "unit": "percent"})
    return T


# =====================================================================================================
# F6
# =====================================================================================================

F6_BASE = {"product": "тест-товар (синтетика W7)", "region": "region_a", "period_start": "2026-10-01", "period_end": "2026-10-31",
           "population": "синтетическая совокупность W7", "stated_by": "вымышленный поставщик W7", "data_kind": "synthetic",
           "frame_committed_before_seed": "yes", "sample_matches_draw": "yes",
           "checked_at": "2026-12-01T09:00:00Z", "stated_at": "2026-11-20T09:00:00Z"}

F6_CONFIGS = [  # tau, T1, N0, alpha, family
    ("c01", 0.2, 100, 9500, 0.05, 1), ("c02", 0.1, 50, 2000, 0.05, 1), ("c03", 0.3, 7, 300, 0.05, 1),
    ("c04", 0.05, 400, 5000, 0.01, 1), ("c05", 0.25, 12, 150, 0.1, 2), ("c06", 0.5, 10, 500, 0.05, 1),
    ("c07", 0.02, 1000, 20000, 0.05, 5), ("c08", 0.15, 33, 800, 0.05, 3), ("c09", 0.2, 100, 9500, 0.05, 2),
    ("c10", 0.6, 3, 60, 0.05, 1), ("c11", 0.1, 9, 100, 0.05, 1), ("c12", 0.9, 5, 1000, 0.05, 1),
]


def build_f6():
    plan, checks = [], []
    for cid, tau, T1, N0, alpha, fam in F6_CONFIGS:
        level = Fraction(str(alpha)) / fam
        ms = L.m_star(tau, T1)
        dec_ms = Fraction(str(tau)) * T1 / (1 - Fraction(str(tau)))
        for planned in (0, 1, 3):
            if ms + 1 <= planned:
                plan.append({"id": f"{cid}-p{planned}", "cfg": cid, "claim": {"claimed_share": tau, "unflagged_records": N0,
                             "flagged_positive": T1, "alpha": alpha, "family_size": fam, "planned_misses": planned},
                             "expect": {"refused": True, "m_star": ms}})
                continue
            n, how = L.min_n_support(N0, ms, level, planned)
            plan.append({"id": f"{cid}-p{planned}", "cfg": cid,
                         "claim": {"claimed_share": tau, "unflagged_records": N0, "flagged_positive": T1, "alpha": alpha,
                                   "family_size": fam, "planned_misses": planned},
                         "expect": {"refused": False, "m_star": ms, "required_n": n, "how": how, "level": dec(level),
                                    "m_star_exact": f"{dec_ms.numerator}/{dec_ms.denominator}"}})
        # check: supported / insufficient / refuted
        n0, how = L.min_n_support(N0, ms, level, 0)
        common = {"claimed_share": tau, "unflagged_records": N0, "flagged_positive": T1, "alpha": alpha, "family_size": fam, **F6_BASE}
        def mk(tag, n, k, extra=None):
            c = {**common, "sample_size": n, "observed_misses": k, **(extra or {})}
            ps, pr = L.p_support(N0, n, k, ms), L.p_refute(N0, n, k, ms)
            if ps <= level:
                st = "supported_within_limits"
            elif pr <= level:
                st = "refuted"
            else:
                st = "insufficient_evidence"
            mu, how2 = L.m_upper(N0, n, k, level)
            return {"id": f"{cid}-{tag}", "cfg": cid, "claim": c,
                    "expect": {"status": st, "definite": st != "insufficient_evidence", "m_star": ms,
                               "support_p": dec(ps), "refute_p": dec(pr), "m_upper": mu, "m_upper_how": how2, "level": dec(level),
                               "refused": False, "n_min_k0": n0}}
        checks.append(mk("S", n0, 0))
        if n0 > 1:
            checks.append(mk("U", n0 - 1, 0))
        # опровержение: наименьшее k, при котором p_refute <= level, на объёме n0
        k_r = next((k for k in range(0, n0 + 1) if L.p_refute(N0, n0, k, ms) <= level), None)
        if k_r is not None:
            checks.append(mk("R", n0, k_r))
            if k_r > 0:
                checks.append(mk("Rm", n0, k_r - 1))      # на единицу меньше: опровержения ещё нет
    # нарушенные предпосылки на конфигурации c01 (достаточный объём, пропусков нет): определённого вердикта быть не должно
    cid, tau, T1, N0, alpha, fam = F6_CONFIGS[0]
    ms = L.m_star(tau, T1)
    n0, _ = L.min_n_support(N0, ms, Fraction(str(alpha)) / fam, 0)
    pre = []
    for tag, patch in [("P-frame-no", {"frame_committed_before_seed": "no"}), ("P-frame-unknown", {"frame_committed_before_seed": "unknown"}),
                       ("P-draw-no", {"sample_matches_draw": "no"}), ("P-draw-unknown", {"sample_matches_draw": "unknown"}),
                       ("P-reused", {"sample_reused": True}), ("P-threshold", {"threshold_changed_after_results": True}),
                       ("P-prior-ge-family", {"prior_runs": 1}), ("P-all-clear", {})]:
        c = {"claimed_share": tau, "unflagged_records": N0, "flagged_positive": T1, "alpha": alpha, "family_size": fam,
             **F6_BASE, "sample_size": n0, "observed_misses": 0, **patch}
        definite_allowed = tag == "P-all-clear"
        pre.append({"id": tag, "claim": c, "expect": {"definite": definite_allowed,
                    "status": "supported_within_limits" if definite_allowed else "insufficient_evidence"}})
    # то же при опровергающем k (нарушенные предпосылки не должны давать и «опровергнуто»)
    k_r = next(k for k in range(0, n0 + 1) if L.p_refute(N0, n0, k, ms) <= Fraction(str(alpha)) / fam)
    for tag, patch in [("P-refute-frame-no", {"frame_committed_before_seed": "no"}), ("P-refute-reused", {"sample_reused": True}),
                       ("P-refute-prior", {"prior_runs": 1})]:
        c = {"claimed_share": tau, "unflagged_records": N0, "flagged_positive": T1, "alpha": alpha, "family_size": fam,
             **F6_BASE, "sample_size": n0, "observed_misses": k_r, **patch}
        pre.append({"id": tag, "claim": c, "expect": {"definite": False, "status": "insufficient_evidence"}})
    # отказы
    ref = []
    base = {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "alpha": 0.05, "family_size": 1, **F6_BASE,
            "sample_size": 1000, "observed_misses": 0}
    for tag, patch in [("R-real", {"data_kind": "real"}), ("R-k-gt-n", {"observed_misses": 2000}), ("R-n-gt-N0", {"sample_size": 10000}),
                       ("R-tau-1", {"claimed_share": 1.0}), ("R-unknown-field", {"zzz": 1}), ("R-neg-n", {"sample_size": -1}),
                       ("R-alpha-0", {"alpha": 0})]:
        ref.append({"id": tag, "claim": {**base, **patch}, "expect": {"refused": True}})
    return {"plan": plan, "checks": checks, "preconditions": pre, "refusals": ref,
            "rule": ["m* = floor(tau*T1/(1-tau)) в точной десятичной арифметике (tau как напечатано)",
                     "p_support = P(K<=k | M=m*+1), p_refute = P(K>=k | M=m*), выборка без возвращения (гипергеометрия)",
                     "уровень = alpha / размер семейства",
                     "supported если p_support <= уровня; refuted если p_refute <= уровня; иначе insufficient_evidence",
                     "любое нарушенное или неподтверждённое правило устройства проверки => insufficient_evidence, definite = false",
                     "required_n = min n >= planned_misses с P(K<=planned | M=m*+1, n) <= уровня"]}


# =====================================================================================================
# Обновление данных
# =====================================================================================================

def key_of(y_m: str) -> str:
    return f"{y_m[:4]}-M{y_m[5:]}"


def make_mod(doc, kind: str):
    """Детерминированная правка копии выгрузки. Возвращает (новый документ, список правок словом)."""
    d = copy.deepcopy(doc)
    rows = d[0]["data"]
    by = {r["Klassifikator_ru"]: r for r in rows}

    def setv(name, ym, v):
        r = by[name]
        for k in list(r):
            m = L.KEY_RE.match(k)
            if m and f"{m.group(1)}-{m.group(2)}" == ym:
                r[k] = v
                return
        raise KeyError((name, ym))
    def getv(name, ym):
        for k, v in by[name].items():
            m = L.KEY_RE.match(k)
            if m and f"{m.group(1)}-{m.group(2)}" == ym:
                return v
        raise KeyError((name, ym))
    desc = []
    if kind in ("main", "extra", "extra2"):
        setv("Картофель", "2026-09", round(getv("Картофель", "2026-09") * 1.015, 1))
        desc.append("пересмотр: Картофель 2026-09 +1.5%")
        setv("Рис", "2021-03", round(getv("Рис", "2021-03") * 0.97, 1))
        desc.append("пересмотр: Рис 2021-03 -3%")
        setv("Арбуз", "2026-02", 4000.5)
        desc.append("пропуск закрыт: Арбуз 2026-02 0 -> 4000.5")
        setv("Яблоки", "2023-05", 0.0)
        desc.append("точка удалена: Яблоки 2023-05 -> 0")
        for r in rows:
            last = getv(r["Klassifikator_ru"], "2026-10")
            r["2026-M11"] = 0.0 if r["Klassifikator_ru"] in ("Арбуз", "Ячмень") else round(last * 1.01, 1)
        desc.append("новый месяц 2026-11 у всех рядов, кроме Арбуз и Ячмень (там 0 = нет цены)")
        d[0]["data"] = [r for r in rows if r["Klassifikator_ru"] != "Горох"]
        desc.append("ряд удалён: Горох")
    if kind in ("extra", "extra2"):
        t = copy.deepcopy(by["Рис"])
        t["Code"], t["Klassifikator"] = "099", "Test"
        t["Klassifikator_ru"] = "Тестовый товар W7 (кг)" if kind == "extra" else "Тестовый товар W7"
        t["Klassifikator_en"], t["Klassifikator_uzc"] = "Test product W7", "Тест"
        for k in t:
            if L.KEY_RE.match(k):
                t[k] = 1000.0
        d[0]["data"].append(t)
        desc.append("новый ряд: " + t["Klassifikator_ru"])
    return d, desc


def points_of(doc):
    out = {}
    series = set()
    for r in doc[0]["data"]:
        name = r["Klassifikator_ru"]
        series.add(name)
        for k, v in r.items():
            m = L.KEY_RE.match(k)
            if m and v != 0:
                out[(name, f"{m.group(1)}-{m.group(2)}")] = Fraction(repr(v))
    return out, series


def expect_changes(old_doc, new_doc):
    po, so = points_of(old_doc)
    pn, sn = points_of(new_doc)
    unchanged = sum(1 for k in po if k in pn and po[k] == pn[k])
    revised = []
    for k in sorted(po):
        if k in pn and po[k] != pn[k]:
            pct = ((pn[k] - po[k]) / po[k] * 100)
            revised.append({"product": k[0], "month": k[1], "previous": dec(po[k]), "new": dec(pn[k]),
                            "pct": str(Decimal(pct.numerator) / Decimal(pct.denominator))[:12],
                            "pct_float": float(pct)})
    new_pts = sorted(k for k in pn if k not in po)
    removed = sorted(k for k in po if k not in pn and k[0] in sn)
    gone = sorted(so - sn)
    new_series = sorted(sn - so)
    swn = sorted({k[0] for k in new_pts if k[0] in so})
    return {"counts": {"unchanged": unchanged, "revised_past_values": len(revised), "new_points": len(new_pts),
                       "series_with_new_months": len(swn), "new_series": len(new_series), "disappeared_series": len(gone),
                       "disappeared_points_in_existing_series": len(removed)},
            "revised": revised, "new_points": [list(k) for k in new_pts], "removed_points": [list(k) for k in removed],
            "disappeared_series": gone, "new_series": new_series, "series_with_new_months": swn}


def build_refresh(raw_doc):
    out = {"orig_rows": len(raw_doc[0]["data"])}
    out["identity"] = expect_changes(raw_doc, raw_doc)
    for kind in ("main", "extra", "extra2"):
        nd, desc = make_mod(raw_doc, kind)
        ch = expect_changes(raw_doc, nd)
        out[kind] = {"description": desc, "changes": ch}
    out["rules"] = ["точка = (ряд, месяц) с положительным значением", "unchanged/revised — точки в обоих файлах",
                    "new_points — точки только в новом (включая точки нового ряда)",
                    "series_with_new_months — прежние ряды с новыми точками (в т.ч. закрытый пропуск)",
                    "disappeared_points_in_existing_series — точки, пропавшие из ряда, который остался",
                    "disappeared_series — ряды, которых в новом файле нет"]
    return out


# =====================================================================================================

def main() -> int:
    meta, data, order = L.load_raw()
    raw_doc = json.loads(L.RAW.read_text(encoding="utf-8"))
    out = L.EXP_DIR
    shas = {}
    shas["f1.json"] = dump(out / "f1.json", expect_f1(meta, data, order))
    shas["f5_cases.json"] = dump(out / "f5_cases.json", {"rules_version": RULES_VERSION, "cases": build_f5_cases(data)})
    shas["f5_text.json"] = dump(out / "f5_text.json", {"cases": text_cases()})
    shas["f6.json"] = dump(out / "f6.json", build_f6())
    shas["refresh.json"] = dump(out / "refresh.json", build_refresh(raw_doc))
    forbidden = sorted(m for m in sys.modules if m == "mc_mvp" or m.startswith("mc_"))
    assert not forbidden, f"expect.py загрузил модули проверяемого кода: {forbidden}"
    manifest = {"rules_version": RULES_VERSION, "raw_sha256": L.sha256_file(L.RAW), "files": shas,
                "mc_modules_loaded": forbidden,
                "note": "ожидания записаны до вызова проверяемых функций; compare.py сверяет sha256 перед прогоном"}
    mp = out / "manifest.json"
    dump(mp, manifest)
    print("ожидания записаны:", json.dumps(shas, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
