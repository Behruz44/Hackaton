"""Logic of the document input of the EV "check documents" screen (M3); mc_demo renders it.

    inbox = Inbox(directory)                          # operator's folder of incoming documents (server option)
    f = inbox.get(name)                               # name chosen from inbox.files(); no paths from the browser
    doc = inbox.read(f)                               # text or PDF with a text layer -> text, sha256
    meta = document_meta(f, company, kind)            # from the folder index, or chosen by the specialist
    p, j = propose(doc["text"], meta, mode, ...)      # mode: recorded | manual | live; j = journal params
    c, r, j = confirm_and_check(p, rejected_paths, text=doc["text"])

Modes:
- recorded: recorded model answers only (data/ai_recorded); works without network;
- manual: the specialist enters the fields ("path = value | quote; ..."); works without network;
- live: `claude -p`, allowed only when the operator started the server with the live flag; on any CLI failure the
  recorded answer is used and `fallback` says why (FallbackExtractor).

Journal params are flat scalars for the mc_demo journal line: mode, live_allowed, source, model, prompt_version,
doc_id, doc_sha256 (of the document text), file_sha256, answer_sha256 (of the answer the fields came from),
fallback code, counts. Statuses come only from EV.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import fields
from . import pipeline as pl
from . import textcheck as tc
from .extractor import (
    ROOT,
    ExtractorUnavailableError,
    Json,
    ManualExtractor,
    RecordNotFoundError,
    get_extractor,
    sha256_text,
)
from .pdftext import MAX_BYTES, PdfTextError, pdf_text

MODES = ("recorded", "manual", "live")
DEFAULT_INBOX = ROOT / "data" / "ai_demo_docs"
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\.(?:txt|pdf)")
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")      # EV id pattern ($defs/id)
MAX_TEXT_CHARS = 200_000
MANUAL_MAX_ITEMS = 40
JOURNAL_FUNCTION = "AI"
_CACHE_SIZE = 32


class ScreenError(ValueError):
    """An error the screen shows as is: `code` (machine) and `message_ru` (interface text)."""

    def __init__(self, code: str, message_ru: str) -> None:
        """Store the machine code and the interface message."""
        super().__init__(f"{code}: {message_ru}")
        self.code, self.message_ru = code, message_ru


def read_document(data: bytes, filename: str = "") -> Json:
    """Read a file: {text, format: text|pdf, file_sha256, doc_sha256, chars}. PDF needs a text layer."""
    if data[:5] == b"%PDF-" or filename.lower().endswith(".pdf"):
        try:
            text, fmt = pdf_text(data), "pdf"
        except PdfTextError as exc:
            raise ScreenError(exc.code, exc.message_ru) from None
    else:
        try:
            text, fmt = data.decode("utf-8-sig"), "text"
        except UnicodeDecodeError:
            msg = "not_utf8"
            raise ScreenError(msg, "текст не в кодировке UTF-8") from None
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        msg = "empty_document"
        raise ScreenError(msg, "документ пустой")
    if len(text) > MAX_TEXT_CHARS:
        msg = "too_long"
        raise ScreenError(msg, f"текст длиннее {MAX_TEXT_CHARS} знаков")
    return {"text": text, "format": fmt, "file_sha256": hashlib.sha256(data).hexdigest(),
            "doc_sha256": sha256_text(text), "chars": len(text)}


# ---------------------------------------------------------------- inbox of incoming documents

@dataclass(frozen=True)
class InboxFile:
    """A document file of the inbox: name, size and, when the folder index describes it, its metadata."""

    name: str
    path: Path
    size: int
    meta: Json | None


class Inbox:
    """The operator's folder of incoming documents.

    The folder comes only from the server's command line. The browser chooses a file name from `files()`; a name
    that is not in that list is refused, so no path, subfolder, link or `..` from a request is ever opened.
    """

    def __init__(self, directory: Path | str = DEFAULT_INBOX) -> None:
        """Use the given folder (it must exist)."""
        self.directory = Path(directory).resolve()
        if not self.directory.is_dir():
            msg = f"inbox folder not found: {self.directory}"
            raise ValueError(msg)

    def _index(self) -> tuple[dict[str, Json], set[str]]:
        """Return metadata of documents and file names of statements from index.json, if the folder has one."""
        path = self.directory / "index.json"
        if not path.is_file():
            return {}, set()
        try:
            index = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}, set()
        docs = {d["file"]: {k: v for k, v in d.items() if k not in ("file", "language")}
                for d in index.get("documents", []) if isinstance(d, dict) and isinstance(d.get("file"), str)}
        statements = {s["file"] for s in index.get("statements", []) if isinstance(s, dict) and "file" in s}
        return docs, statements

    def files(self) -> list[InboxFile]:
        """List the document files: plain files directly in the folder, with an allowed name and size."""
        metas, statements = self._index()
        out = []
        for p in sorted(self.directory.iterdir(), key=lambda x: x.name):
            if not NAME_RE.fullmatch(p.name) or p.name in statements or p.is_symlink() or not p.is_file():
                continue
            if p.resolve().parent != self.directory:
                continue
            size = p.stat().st_size
            if size > MAX_BYTES:
                continue
            out.append(InboxFile(p.name, p, size, metas.get(p.name)))
        return out

    def get(self, name: str) -> InboxFile:
        """Return the file of that name from the list, or raise ScreenError(unknown_file)."""
        if NAME_RE.fullmatch(name):
            for f in self.files():
                if f.name == name:
                    return f
        msg = "unknown_file"
        raise ScreenError(msg, "такого документа в папке входящих нет")

    @staticmethod
    def read(f: InboxFile) -> Json:
        """Read the file as a document (read_document)."""
        return read_document(f.path.read_bytes(), f.name)


def _base_case() -> Json:
    case: Json = json.loads((ROOT / pl.BASE_CASE).read_text(encoding="utf-8"), parse_float=Decimal)
    return case


def companies() -> list[Json]:
    """Return the companies of the EV demo case a new document can belong to: [{company_id, name_ru}]."""
    return [{"company_id": c["company_id"], "name_ru": c.get("name_ru", c["company_id"])}
            for c in _base_case()["companies"]]


def document_meta(f: InboxFile, company: str | None = None, kind: str | None = None) -> Json:
    """Return the document metadata: from the folder index, or from the company and kind chosen by the specialist.

    A document without index metadata gets doc_id = file name without extension (EV id pattern), the company's
    geography from the case, and synthetic = false.
    """
    if f.meta is not None:
        if company is not None or kind is not None:
            msg = "meta_fixed"
            raise ScreenError(msg, "у этого документа компания и вид заданы в описании папки")
        return dict(f.meta)
    case = _base_case()
    comp = next((c for c in case["companies"] if c["company_id"] == company), None)
    if comp is None:
        msg = "no_company"
        raise ScreenError(msg, "выберите компанию документа")
    if kind not in fields.KINDS:
        msg = "no_kind"
        raise ScreenError(msg, "выберите вид документа")
    doc_id = f.name.rsplit(".", 1)[0]
    if not ID_RE.fullmatch(doc_id):
        msg = "bad_name"
        raise ScreenError(msg, "имя файла не годится как номер документа EV")
    geo = next((d["geography"] for d in case["documents"] if d["company_id"] == company), None)
    geo = geo or {"level": "company", "name": comp.get("name_ru", company)}
    return {"doc_id": doc_id, "company_id": company, "company_name": comp.get("name_ru", company), "kind": kind,
            "title_ru": f.name, "synthetic": False, "geography": geo}


# ---------------------------------------------------------------- proposal

_MANUAL_ITEM = re.compile(r"\s*([A-Za-z0-9_.\[\]]{1,80})\s*=\s*([^|]*?)\s*(?:\|\s*(.*?)\s*)?")


def parse_manual(text: str) -> list[Json]:
    """Parse the specialist's input "path = value | quote; path = value" into items (quote optional)."""
    items = []
    for part in re.split(r"[;\n]", text):
        if not part.strip():
            continue
        m = _MANUAL_ITEM.fullmatch(part)
        if m is None or not m.group(2):
            msg = "manual_format"
            raise ScreenError(msg, f"не разобрано «{part.strip()[:60]}»: нужно «путь = значение | цитата»")
        item: Json = {"path": m.group(1), "value": m.group(2)}
        if m.group(3):
            item["quote"] = m.group(3)
        items.append(item)
    if not items:
        msg = "manual_empty"
        raise ScreenError(msg, "введите поля: «путь = значение | цитата; …»")
    if len(items) > MANUAL_MAX_ITEMS:
        msg = "manual_format"
        raise ScreenError(msg, f"не больше {MANUAL_MAX_ITEMS} полей")
    return items


def _with_spans(fields_: list[Json], text: str) -> list[Json]:
    """Add `span` = [start, length] of the quote in the document text (None without a quote)."""
    out = []
    for f in fields_:
        span = tc.quote_span(f.get("quote"), text)
        out.append({**f, "span": list(span) if span else None})
    return out


def journal_params(proposal: Json, *, file_sha256: str | None = None, live_allowed: bool = False) -> Json:
    """Return flat scalar params for the mc_demo journal line."""
    fb = proposal.get("fallback") or {}
    return {"event": "ai_propose", "mode": proposal.get("mode"), "live_allowed": live_allowed,
            "source": proposal["source"],
            "model": proposal.get("model") if isinstance(proposal.get("model"), str) else None,
            "prompt_version": proposal.get("prompt_version"), "doc_id": proposal["doc_id"],
            "doc_sha256": proposal["input_sha256"], "file_sha256": file_sha256,
            "answer_sha256": proposal.get("answer_sha256"), "fallback": fb.get("code"),
            "accepted": len(proposal["accepted"]), "rejected": len(proposal["rejected"]),
            "text_warnings": len(proposal.get("text_warnings") or [])}


_cache: OrderedDict[str, Json] = OrderedDict()
_cache_lock = threading.Lock()


def _cache_key(text: str, meta: Json) -> str:
    return sha256_text(json.dumps({"text": sha256_text(text), "meta": meta}, ensure_ascii=False, sort_keys=True,
                                  default=str))


def _live_proposal(text: str, meta: Json) -> Json:
    """Live proposal, made once per document text and metadata in this process (page reloads reuse it)."""
    key = _cache_key(text, meta)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return copy.deepcopy(hit)
        p = pl.propose(text, meta, extractor=get_extractor("auto"))
        _cache[key] = p
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
        return copy.deepcopy(p)


def propose(text: str, meta: Json, mode: str, *, manual_items: list[Json] | None = None,  # noqa: PLR0913
            file_sha256: str | None = None, live_allowed: bool = False) -> tuple[Json, Json]:
    """Return the proposal for the screen and its journal params.

    Raises ScreenError: unknown mode, live mode without the operator's flag, no recorded answer for this document.
    """
    if mode not in MODES:
        msg = "unknown_mode"
        raise ScreenError(msg, f"режим {mode!r} не из списка {', '.join(MODES)}")
    try:
        if mode == "live":
            if not live_allowed:
                msg = "live_off"
                raise ScreenError(msg, "режим live включает оператор при запуске сервера")
            p = _live_proposal(text, meta)
        elif mode == "manual":
            p = pl.propose(text, meta, extractor=ManualExtractor(document_items=manual_items or []))
        else:
            p = pl.propose(text, meta, extractor=get_extractor("recorded"))
    except RecordNotFoundError:
        msg = "no_record"
        raise ScreenError(msg, "для этого документа нет записанного ответа модели: выберите режим manual "
                                       "или live") from None
    except ExtractorUnavailableError as exc:
        raise ScreenError(exc.code, exc.message_ru) from None
    p["mode"] = mode
    p["accepted"], p["rejected"] = _with_spans(p["accepted"], text), _with_spans(p["rejected"], text)
    return p, journal_params(p, file_sha256=file_sha256, live_allowed=live_allowed)


def confirm_and_check(proposal: Json, rejected_paths: list[str] | None = None, *, text: str,
                      documents: list[Json] | None = None) -> tuple[Json, Json | None, Json]:
    """Apply the specialist's decisions, build the EV document and run the evidence check.

    Every field accepted by the rules goes to EV unless its path is in `rejected_paths`. Returns (confirmed,
    EV check or None, journal params). EV runs only when the document is ready (ready_for_ev); other confirmed
    documents go in `documents`. The check covers the claims of the document's company in the EV demo case.
    """
    decisions: dict[str, Any] = dict.fromkeys(rejected_paths or [], "reject")
    c = pl.confirm(proposal, decisions, text=text)
    result = pl.check([*(documents or []), c["document"]]) if c["ready_for_ev"] else None
    statuses = pl.statuses(result) if result and not result.get("case_refused") else {}
    params = {"event": "ai_confirm_check", "mode": proposal.get("mode"), "doc_id": c["doc_id"],
              "doc_sha256": proposal["input_sha256"], "answer_sha256": proposal.get("answer_sha256"),
              "confirmed": len(c["confirmed"]), "rejected_by_specialist": len(c["rejected_by_specialist"]),
              "ready_for_ev": c["ready_for_ev"], "case_refused": bool(result and result.get("case_refused")),
              "statuses": ", ".join(f"{k}={v}" for k, v in sorted(statuses.items()))}
    return c, result, params
