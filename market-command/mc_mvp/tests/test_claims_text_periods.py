"""T-F5-7: месяцы цифрами (ГГГГ-ММ, ММ.ГГГГ, ММ/ГГГГ) в диапазонах и uz-диапазоны с аффиксом на слове, разделённым
dan/gacha, с одним годом на оба конца. A — поздний, B — база."""
from __future__ import annotations

import pytest

from mc_mvp import claims_text as ct

RU = "Цена на хлеб выросла на 5% {r}"
UZ = "Non narxi 5% ga oshdi {r}"


@pytest.mark.parametrize("rng", ["с марта 2024 по март 2025", "с 2024-03 по 2025-03", "с 03.2024 по 03.2025",
                                 "с 03/2024 до 03/2025", "от 2024-03 до 2025-03"])
def test_ru_range_forms_give_late_a_and_base_b(rng):
    p = ct.parse(RU.format(r=rng), "ru")
    assert (p["fields"]["period_a"], p["fields"]["period_b"]) == ("2025-03", "2024-03"), rng
    assert "period_a" not in p["unparsed"] and "period_b" not in p["unparsed"]
    assert p["spans"]["period_a"]["text"] and p["spans"]["period_b"]["text"]


@pytest.mark.parametrize("rng", ["2024-03 dan 2025-03 gacha", "03.2024 dan 03.2025 gacha", "03/2024dan 03/2025gacha",
                                 "2024-yil mart dan 2025-yil mart gacha", "2024-yil martdan 2025-yil martgacha"])
def test_uz_range_forms_give_late_a_and_base_b(rng):
    p = ct.parse(UZ.format(r=rng), "uz")
    assert (p["fields"]["period_a"], p["fields"]["period_b"]) == ("2025-03", "2024-03"), rng


@pytest.mark.parametrize("rng, a, b", [("2024-yil martdan aprelgacha", "2024-04", "2024-03"),
                                       ("martdan 2025-yil aprelgacha", "2025-04", "2025-03"),
                                       ("2024-yil mart dan aprel gacha", "2024-04", "2024-03")])
def test_uz_one_year_applies_to_both_ends(rng, a, b):
    p = ct.parse(UZ.format(r=rng), "uz")
    assert (p["fields"]["period_a"], p["fields"]["period_b"]) == (a, b)


@pytest.mark.parametrize("lang, text", [
    ("ru", RU.format(r="с 2025-03 по 2024-03")), ("ru", RU.format(r="с 2024-03 по 2024-03")),
    ("ru", RU.format(r="с 2024-03 по 2025-03, в декабре 2025 года")),
    ("uz", UZ.format(r="2025-03 dan 2024-03 gacha")), ("uz", UZ.format(r="martdan aprelgacha")),
    ("uz", UZ.format(r="2024-yil noyabrdan martgacha"))])
def test_unsound_ranges_leave_periods_empty_with_a_reason(lang, text):
    p = ct.parse(text, lang)
    assert "period_a" not in p["fields"] and "period_b" not in p["fields"]
    assert {"period_a", "period_b"} <= set(p["unparsed"]) and p["ready_for_check"] is False
    assert any("период" in n for n in p["confidence_notes"])


def test_numeric_month_is_not_taken_from_a_longer_number():
    p = ct.parse(RU.format(r="с 2024-031 по 2025-03"), "ru")
    assert "period_b" not in p["fields"] or p["fields"]["period_b"] != "2024-03"
