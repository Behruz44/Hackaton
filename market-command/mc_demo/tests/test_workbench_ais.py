"""Statement -> claims in the workbench (function ais): demo statements and pasted text, modes, confirmation,
market context and EV, journal, refusals. No network."""

from __future__ import annotations

import html
import json
import re
from urllib.parse import quote

import pytest

from mc_ai import extractor as ai_extractor
from mc_ai import prompt as ai_prompt
from mc_ai import statement as ai_statement
from mc_ai.extractor import sha256_text
from mc_demo import ais_input, check
from mc_demo.serve import respond
from mc_demo.views import State
from mc_demo.workbench import FNS, FUNCTION

RULES_TEXT = "Хлеб подорожал на 5% с сентября 2026 по октябрь 2026"
UZ_TEXT = "Non narxi 2026-yil sentyabrdan oktyabrgacha 3% oshdi"


@pytest.fixture(scope="module")
def jstate(tmp_path_factory: pytest.TempPathFactory) -> State:
    """Server state with a journal in a temporary directory; live mode off."""
    return State(journal_path=tmp_path_factory.mktemp("journal") / "runs.jsonl")


@pytest.fixture(scope="module")
def sources(jstate: State) -> check.Sources:
    return check.Sources(jstate)


@pytest.fixture(autouse=True)
def no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Recorded and rules modes never start the claude CLI."""
    def forbidden(*_a: object, **_k: object) -> None:
        msg = "a process was started"
        raise AssertionError(msg)
    monkeypatch.setattr(ai_extractor.subprocess, "run", forbidden)
    ai_statement._cache.clear()


def target(query: dict[str, str]) -> str:
    return "/view/workbench?" + "&".join(f"{k}={quote(v)}" for k, v in query.items())


def page(state: State, query: dict[str, str]) -> str:
    code, _, body, _ = respond(state, target(query))
    assert code == 200, (query, body[:300])
    return body.replace("<wbr>", "")


def assert_traced(state: State, sources: check.Sources, query: dict[str, str]) -> str:
    """The page renders; every number and code checks out; no external addresses."""
    body = page(state, query)
    r = check.check_fragment(body, check.bundles_for(state, "workbench", query),
                             check.sources_for(state, "workbench", query, sources))
    assert r["problems"] == [], (query, r["problems"][:5])
    assert check.external_addresses(body) == []
    return body


def last_journal(state: State) -> dict:
    return json.loads(state.journal.path.read_text(encoding="utf-8").splitlines()[-1])


def test_menu_has_ais_right_after_ai():
    assert FNS[FNS.index("ai") + 1] == "ais"
    assert FUNCTION["ais"] == "AIS"


@pytest.mark.parametrize("sid", ["A-S1", "B-S1", "C-S1"])
@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_demo_statements_proposed_and_checked(jstate: State, sources: check.Sources, sid: str, lang: str):
    body = assert_traced(jstate, sources, {"w.fn": "ais", "w.s.demo": sid, "lang": lang})
    assert 'data-param="w.s.rej"' in body
    body = assert_traced(jstate, sources, {"w.fn": "ais", "w.s.demo": sid, "w.s.ok": "1", "lang": lang})
    assert "<code>supported</code>" in body or "<code>contradicted</code>" in body or \
        "<code>insufficient_data</code>" in body


def test_confirmation_journals_mode_model_and_hashes(jstate: State, sources: check.Sources):
    assert_traced(jstate, sources, {"w.fn": "ais", "w.s.demo": "A-S1", "w.s.rej": "2", "w.s.ok": "1"})
    e = last_journal(jstate)
    assert e["function"] == "AIS"
    p = e["params"]
    text = ais_input.demo_statements()["A-S1"]["text"]
    assert p["event"] == "ais_check"
    assert p["mode"] == "recorded"
    assert p["live_allowed"] is False
    assert p["model"] == "claude-opus-5-5"
    assert p["prompt_version"] == ai_prompt.CLAIMS_PROMPT_VERSION
    assert p["text_sha256"] == sha256_text(text)
    assert re.fullmatch(r"[0-9a-f]{64}", p["answer_sha256"])
    assert p["company"] == "A"
    assert p["rejected_by_specialist"] == 1
    assert p["ev"] == "0=supported, 1=supported, 3=not_run"
    assert p["market"] == "0=refuted, 1=not_run, 3=not_run"           # A-S1 names the CASE_PACK months


@pytest.mark.parametrize(("text", "lang"), [(RULES_TEXT, "ru"), (UZ_TEXT, "uz")])
def test_pasted_text_without_a_record_uses_the_rules(jstate: State, sources: check.Sources, text: str, lang: str):
    body = assert_traced(jstate, sources, {"w.fn": "ais", "w.s.text": text, "w.s.lang": lang, "w.s.ok": "1"})
    assert "<code>no_record</code>" in body
    p = last_journal(jstate)["params"]
    assert p["source"] == "rules"
    assert p["fallback"] == "no_record"
    assert p.get("model") is None                                 # the journal leaves out empty params
    assert p.get("answer_sha256") is None
    assert p["text_sha256"] == sha256_text(text)
    assert p["market"] in {f"0={v}" for v in ("supported_within_limits", "refuted", "non_identifiable",
                                              "depends_on_reading")}


def test_market_link_opens_the_claim_form(jstate: State):
    body = page(jstate, {"w.fn": "ais", "w.s.demo": "A-S1"})
    hrefs = [html.unescape(h) for h in re.findall(r'data-go="claim" href="([^"]+)"', body)]
    assert hrefs
    code, *_ = respond(jstate, hrefs[0].replace("/?screen=workbench&", "/view/workbench?"))
    assert code == 200


def test_live_mode_is_refused_without_the_operator_flag(jstate: State):
    code, *_ = respond(jstate, target({"w.fn": "ais", "w.s.demo": "A-S1", "w.s.mode": "live"}))
    assert code == 400
    modes = re.findall(r'data-param="w\.s\.mode" data-v="(\w+)"', page(jstate, {"w.fn": "ais"}))
    assert modes == ["recorded", "rules"]


def test_live_mode_with_the_flag_falls_back_explicitly(tmp_path, monkeypatch: pytest.MonkeyPatch):
    def no_cli(*_a: object, **_k: object) -> None:
        msg = "claude"
        raise FileNotFoundError(msg)
    monkeypatch.setattr(ai_extractor.subprocess, "run", no_cli)
    monkeypatch.setattr(ai_extractor.shutil, "which", lambda _n: "claude")
    state = State(journal_path=tmp_path / "runs.jsonl", ai_live=True)
    body = page(state, {"w.fn": "ais", "w.s.demo": "B-S1", "w.s.mode": "live"})
    assert 'w.s.mode" data-v="live"' in body
    p = last_journal(state)["params"]
    assert p["live_allowed"] is True
    assert p["mode"] == "live"
    assert p["source"] == "ai_recorded"
    assert p["fallback"] == "no_cli"


@pytest.mark.parametrize("query", [
    {"w.s.demo": "Z-S9"}, {"w.s.demo": "../A-S1"}, {"w.s.lang": "en"}, {"w.s.mode": "auto"},
    {"w.s.demo": "A-S1", "w.s.rej": "9"}, {"w.s.rej": "x"}, {"w.s.ok": "yes"}, {"w.s.co": "Z"},
    {"w.s.text": "x" * 2001}, {"w.s.text": "a\x01b"}, {"w.s.text": "Хлеб", "w.s.demo": "A-S1"}, {"w.s.path": "/etc"},
])
def test_refused_parameters(jstate: State, query: dict[str, str]):
    code, *_ = respond(jstate, target({"w.fn": "ais", **query}))
    assert code == 400


def test_statement_parameters_only_on_their_function(jstate: State):
    code, *_ = respond(jstate, target({"w.fn": "ai", "w.s.demo": "A-S1"}))
    assert code == 400


def test_demo_statement_language_tag_maps_to_screen_language(monkeypatch):
    idx = ais_input.ai_demo.index()
    uz = [{**idx["statements"][0], "statement_id": "U-S1", "language": "uz-Latn"}]
    monkeypatch.setattr(ais_input.ai_demo, "index", lambda: {**idx, "statements": idx["statements"] + uz})
    demos = ais_input.demo_statements()
    assert demos["U-S1"]["lang"] == "uz"
    assert {d["lang"] for k, d in demos.items() if k != "U-S1"} == {"ru"}
    f = ais_input.parse({"w.s.demo": "U-S1"}, "ais")
    assert f is not None
    assert f["lang"] == "uz"
