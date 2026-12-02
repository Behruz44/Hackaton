"""Экран «Рабочее место»: формы только GET и только из белого списка, мусор не роняет сервер, числа с источниками,
заглушки модулей видны, формы команд строятся из их описания полей, журнал запусков."""
from __future__ import annotations

import random
import sys
import types
from urllib.parse import quote

import pytest

from mc_demo import check
from mc_demo.serve import respond
from mc_demo.views import State
from mc_demo.workbench import FNS, LENGTHS, _pairs, _windows, parse_form
from mc_mvp import workbench as wb


@pytest.fixture(scope="module")
def state():
    return State()


@pytest.fixture(scope="module")
def sources(state):
    return check.Sources(state)


def body_of(state, target: str) -> str:
    code, kind, body, _ = respond(state, target)
    assert code == 200, (target, body[:300])
    return body.replace("<wbr>", "")   # места переноса внутри кодов не мешают поиску строк


def assert_traced(state, sources, query: dict) -> int:
    target = "/view/workbench?" + "&".join(f"{k}={quote(v)}" for k, v in query.items())
    code, _, body, _ = respond(state, target)
    assert code == 200, (target, body[:300])
    r = check.check_fragment(body, check.bundles_for(state, "workbench", query),
                             check.sources_for(state, "workbench", query, sources))
    assert r["problems"] == [], (target, r["problems"][:5])
    assert check.external_addresses(body) == []
    return r["numbers"]


@pytest.mark.parametrize("fn", FNS)
def test_every_function_renders_with_traced_numbers(state, sources, fn):
    assert_traced(state, sources, {"w.fn": fn})


def test_investigation_default_shows_verdict_plan_and_costs(state, sources):
    n = assert_traced(state, sources, {"w.end": "2022-10"})
    body = body_of(state, "/view/workbench?w.end=2022-10")
    assert n > 20
    assert "proxy_limited" in body and "msr_sales_volume" in body and "Стоимость недостающего" in body
    assert 'data-src="json:wbinv:plan.sets.0.cost_to_obtain"' in body
    assert "obs_retail_price_t0" in body and "calc_retail_price_change" in body


def test_marked_and_entered_data_change_the_plan_and_the_run(state, sources):
    assert_traced(state, sources, {"w.volume": "1", "w.margin": "1", "w.end": "2022-10"})
    body = body_of(state, "/view/workbench?w.volume=1&w.margin=1&w.end=2022-10")
    assert "всё отмечено у вас" in body
    assert_traced(state, sources, {"w.volume": "1", "w.volume0": "1200", "w.volume1": "1100", "w.end": "2022-10"})
    body = body_of(state, "/view/workbench?w.volume=1&w.volume0=1200&w.volume1=1100&w.end=2022-10")
    assert "obs_sales_volume_t1" in body
    # оба объёма и маржа введены: ответ определился бы — отказ ядра по контракту, а не падение и не вывод
    q = {"w.volume": "1", "w.margin": "1", "w.volume0": "1200", "w.volume1": "1100", "w.margin0": "0.2",
         "w.margin1": "0.3", "w.end": "2022-10"}
    assert_traced(state, sources, q)
    assert "ось подлинности источника" in body_of(state, "/view/workbench?" + "&".join(f"{k}={v}" for k, v in q.items()))
    # одно число из двух: ядро его не получает, на форме подсказка
    assert "Введите оба значения" in body_of(state, "/view/workbench?w.volume=1&w.volume0=1200")
    # число вне объявленного диапазона — отказ функции с причиной (200), а не ошибка сервера
    assert "вне объявленного диапазона" in body_of(state, "/view/workbench?w.margin=1&w.margin0=0.2&w.margin1=1.5")


@pytest.mark.parametrize("pid", list(_pairs()))
def test_every_pair_and_window_length(state, sources, pid):
    for length in LENGTHS:
        ends = _windows(pid, int(length))
        if ends:
            assert_traced(state, sources, {"w.pair": pid, "w.len": length, "w.end": ends[0]})


@pytest.mark.parametrize("target", [
    "/view/workbench?w.fn=admin", "/view/workbench?w.pair=..%2Fetc", "/view/workbench?w.len=7",
    "/view/workbench?w.end=1999-01", "/view/workbench?w.cost=yes", "/view/workbench?w.volume0=1",
    "/view/workbench?w.volume=1&w.volume0=1e9", "/view/workbench?w.volume=1&w.volume0=%3Cb%3E",
    "/view/workbench?w.volume=1&w.volume0=NaN", "/view/workbench?w.margin=1&w.margin0=-",
    "/view/workbench?w.c.claim=1", "/view/workbench?w.d.x=1", "/view/workbench?w.zzz=1",
    "/view/workbench?w.in=..", "/view/workbench?w.from=2021-01&w.to=2021-01", "/?screen=workbench&w.len=0",
])
def test_values_outside_whitelist_are_rejected_with_400(state, target):
    assert respond(state, target)[0] == 400


def test_garbage_never_crashes_the_server(state):
    rng = random.Random(29112026)
    names = ["w.fn", "w.pair", "w.len", "w.end", "w.cost", "w.volume", "w.margin", "w.volume0", "w.volume1",
             "w.margin0", "w.cost1", "w.in", "w.out", "w.from", "w.to", "w.c.x", "w.d.y", "lang", "case", "pair", "t1"]
    junk = ["", "1", "0", "-1", "1.5", "1e3", "%00", "..%2F..", "%3Cscript%3E", "2022-10", "2099-12", "inv", "status",
            "bread_flour1", "x" * 150, "%FF%FE", "12", "24", "0.3", "%20", "%E2%80%AE"]
    codes = set()
    for _ in range(400):
        q = "&".join(f"{rng.choice(names)}={rng.choice(junk)}" for _ in range(rng.randint(0, 6)))
        code = respond(state, f"/view/workbench?{q}")[0]
        codes.add(code)
        assert code in (200, 400, 414), q
    assert {200, 400} <= codes


def test_form_parse_defaults_are_the_latest_annual_window():
    form = parse_form({})
    assert form["fn"] == "inv" and form["len"] == "12" and form["end"] == _windows(form["pair"], 12)[-1]
    assert form["have"] == [] and form["values"] == {}


def test_page_keeps_form_values_in_state_and_has_no_digits_in_inputs(state):
    code, _, body, policy = respond(state, "/?screen=workbench&w.volume=1&w.volume0=1200&w.volume1=1100")
    assert code == 200 and "default-src 'none'" in policy
    assert '"w.volume0": "1200"' in body                                   # значение — в состоянии страницы
    assert 'data-param="w.volume0"' in body and 'value="1200"' not in body   # в разметке поля цифр нет


@pytest.fixture
def fake_claims(monkeypatch):
    """Модуль F5 в формате описания полей команды PROOF: форма строится из fields(), вызов — check(claim)."""
    mod = types.ModuleType("mc_mvp.claims_live")
    mod.fields = lambda: {"fields": [
        {"id": "product", "type": "choice", "required": True, "label_ru": "Товар", "label_uz": "Tovar",
         "values": [{"value": "Рис"}, {"value": "Яйца (10 штук)"}]},
        {"id": "period_a", "type": "month", "required": True, "label_ru": "Период A", "label_uz": "A davr"},
        {"id": "magnitude", "type": "number", "required": True, "label_ru": "Величина", "label_uz": "Kattalik"},
        {"id": "exact", "type": "boolean", "required": False, "label_ru": "Точно", "label_uz": "Aniq"},
        {"id": "comment", "type": "text", "required": False, "label_ru": "Комментарий", "label_uz": "Izoh"},
        {"id": "stated_by", "type": "text", "required": False, "label_ru": "Кто сказал", "label_uz": "Kim aytdi"},
    ]}
    mod.check = lambda claim: {"status": "ok", "claim": claim, "verdict": {"status": "supported", "value": 12.5,
                                                                          "rows": [1, 2.5, "Яйца (10 штук)"]}}
    monkeypatch.setitem(sys.modules, "mc_mvp.claims_live", mod)
    return mod


def test_team_form_is_built_from_fields_and_result_is_traced(state, sources, fake_claims):
    q = {"w.fn": "claim", "w.c.product": "Яйца (10 штук)", "w.c.period_a": "2022-10", "w.c.magnitude": "12.5",
         "w.c.exact": "yes"}
    assert_traced(state, sources, q) >= 3
    body = body_of(state, "/view/workbench?" + "&".join(f"{k}={quote(v)}" for k, v in q.items()))
    assert 'data-param="w.c.magnitude"' in body and "свободный текст" in body and "supported" in body
    assert respond(state, "/view/workbench?w.fn=claim&w.c.product=Хлеб")[0] == 400        # не из списка
    assert respond(state, "/view/workbench?w.fn=claim&w.c.stated_by=Иванов")[0] == 400     # не из списка
    assert respond(state, "/view/workbench?w.fn=claim&w.c.comment=abc")[0] == 400           # свободный текст
    assert respond(state, f"/view/workbench?w.fn=claim&w.c.stated_by={quote('третья сторона')}")[0] == 200
    assert respond(state, "/view/workbench?w.fn=claim&w.c.magnitude=много")[0] == 400
    assert_traced(state, sources, {"w.fn": "claim"})                                       # пустая форма


def test_stub_is_visible_while_module_is_missing(state):
    if wb.module("F3") is not None:
        pytest.skip("модуль F3 уже в сборке")
    body = body_of(state, "/view/workbench?w.fn=screen")
    assert "Модуль в разработке" in body and "screening_live.run" in body


def test_journal_records_runs_but_not_views(tmp_path):
    st = State(journal_path=tmp_path / "runs.jsonl")
    for target in ("/view/workbench?w.end=2022-10", "/view/workbench?w.fn=status", "/view/workbench?w.fn=catalog",
                   "/view/workbench?w.fn=screen"):
        assert respond(st, target)[0] == 200
    rows = st.journal.tail()
    # просмотр состояния не журналируется; каталог F1 — вызов функции и журналируется (W2 F9-1, T-UI-5)
    assert [r["function"] for r in rows] == ["F4", "F1", "F3"]
    assert rows[0]["params"]["end"] == "2022-10" and rows[0]["status"] == "ok"
    body = respond(st, "/view/workbench?w.fn=status")[2]
    assert "runs.jsonl" in body and rows[0]["result_sha256"][:16] in body
    src = check.Sources(st)
    r = check.check_fragment(body, [], check.sources_for(st, "workbench", {"w.fn": "status"}, src))
    assert r["problems"] == []


@pytest.mark.parametrize("fn,prefix", [("claim", "w.c."), ("det", "w.d.")])
def test_team_module_examples_fill_the_form_and_are_traced(state, sources, fn, prefix):
    from mc_demo.workbench import _examples
    examples = _examples(fn)
    if not examples:
        pytest.skip("модуль команды ещё не в сборке")
    for eid in examples:
        for lang in ("ru", "uz"):
            assert_traced(state, sources, {"w.fn": fn, prefix + "ex": eid, "lang": lang})
    assert respond(state, f"/view/workbench?w.fn={fn}&{prefix}ex=nope")[0] == 400


def test_detector_on_real_data_shows_plan_not_verdict(state, sources):
    from mc_demo.workbench import _examples
    ex = _examples("det")
    if not ex:
        pytest.skip("модуль F6 ещё не в сборке")
    q = {"w.fn": "det", "w.d.ex": next(iter(ex)), "w.d.data_kind": "real"}
    assert_traced(state, sources, q)
    body = body_of(state, "/view/workbench?" + "&".join(f"{k}={quote(v)}" for k, v in q.items()))
    assert "План проверки на реальных данных" in body and "required_n" in body
