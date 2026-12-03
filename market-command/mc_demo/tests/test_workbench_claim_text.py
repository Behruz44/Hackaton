"""T-UI-3: утверждение текстом в форме F5 рабочего места (w.c.text): текст -> claims_text.parse -> поля формы,
фрагменты-источники, неразобранное помечено, специалист правит поля и проверяет. Только GET и белый список."""
from __future__ import annotations

import html
import re
import threading
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener

import pytest

from mc_demo import check
from mc_demo.serve import make_server, parse_query, respond
from mc_demo.cases import Rejected
from mc_demo.views import State
from mc_demo.workbench import TEXT_MAX, parse_form

GOOD = "Цена картофеля в октябре 2026 года выросла на 5% по сравнению с сентябрем 2026 года."
UZ = "Kartoshka narxi 2026 yil oktyabrda 2026 yil sentyabrga nisbatan 5% ga oshdi."


@pytest.fixture(scope="module")
def state():
    return State()


@pytest.fixture(scope="module")
def sources(state):
    return check.Sources(state)


@pytest.fixture(scope="module")
def http(state):
    server = make_server(state, 0, quiet=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    opener = build_opener(ProxyHandler({}))
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def get(path: str) -> tuple[int, str]:
        try:
            with opener.open(base + path, timeout=120) as r:
                return r.status, r.read().decode("utf-8")
        except HTTPError as e:
            return e.code, e.read().decode("utf-8")
    yield get
    server.shutdown()
    server.server_close()


def target(**q) -> str:
    q = {"w.fn": "claim", **q}
    return "/view/workbench?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items())


def view(http, text: str, **extra) -> tuple[int, str]:
    q = {"w.fn": "claim", "w.c.text": text, **extra}
    return http("/view/workbench?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items()))


def traced(state, sources, q: dict) -> str:
    t = "/view/workbench?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items())
    code, _, body, _ = respond(state, t)
    assert code == 200, body[:300]
    r = check.check_fragment(body, check.bundles_for(state, "workbench", q), check.sources_for(state, "workbench", q, sources))
    assert r["problems"] == [], r["problems"][:5]
    assert "<script" not in body and "<form" not in body.lower()
    return body.replace("<wbr>", "")


def test_text_fills_fields_and_shows_fragments(http):
    code, body = view(http, GOOD)
    assert code == 200
    # поля формы выбраны по тексту
    assert re.search(r'class="pick on sm" data-param="w\.c\.product" data-v="Картофель"', body)
    assert re.search(r'class="pick on sm" data-param="w\.c\.direction" data-v="up"', body)
    assert '<option class="dt" data-v="2026-10" selected>' in body and '<option class="dt" data-v="2026-09" selected>' in body
    assert 'data-param="w.c.unit"' in body
    # фрагменты-источники отмечены в тексте и названы в таблице
    for fid in ("product", "period_a", "period_b", "magnitude", "unit", "direction"):
        assert f'<mark class="frag" data-field="{fid}">' in body, fid
    assert "картофеля" in body and "октябре 2026 года" in body and "сентябрем 2026 года" in body
    # проверка выполнена по заполненным полям: вердикт или отказ ядра виден
    assert "Картофель" in body and 'data-text="1"' in body and 'data-param="w.c.text"' in body
    assert 'class="unparsed"' not in body


def test_numbers_and_strings_have_sources(state, sources):
    for q in ({"w.fn": "claim", "w.c.text": GOOD, "w.c.tl": "ru"},
              {"w.fn": "claim", "w.c.text": "Цена на яблоки выросла на 0,15 % в октябре 2026 к сентябрю.", "w.c.tl": "ru"},
              {"w.fn": "claim", "w.c.text": UZ, "w.c.tl": "uz", "lang": "uz"}):
        traced(state, sources, q)


def test_unparsed_fields_are_marked(http):
    code, body = view(http, "Цена кофе в октябре 2026 года выросла на 5% по сравнению с сентябрем 2026 года.")
    assert code == 200
    assert '<ul class="unparsed">' in body and 'data-field="product"' in body
    assert "Не разобрано" in body and "«кофе» — такого товара нет в каталоге" in body   # T-F5-8: место товара распознано
    assert 'class="pick on sm" data-param="w.c.product"' not in body          # товар не угадан


def test_specialist_edit_wins_over_text(state, sources):
    q = {"w.fn": "claim", "w.c.text": GOOD, "w.c.magnitude": "7"}
    form = parse_form(q)
    assert form["claim"]["magnitude"] == 7.0 and form["claim"]["product"] == "Картофель"
    assert form["claim_text"]["overridden"] == ["magnitude"]
    body = traced(state, sources, q)
    assert "Поля, исправленные специалистом" in body and "Величина изменения" in body


def test_text_only_does_not_overwrite_example_and_fields(state):
    form = parse_form({"w.fn": "claim", "w.c.ex": "supported", "w.c.text": GOOD, "w.c.direction": "down"})
    assert form["claim"]["direction"] == "down" and form["claim"]["product"] == "Картофель"


@pytest.mark.parametrize("text", [
    "<script>alert(1)</script> Рис подорожал на 3%",
    '"><img src=x onerror=alert(1)> Рис',
    "' onmouseover='alert(1)' Рис & &amp; &lt;b&gt;",
    "<style>*{display:none}</style>Картофель</mark><mark class=\"frag\" data-field=\"product\">",
    "javascript:alert(1) Рис 5% \u202e rtl",
])
def test_hostile_text_is_escaped(http, state, sources, text):
    code, body = view(http, text)
    assert code == 200
    low = body.lower()
    for bad in ("<script", "<img", "<style", "<b>"):
        assert bad not in low, bad
    assert not re.search(r"<[^>]*\bon\w+\s*=", low)          # обработчиков событий в разметке нет, только текст
    q = {"w.fn": "claim", "w.c.text": text}
    assert "<script" not in traced(state, sources, q).lower()
    # исходный текст виден как текст (экранированный), а не как разметка
    assert html.escape(text.split(" ")[0], quote=True) in body or "&lt;" in body or "&quot;" in body or "&#x27;" in body \
        or "javascript" in low


def test_text_longer_than_500_is_400(http, state):
    ok = ("Рис " * 125)[:TEXT_MAX]
    assert len(ok) == TEXT_MAX
    assert view(http, ok)[0] == 200
    code, _ = view(http, ok + "я")
    assert code == 400
    code, _ = view(http, "я" * 501)
    assert code == 400
    code, _, body, _ = respond(state, target(**{"w.c.text": "ж" * 501}).replace("w.fn", "w.fn"))
    assert code == 400 and "<script" not in body
    with pytest.raises(Rejected):
        parse_form({"w.fn": "claim", "w.c.text": "x" * 501})
    # длинное значение другого параметра по-прежнему отклоняется
    code, _ = http("/view/workbench?w.fn=claim&w.c.product=" + quote("я" * 201))
    assert code == 400
    with pytest.raises(Rejected):
        parse_query("w.c.product=" + "x" * 201)
    with pytest.raises(Rejected):
        parse_query("w.c.text=" + "x" * 2001)


@pytest.mark.parametrize("raw", ["%00", "a%0Ab", "a%09b", "%1F", "%7F", "a%E2%80%A8b"])
def test_control_characters_are_400(http, raw):
    code, _ = http("/view/workbench?w.fn=claim&w.c.text=" + raw)
    assert code == 400


def test_language_whitelist_and_default(http):
    assert view(http, GOOD, **{"w.c.tl": "de"})[0] == 400
    assert view(http, UZ, **{"w.c.tl": "uz"})[0] == 200
    code, body = view(http, UZ, **{"w.c.tl": "uz"})
    assert 'data-v="Картофель"' in body and re.search(r'class="pick on sm" data-param="w\.c\.tl" data-v="uz"', body)
    # узбекский текст при языке ru не разбирается: товар пустой, причина показана
    code, body = view(http, UZ)
    assert code == 200 and '<ul class="unparsed">' in body


def test_empty_text_is_plain_form(http):
    code, body = http("/view/workbench?w.fn=claim&w.c.text=")
    assert code == 200 and 'class="unparsed"' not in body and 'class="frag-text"' not in body
    code, plain = http("/view/workbench?w.fn=claim")
    assert code == 200 and 'data-param="w.c.text"' in plain


def test_other_functions_unchanged_and_no_text_input(http):
    code, body = http("/view/workbench?w.fn=det")
    assert code == 200 and 'data-param="w.c.text"' not in body
    code, body = http("/view/workbench?w.fn=catalog&w.c.text=" + quote("Рис"))
    assert code == 200


def test_page_script_sends_text_without_number_check():
    from mc_demo.page import page
    from mc_demo.views import State as S
    body, _ = page(S(), {})
    assert "hasAttribute('data-text')" in body
