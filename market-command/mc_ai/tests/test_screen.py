"""Document input of the EV "check documents" screen (mc_ai.screen) and PDF text (mc_ai.pdftext). No network."""

from __future__ import annotations

import json
import subprocess
import zlib
from pathlib import Path

import pytest

from mc_ai import demo
from mc_ai import extractor as ext
from mc_ai import screen as scr
from mc_ai import textcheck as tc
from mc_ai.extractor import sha256_text
from mc_ai.pdftext import PdfTextError, pdf_text

DOCS = {m["doc_id"]: (m, t) for m, t in demo.documents()}
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def no_network(monkeypatch):
    """Any attempt to start a process (the claude CLI) fails the test."""
    def forbidden(*_a, **_k):
        msg = "a process was started: recorded and manual modes must work without the CLI"
        raise AssertionError(msg)
    monkeypatch.setattr(ext.subprocess, "run", forbidden)


@pytest.fixture(autouse=True)
def _empty_cache():
    scr._cache.clear()
    yield
    scr._cache.clear()


# ---------------------------------------------------------------- modes

@pytest.mark.usefixtures("no_network")
def test_recorded_mode_works_offline():
    meta, text = DOCS["A-D2"]
    p, j = scr.propose(text, meta, "recorded")
    assert p["source"] == "ai_recorded"
    assert p["accepted"]
    assert p["fallback"] is None
    assert j["mode"] == "recorded"
    assert j["live_allowed"] is False
    assert j["model"] == p["model"]
    assert j["doc_sha256"] == sha256_text(text)
    rec_text = ext.RecordedExtractor()._find("document", text, meta)["model_result_text"]
    assert j["answer_sha256"] == sha256_text(rec_text)
    assert all(isinstance(v, (str, int, float, bool, type(None))) for v in j.values())   # flat journal params


@pytest.mark.usefixtures("no_network")
def test_every_quote_has_its_place_in_the_document():
    """The span of each quote is the verbatim place of the document text the screen shows."""
    for d in ("A-D1", "A-D2", "B-D2", "C-D2"):
        meta, text = DOCS[d]
        p, _ = scr.propose(text, meta, "recorded")
        for f in p["accepted"]:
            start, length = f["span"]
            assert tc.normalize(text[start:start + length]) == tc.normalize(f["quote"]), (d, f["path"])


def test_quote_span_maps_back_over_line_breaks_and_spaces():
    text = "Итого:\n  1 840\u00a0000 сум.\nКонец"
    start, length = tc.quote_span("Итого: 1 840 000 сум", text)
    assert text[start:start + length] == "Итого:\n  1 840\u00a0000 сум"
    assert tc.quote_span("нет такого", text) is None
    assert tc.quote_span("", text) is None


@pytest.mark.usefixtures("no_network")
def test_manual_mode_works_offline():
    meta, text = DOCS["A-D2"]
    items = scr.parse_manual("date = 2026-11-06 | Дата составления реестра: 06.11.2026; issuer.type = counterparty")
    assert items[0] == {"path": "date", "value": "2026-11-06", "quote": "Дата составления реестра: 06.11.2026"}
    p, j = scr.propose(text, meta, "manual", manual_items=items)
    assert p["source"] == "manual"
    assert [f["path"] for f in p["accepted"]] == ["date", "issuer.type"]
    assert p["accepted"][1]["span"] is None                       # no quote: nothing to place
    assert j["mode"] == "manual"
    assert j["model"] is None
    assert j["answer_sha256"] == sha256_text(json.dumps({"items": items}, ensure_ascii=False, sort_keys=True))


@pytest.mark.parametrize("text", ["", " ; ", "date 2026-11-06", "= 5", "date = "])
def test_manual_input_errors(text):
    with pytest.raises(scr.ScreenError) as exc:
        scr.parse_manual(text)
    assert exc.value.code in {"manual_empty", "manual_format"}


@pytest.mark.usefixtures("no_network")
def test_live_mode_needs_the_operator_flag():
    meta, text = DOCS["A-D2"]
    with pytest.raises(scr.ScreenError) as exc:
        scr.propose(text, meta, "live")
    assert exc.value.code == "live_off"


def test_live_mode_without_cli_falls_back_explicitly(monkeypatch):
    calls = []

    def no_cli(*_a, **_k):
        calls.append(1)
        msg = "claude"
        raise FileNotFoundError(msg)
    monkeypatch.setattr(ext.subprocess, "run", no_cli)
    monkeypatch.setattr(ext.shutil, "which", lambda _name: "claude")
    meta, text = DOCS["A-D2"]
    p, j = scr.propose(text, meta, "live", live_allowed=True)
    assert p["fallback"]["code"] == "no_cli"
    assert p["source"] == "ai_recorded"
    assert j["fallback"] == "no_cli"
    assert j["mode"] == "live"
    assert j["live_allowed"] is True
    scr.propose(text, meta, "live", live_allowed=True)              # a page reload reuses the proposal
    assert len(calls) == 1


def test_live_mode_timeout_falls_back(monkeypatch):
    def timeout(*_a, **_k):
        msg = "claude"
        raise subprocess.TimeoutExpired(msg, 1)
    monkeypatch.setattr(ext.subprocess, "run", timeout)
    monkeypatch.setattr(ext.shutil, "which", lambda _name: "claude")
    meta, text = DOCS["A-D2"]
    p, j = scr.propose(text, meta, "live", live_allowed=True)
    assert j["fallback"] == "timeout"
    assert p["accepted"]


@pytest.mark.usefixtures("no_network")
def test_recorded_mode_unknown_document_is_explicit():
    meta = {**DOCS["A-D2"][0], "doc_id": "X-1"}
    with pytest.raises(scr.ScreenError) as exc:
        scr.propose("Новый документ пользователя: 1 000 сум.", meta, "recorded")
    assert exc.value.code == "no_record"


def test_unknown_mode():
    with pytest.raises(scr.ScreenError) as exc:
        scr.propose("x", DOCS["A-D2"][0], "auto")
    assert exc.value.code == "unknown_mode"


# ---------------------------------------------------------------- confirmation and EV

@pytest.mark.usefixtures("no_network")
def test_confirm_and_check_gives_ev_statuses():
    meta, text = DOCS["A-D3"]
    p, _ = scr.propose(text, meta, "recorded")
    c, r, j = scr.confirm_and_check(p, [], text=text)
    assert c["ready_for_ev"]
    assert r is not None
    assert j["ready_for_ev"] is True
    assert {"A-C1=supported", "A-C2=supported"} <= set(j["statuses"].split(", "))


@pytest.mark.usefixtures("no_network")
def test_specialist_rejection_keeps_the_field_out_of_ev():
    meta, text = DOCS["A-D3"]
    p, _ = scr.propose(text, meta, "recorded")
    path = p["accepted"][0]["path"]
    c, _r, j = scr.confirm_and_check(p, [path], text=text)
    assert [f["path"] for f in c["rejected_by_specialist"]] == [path]
    assert path not in {f["path"] for f in c["confirmed"]}
    assert j["rejected_by_specialist"] == 1


@pytest.mark.usefixtures("no_network")
def test_not_ready_document_is_not_checked():
    meta, text = DOCS["B-D3"]                       # the model gives no issuer: the specialist must enter it
    p, _ = scr.propose(text, meta, "recorded")
    c, r, j = scr.confirm_and_check(p, [], text=text)
    assert not c["ready_for_ev"]
    assert r is None
    assert j["statuses"] == ""


# ---------------------------------------------------------------- inbox of incoming documents

def test_demo_inbox_lists_documents_with_metadata():
    files = scr.Inbox().files()
    assert [f.name for f in files] == [f"{d}.txt" for d in DOCS]      # statements are not documents
    assert all(f.meta is not None for f in files)
    f = scr.Inbox().get("A-D2.txt")
    assert scr.document_meta(f) == DOCS["A-D2"][0]
    assert scr.Inbox.read(f)["text"] == DOCS["A-D2"][1]


@pytest.mark.parametrize("name", ["../index.json", "..\\A-D2.txt", "index.json", "A-S1.txt", "sub/x.txt",
                                  "A-D2.TXT", "nope.txt", "", "C:/Windows/win.ini"])
def test_inbox_refuses_names_outside_the_list(name):
    with pytest.raises(scr.ScreenError) as exc:
        scr.Inbox().get(name)
    assert exc.value.code == "unknown_file"


def test_inbox_new_document_needs_company_and_kind(tmp_path):
    (tmp_path / "invoice_2026.txt").write_text(DOCS["A-D2"][1], encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "hidden.txt").write_text("x", encoding="utf-8")
    (tmp_path / "notes.docx").write_bytes(b"x")
    inbox = scr.Inbox(tmp_path)
    assert [f.name for f in inbox.files()] == ["invoice_2026.txt"]
    f = inbox.get("invoice_2026.txt")
    for company, kind, code in ((None, "invoice_series", "no_company"), ("A", None, "no_kind"),
                                ("Z", "invoice_series", "no_company"), ("A", "poem", "no_kind")):
        with pytest.raises(scr.ScreenError) as exc:
            scr.document_meta(f, company, kind)
        assert exc.value.code == code
    meta = scr.document_meta(f, "A", "invoice_series")
    assert meta["doc_id"] == "invoice_2026"
    assert meta["synthetic"] is False
    with pytest.raises(scr.ScreenError) as exc:
        scr.document_meta(scr.Inbox().get("A-D2.txt"), "A", "invoice_series")
    assert exc.value.code == "meta_fixed"


# ---------------------------------------------------------------- reading documents

def test_read_text_document():
    _meta, text = DOCS["B-D2"]
    doc = scr.read_document(("\ufeff" + text.replace("\n", "\r\n")).encode(), "b-d2.txt")
    assert doc["format"] == "text"
    assert doc["text"] == text
    assert doc["doc_sha256"] == sha256_text(text)


@pytest.mark.parametrize(("data", "name", "code"), [
    (b"\xff\xfe\x00bad", "x.txt", "not_utf8"), (b"   \n", "x.txt", "empty_document"),
    (b"%PDF-1.4\n1 0 obj << /Encrypt 2 0 R >> endobj", "x.pdf", "encrypted"),
    (b"not a pdf", "x.pdf", "not_pdf"),
])
def test_read_document_errors(data, name, code):
    with pytest.raises(scr.ScreenError) as exc:
        scr.read_document(data, name)
    assert exc.value.code == code
    assert exc.value.message_ru


def _pdf(content: bytes, *, font: bytes = b"", extra: tuple[bytes, ...] = ()) -> bytes:
    """Build a minimal PDF: one page, the given (Flate-compressed) content stream and font objects."""
    z = zlib.compress(content)
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(z) + z + b"\nendstream",
            font or b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", *extra]
    out = b"%PDF-1.7\n"
    for i, o in enumerate(objs, 1):
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    return out + b"trailer << /Root 1 0 R >>\n%%EOF\n"


def test_pdf_scan_without_text_layer():
    data = _pdf(b"q 100 0 0 100 0 0 cm /Im1 Do Q")
    with pytest.raises(PdfTextError) as exc:
        pdf_text(data)
    assert exc.value.code == "no_text_layer"


def test_pdf_latin_simple_font():
    data = _pdf(b"BT /F1 12 Tf 72 700 Td (Invoice No 118: 216 t) Tj 0 -14 Td [(Total ) -50 (2 203 200 000)] TJ ET")
    assert pdf_text(data) == "Invoice No 118: 216 t\nTotal 2 203 200 000"


def test_pdf_cyrillic_tounicode_cmap():
    """Two-byte codes mapped by a ToUnicode CMap (as browsers and office programs write Cyrillic)."""
    line = "Мука: доля 64,8%"
    chars = sorted(set(line))
    codes = {ch: i + 1 for i, ch in enumerate(chars)}
    bfchar = b"".join(b"<%04X> <%s>\n" % (codes[ch], ch.encode("utf-16-be").hex().upper().encode()) for ch in chars)
    cmap = (b"/CIDInit /ProcSet findresource begin\nbegincmap\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
            b"%d beginbfchar\n" % len(chars) + bfchar + b"endbfchar\nendcmap\n")
    hexline = "".join(f"{codes[ch]:04X}" for ch in line).encode()
    content = b"BT /F1 12 Tf 1 0 0 1 72 700 Tm <" + hexline + b"> Tj ET"
    font = b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /ToUnicode 6 0 R >>"
    zc = zlib.compress(cmap)
    cmap_obj = b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(zc) + zc + b"\nendstream"
    assert pdf_text(_pdf(content, font=font, extra=(cmap_obj,))) == line


def test_real_pdf_of_demo_document():
    """A-D1 printed to PDF by a browser: the text layer holds every quote of the recorded A-D1 answer."""
    path = FIXTURES / "A-D1.pdf"
    doc = scr.read_document(path.read_bytes(), path.name)
    assert doc["format"] == "pdf"
    meta, text = DOCS["A-D1"]
    rec = ext.RecordedExtractor()._find("document", text, meta)
    items = ext.parse_model_json(rec["model_result_text"])["items"]
    p, _ = scr.propose(doc["text"], meta, "manual", manual_items=items)
    assert not p["rejected"], p["rejected"]
    assert len(p["accepted"]) == len(items)
