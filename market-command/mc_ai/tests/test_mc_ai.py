"""mc_ai tests without network. No live `claude -p` call happens here (see test_live_isolation.py).

Machine reason codes (reason_code, warning code, fallback code) are asserted everywhere; interface texts are
checked in Russian, as shown in the product.
"""
from __future__ import annotations

import ast
import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from mc_ai import demo
from mc_ai import extractor as ext
from mc_ai import fields as fl
from mc_ai import pipeline as pl
from mc_ai import textcheck as tc
from mc_ai.extractor import (
    ClaudeCliExtractor,
    FallbackExtractor,
    ManualExtractor,
    RecordedExtractor,
    RecordNotFoundError,
    _classify_failure,
    cli_command,
    record_key,
    sha256_text,
)

ROOT = Path(__file__).resolve().parents[2]
TEXT = ("Дата составления реестра: 06.11.2026\nПериод: октябрь 2025 — октябрь 2026\n"
        "Счёт № 118 за октябрь 2025: поставщик «Каменный брод», 216 т по 4 800 сум/кг, сумма 1 036 800 000 сум.\n"
        "Мука: доля 64,8%, изменение +12,5%. Остаток 1234.5 кг. Платёж 1 234,5 сум.")
EXPECTED_STATUSES = {"A-C1": "supported", "A-C2": "supported", "B-C1": "contradicted", "B-C2": "supported",
                     "C-C1": "insufficient_data", "C-C2": "insufficient_data"}

# issuer that the model did not find in the text: entered by the specialist (same in recorded and manual modes)
ISSUER_BY_HAND = {
    "B-D2": ("counterparty", "«Oq vodiy» va «Dala pargari»",
             "Yetkazib beruvchilar: oʻylab topilgan «Oq vodiy» va «Dala pargari» korxonalari"),
    "B-D3": ("counterparty", "«Белая долина»", "Поставщик: вымышленное предприятие «Белая долина»."),
    "C-D2": ("counterparty", "«Shimoliy hovli»", "Xaridor: oʻylab topilgan «Shimoliy hovli» savdo tarmogʻi."),
}


def item(path, value, quote, unit=None, label=None):
    return {"path": path, "value": value, "unit": unit, "label": label, "quote": quote}


def check(it, kind="invoice_series", text=TEXT):
    return fl.check_item(it, text, target="document", kind=kind)


def issuer_decisions(doc_id: str) -> dict:
    if doc_id not in ISSUER_BY_HAND:
        return {}
    kind, name, quote = ISSUER_BY_HAND[doc_id]
    return {"issuer.type": {"value": kind, "quote": quote}, "issuer.name": {"value": name, "quote": quote}}


def demo_doc(doc_id: str) -> tuple[dict, str]:
    return next((m, t) for m, t in demo.documents() if m["doc_id"] == doc_id)


# ---------------------------------------------------------------- quotes and numbers

@pytest.mark.parametrize(("it", "kind"), [
    (item("series.rows[0].qty", Decimal(216), "216 т по 4 800 сум/кг", "t"), "invoice_series"),
    (item("series.rows[0].price", Decimal(4800), "216 т по 4 800 сум/кг", "UZS/kg"), "invoice_series"),
    (item("integrity[0].declared_total", Decimal(1036800000), "сумма 1 036 800 000 сум", "UZS"), "invoice_series"),
    (item("fields.cost_share.flour", Decimal("0.648"), "доля 64,8%", "share"), "cost_breakdown"),
    (item("fields.cost_change.flour", Decimal("0.125"), "изменение +12,5%", "ratio"), "cost_breakdown"),
    (item("integrity[0].declared_total", Decimal("1234.5"), "Остаток 1234.5 кг", "t"), "invoice_series"),
    (item("integrity[0].declared_total", Decimal("1234.5"), "Платёж 1 234,5 сум", "UZS"), "invoice_series"),
    (item("date", "2026-11-06", "Дата составления реестра: 06.11.2026"), "invoice_series"),
    (item("period.from", "2025-10", "Период: октябрь 2025 — октябрь 2026"), "invoice_series"),
    (item("series.rows[0].supplier", "Каменный брод", "поставщик «Каменный брод»"), "invoice_series"),
])
def test_correct_quote_accepted(it, kind):
    r = check(it, kind)
    assert r["accepted"], r["reason_code"]
    assert r["reason_code"] is None


def test_quote_whitespace_and_apostrophes_normalized():
    text = "Yetkazib beruvchilar:\r\n oʻylab topilgan  «Oq vodiy»"
    assert tc.quote_in_text("Yetkazib beruvchilar: o'ylab topilgan «Oq vodiy»", text)


def test_quote_not_in_text_rejected():
    r = check(item("series.rows[0].qty", Decimal(216), "216 т по 4 900 сум/кг", "t"))
    assert not r["accepted"]
    assert r["reason_code"] == "quote_not_in_text"
    assert r["reason_ru"] == "цитаты нет в исходном тексте"


def test_missing_quote_rejected_for_model():
    r = check(item("series.rows[0].qty", Decimal(216), "", "t"))
    assert r["reason_code"] == "no_quote"


@pytest.mark.parametrize(("it", "kind"), [
    (item("series.rows[0].price", Decimal(5400), "216 т по 4 800 сум/кг", "UZS/kg"), "invoice_series"),
    (item("fields.cost_share.flour", Decimal("0.65"), "доля 64,8%", "share"), "cost_breakdown"),
    (item("integrity[0].declared_total", Decimal(1036800001), "сумма 1 036 800 000 сум", "UZS"), "invoice_series"),
    (item("integrity[0].declared_total", Decimal(12345), "Остаток 1234.5 кг", "t"), "invoice_series"),
])
def test_number_mismatch_rejected(it, kind):
    r = check(it, kind)
    assert not r["accepted"]
    assert r["reason_code"] == "number_mismatch"
    assert r["reason_ru"].startswith("число в цитате не равно значению")


def test_date_and_month_mismatch_rejected():
    assert check(item("date", "2026-11-07", "Дата составления реестра: 06.11.2026"))["reason_code"] == "date_mismatch"
    r = check(item("period.to", "2026-09", "Период: октябрь 2025 — октябрь 2026"))
    assert r["reason_code"] == "month_mismatch"


def test_line_label_must_be_in_quote():
    r = check(item("integrity[0].lines[0]", Decimal(1036800000), "сумма 1 036 800 000 сум", "UZS", "Счёт № 118"))
    assert r["reason_code"] == "text_not_in_quote"


@pytest.mark.parametrize(("it", "kind", "code"), [
    (item("issuer.type", "supplier", "поставщик «Каменный брод»"), "invoice_series", "schema"),
    (item("fields.cost_share.flour", Decimal("0.648"), "доля 64,8%", "share"), "invoice_series", "unknown_path"),
    (item("status", "supported", "доля 64,8%"), "invoice_series", "unknown_path"),
])
def test_schema_and_path_rejections(it, kind, code):
    assert check(it, kind)["reason_code"] == code


def test_duplicate_path_rejected():
    it = item("series.rows[0].qty", Decimal(216), "216 т по 4 800 сум/кг", "t")
    accepted, rejected = fl.check_items([it, it], TEXT, target="document", kind="invoice_series")
    assert len(accepted) == 1
    assert [r["reason_code"] for r in rejected] == ["duplicate_path"]


def test_sign_from_words_is_marked():
    r = fl.check_item(item("metric.value", Decimal("-0.3"), "сократил поставки муки на 30%"),
                     "Основной поставщик сократил поставки муки на 30%", target="claim")
    assert r["accepted"]
    assert r["note"] == "знак из слов цитаты"


def test_rejected_fields_carry_reasons_and_no_statuses():
    meta = {"doc_id": "X-D1", "company_id": "A", "kind": "invoice_series", "synthetic": True,
            "geography": {"level": "company", "name": "A"}}
    ex = ManualExtractor([item("series.rows[0].price", Decimal(5400), "216 т по 4 800 сум/кг"),
                          item("series.rows[0].qty", Decimal(216), "216 т по 4 800 сум/кг")])
    p = pl.propose(TEXT, meta, extractor=ex)
    assert [f["path"] for f in p["accepted"]] == ["series.rows[0].qty"]
    assert [f["reason_code"] for f in p["rejected"]] == ["number_mismatch"]
    assert '"status"' not in json.dumps(p, ensure_ascii=False, default=str)  # mc_ai produces no statuses


# ---------------------------------------------------------------- recorded

def _canon(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def test_recorded_exists_for_all_demo_documents_and_statements():
    ex = RecordedExtractor()
    for meta, text in demo.documents():
        out = ex.extract_document(text, meta)
        assert out["accepted"], meta["doc_id"]
        assert out["model"]
        assert out["input_sha256"] == sha256_text(text)
    for meta, text in demo.statements():
        assert ex.extract_claims(text)["claims"], meta["statement_id"]


def test_recorded_files_are_model_calls():
    files = sorted((ROOT / "data" / "ai_recorded").glob("*.json"))
    assert len(files) == len(demo.documents()) + len(demo.statements())
    for f in files:
        rec = json.loads(f.read_text(encoding="utf-8"))
        assert rec["record_format"] == "mc_ai.recorded/1"
        assert rec["record_key"] == f.stem
        assert rec["model"].startswith("claude-")
        assert rec["recorded_utc"].endswith("Z")
        assert rec["command"][:2] == ["claude", "-p"]
        assert rec["command"][rec["command"].index("--tools") + 1] == ""
        json.loads(rec["model_result_text"], parse_float=Decimal)


def _run_logs() -> list[Path]:
    return sorted((ROOT / "data" / "ai_recorded").glob("RUN_LOG*.txt"))


def _run_log_calls() -> dict[str, dict[str, str]]:
    """Parse the run logs data/ai_recorded/RUN_LOG*.txt (`python -m mc_ai.record --log`) into {record path: fields}.

    RUN_LOG.txt: documents and statements, prompt mc_ai-prompt/2; RUN_LOG_claims3.txt: statements again after the
    claims prompt mc_ai-claims/3 (the earlier statement records were removed: no prompt version reaches them).
    """
    calls = {}
    lines = [x for log in _run_logs() for x in log.read_text(encoding="utf-8").splitlines()]
    for line in lines:
        if line.startswith("call "):
            kv = dict(part.split("=", 1) for part in line.split()[1:] if "=" in part)
            calls[kv["record"]] = kv
    return calls


def test_every_record_matches_the_run_log():
    """Provenance: each record comes from the logged run (same time, model, input, prompt and answer sha256)."""
    for log in _run_logs():
        assert "failed=0" in log.read_text(encoding="utf-8").splitlines()[-1]
    calls = _run_log_calls()
    files = sorted((ROOT / "data" / "ai_recorded").glob("*.json"))
    assert {f"data/ai_recorded/{f.name}" for f in files} <= set(calls)
    for f in files:
        rec = json.loads(f.read_text(encoding="utf-8"))
        kv = calls[f"data/ai_recorded/{f.name}"]
        assert kv["id"] == rec["id"]
        assert kv["model"] == rec["model"]
        assert kv["started_utc"] == rec["recorded_utc"]
        assert kv["input_sha256"] == rec["input_sha256"]
        assert kv["prompt_sha256"] == rec["prompt_sha256"]
        assert kv["answer_sha256"] == sha256_text(rec["model_result_text"])
        # the CLI JSON answer is stored verbatim and agrees with the record and the log
        env = json.loads(rec["cli_stdout"], parse_float=Decimal)
        assert kv["cli_stdout_sha256"] == rec["cli_stdout_sha256"] == sha256_text(rec["cli_stdout"])
        assert kv["session_id"] == rec["cli_session_id"] == env["session_id"]
        assert env["subtype"] == "success"
        assert env["is_error"] is False
        assert list(env["modelUsage"]) == [rec["model"]]
        assert env["usage"]
        assert env["duration_ms"] == rec["cli_duration_ms"]
        assert rec["model_result_text"] in (env["result"], json.dumps(env.get("structured_output"),
                                                                      ensure_ascii=False, default=str))


def test_recorded_deterministic():
    hashes = set()
    for _ in range(2):
        ex = RecordedExtractor()
        outs = [ex.extract_document(t, m) for m, t in demo.documents()]
        outs += [ex.extract_claims(t) for _m, t in demo.statements()]
        hashes.add(_canon(outs))
    assert len(hashes) == 1


def test_recorded_unknown_input_is_explicit():
    meta, text = demo.documents()[0]
    with pytest.raises(RecordNotFoundError):
        RecordedExtractor().extract_document(text + " changed", meta)


# ---------------------------------------------------------------- manual == recorded for EV

def _strip_source(doc: dict) -> dict:
    return json.loads(json.dumps(doc, default=str).replace('"ai_recorded"', '"manual"'))


def test_manual_and_recorded_give_same_ev_statuses():
    pytest.importorskip("mc_mvp.evidence")
    rec_docs, man_docs = [], []
    for meta, text in demo.documents():
        c = pl.confirm(pl.propose(text, meta, extractor=RecordedExtractor()),
                       issuer_decisions(meta["doc_id"]), text=text)
        assert c["ready_for_ev"], (meta["doc_id"], c["schema_errors"])
        rec_docs.append(c["document"])
        # the same confirmed fields, entered by hand
        items = [{k: f.get(k) for k in ("path", "value", "unit", "label", "quote")} for f in c["confirmed"]]
        pm = pl.propose(text, meta, extractor=ManualExtractor(items))
        assert not pm["rejected"]
        cm = pl.confirm(pm, text=text)
        man_docs.append(cm["document"])
        assert _strip_source(c["document"]) == _strip_source(cm["document"])
    r_rec, r_man = pl.check(rec_docs), pl.check(man_docs)
    assert r_rec["case_refused"] is None
    assert r_man["case_refused"] is None
    assert pl.statuses(r_rec) == pl.statuses(r_man) == EXPECTED_STATUSES


def test_missing_issuer_blocks_ev_with_schema_code():
    meta, text = demo_doc("B-D3")
    c = pl.confirm(pl.propose(text, meta, extractor=RecordedExtractor()))
    if "issuer.type" in {f["path"] for f in c["confirmed"]}:
        pytest.skip("the recorded answer contains issuer")
    assert not c["ready_for_ev"]
    assert {(e["code"], e["path"]) for e in c["schema_errors"]} >= {("schema_required", "issuer")}


def test_specialist_reject_removes_field():
    meta, text = demo_doc("A-D2")
    c = pl.confirm(pl.propose(text, meta, extractor=RecordedExtractor()), {"date": "reject"})
    assert "date" not in c["document"]
    assert not c["ready_for_ev"]
    assert [f["reason_code"] for f in c["rejected_by_specialist"]] == ["rejected_by_specialist"]


def test_manual_edit_with_wrong_quote_rejected():
    meta, text = demo_doc("A-D2")
    p = pl.propose(text, meta, extractor=RecordedExtractor())
    c = pl.confirm(p, {"date": {"value": "2026-11-07", "quote": "Дата составления реестра: 06.11.2026"}}, text=text)
    assert [f["reason_code"] for f in c["manual_rejected"]] == ["date_mismatch"]
    assert "date" not in c["document"]


def test_incomplete_integrity_block_not_passed_to_ev():
    meta = {"doc_id": "X-D2", "company_id": "A", "kind": "invoice_series", "synthetic": True,
            "geography": {"level": "company", "name": "A"}}
    confirmed = [{"path": "integrity[0].declared_total", "value": Decimal(1036800000), "unit": "UZS",
                  "quote": "сумма 1 036 800 000 сум"}]
    doc, _errors, warnings = fl.assemble_document(meta, confirmed, "manual")
    assert doc["integrity"] == []
    assert [(w["code"], w["ref"]) for w in warnings] == [("integrity_block_incomplete", "integrity[0]")]


# ---------------------------------------------------------------- modes and CLI errors

def test_fallback_when_cli_missing(monkeypatch):
    def no_cli(*_a, **_k):
        raise FileNotFoundError(2, "not found", "mc_ai_no_such_claude_cli")   # what Windows raises; no process starts
    monkeypatch.setattr(ext.subprocess, "run", no_cli)
    meta, text = demo.documents()[0]
    out = FallbackExtractor(live=ClaudeCliExtractor(exe="mc_ai_no_such_claude_cli")).extract_document(text, meta)
    assert out["fallback"]["code"] == "no_cli"
    assert out["fallback"]["mode"] == "ai_recorded"
    assert out["source"] == "ai_recorded"
    assert out["accepted"]


@pytest.mark.parametrize(("stderr", "code"), [
    ("Invalid API key · Please run /login", "no_login"),
    ("Error: getaddrinfo ENOTFOUND api.anthropic.com", "no_network"),
    ("something else broke", "cli_error"),
])
def test_cli_failures_classified(stderr, code):
    assert _classify_failure(1, "", stderr).code == code


def test_cli_command_isolation_flags():
    cmd = cli_command("sys", {"type": "object"})
    assert cmd[:2] == ["claude", "-p"]
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in cmd
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--setting-sources") + 1] == ""
    assert cmd[cmd.index("--output-format") + 1] == "json"


def test_record_key_depends_on_input():
    meta, text = demo.documents()[0]
    assert record_key("document", text, meta) != record_key("document", text + " ", meta)


# ---------------------------------------------------------------- package boundaries

def _imported_modules(path: Path) -> list[str]:
    names = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return names


def test_core_and_mvp_do_not_import_mc_ai():
    bad = [str(f.relative_to(ROOT)) for pkg in ("mc_core", "mc_mvp") for f in (ROOT / pkg).rglob("*.py")
           if any(n == "mc_ai" or n.startswith("mc_ai.") for n in _imported_modules(f))]
    assert not bad


def test_demo_documents_marked_fictional_and_uzbek_present():
    idx = demo.index()
    for d in idx["documents"] + idx["statements"]:
        assert "ВЫМЫШЛЕННЫЕ ДАННЫЕ" in demo.read_text(d["file"])
    assert any(d["language"] == "uz-Latn" for d in idx["documents"])
    assert {"invoice_series", "supply_contract", "cost_breakdown"} <= {d["kind"] for d in idx["documents"]}
