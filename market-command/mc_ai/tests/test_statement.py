"""Company statement -> claims (mc_ai.statement): extraction modes, fallbacks, rules, checks, journal. No network."""

from __future__ import annotations

import re

import pytest

from mc_ai import demo, prompt
from mc_ai import extractor as ext
from mc_ai import statement as st
from mc_ai import textcheck as tc
from mc_ai.extractor import ManualExtractor, sha256_text

STATEMENTS = {m["statement_id"]: (m, t) for m, t in demo.statements()}
RULES_TEXT = "Хлеб подорожал на 5% с сентября 2026 по октябрь 2026"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any attempt to start a process (the claude CLI) fails the test unless the test replaces it."""
    def forbidden(*_a, **_k):
        msg = "a process was started: recorded and rules modes must work without the CLI"
        raise AssertionError(msg)
    monkeypatch.setattr(ext.subprocess, "run", forbidden)
    st._cache.clear()
    yield
    st._cache.clear()


def _no_cli(monkeypatch) -> list[int]:
    calls: list[int] = []

    def no_cli(*_a, **_k):
        calls.append(1)
        msg = "claude"
        raise FileNotFoundError(msg)
    monkeypatch.setattr(ext.subprocess, "run", no_cli)
    monkeypatch.setattr(ext.shutil, "which", lambda _name: "claude")
    return calls


def _paths(claim: dict) -> dict:
    return {f["path"]: f for f in claim["accepted"]}


# ---------------------------------------------------------------- extraction

@pytest.mark.parametrize("sid", sorted(STATEMENTS))
def test_recorded_claims_come_with_verbatim_quotes(sid):
    _meta, text = STATEMENTS[sid]
    p = st.extract_claims(text, "ru")
    assert p["source"] == "ai_recorded"
    assert p["prompt_version"] == prompt.CLAIMS_PROMPT_VERSION
    assert p["model"] == "claude-opus-5-5"
    assert p["text_sha256"] == sha256_text(text)
    assert re.fullmatch(r"[0-9a-f]{64}", p["answer_sha256"])
    assert p["claims"]
    for c in p["claims"]:
        for f in c["accepted"]:
            assert tc.quote_in_text(f["quote"], text)
            start, length = f["span"]
            assert tc.normalize(text[start:start + length]) == tc.normalize(f["quote"])
        assert {"text_ru", "type"} <= set(_paths(c))
        if tc.numbers_in(str(_paths(c)["text_ru"]["value"])):
            assert "metric.value" in _paths(c)                    # a claim with a number carries its value


def test_statement_a_claims_and_their_market_form():
    _meta, text = STATEMENTS["A-S1"]
    claims = st.extract_claims(text, "ru")["claims"]
    assert [c["type"] for c in claims] == ["cost_pass_through", "cost_level", "cost_level", "cost_level"]
    bread = claims[0]["market"]
    assert bread["form"] == {"product": "Хлеб пшеничный из муки 1-го сорта", "period_a": "2026-10",
                             "period_b": "2025-10", "direction": "up", "unit": "percent", "magnitude": 10.0,
                             "qualifier": "about"}                 # months as in CASE_PACK; '>=' is the EV bound
    assert bread["missing"] == []
    assert {"product_by_rules:text_ru", "qualifier_about_for_pass_through"} <= set(bread["notes"])
    market = st.confirm_and_check(st.extract_claims(text, "ru"), company="A")["results"][0]["market"]
    assert market["status"] == "checked"
    assert market["verdict"] == "refuted"                         # the snapshot does not give +10% for bread
    flour = claims[1]["market"]
    assert "product" in flour["missing"]                          # "flour" without a grade: two grades in the catalog


def test_geography_outside_the_snapshot_blocks_the_market_check():
    _meta, text = STATEMENTS["C-S1"]
    city = st.extract_claims(text, "ru")["claims"][2]
    assert _paths(city)["geography"]["value"] == "в нашем городе"
    assert city["market"]["missing"][0] == "geography_outside_snapshot"


def test_without_a_record_the_rule_parser_proposes_and_the_market_check_runs():
    p = st.extract_claims(RULES_TEXT, "ru")
    assert p["source"] == "rules"
    assert p["fallback"] == {"code": "no_record", "mode": "rules", "after": None}
    assert p["model"] is None
    c = p["claims"][0]
    assert c["market"]["missing"] == []
    r = st.confirm_and_check(p, company="C")["results"][0]
    assert r["market"]["status"] == "checked"
    assert r["market"]["verdict"] in {"supported_within_limits", "refuted", "non_identifiable", "depends_on_reading"}
    assert isinstance(r["market"]["recomputed"], float)
    assert r["ev"] == {"status": "not_run", "reason": "no_type", "claim_id": None}


def test_rules_mode_skips_the_model():
    _meta, text = STATEMENTS["A-S1"]
    p = st.extract_claims(text, "ru", "rules")
    assert p["source"] == "rules"
    assert p["fallback"] is None
    assert p["answer_sha256"] is None


def test_live_mode_needs_the_operator_flag():
    with pytest.raises(st.StatementError) as exc:
        st.extract_claims(STATEMENTS["A-S1"][1], "ru", "live")
    assert exc.value.code == "live_off"


def test_live_without_cli_falls_back_to_the_recorded_answer(monkeypatch):
    calls = _no_cli(monkeypatch)
    text = STATEMENTS["B-S1"][1]
    p = st.extract_claims(text, "ru", "live", live_allowed=True)
    assert p["source"] == "ai_recorded"
    assert p["fallback"]["code"] == "no_cli"
    st.extract_claims(text, "ru", "live", live_allowed=True)        # a page reload reuses the proposal
    assert len(calls) == 1


def test_live_without_cli_and_record_falls_back_to_the_rules(monkeypatch):
    _no_cli(monkeypatch)
    p = st.extract_claims(RULES_TEXT, "ru", "live", live_allowed=True)
    assert p["source"] == "rules"
    assert p["fallback"] == {"code": "no_record", "mode": "rules", "after": "live_unavailable"}


@pytest.mark.parametrize(("text", "lang", "code"), [
    ("", "ru", "no_text"), ("   ", "ru", "no_text"), ("x" * (st.MAX_CHARS + 1), "ru", "too_long"),
    ("Хлеб подорожал на 5%", "en", "bad_lang"),
])
def test_input_errors(text, lang, code):
    with pytest.raises(st.StatementError) as exc:
        st.extract_claims(text, lang)
    assert exc.value.code == code


def test_fabricated_number_and_quote_are_rejected():
    text = "Мука подорожала на 12,5%."
    model = ManualExtractor(claims=[[
        {"path": "text_ru", "value": "Мука подорожала на 12,5%", "quote": "Мука подорожала на 12,5%"},
        {"path": "metric.value", "value": 0.25, "unit": "ratio", "quote": "Мука подорожала на 12,5%"},
        {"path": "metric.product", "value": "сахар", "quote": "Сахар подорожал"},
    ]])
    model.require_quote = True
    c = st.extract_claims(text, "ru", extractor=model)["claims"][0]
    assert [f["path"] for f in c["accepted"]] == ["text_ru"]
    assert {f["path"]: f["reason_code"] for f in c["rejected"]} == {"metric.value": "number_mismatch",
                                                                   "metric.product": "quote_not_in_text"}


# ---------------------------------------------------------------- checks

def test_documents_check_on_the_company_evidence_plan():
    expected = {"A-S1": ["supported", "supported", "not_run", "not_run"],
                "B-S1": ["not_run", "contradicted", "supported"],
                "C-S1": ["not_run", "insufficient_data", "insufficient_data"]}
    for sid, statuses in expected.items():
        meta, text = STATEMENTS[sid]
        r = st.confirm_and_check(st.extract_claims(text, "ru"), company=meta["company_id"])
        assert [x["ev"]["status"] for x in r["results"]] == statuses, sid
    gas = st.confirm_and_check(st.extract_claims(STATEMENTS["A-S1"][1], "ru"), company="A")["results"][2]["ev"]
    assert gas["reason"] == "no_evidence_plan"                    # energy: the case plans flour purchases only


def test_documents_check_needs_a_company_and_respects_rejections():
    p = st.extract_claims(STATEMENTS["A-S1"][1], "ru")
    r = st.confirm_and_check(p, [2], company=None)
    assert r["kept"] == [0, 1, 3]
    assert r["rejected_by_specialist"] == [2]
    assert {x["ev"]["reason"] for x in r["results"]} == {"no_company"}


def test_journal_params_record_mode_model_and_hashes():
    meta, text = STATEMENTS["A-S1"]
    p = st.extract_claims(text, "ru")
    j = st.journal_params(p, live_allowed=False)
    assert j == {"event": "ais_propose", "mode": "recorded", "live_allowed": False, "lang": "ru",
                 "source": "ai_recorded", "model": "claude-opus-5-5", "prompt_version": prompt.CLAIMS_PROMPT_VERSION,
                 "text_sha256": sha256_text(text), "answer_sha256": p["answer_sha256"], "fallback": None, "claims": 4}
    checked = st.confirm_and_check(p, company=meta["company_id"])
    j = st.journal_params(p, live_allowed=True, checked=checked)
    assert j["event"] == "ais_check"
    assert j["ev"] == "0=supported, 1=supported, 2=not_run, 3=not_run"
    assert j["market"] == "0=refuted, 1=not_run, 2=not_run, 3=not_run"
    assert all(isinstance(v, (str, int, bool, type(None))) for v in j.values())
