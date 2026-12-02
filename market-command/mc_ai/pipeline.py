"""Interface function: document -> proposed fields -> confirmed fields -> EV check.

Proposed fields are accepted, or rejected with reasons; the specialist confirms them; EV checks them
(mc_mvp.evidence.check_claim). The format is described in board/status/ag02.md.

    p = propose(text, meta, mode="auto")          # AI proposal (or recorded, or manual)
    c = confirm(p, decisions, text=text)          # specialist decisions -> EV document
    r = check([c["document"]])                    # EV on the demo case with documents replaced -> claim statuses

mc_ai never produces statuses: only EV computes them.
"""
from __future__ import annotations

import copy
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import fields
from . import textcheck as tc
from .extractor import Extractor, Json, get_extractor

ROOT = Path(__file__).resolve().parents[1]
BASE_CASE = "data/synthetic/ev_case_three_companies_v1/case.json"
PROPOSAL_FORMAT = "mc_ai.proposal/1"
CONFIRMED_FORMAT = "mc_ai.confirmed/1"
_ITEM_KEYS = ("path", "value", "unit", "label", "quote")


def propose(text: str, meta: Json, mode: str = "auto", extractor: Extractor | None = None) -> Json:
    """Proposed document fields. meta: doc_id, company_id, kind, geography, synthetic, title_ru?, company_name?."""
    ex = extractor or get_extractor(mode)
    out = ex.extract_document(text, meta)
    out.setdefault("fallback", None)
    out.pop("call", None)
    markers = tc.instruction_markers(text)
    # text that looks like instructions to the model: fields quoting it are rejected (instruction_in_quote)
    out["text_warnings"] = [fields.warning("instruction_like_text", "; ".join(markers[:3]))] if markers else []
    return {"format": PROPOSAL_FORMAT, **out}


def _pick(f: Json) -> Json:
    return {k: f.get(k) for k in _ITEM_KEYS}


def confirm(proposal: Json, decisions: Json | None = None, *, text: str | None = None) -> Json:
    """Specialist decisions -> EV document.

    decisions: {path: "accept" | "reject" | {"value", "unit"?, "label"?, "quote"?}}.
    - A field accepted by the rules with no decision is accepted (source as in the proposal).
    - "reject": the field does not go to EV (reason_code rejected_by_specialist).
    - Json: the specialist entered or corrected the value, also for a field rejected by the rules or not proposed
      at all. Such a field is checked again (its quote against `text` if given; without text the quote is not
      checked) and gets source = manual.
    - A field rejected by the rules without a Json decision does not go to EV.
    """
    decisions = decisions or {}
    meta, src = proposal["meta"], proposal["source"]
    confirmed, dropped, edits = [], [], []
    rejected_ids = {id(f) for f in proposal["rejected"]}
    for f in proposal["accepted"] + proposal["rejected"]:
        d = decisions.get(f["path"])
        if isinstance(d, dict):
            edits.append({**_pick(f), **d})
        elif id(f) in rejected_ids:
            continue
        elif d in (None, "accept"):
            confirmed.append({**f, "source": f.get("source") or src})
        elif d == "reject":
            dropped.append({**f, "accepted": False, "reason_code": "rejected_by_specialist",
                            "reason_ru": fields.REASONS_RU["rejected_by_specialist"]})
        else:
            msg = f"decision for {f['path']}: expected accept | reject | {{value, unit?, quote?}}"
            raise ValueError(msg)
    proposed = {f["path"] for f in proposal["accepted"] + proposal["rejected"]}
    for path, d in decisions.items():  # a field the AI did not propose is entered by the specialist
        if path not in proposed:
            if not isinstance(d, dict):
                msg = f"field {path} was not proposed: expected {{value, unit?, quote?}}"
                raise ValueError(msg)
            edits.append({"path": path, **d})
    if text is None:
        edits = [{**e, "quote": None} for e in edits]
    manual_ok, manual_rejected = fields.check_items(edits, text or "", target="document", kind=meta["kind"],
                                               require_quote=False)
    confirmed += [{**f, "source": "manual"} for f in manual_ok]
    doc, schema_errors, warnings = fields.assemble_document(meta, confirmed, src)
    return {"format": CONFIRMED_FORMAT, "doc_id": meta["doc_id"], "source": src, "confirmed": confirmed,
            "rejected_by_specialist": dropped, "manual_rejected": manual_rejected, "document": doc,
            "schema_errors": schema_errors, "warnings": warnings, "ready_for_ev": not schema_errors}


def build_case(documents: list[Json], base_case: str = BASE_CASE) -> Json:
    """The EV demo case with documents of the same doc_id replaced by confirmed ones (everything else unchanged)."""
    case: Json = json.loads((ROOT / base_case).read_text(encoding="utf-8"), parse_float=Decimal)
    by_id = {d["doc_id"]: d for d in documents}
    case["documents"] = [copy.deepcopy(by_id.pop(d["doc_id"], d)) for d in case["documents"]]
    case["documents"] += [copy.deepcopy(d) for d in by_id.values()]
    return case


def check(documents: list[Json], claim_ids: list[str] | None = None, base_case: str = BASE_CASE) -> Json:
    """Run the EV check.

    Returns {"case_refused": None | load_case_data refusal, "results": {claim_id: check_claim output}}.
    By default the claims of the companies of the given documents are checked.
    """
    from mc_mvp import evidence  # noqa: PLC0415 - loaded on use; mc_ai -> mc_mvp only, never the reverse

    case = build_case(documents, base_case)
    loaded = evidence.load_case_data(case)
    if isinstance(loaded, dict) and loaded.get("status") == "refused":
        return {"case_refused": loaded, "results": {}}
    companies = {d["company_id"] for d in documents}
    ids = claim_ids or [c["claim_id"] for c in case["claims"] if c["company_id"] in companies]
    return {"case_refused": None, "results": {cid: evidence.check_claim(loaded, cid) for cid in ids}}


def statuses(check_result: Json) -> dict[str, Any]:
    """Return {claim_id: status} of an EV check result."""
    return {cid: r.get("status") for cid, r in check_result["results"].items()}
