"""Validator fixes after the first evaluation run: month ranges with one year, Uzbek case forms of months, percent
written as a word; the pass-through qualifier of the market form. No network."""

from __future__ import annotations

from decimal import Decimal

import pytest

from mc_ai import statement as st
from mc_ai import textcheck as tc


@pytest.mark.parametrize(("quote", "months"), [
    ("С января по июнь 2026 года", {"2026-01", "2026-06"}),
    ("с сентября по октябрь 2026 года", {"2026-09", "2026-10"}),
    ("с ноября по февраль 2026 года", {"2025-11", "2026-02"}),
    ("с июля по сентябрь 2026 года", {"2026-07", "2026-09"}),
    ("с июня по август 2026 года", {"2026-06", "2026-08"}),
    ("2026-yil oktyabrda sentyabrga nisbatan", {"2026-09", "2026-10"}),
    ("2026-yil sentyabrda avgustga nisbatan", {"2026-08", "2026-09"}),
    ("2026-yil yanvardan iyungacha", {"2026-01", "2026-06"}),
    ("2026-yil martdan mayga qadar", {"2026-03", "2026-05"}),
    ("2026-yil noyabrdan fevralgacha", {"2026-11", "2027-02"}),
    ("В октябре 2026 года хлеб подорожал на 4% по сравнению с сентябрём 2026 года", {"2026-09", "2026-10"}),
    ("октябрь 2025", {"2025-10"}),
    ("15.10.2025", {"2025-10"}),
])
def test_months_in_ranges_and_case_forms(quote, months):
    assert tc.months_in(quote) == months


@pytest.mark.parametrize("quote", ["sentyabrga", "с января по июнь", "в октябре", "market 2026 data"])
def test_month_without_any_year_in_the_quote_gives_no_month(quote):
    assert tc.months_in(quote) == set()


def test_bare_month_does_not_take_a_wrong_year():
    assert "2027-09" not in tc.months_in("2026-yil oktyabrda sentyabrga nisbatan")
    assert "2026-11" not in tc.months_in("с ноября по февраль 2026 года")


@pytest.mark.parametrize(("value", "quote", "note"), [
    (Decimal("-0.2"), "на 20 процентов дешевле", "знак из слов цитаты"),
    (Decimal("0.028"), "на 2,8 процента", None),
    (Decimal("0.08"), "8 foizga qimmatlashdi", None),
    (Decimal("0.25"), "25 foiz qimmat", None),
    (Decimal("0.125"), "12,5%", None),
])
def test_percent_written_as_a_word(value, quote, note):
    assert tc.number_matches(value, quote) == (True, note)


@pytest.mark.parametrize("quote", ["на 5 процентных пунктов", "3 foiz punktga"])
def test_percentage_points_are_not_percent(quote):
    assert not any(n["percent"] for n in tc.numbers_in(quote))
    assert tc.number_matches(Decimal("0.05") if "5" in quote else Decimal("0.03"), quote) == (False, None)


def _field(path, value, quote, unit=None):
    return {"path": path, "value": value, "quote": quote, "unit": unit}


def test_pass_through_price_change_is_about_in_the_market_form():
    claim = {"accepted": [
        _field("text_ru", "Цена хлеба выросла на 7%", "Цена хлеба выросла на 7%"),
        _field("type", "cost_pass_through", "Цена хлеба выросла на 7%"),
        _field("metric.value", Decimal("0.07"), "на 7%", "ratio"),
        _field("metric.operator", ">=", "выросла на 7%"),
    ]}
    form = st.market_form(claim, "ru")
    assert form["form"]["qualifier"] == "about"
    assert "qualifier_about_for_pass_through" in form["notes"]
    claim["accepted"][1] = _field("type", "cost_level", "Цена хлеба выросла не менее чем на 7%")
    assert st.market_form(claim, "ru")["form"]["qualifier"] == "at_least"
