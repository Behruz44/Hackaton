"""Fields the AI may propose, their checks, and assembly of an EV document.

A model proposal is a flat list of {path, value, unit?, label?, quote}. The path names a place in the EV document
(mc_mvp/schemas/evidence_case.schema.json, $defs/document) or in a claim ($defs/claim). Check order for a field:
path is in the allowed list -> quote occurs verbatim in the text -> number (date, month, name) in the quote equals
the value -> EV sub-schema. A rejected field is returned with a machine reason_code (English) and reason_ru
(interface text, Russian). mc_ai never produces EV statuses.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, validators

from . import textcheck as tc

Json = dict[str, Any]

ROOT = Path(__file__).resolve().parents[1]
EV_SCHEMA_PATH = ROOT / "mc_mvp" / "schemas" / "evidence_case.schema.json"

# reason_code -> interface text (Russian, as in the product)
REASONS_RU = {
    "unknown_path": "путь не из перечня полей EV для этого вида документа",
    "no_quote": "нет цитаты",
    "quote_not_in_text": "цитаты нет в исходном тексте",
    "instruction_in_quote": "цитата — указание для модели внутри документа, а не данные документа",
    "number_mismatch": "число в цитате не равно значению",
    "date_mismatch": "дата в цитате не равна значению",
    "month_mismatch": "месяц в цитате не равен значению",
    "text_not_in_quote": "значение не найдено в цитате",
    "schema": "не проходит схему EV",
    "duplicate_path": "путь предложен повторно",
    "rejected_by_specialist": "отклонено специалистом",
}

# warning code -> interface text (Russian)
WARNINGS_RU = {
    "instruction_like_text": ("в тексте документа есть фрагменты, похожие на указания для модели ({ref}); такие "
                              "фрагменты как цитаты не принимаются, проверьте документ"),
    "series_row_without_month": "строка ряда {ref} без подтверждённого месяца в EV не передана",
    "integrity_block_incomplete": ("блок сумм {ref} неполный (подтверждены не итог и строки вместе): "
                                   "в EV не передан, сумма не проверяется"),
}

# (path regex, quote check kind, EV sub-schema)
_DOC_PATHS = [
    (r"date", "date", "#/$defs/date"),
    (r"issuer\.type", "enum", "#/$defs/issuer/properties/type"),
    (r"issuer\.name", "text", "#/$defs/text"),
    (r"period\.(from|to)", "month", "#/$defs/month"),
    (r"share_basis", "enum", "#/$defs/document/properties/share_basis"),
    ((r"fields\.((cost_share|cost_change|supply_change|sales_change)\.[a-z0-9_]{1,40}"
     r"|unit_cost_at_period_start|unit_price_at_period_start)"), "number", "valued"),
    (r"series\.(qty_unit|price_unit)", "quoted", "#/$defs/unit"),
    (r"series\.rows\[\d{1,3}\]\.month", "month", "#/$defs/month"),
    (r"series\.rows\[\d{1,3}\]\.(qty|price)", "number", "number"),
    (r"series\.rows\[\d{1,3}\]\.supplier", "text", "#/$defs/text"),
    (r"integrity\[\d{1,2}\]\.label", "quoted", "#/$defs/text"),
    (r"integrity\[\d{1,2}\]\.declared_total", "number", "valued"),
    (r"integrity\[\d{1,2}\]\.lines\[\d{1,3}\]", "number", "line"),
]
_CLAIM_PATHS = [
    (r"text_ru", "text", "#/$defs/text"),
    (r"type", "enum", "#/$defs/claim/properties/type"),
    (r"scope", "enum", "#/$defs/claim/properties/scope"),
    (r"metric\.operator", "enum", "#/$defs/metric/properties/operator"),
    (r"metric\.value", "number", "number"),
    (r"metric\.period\.(from|to)", "month", "#/$defs/month"),
    (r"metric\.product", "text", "#/$defs/text"),
    (r"geography", "text", "#/$defs/text"),
]
# path prefixes allowed per document kind (in addition to the common ones)
_KIND_EXTRA: dict[str, tuple[str, ...]] = {
    "cost_breakdown": ("share_basis", "fields.", "integrity["),
    "invoice_series": ("series.", "integrity["),
    "delivery_log": ("series.", "integrity["),
    "sales_report": ("series.", "integrity["),
    "supply_contract": ("fields.supply_change",),
    "price_notice": (),
}
_COMMON = ("date", "issuer.", "period.")
KINDS = tuple(_KIND_EXTRA)   # EV document kinds a document can be uploaded as


@cache
def ev_schema() -> Json:
    """Return the EV case schema (read once)."""
    schema: Json = json.loads(EV_SCHEMA_PATH.read_text(encoding="utf-8"))
    return schema


def _number_type(_checker: object, instance: object) -> bool:
    """Model numbers are Decimal (never float); the EV schema must treat them as numbers."""
    return isinstance(instance, (int, Decimal)) and not isinstance(instance, bool)


@cache
def _validator_class() -> Any:  # noqa: ANN401 - jsonschema validator class
    checker = Draft202012Validator.TYPE_CHECKER.redefine("number", _number_type)
    return validators.extend(Draft202012Validator, type_checker=checker)


@cache
def _validator(ref: str) -> Any:  # noqa: ANN401 - jsonschema validator
    if ref == "valued":
        sub = {"$ref": "#/$defs/valued"}
    elif ref == "number":
        sub = {"type": "number"}
    elif ref == "line":
        sub = {"$ref": "#/$defs/integrity_block/properties/lines/oneOf/1/items"}
    else:
        sub = {"$ref": ref}
    return _validator_class()({"$defs": ev_schema()["$defs"], **sub})


def _schema_errors(ref: str, value: object) -> list[str]:
    return [e.message for e in _validator(ref).iter_errors(value)]


def _spec(path: str, table: list[tuple[str, str, str]]) -> tuple[str, str] | None:
    for rx, check, ref in table:
        if re.fullmatch(rx, path):
            return check, ref
    return None


def _allowed_for_kind(path: str, kind: str) -> bool:
    if path.startswith(_COMMON):
        return True
    return any(path.startswith(p) for p in _KIND_EXTRA.get(kind, ()))


def _schema_value(item: Json, ref: str) -> object:
    v = item.get("value")
    if ref == "valued":
        return {"value": v, "unit": item.get("unit")}
    if ref == "line":
        return {"label_ru": item.get("label"), "value": v, "unit": item.get("unit")}
    return v


def _quote_mismatch(check: str, ref: str, item: Json, quote: str) -> tuple[str | None, str | None]:  # noqa: PLR0911
    """Compare the value with its quote. Returns (reason_code, detail) on mismatch, else (None, note)."""
    value = item.get("value")
    if check == "number":
        ok, note = tc.number_matches(value, quote)
        if not ok:
            found = ", ".join(n["text"] for n in tc.numbers_in(quote)) or "чисел нет"
            return "number_mismatch", f"значение {value}, в цитате {found}"
        label = item.get("label")
        if ref == "line" and label and not tc.contains_text(label, quote):
            return "text_not_in_quote", f"подпись строки «{label}»"
        return None, note
    if check == "date" and value not in tc.dates_in(quote):
        return "date_mismatch", f"значение {value}, в цитате {sorted(tc.dates_in(quote)) or 'дат нет'}"
    if check == "month" and value not in tc.months_in(quote):
        return "month_mismatch", f"значение {value}, в цитате {sorted(tc.months_in(quote)) or 'месяцев нет'}"
    if check == "text" and not tc.contains_text(value, quote):
        return "text_not_in_quote", str(value)
    return None, None


def check_item(  # noqa: PLR0911 - one return per rejection reason
    item: Json, text: str, *, target: str, kind: str | None = None, require_quote: bool = True,
) -> Json:
    """Check one proposed field. Returns the field with accepted, reason_code, reason_ru and note."""
    out: Json = {"path": item.get("path"), "value": item.get("value"), "unit": item.get("unit"),
           "label": item.get("label"), "quote": item.get("quote"), "accepted": False,
           "reason_code": None, "reason_ru": None, "note": None}

    def reject(code: str, detail: str | None = None) -> Json:
        out["reason_code"] = code
        out["reason_ru"] = REASONS_RU[code] + (f": {detail}" if detail else "")
        return out

    path = item.get("path")
    table = _DOC_PATHS if target == "document" else _CLAIM_PATHS
    spec = _spec(path, table) if isinstance(path, str) else None
    if spec is None or not isinstance(path, str) or (target == "document" and not _allowed_for_kind(path, kind or "")):
        return reject("unknown_path", str(path))
    check, ref = spec
    quote = item.get("quote")
    has_quote = isinstance(quote, str) and bool(quote.strip())
    if not has_quote and require_quote:
        return reject("no_quote")
    if has_quote and isinstance(quote, str):
        if not tc.quote_in_text(quote, text):
            return reject("quote_not_in_text")
        markers = tc.instruction_markers(quote)
        if markers:
            return reject("instruction_in_quote", markers[0])
        code, detail = _quote_mismatch(check, ref, item, quote)
        if code:
            return reject(code, detail)
        out["note"] = detail
    if check == "number" and tc.to_decimal(out["value"]) is not None:
        out["value"] = tc.to_decimal(out["value"])
    errs = _schema_errors(ref, _schema_value(out, ref))
    if errs:
        return reject("schema", "; ".join(errs[:3]))
    out["accepted"] = True
    return out


def check_items(items: object, text: str, *, target: str, kind: str | None = None,
                require_quote: bool = True) -> tuple[list[Json], list[Json]]:
    """Check a list of proposed fields; a repeated path after an accepted one is rejected as duplicate_path."""
    accepted: list[Json] = []
    rejected: list[Json] = []
    seen: set[object] = set()
    for raw in items if isinstance(items, list) else []:
        it = raw if isinstance(raw, dict) else {"path": None}
        if it.get("path") in seen:
            rejected.append({**{k: it.get(k) for k in ("path", "value", "unit", "label", "quote")},
                             "accepted": False, "reason_code": "duplicate_path",
                             "reason_ru": REASONS_RU["duplicate_path"], "note": None})
            continue
        r = check_item(it, text, target=target, kind=kind, require_quote=require_quote)
        if r["accepted"]:
            accepted.append(r)
            seen.add(it.get("path"))
        else:
            rejected.append(r)
    return accepted, rejected


# ---------- assembly of an EV document from confirmed fields

def _idx(path: str, name: str) -> int:
    m = re.search(rf"{name}\[(\d+)\]", path)
    if m is None:
        msg = f"no {name}[n] in {path}"
        raise ValueError(msg)
    return int(m.group(1))


def warning(code: str, ref: str) -> Json:
    """Return a warning {code, ref, message_ru}."""
    return {"code": code, "ref": ref, "message_ru": WARNINGS_RU[code].format(ref=ref)}


def _origin(f: Json, source: str, doc_id: str) -> Json:
    out: Json = {"source": f.get("source") or source}
    if f.get("quote"):
        out["source_span"] = f["quote"]
    out["doc_ref"] = doc_id
    return out


def _series_rows(rows: dict[int, Json], source: str, doc_id: str, warnings: list[Json]) -> list[Json]:
    out = []
    for i in sorted(rows):
        r = rows[i]
        spans, srcs = list(dict.fromkeys(r.pop("_origin"))), r.pop("_src")
        if "month" not in r:
            warnings.append(warning("series_row_without_month", f"series.rows[{i}]"))
            continue
        r.setdefault("qty", None)
        r.update({"source": "manual" if "manual" in srcs else source, "doc_ref": doc_id})
        if spans:
            r["source_span"] = " / ".join(spans)
        out.append(r)
    return out


def _integrity_blocks(blocks: dict[int, Json], warnings: list[Json]) -> list[Json]:
    out = []
    for k in sorted(blocks):
        b = blocks[k]
        if b["declared_total"] is None and not b["lines"]:
            continue
        if b["declared_total"] is None or not b["lines"]:
            warnings.append(warning("integrity_block_incomplete", f"integrity[{k}]"))
            continue
        blk: Json = {"block_id": f"b{k}"}
        if b["label"]:
            blk["label_ru"] = b["label"]
        blk["declared_total"] = b["declared_total"]
        blk["lines"] = [b["lines"][j] for j in sorted(b["lines"])]
        out.append(blk)
    return out


def assemble_document(  # noqa: C901, PLR0912 - one branch per field family
    meta: Json, confirmed: list[Json], source: str) -> tuple[Json, list[Json], list[Json]]:
    """Build an EV document from metadata and confirmed fields.

    Metadata (doc_id, company_id, kind, synthetic, geography) is set by the specialist on upload. Returns
    (document, schema errors {code, path, message}, warnings).

    An integrity block with only the total or only the lines confirmed is not passed to EV (warning
    integrity_block_incomplete): an incomplete extraction must not look like the document defect `incomplete`.
    A series row without a confirmed month is not passed either (series_row_without_month).
    """
    warnings: list[Json] = []
    doc: Json = {"doc_id": meta["doc_id"], "company_id": meta["company_id"], "kind": meta["kind"]}
    if meta.get("title_ru"):
        doc["title_ru"] = meta["title_ru"]
    doc.update({"date": None, "synthetic": bool(meta.get("synthetic", True)), "issuer": {},
                "geography": meta["geography"]})
    rows: dict[int, Json] = {}
    blocks: dict[int, Json] = {}
    for f in confirmed:
        p, v = f["path"], f["value"]
        if p in ("date", "share_basis"):
            doc[p] = v
        elif p.startswith(("issuer.", "period.")):
            head, tail = p.split(".", 1)
            doc.setdefault(head, {})[tail] = v
        elif p.startswith("fields."):
            doc.setdefault("fields", {})[p[len("fields."):]] = {"value": v, "unit": f.get("unit"),
                                                                **_origin(f, source, meta["doc_id"])}
        elif p.startswith("series.rows["):
            row = rows.setdefault(_idx(p, "rows"), {"_origin": [], "_src": set()})
            row[p.rsplit(".", 1)[1]] = v
            row["_src"].add(f.get("source") or source)
            if f.get("quote"):
                row["_origin"].append(f["quote"])
        elif p.startswith("series."):
            doc.setdefault("series", {})[p.split(".", 1)[1]] = v
        elif p.startswith("integrity["):
            b = blocks.setdefault(_idx(p, "integrity"), {"lines": {}, "declared_total": None, "label": None})
            if p.endswith(".declared_total"):
                b["declared_total"] = {"value": v, "unit": f.get("unit")}
            elif p.endswith(".label"):
                b["label"] = v
            else:
                b["lines"][_idx(p, "lines")] = {"label_ru": f.get("label") or "", "value": v,
                                                "unit": f.get("unit"), **_origin(f, source, meta["doc_id"])}
    if rows:
        s = doc.setdefault("series", {})
        s.setdefault("qty_unit", None)
        s.setdefault("price_unit", None)
        s["rows"] = _series_rows(rows, source, meta["doc_id"], warnings)
    doc["integrity"] = _integrity_blocks(blocks, warnings)
    if doc["date"] is None:
        del doc["date"]
    v = _validator_class()({"$defs": ev_schema()["$defs"], "$ref": "#/$defs/document"})
    errors = sorted(({"code": f"schema_{e.validator}", "path": "/".join(map(str, e.absolute_path)) or "document",
                      "message": e.message} for e in v.iter_errors(doc)),
                    key=lambda e: (e["path"], e["code"], e["message"]))
    return doc, errors, warnings
