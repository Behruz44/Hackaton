"""AI document input in the workbench (mc_ai, M3): inbox, modes, live flag, confirmation, EV, journal and the
quote markup that mc_demo.check verifies against the document text."""

from __future__ import annotations

import hashlib
import html
import json
import re
from urllib.parse import quote

import pytest

from mc_ai import extractor as ai_extractor
from mc_ai import screen as ai_screen
from mc_demo import check
from mc_demo.i18n import S
from mc_demo.serve import respond
from mc_demo.views import State
from mc_demo.workbench import FNS, FUNCTION, ai_quote

DOCS = ("A-D1.txt", "A-D2.txt", "A-D3.txt", "B-D2.txt", "B-D3.txt", "C-D2.txt")


@pytest.fixture(scope="module")
def jstate(tmp_path_factory: pytest.TempPathFactory) -> State:
    """Server state with a journal in a temporary directory; demo inbox; live mode off."""
    return State(journal_path=tmp_path_factory.mktemp("journal") / "runs.jsonl")


@pytest.fixture(scope="module")
def sources(jstate: State) -> check.Sources:
    return check.Sources(jstate)


@pytest.fixture
def no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Recorded and manual modes never start the claude CLI."""
    def forbidden(*_a: object, **_k: object) -> None:
        msg = "a process was started"
        raise AssertionError(msg)
    monkeypatch.setattr(ai_extractor.subprocess, "run", forbidden)


def target(query: dict[str, str]) -> str:
    return "/view/workbench?" + "&".join(f"{k}={quote(v)}" for k, v in query.items())


def page(state: State, query: dict[str, str]) -> str:
    code, _, body, _ = respond(state, target(query))
    assert code == 200, (query, body[:300])
    return body.replace("<wbr>", "")


def assert_traced(state: State, sources: check.Sources, query: dict[str, str]) -> str:
    """The page renders; every number, code and quote checks out; no external addresses."""
    body = page(state, query)
    r = check.check_fragment(body, check.bundles_for(state, "workbench", query),
                             check.sources_for(state, "workbench", query, sources))
    assert r["problems"] == [], (query, r["problems"][:5])
    assert check.external_addresses(body) == []
    return body


def last_journal(state: State) -> dict:
    return json.loads(state.journal.path.read_text(encoding="utf-8").splitlines()[-1])


# ---------------------------------------------------------------- quote markup checked by mc_demo.check

TEXT = "Счёт № 118 от 06.11.2026: мука 216 т, итого 2 203 200 000 сум."
SHA = hashlib.sha256(TEXT.encode()).hexdigest()


def test_valid_quote_passes_and_its_digits_are_not_counted():
    start = TEXT.index("мука")
    frag = "<p>" + ai_quote(SHA, TEXT, [start, len("мука 216 т")]) + "</p>"
    _, problems = check.check_quotes(frag, {SHA: TEXT})
    assert problems == []
    r = check.check_fragment(frag, [], _bare_sources({SHA: TEXT}))
    assert r["problems"] == []


def test_changed_digit_in_quote_is_caught():
    start = TEXT.index("мука")
    frag = ai_quote(SHA, TEXT, [start, len("мука 216 т")]).replace("216", "218")
    _, problems = check.check_quotes(frag, {SHA: TEXT})
    assert len(problems) == 1
    assert "не совпадает" in problems[0]


def test_quote_without_attributes_is_caught():
    for frag in ('<span class="quote">мука 216 т</span>', '<span class="quote" data-doc="x">мука</span>',
                 f'<span class="quote" data-doc="{SHA}" data-at="5">мука 216 т</span>'):
        r = check.check_fragment(frag, [], _bare_sources({SHA: TEXT}))
        assert any("без атрибутов" in x for x in r["problems"]), frag


def test_quote_of_unknown_document_or_wrong_place_is_caught():
    start = TEXT.index("мука")
    other = "0" * 64
    _, p1 = check.check_quotes(ai_quote(SHA, TEXT, [start, 10]).replace(SHA, other), {SHA: TEXT})
    assert "неизвестного документа" in p1[0]
    shifted = (f'<span class="quote" data-doc="{SHA}" data-at="{start + 1}" data-len="10">'
               f'{TEXT[start:start + 10]}</span>')
    _, p2 = check.check_quotes(shifted, {SHA: TEXT})
    assert "не совпадает" in p2[0]
    _, p3 = check.check_quotes(f'<span class="quote" data-doc="{SHA}" data-at="0" data-len="4"><b>Счёт</b></span>',
                               {SHA: TEXT})
    assert "разметка" in p3[0]


def _bare_sources(texts: dict[str, str]) -> check.Sources:
    """Sources without any data file: only document texts (for fragments that hold nothing else)."""
    s = check.Sources.__new__(check.Sources)
    s.codes, s.dates, s.csv, s.json, s.texts = set(), set(), {}, {}, texts
    return s


# ---------------------------------------------------------------- the screen

def test_menu_has_ai_right_after_ev():
    assert FNS[FNS.index("ev") + 1] == "ai"
    assert FUNCTION["ai"] == "AI"


@pytest.mark.usefixtures("no_process")
@pytest.mark.parametrize("name", DOCS)
@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_every_demo_document_proposed_and_checked(jstate: State, sources: check.Sources, name: str, lang: str):
    body = assert_traced(jstate, sources, {"w.fn": "ai", "w.a.doc": name, "lang": lang})
    assert body.count('class="quote"') >= 2                       # field quotes and the document text
    assert_traced(jstate, sources, {"w.fn": "ai", "w.a.doc": name, "w.a.ok": "1", "lang": lang})


@pytest.mark.usefixtures("no_process")
def test_confirmation_runs_ev_and_journals_hashes(jstate: State, sources: check.Sources):
    body = assert_traced(jstate, sources, {"w.fn": "ai", "w.a.doc": "A-D3.txt", "w.a.ok": "1"})
    assert "<code>supported</code>" in body
    e = last_journal(jstate)
    assert e["function"] == "AI"
    p = e["params"]
    assert p["event"] == "ai_confirm_check"
    assert p["mode"] == "recorded"
    assert p["live_allowed"] is False
    assert p["model"] == "claude-opus-5-5"
    text = (ai_screen.DEFAULT_INBOX / "A-D3.txt").read_bytes()
    assert p["file_sha256"] == hashlib.sha256(text).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", p["doc_sha256"])
    assert re.fullmatch(r"[0-9a-f]{64}", p["answer_sha256"])
    assert p["statuses"] == "A-C1=supported, A-C2=supported"


@pytest.mark.usefixtures("no_process")
def test_specialist_rejection_and_manual_mode(jstate: State, sources: check.Sources):
    assert_traced(jstate, sources, {"w.fn": "ai", "w.a.doc": "A-D3.txt", "w.a.rej": "0,2", "w.a.ok": "1"})
    assert last_journal(jstate)["params"]["rejected_by_specialist"] == 2
    manual = "date = 2026-11-06 | Дата составления реестра: 06.11.2026; issuer.type = counterparty"
    body = assert_traced(jstate, sources, {"w.fn": "ai", "w.a.doc": "A-D2.txt", "w.a.mode": "manual",
                                           "w.am.text": manual})
    assert "issuer.type" in html.unescape(body)
    assert S["wb_ai_not_applied"][0] in html.unescape(body)           # manual mode: the AI was not applied
    assert S["wb_ai_no_record_manual"][0] not in html.unescape(body)  # chosen, not a fallback
    assert last_journal(jstate)["params"]["source"] == "manual"


def test_live_mode_is_refused_without_the_operator_flag(jstate: State):
    code, *_ = respond(jstate, target({"w.fn": "ai", "w.a.doc": "A-D2.txt", "w.a.mode": "live"}))
    assert code == 400
    modes = re.findall(r'data-param="w\.a\.mode" data-v="(\w+)"', page(jstate, {"w.fn": "ai"}))
    assert modes == ["recorded", "manual"]


def test_live_mode_with_the_flag_falls_back_explicitly(tmp_path, monkeypatch: pytest.MonkeyPatch):
    ai_screen._cache.clear()

    def no_cli(*_a: object, **_k: object) -> None:
        msg = "claude"
        raise FileNotFoundError(msg)
    monkeypatch.setattr(ai_extractor.subprocess, "run", no_cli)
    monkeypatch.setattr(ai_extractor.shutil, "which", lambda _n: "claude")
    state = State(journal_path=tmp_path / "runs.jsonl", ai_live=True)
    body = page(state, {"w.fn": "ai", "w.a.doc": "A-D2.txt", "w.a.mode": "live"})
    assert "<code>no_cli</code>" in body
    p = last_journal(state)["params"]
    assert p["live_allowed"] is True
    assert p["mode"] == "live"
    assert p["fallback"] == "no_cli"
    ai_screen._cache.clear()


@pytest.mark.parametrize("query", [
    {"w.a.doc": "../../etc/passwd"}, {"w.a.doc": "index.json"}, {"w.a.doc": "A-S1.txt"}, {"w.a.doc": "x.txt"},
    {"w.a.mode": "auto"}, {"w.a.doc": "A-D2.txt", "w.a.rej": "99"}, {"w.a.ok": "yes"}, {"w.a.kind": "poem"},
    {"w.am.text": "date=1"}, {"w.a.path": "/etc"},
])
def test_refused_parameters(jstate: State, query: dict[str, str]):
    code, *_ = respond(jstate, target({"w.fn": "ai", **query}))
    assert code == 400


def test_new_document_in_an_operator_inbox(tmp_path, sources: check.Sources):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "invoice_new.txt").write_text((ai_screen.DEFAULT_INBOX / "A-D2.txt").read_text(encoding="utf-8"),
                                           encoding="utf-8")
    state = State(ai_docs=inbox, journal_path=tmp_path / "runs.jsonl")
    body = page(state, {"w.fn": "ai", "w.a.doc": "invoice_new.txt"})
    assert 'data-param="w.a.co"' in body
    assert 'data-param="w.a.kind"' in body
    body = page(state, {"w.fn": "ai", "w.a.doc": "invoice_new.txt", "w.a.co": "A", "w.a.kind": "invoice_series"})
    # No recorded answer and live off: the screen switches to manual mode and says that the AI was not applied.
    assert "<code>no_record</code>" not in body
    assert 'data-param="w.am.text"' in body
    for key in ("wb_ai_not_applied_title", "wb_ai_not_applied", "wb_ai_no_record_manual"):
        assert S[key][0] in html.unescape(body), key
    params = last_journal(state)["params"]
    assert (params["mode"], params["fallback"]) == ("manual", "no_record")
    query = {"w.fn": "ai", "w.a.doc": "invoice_new.txt", "w.a.co": "A", "w.a.kind": "invoice_series",
             "w.a.mode": "manual", "w.am.text": "date = 2026-11-06 | Дата составления реестра: 06.11.2026"}
    own = check.Sources.__new__(check.Sources)
    own.__dict__.update(sources.__dict__)
    own.texts = check.document_texts(state)
    r = check.check_fragment(page(state, query), check.bundles_for(state, "workbench", query),
                             check.sources_for(state, "workbench", query, own))
    assert r["problems"] == []
