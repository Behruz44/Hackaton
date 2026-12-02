"""T-UI-2 п.2: дело F7 по HTTP — F3 → F4 → F5 (по ссылкам страниц) → «Добавить в дело» → страница дела и выгрузка
/case.html и /case.json только из журнала этого сервера; шаги дела — с теми же хешами, что у результатов страниц."""
from __future__ import annotations

import html
import json
import re
import threading
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, build_opener

import pytest

from mc_demo import check
from mc_demo.serve import make_server, respond
from mc_demo.views import State
from mc_demo.workbench import compute, parse_form
from mc_mvp import case_file
from mc_mvp.provenance import sha256_obj


@pytest.fixture(scope="module")
def jstate(tmp_path_factory):
    """Сервер с журналом во временном каталоге (вне репозитория): дело собирается только из него."""
    return State(journal_path=tmp_path_factory.mktemp("journal") / "runs.jsonl")


@pytest.fixture(scope="module")
def http(jstate):
    server = make_server(jstate, 0, quiet=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    opener = build_opener(ProxyHandler({}))
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def get(path: str):
        try:
            with opener.open(base + path, timeout=120) as r:
                return r.status, dict(r.headers), r.read().decode("utf-8").replace("<wbr>", "")
        except HTTPError as e:
            return e.code, dict(e.headers), e.read().decode("utf-8")
    yield get
    server.shutdown()
    server.server_close()


def link(body: str, go: str, pair: str | None = None) -> str:
    pat = rf'<a class="go" data-go="{go}"' + (rf' data-pair="{pair}"' if pair else "") + r'[^>]* href="([^"]+)"'
    found = re.findall(pat, body)
    assert found, go
    return html.unescape(found[0])


def wq(href: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(href).query).items() if k.startswith("w.")}


def test_f3_f4_f5_steps_go_into_the_case_with_the_same_hashes(http, jstate, sources):
    pages = []
    # F3: обзор → «Подробно» по хлебу/муке
    _, _, ov = http("/?screen=workbench&w.fn=overview")
    f3 = link(ov, "screen", "bread_flour1")
    # F4: обзор → «Исследовать эту пару»
    f4 = link(ov, "inv", "bread_flour1")
    for href in (f3, f4):
        code, _, body = http(href)
        assert code == 200
        pages.append((href, body))
    # F5: из F4 — «Проверить утверждение по этой паре»; специалист дописывает направление, величину и единицу
    f5 = link(pages[1][1], "claim") + "&" + "&".join(f"w.c.{k}={v}" for k, v in
                                                     (("direction", "up"), ("magnitude", "5"), ("unit", "percent")))
    # после T-F5-7 ссылка пары передаёт значения как w.c.lk.<поле> (слабее текста утверждения)
    assert wq(f5)["w.c.lk.period_a"] == "2026-10" and wq(f5)["w.c.lk.period_b"] == "2025-10"
    code, _, body = http(f5)
    assert code == 200
    pages.append((f5, body))

    shown = [re.findall(r'data-step-hash="([^"]+)"', body) for _, body in pages]
    assert all(len(x) == 1 for x in shown)                     # у каждой страницы F3/F4/F5 — одна строка «хеш шага»
    added = []
    for href, body in pages:
        add = link(body, "case-add")
        code, _, case_page = http(add)
        assert code == 200
        added.append(int(wq(add)["w.add"]))
    assert added == sorted(added) and len(set(added)) == 3

    # хеши тех же шагов, посчитанные заново тем же путём, что у сервера и у проверки mc_demo.check
    expected = []
    for (href, _), fn in zip(pages, ("screening_live.run", "investigate.run", "claims_live.check")):
        result = compute(jstate, parse_form(wq(href)))["result"]
        expected.append((fn, case_file._step_hash(result)[0], sha256_obj(result)))

    code, headers, raw = http("/case.json")
    assert code == 200 and headers["Content-Type"].startswith("application/json")
    bundle = json.loads(raw)
    assert bundle["status"] == "ok" and bundle["step_count"] == 3
    assert [(s["fn"], s["hash"], s["result_sha256"]) for s in bundle["steps"]] == expected
    # хеш шага в деле равен хешу, показанному на странице этого шага (F4 — главный случай: у его документа экрана
    # нет поля output, и хеш документа отличается — он подписан отдельно)
    assert [s["hash"] for s in bundle["steps"]] == [html.unescape(x[0]) for x in shown]
    # строки журнала сервера: те же sha256 результатов (дело собрано только из них)
    journal = [json.loads(x) for x in jstate.journal.path.read_text(encoding="utf-8").splitlines()]
    shas = [x["result_sha256"] for x in journal]
    assert all(e[2] in shas for e in expected)
    assert [x["params"] for x in journal if x["function"] == "F7" and "add" in x["params"]][-3:] == \
        [{"add": n} for n in added]
    assert any(x["function"] == "F7" and x["params"].get("event") == "build" for x in journal)   # сборка — в журнале

    # страница дела показывает те же хеши и пакет
    code, _, case_page = http("/?screen=workbench&w.fn=case")
    assert code == 200
    for _, h, _ in expected:
        assert h in case_page
    assert bundle["bundle_sha256"] in case_page
    q = {"w.fn": "case"}
    _, _, frag, _ = respond(jstate, "/view/workbench?w.fn=case")
    r = check.check_fragment(frag, check.bundles_for(jstate, "workbench", q), check.sources_for(jstate, "workbench", q,
                                                                                               check.Sources(jstate)))
    assert r["problems"] == [], r["problems"][:5]

    # отчёт для печати: самодостаточен, без сценариев и внешних ресурсов, строгая политика содержимого
    code, headers, report = http("/case.html")
    assert code == 200 and headers["Content-Type"].startswith("text/html")
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert "<script" not in report and check.external_addresses(report) == []
    for _, h, _ in expected:
        assert html.escape(h) in report

    # убрать шаг из дела — обычной ссылкой со страницы дела
    drop = link(case_page, "case-drop")
    assert http(drop)[0] == 200
    assert json.loads(http("/case.json")[2])["step_count"] == 2


@pytest.mark.parametrize("path", [
    "/case.json?x=1", "/case.html?path=%2Fetc%2Fpasswd", "/case.html?journal=..%2Fruns.jsonl",
    "/?screen=workbench&w.fn=case&w.add=999999", "/?screen=workbench&w.fn=case&w.add=0",
    "/?screen=workbench&w.fn=case&w.add=1x", "/?screen=workbench&w.fn=screen&w.add=1",
    "/?screen=workbench&w.fn=case&w.drop=%2E%2E",
])
def test_case_parameters_are_whitelisted(http, path):
    assert http(path)[0] == 400


def test_without_journal_the_case_is_refused(state, sources):
    """Сервер без журнала: дела нет — страница и выгрузка говорят почему, ничего не собирается из других мест."""
    code, _, body, _ = respond(state, "/view/workbench?w.fn=case")
    assert code == 200 and "Журнал запусков выключен" in body
    assert 'data-go="case-add"' not in respond(state, "/view/workbench?w.fn=screen")[2]
    code, kind, raw, _ = respond(state, "/case.json")
    assert code == 200 and json.loads(raw)["status"] == "refused"
    r = check.check_fragment(body, [], check.sources_for(state, "workbench", {"w.fn": "case"}, sources))
    assert r["problems"] == []


def test_catalog_links_to_overview(state):
    _, _, body, _ = respond(state, "/view/workbench?w.fn=catalog")
    assert link(body, "overview").endswith("w.fn=overview")


def test_f4_page_hash_equals_case_hash_and_doc_hash_is_labelled_apart(http, jstate):
    """Находка сквозного сценария (High): у F4 хеш в деле и на странице совпадает; хеш документа экрана без output
    подписан отдельно и не выдаётся за хеш шага."""
    href = "/?screen=workbench&w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2026-10"
    _, _, body = http(href)
    page_hash = html.unescape(re.findall(r'data-step-hash="([^"]+)"', body)[0])
    result = compute(jstate, parse_form(wq(href)))["result"]
    assert "output" in result and page_hash == case_file._step_hash(result)[0]
    doc_hash = "sha256:" + sha256_obj({k: v for k, v in result.items() if k != "output"})
    assert doc_hash != page_hash and doc_hash in body
    assert "Хеш записи на экране (результат без поля output" in body
    assert http(link(body, "case-add"))[0] == 200
    bundle = json.loads(http("/case.json")[2])
    assert bundle["steps"][-1]["fn"] == "investigate.run" and bundle["steps"][-1]["hash"] == page_hash
