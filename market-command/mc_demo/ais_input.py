"""Logic of the statement screen (workbench function ``ais``): parameters, screen document and journal params.

The specialist pastes a company statement (``w.s.text``) or picks a demo statement (``w.s.demo``), chooses its
language and the mode, keeps or rejects proposed claims (``w.s.rej``), chooses the company and confirms
(``w.s.ok=1``). Live mode exists only with the operator flag (``State.ai_live``). The checks are those of
``mc_ai.statement``: market context (``mc_mvp.claims_live``) and documents (EV). ``mc_demo.workbench`` only renders
the document built here, so restyling the screen changes markup alone.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NoReturn

from mc_ai import demo as ai_demo
from mc_ai import screen as ai_screen
from mc_ai import statement as st

from .cases import Rejected

if TYPE_CHECKING:
    from .views import State

Json = dict[str, Any]

PREFIX = "w.s."
REJ_RE = re.compile(r"(?:\d{1,2}(?:,\d{1,2}){0,49})?")
CO_RE = re.compile(r"[A-Za-z0-9_-]{1,20}")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
MARKET_FIELDS = ("product", "period_a", "period_b", "direction", "magnitude", "unit", "qualifier")


def _refuse(message: str) -> NoReturn:
    """Refuse the request: the server answers 400 with this message."""
    raise Rejected(message)


def demo_statements() -> dict[str, Json]:
    """Demo statements by id: {id: {text, company_id, lang}} (fictional texts of the EV demo case)."""
    return {s["statement_id"]: {"text": ai_demo.read_text(s["file"]), "company_id": s.get("company_id"),
                                "lang": "uz" if str(s.get("language", "ru")).startswith("uz") else "ru"}
            for s in ai_demo.index()["statements"]}


def _choices(f: Json) -> None:
    if f["demo"] is not None and f["demo"] not in demo_statements():
        _refuse("w.s.demo: заявление из списка")
    if f["text"] is not None and (len(f["text"]) > st.MAX_CHARS or CONTROL_RE.search(f["text"])):
        _refuse(f"w.s.text: не длиннее {st.MAX_CHARS} знаков, без управляющих знаков")
    if f["demo"] is not None and f["text"] is not None:
        _refuse("w.s.text, w.s.demo: либо свой текст, либо заявление из списка")
    if f["lang"] not in st.LANGS:
        _refuse("w.s.lang: ru или uz")
    if f["mode"] not in st.MODES:
        _refuse("w.s.mode: режим из списка")
    if f["co"] is not None and not CO_RE.fullmatch(f["co"]):
        _refuse("w.s.co: компания из списка")


def parse(q: dict[str, str], fn: str) -> Json | None:
    """Pop and check the w.s.* parameters (formats only; the live flag and the company are checked later)."""
    keys = [k for k in q if k.startswith(PREFIX)]
    if fn != "ais":
        if keys:
            _refuse("w.s.*: параметры заявления только у функции ais")
        return None
    f: Json = {"text": q.pop("w.s.text", None), "demo": q.pop("w.s.demo", None), "lang": q.pop("w.s.lang", None),
               "mode": q.pop("w.s.mode", st.MODES[0]), "co": q.pop("w.s.co", None)}
    if f["lang"] is None:
        f["lang"] = demo_statements()[f["demo"]]["lang"] if f["demo"] in demo_statements() else st.LANGS[0]
    rej, ok = q.pop("w.s.rej", ""), q.pop("w.s.ok", None)
    _choices(f)
    if not REJ_RE.fullmatch(rej):
        _refuse("w.s.rej: номера утверждений через запятую")
    f["rej"] = sorted({int(x) for x in rej.split(",") if x})
    if ok not in {None, "1"}:
        _refuse("w.s.ok: только 1")
    f["ok"] = ok == "1"
    unknown = sorted(k for k in q if k.startswith(PREFIX))
    if unknown:
        _refuse(f"неизвестные параметры заявления: {unknown}")
    return f


def _market_link(claim: Json) -> Json:
    """Values the rules derived for the F5 form: the specialist completes the rest on the F5 page."""
    form = claim["market"]["form"]
    return {k: form[k] for k in MARKET_FIELDS if k in form}


def _start(state: State, f: Json) -> tuple[Json, Json]:
    companies = ai_screen.companies()
    demos = demo_statements()
    doc: Json = {"status": "no_text", "mode": f["mode"], "lang": f["lang"], "live_allowed": state.ai_live,
                 "modes": [m for m in st.MODES if m != "live" or state.ai_live], "langs": list(st.LANGS),
                 "demos": [{"id": k, "company_id": v["company_id"]} for k, v in sorted(demos.items())],
                 "companies": companies, "company": f["co"], "text": None, "proposal": None, "checked": None,
                 "error": None}
    return doc, {"event": "ais_open", "mode": f["mode"], "live_allowed": state.ai_live}


def compute(state: State, f: Json) -> tuple[Json, Json]:
    """Return the screen document (JSON types only) and the journal params of this page load."""
    if f["mode"] == "live" and not state.ai_live:
        _refuse("w.s.mode: режим live выключен оператором сервера")
    doc, params = _start(state, f)
    if f["co"] is not None and f["co"] not in {c["company_id"] for c in doc["companies"]}:
        _refuse("w.s.co: компании нет в кейсе EV")
    text = demo_statements()[f["demo"]]["text"] if f["demo"] else f["text"]
    if f["demo"] and f["co"] is None:
        doc["company"] = demo_statements()[f["demo"]]["company_id"]
    if not text:
        return st.plain(doc), params
    doc["text"] = text
    try:
        prop = st.extract_claims(text, f["lang"], f["mode"], live_allowed=state.ai_live)
    except st.StatementError as exc:
        doc["error"] = {"code": exc.code, "message_ru": exc.message_ru}
        doc["status"] = "error"
        return st.plain(doc), {**params, "error": exc.code}
    if any(i >= len(prop["claims"]) for i in f["rej"]):
        _refuse("w.s.rej: нет утверждения с таким номером")
    for c in prop["claims"]:
        c["market_link"] = _market_link(c)
    doc["proposal"], doc["status"] = prop, "proposed"
    checked = None
    if f["ok"]:
        checked = st.confirm_and_check(prop, f["rej"], company=doc["company"])
        doc["checked"], doc["status"] = checked, "checked"
    params = st.journal_params(prop, live_allowed=state.ai_live, checked=checked)
    return st.plain(doc), params
