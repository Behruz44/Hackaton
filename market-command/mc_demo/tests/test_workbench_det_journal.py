"""T-UI-4: F6 в рабочем месте — журнал протокола выбором из каталога demo/journals (белый список имён, путь в параметрах
не передаётся): w.d.journal=<имя> -> protocol_journal -> blindspot_live.check. Без журнала — insufficient_evidence."""
from __future__ import annotations

import json
import re
import sys
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener

import pytest

from mc_demo import check, workbench
from mc_demo.cases import Rejected
from mc_demo.serve import make_server, respond
from mc_demo.views import State
from mc_demo.workbench import compute, journal_names, load_journal, parse_form
from mc_mvp import blindspot_live as bl
from mc_mvp.tests.test_blindspot_live import _form_from_handoff

ROOT = Path(__file__).resolve().parents[2]
NAMES = ("detector_insufficient", "detector_supported", "forged_sample_replaced")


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


def q_of(**extra) -> dict:
    return {"w.fn": "det", "w.d.ex": "supported", **extra}


def target(q: dict) -> str:
    return "/view/workbench?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items())


def result_of(state, **extra) -> dict:
    return compute(state, parse_form(q_of(**extra)))["result"]


def test_catalog_lists_exactly_the_three_journals():
    assert journal_names() == NAMES
    for n in NAMES:
        assert set(load_journal(n)) == {"frame", "log", "results"}


def test_w5_copies_are_the_w5_protocol_files():
    for n in ("detector_insufficient", "detector_supported"):
        d = ROOT / "evidence/w5/protocol" / n
        got = load_journal(n)
        for part, fname in (("frame", "frame.json"), ("log", "protocol_log.json"), ("results", "audit_results.json")):
            assert got[part] == json.loads((d / fname).read_text(encoding="utf-8")), (n, part)


@pytest.mark.parametrize("name, handoff, status", [("detector_supported", "detector_supported", "supported_within_limits"),
                                                   ("detector_insufficient", "detector_insufficient", "insufficient_evidence")])
def test_w5_journals_give_the_recorded_verdicts(name, handoff, status):
    form, rec = _form_from_handoff(f"handoffs/w5/{handoff}.json")
    r = bl.check({**form, "protocol_journal": load_journal(name)})
    assert r["journal_verified"] is True and r["status"] == rec["verdict"]["status"] == status


def test_forged_journal_from_the_list_is_not_verified():
    form, _ = _form_from_handoff("handoffs/w5/detector_supported.json")
    r = bl.check({**form, "protocol_journal": load_journal("forged_sample_replaced")})
    assert r["status"] == "insufficient_evidence" and r["definite"] is False and r["journal_verified"] is False
    assert {p["name"]: p["status"] for p in r["journal"]["preconditions"]}["sample_matches_committed_draw"] == "violated"


def test_screen_with_journal_verdict_only_when_verified(state, sources):
    ok = result_of(state, **{"w.d.journal": "detector_supported"})
    assert ok["status"] == "supported_within_limits" and ok["journal_verified"] is True
    forged = result_of(state, **{"w.d.journal": "forged_sample_replaced"})
    assert forged["status"] == "insufficient_evidence" and forged["journal_verified"] is False
    none = result_of(state)
    assert none["status"] == "insufficient_evidence" and none["journal"]["provided"] is False
    other = result_of(state, **{"w.d.journal": "detector_insufficient"})       # числа формы не совпадают с журналом
    assert other["status"] == "insufficient_evidence" and other["journal"]["mismatches"]


@pytest.mark.parametrize("journal", ["", "detector_supported", "forged_sample_replaced", "detector_insufficient"])
def test_http_page_numbers_have_sources(http, state, sources, journal):
    q = q_of(**({"w.d.journal": journal} if journal else {}))
    code, body = http(target(q))
    assert code == 200
    r = check.check_fragment(body, check.bundles_for(state, "workbench", q), check.sources_for(state, "workbench", q, sources))
    assert r["problems"] == [], r["problems"][:5]
    assert "<script" not in body and "<form" not in body.lower()


def test_picker_shows_names_only_not_paths(http):
    code, body = http(target({"w.fn": "det"}))
    assert code == 200
    for n in NAMES:
        assert f'data-param="w.d.journal" data-v="{n}"' in body
    assert 'data-param="w.d.journal" data-v=""' in body
    assert "demo/journals" not in body and ".json" not in body and "/home/" not in body
    code, sel = http(target(q_of(**{"w.d.journal": "forged_sample_replaced"})))
    assert re.search(r'class="pick on sm" data-param="w\.d\.journal" data-v="forged_sample_replaced"', sel)
    assert "supported_within_limits" not in re.sub(r"<[^>]+>", " ", sel).split("Журнал протокола")[0]


@pytest.mark.parametrize("bad", ["nope", "../../etc/passwd", "..%2f..%2fetc%2fpasswd", "detector_supported.json",
                                 "demo/journals/detector_supported", "DETECTOR_SUPPORTED", "detector supported",
                                 "detector_supported%00", "x" * 61, "/etc/passwd", "~root", "detector-supported"])
def test_name_outside_list_is_400(http, bad):
    code, body = http("/view/workbench?w.fn=det&w.d.journal=" + (bad if "%" in bad else quote(bad, safe="")))
    assert code == 400 and "<script" not in body
    with pytest.raises(Rejected):
        parse_form({"w.fn": "det", "w.d.journal": bad})


def test_journal_cannot_be_given_as_a_value_of_the_field(http):
    code, _ = http("/view/workbench?w.fn=det&w.d.protocol_journal=" + quote('{"frame":{}}'))
    assert code == 400
    with pytest.raises(Rejected):
        parse_form({"w.fn": "det", "w.d.protocol_journal": "x"})


def test_only_regular_json_files_with_plain_names_are_listed(tmp_path, monkeypatch):
    (tmp_path / "ok_name.json").write_text("{}", encoding="utf-8")
    (tmp_path / "Bad.json").write_text("{}", encoding="utf-8")
    (tmp_path / "with space.json").write_text("{}", encoding="utf-8")
    (tmp_path / "digits1.json").write_text("{}", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    try:
        (tmp_path / "link.json").symlink_to(ROOT / "demo/journals/detector_supported.json")
        linked = True
    except OSError as exc:                          # Windows без режима разработчика и без прав администратора
        if getattr(exc, "winerror", None) != 1314:
            raise
        linked = False
    monkeypatch.setattr(workbench, "JOURNAL_DIR", tmp_path)
    assert journal_names() == ("ok_name",)
    if not linked:
        pytest.skip("символьная ссылка не создана: у пользователя Windows нет привилегии SeCreateSymbolicLinkPrivilege "
                    "(WinError 1314); остальные проверки теста выполнены, отказ для ссылки не проверен")
    with pytest.raises(Rejected):
        load_journal("link")


def test_missing_directory_gives_empty_list(tmp_path, monkeypatch):
    monkeypatch.setattr(workbench, "JOURNAL_DIR", tmp_path / "absent")
    assert journal_names() == ()
    with pytest.raises(Rejected):
        parse_form({"w.fn": "det", "w.d.journal": "detector_supported"})


def test_empty_value_means_no_journal(state):
    form = parse_form({"w.fn": "det", "w.d.ex": "supported", "w.d.journal": ""})
    assert "protocol_journal" not in form["det"] and form["det_journal"] is None


def test_journal_not_stored_in_run_log_params(state):
    form = parse_form(q_of(**{"w.d.journal": "detector_supported"}))
    params = workbench.form_params(form)
    assert params["journal"] == "detector_supported" and all(not isinstance(v, (dict, list)) for v in params.values())
