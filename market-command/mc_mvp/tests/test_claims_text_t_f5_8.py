"""T-F5-8: товар, названный в тексте вне каталога; uz-диапазоны с годом после месяца и месяцы sentabr/oktabr."""
import pytest

from mc_mvp import claims_text as ct


@pytest.mark.parametrize("text,lang", [
    ("Цена на бананы выросла на 5% с марта 2024 по март 2025", "ru"),
    ("Киви подорожали на 3% за год", "ru"),
    ("Ananas narxi 4% oshdi", "uz"),
])
def test_product_named_outside_catalog_is_flagged(text, lang):
    r = ct.parse(text, lang)
    assert "product" not in r["fields"] and r["product_named"] is True
    assert any("нет в каталоге" in n for n in r["confidence_notes"])


@pytest.mark.parametrize("text,lang", [
    ("Цена выросла на 5% с марта 2024 по март 2025", "ru"),
    ("Цены выросли на 2% за месяц", "ru"),
    ("Narx 5% oshdi", "uz"),
])
def test_text_without_product_is_not_flagged(text, lang):
    r = ct.parse(text, lang)
    assert "product" not in r["fields"] and r["product_named"] is False


def test_catalog_product_is_named():
    r = ct.parse("Цена на картофель выросла на 5% с марта 2024 по март 2025", "ru")
    assert r["fields"]["product"] == "Картофель" and r["product_named"] is True


@pytest.mark.parametrize("text,a,b", [
    ("Kartoshka narxi aprel 2024 dan aprel 2025 gacha 6% oshdi", "2025-04", "2024-04"),
    ("Kartoshka narxi aprel 2024-yildan aprel 2025-yilgacha 6% oshdi", "2025-04", "2024-04"),
    ("Kartoshka narxi 2025 yil maydan oktabrgacha 6% oshdi", "2025-10", "2025-05"),
    ("Kartoshka narxi 2025 yil maydan oktyabrgacha 6% oshdi", "2025-10", "2025-05"),
    ("Kartoshka narxi 2025 yil iyuldan sentabrgacha 2% kamaydi", "2025-09", "2025-07"),
])
def test_uz_ranges_year_after_month_and_official_month_spelling(text, a, b):
    r = ct.parse(text, "uz")
    assert (r["fields"].get("period_a"), r["fields"].get("period_b")) == (a, b), r["confidence_notes"]
