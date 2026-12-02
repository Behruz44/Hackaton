"""Logic of the EV screen "check documents" (no HTML): case whitelist, selection, JSON-safe results.

The screen lets a specialist pick a case file, a company and one of its claims, then shows the EV result.
Case files come from a whitelist only; a request names a file, never a path:

* demo cases: ``data/synthetic/<name>/case.json`` where ``<name>`` starts with ``ev_case_``;
* uploaded cases: ``demo/ev_cases/<name>.json`` (the operator puts a JSON file there; the demo server is GET-only
  and has no upload endpoint).

EV results carry Decimal numbers; the journal, the case file and the screen number check accept JSON types only.
``plain`` converts a result once through ``evidence.dumps`` + ``json.loads``; every consumer uses that same object,
so hashes agree across the screen, the journal and the case file.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import evidence

JSON = dict[str, Any]

ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = ROOT / "data" / "synthetic"
DEMO_PREFIX = "ev_case_"
UPLOAD_DIR = ROOT / "demo" / "ev_cases"
NAME_RE = re.compile(r"[a-z0-9_]{1,60}")
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
VIEW_SCHEMA = "mc_mvp.evidence_view/0.1"
JOURNAL_FN = "evidence.check_claim"


class SelectionError(ValueError):
    """A request names a case, company or claim outside the whitelist."""


@dataclass(frozen=True)
class CaseFile:
    """One whitelisted case file: name used in requests, repository-relative path, origin kind."""

    name: str
    path: str
    kind: str          # "demo" | "uploaded"


def _regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def case_files() -> tuple[CaseFile, ...]:
    """Return the whitelist: demo cases first, then uploaded ones; a name taken by a demo case is not reused."""
    found: list[CaseFile] = []
    try:
        demo = sorted(DEMO_DIR.iterdir())
    except OSError:
        demo = []
    for d in demo:
        f = d / "case.json"
        if d.name.startswith(DEMO_PREFIX) and NAME_RE.fullmatch(d.name) and not d.is_symlink() and _regular(f):
            found.append(CaseFile(d.name, f.relative_to(ROOT).as_posix(), "demo"))
    taken = {c.name for c in found}
    try:
        uploads = sorted(UPLOAD_DIR.iterdir())
    except OSError:
        uploads = []
    found.extend(CaseFile(f.stem, f.relative_to(ROOT).as_posix(), "uploaded") for f in uploads
                 if f.suffix == ".json" and NAME_RE.fullmatch(f.stem) and f.stem not in taken and _regular(f))
    return tuple(found)


def find_case(name: str) -> CaseFile | None:
    """Return the whitelisted case file with this name, or None."""
    return next((c for c in case_files() if c.name == name), None)


def plain(obj: object) -> Any:  # noqa: ANN401 - any JSON value
    """Convert an EV output to plain JSON types (Decimal -> JSON number) through its canonical text."""
    return json.loads(evidence.dumps(obj))


@lru_cache(maxsize=16)
def _load(path: str, mtime_ns: int, size: int) -> JSON:
    del mtime_ns, size          # cache key only: a changed file is read again
    return evidence.load_case(ROOT / path)


def load(case: CaseFile) -> JSON:
    """Load a whitelisted case (cached by modification time and size); refusals are returned, never raised."""
    try:
        st = (ROOT / case.path).stat()
    except OSError:
        return evidence.load_case(ROOT / case.path)
    return _load(case.path, st.st_mtime_ns, st.st_size)


def companies(loaded: JSON) -> list[JSON]:
    """Companies of a loaded case that have claims, in case order: {company_id, name_ru, claims: [claim_id]}."""
    if loaded.get("status") != "loaded":
        return []
    case = loaded["case"]
    out = []
    for comp in case["companies"]:
        claims = [c["claim_id"] for c in case["claims"] if c["company_id"] == comp["company_id"]]
        if claims:
            out.append({"company_id": comp["company_id"], "name_ru": comp["name_ru"], "claims": claims})
    return out


@dataclass(frozen=True)
class Selection:
    """A validated choice on the screen."""

    case: CaseFile
    company: str | None
    claim: str | None


def _select_case(case_name: str | None) -> CaseFile:
    files = case_files()
    if not files:
        msg = "нет ни одного файла кейса EV"
        raise SelectionError(msg)
    if case_name is None:
        return files[0]
    found = find_case(case_name) if NAME_RE.fullmatch(case_name) else None
    if found is None:
        msg = "w.e.case: кейса нет в каталоге"
        raise SelectionError(msg)
    return found


def select(case_name: str | None, company: str | None, claim: str | None) -> Selection:
    """Validate a request; defaults are the first case, its first company and that company's first claim."""
    case = _select_case(case_name)
    for param, value in (("w.e.co", company), ("w.e.claim", claim)):
        if value is not None and not ID_RE.fullmatch(value):
            msg = f"{param}: недопустимый идентификатор"
            raise SelectionError(msg)
    comps = companies(load(case))
    if not comps:
        if company is not None or claim is not None:
            msg = "w.e.co, w.e.claim: кейс не принят, выбирать в нём нечего"
            raise SelectionError(msg)
        return Selection(case, None, None)
    by_id = {c["company_id"]: c for c in comps}
    if company is None and claim is not None:
        company = next((c["company_id"] for c in comps if claim in c["claims"]), None)
        if company is None:
            msg = "w.e.claim: утверждения нет в кейсе"
            raise SelectionError(msg)
    company = company if company is not None else comps[0]["company_id"]
    if company not in by_id:
        msg = "w.e.co: компании нет в кейсе"
        raise SelectionError(msg)
    claims = by_id[company]["claims"]
    claim = claim if claim is not None else claims[0]
    if claim not in claims:
        msg = "w.e.claim: утверждения нет у этой компании"
        raise SelectionError(msg)
    return Selection(case, company, claim)


def request_of(sel: Selection) -> JSON:
    """Journal and case-file request (contract B.9): repository-relative case path and claim id."""
    out: JSON = {"case_path": sel.case.path}
    if sel.claim is not None:
        out["claim_id"] = sel.claim
    return out


def run_claim(case_path: str, claim_id: str | None) -> JSON:
    """Run evidence.check_claim on a repository-relative case path and return the JSON-safe result.

    Used for the screen, the journal replay and the case-file rebuild, so all three hash the same object.
    """
    loaded = evidence.load_case(ROOT / case_path)
    if loaded.get("status") != "loaded" or claim_id is None:
        result: JSON = plain(loaded if loaded.get("status") != "loaded" else
                             {"status": "refused", "refusal_code": "unknown_claim",
                              "refusal_reason": "утверждение не выбрано", "errors": []})
        return result
    out: JSON = plain(evidence.check_claim(loaded, claim_id))
    return out


def view(sel: Selection) -> JSON:
    """Build the screen model: case, companies with statuses, claims of the chosen company, chosen claim result."""
    loaded = load(sel.case)
    case_doc: JSON = {"name": sel.case.name, "path": sel.case.path, "kind": sel.case.kind}
    files = [{"name": c.name, "path": c.path, "kind": c.kind} for c in case_files()]   # the picker list
    if loaded.get("status") != "loaded" or sel.claim is None:
        refusal: JSON = plain(loaded) if loaded.get("status") != "loaded" else run_claim(sel.case.path, None)
        return {"schema": VIEW_SCHEMA, "status": "refused", "case_files": files, "case": case_doc, "companies": [],
                "company": None, "claim": None, "company_status": None, "claims": [], "result": refusal}
    case = loaded["case"]
    case_doc.update({"case_id": case["case_id"], "synthetic": case["synthetic"],
                     "synthetic_note_ru": case.get("synthetic_note_ru"), "check_date": case["check_date"]})
    summary: JSON = plain(evidence.check_case(loaded))
    if summary.get("status") != "checked":
        return {"schema": VIEW_SCHEMA, "status": "refused", "case_files": files, "case": case_doc, "companies": [],
                "company": None, "claim": None, "company_status": None, "claims": [], "result": summary}
    status_of = {c["company_id"]: c for c in summary["companies"]}
    comps = [{**c, "status": status_of[c["company_id"]]["status"],
              "status_label_ru": status_of[c["company_id"]]["status_label_ru"],
              "status_label_uz": status_of[c["company_id"]]["status_label_uz"]} for c in companies(loaded)]
    claims = [{"claim_id": r["claim_id"], "type": r["type"], "status": r["status"],
               "status_label_ru": r["status_label_ru"], "status_label_uz": r["status_label_uz"],
               "reason_codes": sorted({ch["reason_code"] for ch in r["checks"]})}
              for r in summary["results"] if r["company_id"] == sel.company]
    result = next(r for r in summary["results"] if r["claim_id"] == sel.claim)
    return {"schema": VIEW_SCHEMA, "status": "checked", "case_files": files, "case": case_doc, "companies": comps,
            "company": sel.company,
            "claim": sel.claim, "company_status": status_of[sel.company], "claims": claims,
            "company_rule_ru": summary["company_rule_ru"], "result": result}


# ---------------------------------------------------------------- F4 block "company explanations" (contract C.9)

EXPLANATIONS_SCHEMA = "mc_mvp.evidence_explanations/0.1"


@lru_cache(maxsize=16)
def _summary(path: str, mtime_ns: int, size: int) -> JSON:
    del mtime_ns, size          # cache key only, as in _load
    loaded = evidence.load_case(ROOT / path)
    out: JSON = plain(evidence.check_case(loaded)) if loaded.get("status") == "loaded" else plain(loaded)
    return out


def summary(case: CaseFile) -> JSON:
    """evidence.check_case of a whitelisted case as plain JSON (cached by modification time and size)."""
    try:
        st = (ROOT / case.path).stat()
    except OSError:
        return {"status": "refused"}
    return _summary(case.path, st.st_mtime_ns, st.st_size)


def _matches(case: JSON, pair_id: str, start: str, end: str) -> bool:
    mc = case.get("market_context") or {}
    return bool(mc.get("pair_id") == pair_id and mc.get("window") == {"start": start, "end": end})


def _company_block(case: JSON, comp: JSON, results: list[JSON], status: JSON) -> JSON:
    cid = comp["company_id"]
    statements = [{"statement_id": s["statement_id"], "date": s["date"], "text_ru": s["text_ru"]}
                  for s in case["statements"] if s["company_id"] == cid]
    claims = [{"claim_id": r["claim_id"], "type": r["type"], "status": r["status"],
               "status_label_ru": r["status_label_ru"], "status_label_uz": r["status_label_uz"]}
              for r in results if r["company_id"] == cid]
    return {"company_id": cid, "name_ru": comp["name_ru"], "explanation_type": comp.get("explanation_type"),
            "statements": statements, "claims_count": len(claims), "claims": claims, "status": status["status"],
            "status_label_ru": status["status_label_ru"], "status_label_uz": status["status_label_uz"]}


def explanations(pair_id: str, start: str, end: str) -> JSON:
    """Company explanations for the F4 page (contract C.9).

    Every accepted whitelisted case whose market_context has this pair and exactly this window, with each company's
    statements, claim statuses and EV company status. A case that is refused at load or at check is left out:
    its market context cannot be trusted.
    """
    cases: list[JSON] = []
    for cf in case_files():
        loaded = load(cf)
        if loaded.get("status") != "loaded" or not _matches(loaded["case"], pair_id, start, end):
            continue
        summ = summary(cf)
        if summ.get("status") != "checked":
            continue
        case = plain(loaded["case"])
        status_of = {c["company_id"]: c for c in summ["companies"]}
        comps = [_company_block(case, comp, summ["results"], status_of[comp["company_id"]])
                 for comp in case["companies"] if comp["company_id"] in status_of]
        cases.append({"name": cf.name, "path": cf.path, "kind": cf.kind, "case_id": case["case_id"],
                      "synthetic": case["synthetic"], "synthetic_note_ru": case.get("synthetic_note_ru"),
                      "claims_count": sum(c["claims_count"] for c in comps), "companies": comps})
    return {"schema": EXPLANATIONS_SCHEMA, "pair_id": pair_id, "window": {"start": start, "end": end},
            "company_rule_ru": evidence.COMPANY_RULE_RU, "cases": cases}


# ---------------------------------------------------------------- quote markup (ag02 rule)

QUOTE_SEP = " / "


def _pairs(at: object) -> list[tuple[int, int]] | None:
    """source_at as a list of (start, length): the case schema allows one pair or a list of pairs."""
    if not isinstance(at, list) or not at:
        return None
    rows = at if isinstance(at[0], list) else [at]
    return [(int(r[0]), int(r[1])) for r in rows]


def quotes(result: JSON, texts: dict[str, str]) -> list[JSON]:
    """Quotes of a claim result that can be marked by the ag02 rule (board for_ag01/AI_quote_markup_from_ag02.md).

    ``texts`` maps the sha256 of a document text to the text (the operator's inbox, read by the server). A value's
    quote is marked only when its document carries ``doc_sha256``, that text is known, ``source_at`` gives one
    [start, length] pair per " / " part of ``source_span`` and every part equals the text at its place. The answer
    is a list of {check, input, parts: [{doc, at, len, text}]}; any other quote stays a plain data string.
    """
    shas = {d["doc_id"]: d.get("doc_sha256") for d in result.get("documents", [])}
    out: list[JSON] = []
    for i, ch in enumerate(result.get("checks", [])):
        for j, x in enumerate(ch.get("inputs", [])):
            sha, span, pairs = shas.get(x.get("doc_id")), x.get("source_span"), _pairs(x.get("source_at"))
            if not (sha and isinstance(span, str) and pairs and sha in texts):
                continue
            parts, text = span.split(QUOTE_SEP), texts[sha]
            if len(parts) != len(pairs):
                continue
            if any(text[a:a + n] != part for part, (a, n) in zip(parts, pairs, strict=True)):
                continue
            out.append({"check": i, "input": j, "parts": [{"doc": sha, "at": a, "len": n, "text": part}
                                                          for part, (a, n) in zip(parts, pairs, strict=True)]})
    return out
