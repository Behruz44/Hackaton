"""T-F5-7: старшинство полей формы F5. Значения из ссылки страницы пары (w.c.lk.*) слабее текста; правка поля после
разбора (w.c.<поле>) сильнее текста и помечается; поле, которого в тексте нет, берётся из формы и помечается «не из текста»."""
from __future__ import annotations

import re
from urllib.parse import quote

import pytest

from mc_demo.cases import Rejected
from mc_demo.serve import respond
from mc_demo.views import State
from mc_demo.workbench import compute, parse_form

BREAD = "Хлеб пшеничный из муки 1-го сорта"
LINK = {"w.c.lk.product": BREAD, "w.c.lk.period_a": "2026-10", "w.c.lk.period_b": "2025-10"}
BASE = "Цена на хлеб выросла на 5% "


@pytest.fixture(scope="module")
def state():
    return State()


def q_of(**extra) -> dict:
    return {"w.fn": "claim", **extra}


def page(state, q: dict) -> str:
    code, _, body, _ = respond(state, "/view/workbench?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items()))
    assert code == 200
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


@pytest.mark.parametrize("rng", ["с марта 2024 по март 2025", "с 2024-03 по 2025-03", "с 03.2024 по 03.2025"])
def test_text_periods_beat_link_periods_and_nothing_is_marked_corrected(state, rng):
    q = q_of(**LINK, **{"w.c.text": BASE + rng})
    form = parse_form(dict(q))
    assert (form["claim"]["period_a"], form["claim"]["period_b"]) == ("2025-03", "2024-03")
    assert form["claim_text"]["overridden"] == [] and form["claim_text"]["from_form"] == []
    res = compute(state, form)["result"]
    assert "в периоде 2025-03" in res["claim"]["text"] and "периодом 2024-03" in res["claim"]["text"]
    assert "исправленные специалистом" not in page(state, q)


def test_uz_text_periods_beat_link_periods(state):
    q = q_of(**LINK, **{"w.c.tl": "uz", "w.c.text": "Non narxi 5% ga oshdi 2024-03 dan 2025-03 gacha"})
    form = parse_form(dict(q))
    assert (form["claim"]["period_a"], form["claim"]["period_b"]) == ("2025-03", "2024-03")
    assert form["claim_text"]["overridden"] == []


def test_text_without_periods_keeps_form_periods_with_a_visible_note(state):
    q = q_of(**LINK, **{"w.c.text": BASE})
    form = parse_form(dict(q))
    assert form["claim"]["period_a"] == "2026-10" and form["claim"]["period_b"] == "2025-10"
    assert form["claim_text"]["from_form"] == ["period_a", "period_b"] and form["claim_text"]["overridden"] == []
    t = page(state, q)
    assert t.lower().count("не из текста") >= 2 and "исправленные специалистом" not in t
    assert "Не разобрано" not in t or "период" not in t.split("Не разобрано")[1][:200].lower()


def test_text_about_another_product_beats_the_product_from_the_pair_page(state):
    q = q_of(**LINK, **{"w.c.text": "Цена картофеля в октябре 2026 года выросла на 5% по сравнению с сентябрем 2026 года."})
    form = parse_form(dict(q))
    assert form["claim"]["product"] != BREAD and "артофел" in form["claim"]["product"]
    assert (form["claim"]["period_a"], form["claim"]["period_b"]) == ("2026-10", "2026-09")
    res = compute(state, form)["result"]
    assert "артофел" in res["claim"]["text"] and BREAD not in res["claim"]["text"]
    assert form["claim_text"]["overridden"] == []


def test_text_without_product_keeps_the_form_product_with_a_visible_note(state):
    q = q_of(**LINK, **{"w.c.text": "Цена выросла на 5% в октябре 2026 года к сентябрю 2026 года."})
    form = parse_form(dict(q))
    assert form["claim"]["product"] == BREAD and form["claim_text"]["from_form"] == ["product"]
    assert "товар не из текста" in page(state, q).lower()


def test_manual_edit_after_parse_still_wins_and_is_marked(state):
    q = q_of(**LINK, **{"w.c.text": BASE + "с 2024-03 по 2025-03", "w.c.period_a": "2025-04"})
    form = parse_form(dict(q))
    assert form["claim"]["period_a"] == "2025-04" and form["claim"]["period_b"] == "2024-03"
    assert form["claim_text"]["overridden"] == ["period_a"]
    assert "исправленные специалистом" in page(state, q)


def test_edit_equal_to_the_text_is_not_marked(state):
    q = q_of(**{"w.c.text": BASE + "с 2024-03 по 2025-03", "w.c.period_a": "2025-03"})
    assert parse_form(dict(q))["claim_text"]["overridden"] == []


def test_link_values_without_text_are_ordinary_form_values(state):
    form = parse_form(q_of(**LINK))
    assert form["claim"]["product"] == BREAD and form["claim"]["period_a"] == "2026-10" and "claim_text" not in form


@pytest.mark.parametrize("bad", [{"w.c.lk.nope": "x"}, {"w.c.lk.period_a": "2099-01"}, {"w.c.lk.product": "не из каталога"}])
def test_link_values_pass_the_same_whitelist(bad):
    with pytest.raises(Rejected):
        parse_form(q_of(**bad))


def test_pair_page_link_uses_the_weak_link_parameters(state):
    t = respond(state, "/view/workbench?w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2026-10")[2]
    assert "w.c.lk.period_a=2026-10" in t.replace("%2E", ".") or "w.c.lk.period_a" in t
    assert "w.c.period_a=" not in t


def test_text_naming_a_product_outside_the_catalog_does_not_take_the_pair_product():
    """T-F5-8 (W7 C06): со страницы пары хлеба текст о товаре вне каталога не проверяется как хлеб."""
    from mc_demo.workbench import parse_form
    q = {"w.fn": "claim", "w.c.lk.product": "Хлеб пшеничный из муки 1-го сорта", "w.c.lk.period_a": "2026-10",
         "w.c.lk.period_b": "2025-10", "w.c.text": "Цена на бананы выросла на 5% с марта 2024 по март 2025", "w.c.tl": "ru"}
    form = parse_form(q)
    assert "product" not in form["claim"] or not form["claim"]["product"]
    assert (form["claim"]["period_a"], form["claim"]["period_b"]) == ("2025-03", "2024-03")
