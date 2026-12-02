"""T-UI-1: сквозная цепочка по HTTP без сценариев страницы — обзор всех пар (F3 run_all) → ссылка строки
bread_flour1 «Исследовать эту пару» → F4 той же пары и окна → блок вердикта или отказа; «Подробно» → F3 со сводкой
сверху. Новые параметры — только белый список: неизвестное значение → 400."""
from __future__ import annotations

import html
import re
import threading
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import ProxyHandler, build_opener

import pytest

from mc_demo import check
from mc_demo.serve import make_server
from mc_demo.workbench import compute, parse_form
from mc_mvp import catalog

LINK = re.compile(r'<a class="go" data-go="(?P<go>[a-z]+)" data-pair="(?P<pair>[a-z0-9_]+)" href="(?P<href>[^"]+)"')


@pytest.fixture(scope="module")
def http(state):
    server = make_server(state, 0, quiet=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    opener = build_opener(ProxyHandler({}))      # напрямую к 127.0.0.1, без прокси окружения
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def get(path: str) -> tuple[int, str]:
        try:
            with opener.open(base + path, timeout=120) as r:
                return r.status, r.read().decode("utf-8").replace("<wbr>", "")
        except HTTPError as e:
            return e.code, e.read().decode("utf-8")
    yield get
    server.shutdown()
    server.server_close()


def links(body: str) -> dict[tuple[str, str], str]:
    return {(m["go"], m["pair"]): html.unescape(m["href"]) for m in LINK.finditer(body)}


def query_of(href: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(href).query, keep_blank_values=True).items()}


def traced(state, sources, query: dict) -> None:
    """Тот же фрагмент, что сервер отдаёт по /view/: каждое число с источником (как в mc_demo.check)."""
    from mc_demo.serve import respond
    q = {k: v for k, v in query.items() if k != "screen"}
    code, _, body, _ = respond(state, "/view/workbench?" + "&".join(f"{k}={quote(v)}" for k, v in q.items()))
    assert code == 200
    r = check.check_fragment(body, check.bundles_for(state, "workbench", q), check.sources_for(state, "workbench", q,
                                                                                               sources))
    assert r["problems"] == [], r["problems"][:5]
    assert "<script" not in body                   # фрагмент экрана без сценариев


def test_overview_to_investigation_of_bread_flour1(http, state, sources):
    code, page = http("/?screen=workbench&w.fn=overview")
    assert code == 200
    rows = re.findall(r'<tr data-pair="([a-z0-9_]+)"', page)
    assert rows == [p["id"] for p in catalog.pairs()] and len(rows) == 17
    found = links(page)
    href = found[("inv", "bread_flour1")]
    q = query_of(href)
    assert q == {"screen": "workbench", "lang": "ru", "w.fn": "inv", "w.pair": "bread_flour1", "w.len": "12",
                 "w.end": "2026-10"}                     # та же пара, годовое окно, конец — конец окна обзора
    traced(state, sources, {"w.fn": "overview"})

    code, inv_page = http(href)
    assert code == 200
    form = parse_form({k: v for k, v in q.items() if k.startswith("w.")})
    res = compute(state, form)["result"]
    assert "<code>bread_flour1</code>" in inv_page
    w = res["window"]
    assert f"<time>{w['start']}</time>" in inv_page and f"<time>{w['end']}</time>" in inv_page
    assert w["end"] == "2026-10"
    # блок вердикта ядра или отказа с причиной — первым в результате
    steps = inv_page[inv_page.index('<div class="steps">'):]
    assert re.search(r'<div class="hero (result|refusal|alarm)', steps)
    traced(state, sources, q)


def test_overview_states_which_family_was_registered_before_data(http):
    """Решение владельца: обе поправки рядом, статус — по своей объявленной семье, над таблицей — три факта."""
    _, page = http("/?screen=workbench&w.fn=overview")
    facts, table = page.index('<div class="facts">'), page.index('<table class="data ovr">')
    assert facts < table
    cap = page[facts:table]
    for text in ("<code>mc_model/real_pairs.json</code>", "применение метода, а не его проверка",
                 "<code>mc_mvp/econ/pairs.json</code>", "до их скрининга", "<code>feed_barley</code>", "17:58",
                 "до данных не регистрировалась", "справочно", "задним числом не выбирается"):
        assert text in cap, text
    head = page[table:page.index("</thead>", table)]
    cols = [head.index(x) for x in ("<th class=\"r\">p</th>", "p с поправкой в своей семье", "p с поправкой по всем парам")]
    assert cols == sorted(cols)                                   # обе поправки рядом, после p
    assert page.count('<tr class="grp">') == 2                   # строки сгруппированы по объявленным семьям
    bread = page[page.index('<tr data-pair="bread_flour1"'):]
    bread = bread[:bread.index("</tr>")]
    assert 'data-status="signal"' in bread                       # статус по своей семье (7), не по всем
    assert 'json:wbovr:rows.0.p_holm_table' in bread


def test_overview_details_link_opens_f3_with_summary_on_top(http, state, sources):
    _, page = http("/?screen=workbench&w.fn=overview")
    href = links(page)[("screen", "bread_flour1")]
    q = query_of(href)
    assert (q["w.fn"], q["w.in"], q["w.out"], q["w.from"], q["w.to"]) == ("screen", "flour_first", "bread_first",
                                                                         "2021-01", "2026-10")
    code, f3 = http(href)
    assert code == 200
    top = f3.index('<div class="hero', f3.index('<div class="steps">'))
    summary, raw = f3.index('class="panel wbsum"'), f3.index("Запись результата модуля")
    assert top < summary < raw                            # итог и сводка сверху, запись модуля как есть — ниже
    head = f3[top:raw]
    assert "Сигнал для исследования" in head[:head.index('class="panel wbsum"')]   # статус — первым
    assert "<code>w9_declared</code>" in head and "до данных не регистрировалась" in head   # чья семья и что справочно
    for src in ('data-src="json:wbscr:p_value"', 'data-src="json:wbscr:p_adjusted"',
                'data-src="json:wbovr:rows.0.p_holm_table"'):
        assert src in head
    assert "Сигнал для исследования, не доказательство нарушения" in head
    traced(state, sources, q)


def test_overview_windows_are_plain_links(http, state, sources):
    _, page = http("/?screen=workbench&w.fn=overview")
    assert "<form" not in page.split('<div class="inv wbv">', 1)[1]      # форм нет: окна — обычные ссылки
    wins = [html.unescape(h) for h in re.findall(r'<a class="go" data-go="window"[^>]* href="([^"]+)"', page)]
    ends = {(query_of(h)["w.from"], query_of(h)["w.to"]) for h in wins}
    assert ("2021-01", "2026-10") in ends and ("2021-01", "2025-10") in ends and len(wins) == len(ends) >= 3
    href = next(h for h in wins if query_of(h)["w.to"] == "2025-10")
    code, other = http(href.replace("lang=ru", "lang=uz"))
    assert code == 200
    assert query_of(links(other)[("inv", "bread_flour1")])["w.end"] == "2025-10"
    traced(state, sources, {"w.fn": "overview", "lang": "uz", "w.from": "2021-01", "w.to": "2025-10"})
    traced(state, sources, {"w.fn": "overview", "w.from": "2022-03", "w.to": "2026-08"})


@pytest.mark.parametrize("path", [
    "/?screen=workbench&w.fn=overview&w.from=1999-01",
    "/?screen=workbench&w.fn=overview&w.from=2026-10&w.to=2021-01",
    "/?screen=workbench&w.fn=overview&w.to=2026-11",
    "/?screen=workbench&w.fn=overview&w.ov=1",
    "/?screen=workbench&w.fn=overview&w.from=%3Cscript%3E",
    "/?screen=workbench&w.fn=screen&w.from=1999-01",
    "/?screen=workbench&w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2027-01",
    "/view/workbench?w.fn=overviews",
])
def test_new_parameters_are_whitelisted(http, path):
    assert http(path)[0] == 400


ENTERED = ("/view/workbench?w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2025-03&w.volume=1&w.volume0=1200"
           "&w.volume1=1100&w.margin=1&w.margin0=0.2&w.margin1=0.3")


def test_f4_core_refusal_shows_entered_numbers_and_changes(http, state, sources):
    """T-UI-2 п.1: ядро отказало (вердикт по несинтетическим данным не выдаётся) — числа специалиста, изменения и
    исходы из entered_changes видны на странице, каждое число — с источником в результате investigate.run."""
    code, body = http(ENTERED)
    assert code == 200
    assert '<div class="hero refusal' in body and 'class="panel entered"' in body
    for path in ("entered_changes.0.start_value", "entered_changes.0.end_value", "entered_changes.0.change.value",
                 "entered_changes.1.start_value", "entered_changes.1.end_value", "entered_changes.1.change.value"):
        assert f'data-src="json:wbinv:{path}"' in body, path
    text = re.sub(r"(?<=\d)[\s\u00a0\u202f](?=\d)", "", re.sub(r"<[^>]+>", " ", body))
    for pattern in (r"1200", r"1100", r"0[.,]2\b", r"0[.,]3\b", r"8[.,]33"):
        assert re.search(pattern, text), pattern
    q = query_of(ENTERED)
    traced(state, sources, q)


def test_preset_window_links_show_results_and_min_data_rule_from_the_function(http, state, sources):
    """T-UI-4 (P1): у ссылок готовых окон — итог run_all на этом окне и правило минимума данных; числа — из ответа."""
    from mc_mvp import screening_live
    from mc_demo.workbench import overview_windows
    code, page = http("/?screen=workbench&w.fn=overview")
    assert code == 200
    doc = compute(state, parse_form({"w.fn": "overview"}))["docs"]["wbwins"]
    for i, (a, b) in enumerate(overview_windows()):
        r = screening_live.run_all(a, b)
        w = doc["windows"][i]
        assert (w["from"], w["to"], w["n_months"], w["counts"]) == (a, b, r["window"]["n_months"], r["counts"])
        for path in ("n_months", "counts.signal", "counts.no_signal", "counts.refused"):
            assert f'data-src="json:wbwins:windows.{i}.{path}"' in page, (i, path)
    one = screening_live.run("flour_first", "bread_first", "2021-01", "2026-10")
    assert doc["need"] == one["statistics"]["min_data"]          # минимумы — те же, что у функции, не из текста
    for path in ("need.rows", "need.input_up", "need.input_down"):
        assert f'data-src="json:wbwins:{path}"' in page
    assert "Правило минимума данных" in page and "не проверено" in page
    traced(state, sources, {"w.fn": "overview"})
