"""Logic of the AI document input screen (workbench function ``ai``, M3), apart from its markup.

The operator's inbox folder and the live flag come from the server command line (``State.ai_inbox``,
``State.ai_live``). The browser chooses only a file name from the inbox listing, a mode, the specialist's decisions
and manual fields. This module checks those parameters and builds the screen document (JSON types only) and the
journal params; ``mc_demo.workbench`` only renders that document, so restyling the screen changes markup alone.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NoReturn

from mc_ai import fields as ai_fields
from mc_ai import screen as ai_screen
from mc_mvp import evidence_view

from .cases import Rejected

if TYPE_CHECKING:
    from .views import State

Json = dict[str, Any]

PREFIXES = ("w.a.", "w.am.")
REJ_RE = re.compile(r"(?:\d{1,3}(?:,\d{1,3}){0,199})?")
CO_RE = re.compile(r"[A-Za-z0-9_-]{1,20}")
MANUAL_MAX = 600
FIELD_KEYS = ("path", "value", "unit", "label", "quote", "span", "reason_code", "reason_ru", "note")
PROPOSAL_KEYS = ("mode", "source", "model", "prompt_version", "answer_sha256", "input_sha256", "fallback",
                 "text_warnings")


def _refuse(message: str) -> NoReturn:
    """Refuse the request: the server answers 400 with this message."""
    raise Rejected(message)


def _check_choices(f: Json) -> None:
    if f["doc"] is not None and not ai_screen.NAME_RE.fullmatch(f["doc"]):
        _refuse("w.a.doc: имя файла только из списка папки входящих")
    if f["mode"] not in ai_screen.MODES:
        _refuse("w.a.mode: режим из списка")
    if f["co"] is not None and not CO_RE.fullmatch(f["co"]):
        _refuse("w.a.co: компания из списка")
    if f["kind"] is not None and f["kind"] not in ai_fields.KINDS:
        _refuse("w.a.kind: вид документа из списка")
    if f["manual"] is not None and (len(f["manual"]) > MANUAL_MAX or f["mode"] != "manual"):
        _refuse("w.am.text: поля вручную только в режиме manual, не длиннее предела")


def parse(q: dict[str, str], fn: str) -> Json | None:
    """Pop and check the w.a.* / w.am.* parameters (formats only; the inbox and the live flag are checked later)."""
    keys = [k for k in q if k.startswith(PREFIXES)]
    if fn != "ai":
        if keys:
            _refuse("w.a.*: параметры документа только у функции ai")
        return None
    f: Json = {"doc": q.pop("w.a.doc", None), "mode": q.pop("w.a.mode", ai_screen.MODES[0]),
               "co": q.pop("w.a.co", None), "kind": q.pop("w.a.kind", None), "manual": q.pop("w.am.text", None)}
    rej, ok = q.pop("w.a.rej", ""), q.pop("w.a.ok", None)
    _check_choices(f)
    if not REJ_RE.fullmatch(rej):
        _refuse("w.a.rej: номера полей через запятую")
    f["rej"] = sorted({int(x) for x in rej.split(",") if x})
    if ok not in {None, "1"}:
        _refuse("w.a.ok: только 1")
    f["ok"] = ok == "1"
    unknown = sorted(k for k in q if k.startswith(PREFIXES))
    if unknown:
        _refuse(f"неизвестные параметры документа: {unknown}")
    return f


def _fields(items: list[Json]) -> list[Json]:
    return [{k: x.get(k) for k in FIELD_KEYS} for x in items]


def _start(state: State, f: Json) -> tuple[Json, Json]:
    files = state.ai_inbox.files()
    doc: Json = {"status": "no_document", "mode": f["mode"], "live_allowed": state.ai_live,
                 "modes": [m for m in ai_screen.MODES if m != "live" or state.ai_live],
                 "inbox": [{"name": x.name, "size": x.size, "known": x.meta is not None} for x in files],
                 "companies": ai_screen.companies(), "kinds": list(ai_fields.KINDS), "file": None, "meta": None,
                 "error": None, "fallback": None, "proposal": None, "rejected_paths": [], "confirmed": None, "ev": None}
    return doc, {"event": "ai_open", "mode": f["mode"], "live_allowed": state.ai_live}


def _confirm(state: State, doc: Json, prop: Json, text: str, params: Json) -> Json:
    conf, result, cparams = ai_screen.confirm_and_check(prop, doc["rejected_paths"], text=text)
    doc["confirmed"] = {"ready_for_ev": conf["ready_for_ev"], "confirmed": len(conf["confirmed"]),
                        "rejected_by_specialist": [x["path"] for x in conf["rejected_by_specialist"]],
                        "schema_errors": conf["schema_errors"], "warnings": conf["warnings"]}
    if result is not None:
        claims = [{"claim_id": cid, "status": r.get("status"), "status_reasons": r.get("status_reasons", []),
                   "missing": [m.get("reason_code") for m in r.get("missing", [])]}
                  for cid, r in sorted(result["results"].items())]
        doc["ev"] = {"case_refused": result["case_refused"], "claims": claims}
    doc["status"] = "checked" if result is not None else "not_ready"
    return {**params, **cparams, "live_allowed": state.ai_live}


def _no_record_manual(f: Json, doc: Json, params: Json) -> Json:
    """No recorded answer and live is off: the screen switches to manual mode and says the AI was not applied."""
    f["mode"] = doc["mode"] = "manual"
    doc["fallback"] = {"code": "no_record", "mode": "manual"}
    doc["status"] = "need_manual"
    params.update(mode="manual", fallback="no_record")
    return params


def _process(state: State, f: Json, entry: ai_screen.InboxFile, doc: Json, params: Json) -> Json:
    """Read, propose and (on confirmation) check one inbox document; return the journal params."""
    read = state.ai_inbox.read(entry)
    doc["file"] = {"name": entry.name, "size": entry.size, "known": entry.meta is not None,
                   **{k: read[k] for k in ("format", "file_sha256", "doc_sha256", "chars", "text")}}
    params.update(doc_sha256=read["doc_sha256"], file_sha256=read["file_sha256"])
    if entry.meta is None and (f["co"] is None or f["kind"] is None):
        doc["status"] = "need_meta"
        return params
    doc["meta"] = meta = ai_screen.document_meta(entry, f["co"], f["kind"])
    if f["mode"] == "manual" and not f["manual"]:
        doc["status"] = "need_manual"
        return params
    items = ai_screen.parse_manual(f["manual"]) if f["mode"] == "manual" else None
    try:
        prop, params = ai_screen.propose(read["text"], meta, f["mode"], manual_items=items,
                                         file_sha256=read["file_sha256"], live_allowed=state.ai_live)
    except ai_screen.ScreenError as exc:
        if exc.code != "no_record" or state.ai_live:
            raise
        return _no_record_manual(f, doc, params)
    params["file"] = entry.name
    if any(i >= len(prop["accepted"]) for i in f["rej"]):
        _refuse("w.a.rej: нет поля с таким номером")
    doc["rejected_paths"] = [prop["accepted"][i]["path"] for i in f["rej"]]
    doc["proposal"] = {**{k: prop.get(k) for k in PROPOSAL_KEYS},
                       "accepted": _fields(prop["accepted"]), "rejected": _fields(prop["rejected"])}
    doc["status"] = "proposed"
    if f["ok"]:
        params = _confirm(state, doc, prop, read["text"], params)
    return params


def compute(state: State, f: Json) -> tuple[Json, Json]:
    """Return the screen document (JSON types only) and the journal params of this page load."""
    if f["mode"] == "live" and not state.ai_live:
        _refuse("w.a.mode: режим live выключен оператором сервера")
    doc, params = _start(state, f)
    if f["doc"] is None:
        return evidence_view.plain(doc), params
    try:
        entry = state.ai_inbox.get(f["doc"])
    except ai_screen.ScreenError as exc:
        _refuse(f"w.a.doc: {exc.message_ru}")
    params["file"] = entry.name
    try:
        params = _process(state, f, entry, doc, params)
    except ai_screen.ScreenError as exc:
        doc["error"] = {"code": exc.code, "message_ru": exc.message_ru}
        doc["status"] = "error"
        params["error"] = exc.code
    return evidence_view.plain(doc), params
