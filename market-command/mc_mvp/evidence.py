"""Evidence Verification (EV): check companies' numeric explanations against documents and market data.

Contract: docs/ev/EV_CONTRACT_v0.2.1.md (part C with sections C.11 and C.12) plus the Director's 2026-12-02
extension: every value may carry an optional origin (``source``, ``source_span``, ``source_at``, ``doc_ref``;
documents may carry ``doc_sha256`` for quote markup) that is copied
to the result unchanged and never affects a status.

Public API: ``load_case(path)``, ``load_case_data(obj)``, ``check_claim(case, claim_id)``, ``check_case(case)``,
``dumps(obj)``.

Rules of the module:
* numbers are ``Decimal`` only: the case is parsed with ``json.loads(parse_float=Decimal)`` and the binary
  floating-point type is not used anywhere (C.12.3);
* no AI and no network calls: the input is JSON that passes ``schemas/evidence_case.schema.json``
  (prepared upstream, e.g. by ``mc_ai``);
* every reason has a stable English ``reason_code``; ``*_ru`` / ``*_uz`` fields are user-interface text;
* EV gives no legal qualification and does not judge whether a price is justified: it checks a number.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import json
import numbers
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, DivisionByZero, InvalidOperation, Overflow, localcontext
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import CORE_TAG, VERSION

JSON = dict[str, Any]

EV_VERSION = "ev-0.2"
RULES_VERSION = "ev-rules/0.2"
CASE_SCHEMA_ID = "mc_mvp.evidence_case/0.2"
SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "evidence_case.schema.json"
RESULT_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "evidence_result.schema.json"
ROOT = Path(__file__).resolve().parents[1]

# C.4: precision 28, ROUND_HALF_EVEN; arithmetic errors raise instead of producing NaN or Infinity.
_CTX = Context(prec=28, rounding=ROUND_HALF_EVEN, traps=[InvalidOperation, DivisionByZero, Overflow])
_OUT_QUANTUM = Decimal("1e-10")      # output numbers: 10 decimal places, ROUND_HALF_EVEN (C.6.3, C.12.3)
_OUT_MAX_ADJUSTED = 17               # larger magnitudes are not quantized (precision 28 would overflow)
_SUM_TOLERANCE = Decimal("0.005")    # doc_integrity sum check: relative, boundary inclusive (C.4.1)
_PCT_QUANTUM = Decimal("0.01")
_ZERO, _ONE, _HUNDRED = Decimal(0), Decimal(1), Decimal(100)

SERIES_KINDS = ("invoice_series", "delivery_log", "sales_report")
SOURCE_FILTERED = ("cost_pass_through", "cost_level", "supply_volume", "demand_change")
STATUSES = ("supported", "partially_supported", "contradicted", "insufficient_data")
ORIGIN_KEYS = ("source", "source_span", "source_at", "doc_ref")

# C.3.2: claim type -> rule -> allowed document kinds.
ALLOWED: dict[str, dict[str, frozenset[str]]] = {
    "cost_pass_through": {"pass_through_bound": frozenset({"cost_breakdown"})},
    "cost_level": {"value_match": frozenset({"cost_breakdown"}), "series_change": frozenset({"invoice_series"})},
    "supply_volume": {"value_match": frozenset({"supply_contract", "delivery_log"}),
                      "series_change": frozenset({"delivery_log"})},
    "demand_change": {"value_match": frozenset({"sales_report"}), "series_change": frozenset({"sales_report"})},
    "market_price_change": {"market_context": frozenset()},
}
SINGLE_REQUIREMENT_TYPES = ("cost_pass_through", "market_price_change")
VALUE_FIELD_PREFIX = {"cost_level": "cost_change.", "supply_volume": "supply_change.", "demand_change": "sales_change."}
AGGREGATION_BY_KIND = {"invoice_series": "qty_weighted_price", "delivery_log": "sum_qty", "sales_report": "sum_qty"}
COST_FIELD, PRICE_FIELD = "unit_cost_at_period_start", "unit_price_at_period_start"

DEFECT_ORDER = ("bad_period", "dated_before_period_end", "dated_after_check", "incomplete", "sum_mismatch",
                "unit_mismatch", "date_out_of_period", "duplicate_row", "null_value", "share_out_of_range",
                "share_sum_exceeds_one", "change_below_minus_one", "negative_quantity", "nonpositive_price",
                "cost_share_out_of_range")

# Reason codes of decided checks; undecided checks use their null_reason as reason_code (C.6.1).
WITHIN_CLAIM, OUTSIDE_CLAIM = "within_claim", "outside_claim"
# Codes that appear only in missing[] (besides null reasons and status reasons).
OTHER_COST_STRUCTURE, NO_DECISIVE_CHECK = "other_cost_structure", "no_decisive_check"
# Refusal codes of load_case / check_claim / check_case (errors[].code uses the same set).
REFUSAL_CODES = ("unreadable", "encoding", "bad_json", "not_decimal", "schema", "bad_date",
                 "L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11", "L12",
                 "unknown_claim", "internal")

# ---------------------------------------------------------------- user-interface texts (RU / UZ)

STATUS_LABELS = {
    "supported": ("Подтверждается приложенными документами", "Ilova qilingan hujjatlar bilan tasdiqlanadi"),
    "partially_supported": ("Подтверждается частично; остальная часть не проверена",
                            "Qisman tasdiqlanadi; qolgan qismi tekshirilmagan"),
    "contradicted": ("Число расходится с приложенными документами", "Raqam ilova qilingan hujjatlarga mos kelmaydi"),
    "insufficient_data": ("Недостаточно данных для проверки", "Tekshirish uchun maʼlumot yetarli emas"),
}
STATUS_LABELS_MARKET = {
    "supported": ("Подтверждается рыночными данными снимка", "Snimokdagi bozor maʼlumotlari bilan tasdiqlanadi"),
    "contradicted": ("Число расходится с рыночными данными снимка",
                     "Raqam snimokdagi bozor maʼlumotlariga mos kelmaydi"),
}
UZ_NOTE = "Узбекский текст (латиница) не вычитан носителем языка"

# C.8.2: the only list of fixed caveats: code -> (RU, UZ).
SCOPE_NOTES = {
    "base": (
        ("Проверено конкретное числовое утверждение по приложенным документам и, где указано, по рыночным данным "
         "снимка. Это не оценка обоснованности цены и не правовая квалификация. Числа номинальные, без поправки на "
         "инфляцию."),
        ("Ilova qilingan hujjatlar va, koʻrsatilgan joyda, snimokdagi bozor maʼlumotlari boʻyicha aniq raqamli tasdiq "
         "tekshirildi. Bu narx asoslanganligiga baho emas va huquqiy baho emas. Raqamlar nominal, inflyatsiyaga "
         "tuzatishsiz.")),
    "pass_through_bound": (
        ("Расчёт вклада предполагает пропорциональный перенос: доли статей от себестоимости единицы на начало периода "
         "и неизменную процентную наценку. Совпадение с расчётом не исключает других причин роста цены."),
        ("Hissa hisobi mutanosib oʻtkazishni nazarda tutadi: moddalar ulushi davr boshidagi birlik tannarxidan olinadi"
         " va foiz ustamasi oʻzgarmaydi. Hisob bilan moslik narx oshishining boshqa sabablarini istisno qilmaydi.")),
    "market_context": (
        ("Сверка с агрегированными средними ценами по стране на момент снимка; дата заявления компании не учитывается,"
         " отдельные компании в этих данных не видны."),
        ("Snimok paytidagi mamlakat boʻyicha agregatlangan oʻrtacha narxlar bilan solishtirish; kompaniya bayonoti "
         "sanasi hisobga olinmaydi, alohida kompaniyalar bu maʼlumotlarda koʻrinmaydi.")),
    "number_not_causality": (
        "Проверено число, а не причинная связь между ним и ценой.",
        "Raqam tekshirildi, uning narx bilan sababiy bogʻliqligi emas."),
    "observation": (
        "Наблюдение: даты и величины изменения цен компаний по их уведомлениям. Это не доказательство координации.",
        ("Kuzatuv: kompaniyalar xabarnomalari boʻyicha narx oʻzgarishi sanalari va miqdorlari. Bu muvofiqlashtirish "
         "dalili emas.")),
}
NOTES = {
    "self_documents_only_supported": (
        "Согласуется с документами самой компании; независимого подтверждения нет.",
        "Kompaniyaning oʻz hujjatlariga mos keladi; mustaqil tasdiq yoʻq."),
    "self_documents_only_contradicted": (
        "Сверка проведена только по документам самой компании.",
        "Solishtirish faqat kompaniyaning oʻz hujjatlari boʻyicha oʻtkazildi."),
    "issued_after_statement": (
        "Документ {doc_id} выпущен после заявления компании ({date}).",
        "{doc_id} hujjati kompaniya bayonotidan keyin chiqarilgan ({date})."),
    "independent_confirmation_after_statement": (
        "Подтверждение выпущено после заявления.",
        "Tasdiq bayonotdan keyin chiqarilgan."),
}
NULL_REASON_UZ = {
    "no_document": "kerakli turdagi hujjat yoʻq",
    "missing_field": "hujjatlarda kerakli koʻrsatkich yoʻq",
    "period_mismatch": "hujjat davri tasdiq davriga toʻgʻri kelmaydi",
    "wrong_company": "hujjat boshqa kompaniyaga tegishli",
    "document_defective": "hujjat yaxlitlik tekshiruvidan oʻtmadi",
    "share_basis_not_unit_cost": "ulushlar davr boshidagi birlik tannarxidan olinmagan",
    "scope_partial_not_checked": "qisman tushuntirish haqidagi tasdiq bu qoida bilan tekshirilmaydi",
    "series_point_missing": "qatorda kerakli oy satrlari yoʻq",
    "quantity_missing": "qatorda miqdor koʻrsatilmagan; narx miqdor boʻyicha tortilgan oʻrtacha sifatida hisoblanadi",
    "division_by_zero": "bazaviy oy miqdori nolga teng; noldan oʻzgarish aniqlanmagan",
    "aggregate_series_not_disclosing": "agregatlangan qator bu koʻrsatkichni ochib bermaydi",
    "f5_inexpressible": "tasdiq sharti F5 shaklida ifodalanmaydi",
    "f5_non_identifiable": "bozor bilan solishtirish aniq natija bermadi",
    "f5_depends_on_reading": "bozor bilan solishtirish aniq natija bermadi",
    "f5_refused": "bozor bilan solishtirish aniq natija bermadi",
    "f5_error": "bozor bilan solishtirish aniq natija bermadi",
    "cost_share_in_price_missing": "kalkulyatsiya kerak: hujjatdan birlik tannarxi va birlik narxi",
    "geography_mismatch": "hujjat yoki qator boshqa geografiyaga tegishli",
    "contract_terms_only": "shartnoma yetkazib berish faktini emas, shartlarni tasdiqlaydi",
    "no_linked_document": "tasdiqqa hujjat bogʻlanmagan; bogʻlanish avtomatik tanlanmaydi",
    "unit_mismatch": "hujjatdagi oʻlchov birliklari bir xil emas",
}
GEO_LEVEL_RU = {"country": "страна", "region": "регион", "city": "город", "company": "компания"}
COMPANY_RULE = "any_contradicted>all_supported>all_insufficient>partially_supported"
COMPANY_RULE_RU = ("Итог по компании: есть «расходится» — расходится; все «подтверждается» — подтверждается; "
                   "все «недостаточно данных» — недостаточно данных; иначе — подтверждается частично.")


# ---------------------------------------------------------------- numbers and canonical JSON

def _d(x: object) -> Decimal:
    """Case number (int or Decimal) -> Decimal without loss."""
    if isinstance(x, bool) or not isinstance(x, (int, Decimal)):
        msg = f"expected Decimal or int, got {type(x).__name__}"
        raise TypeError(msg)
    return x if isinstance(x, Decimal) else Decimal(x)


def _num_text(x: object) -> str:
    """Canonical number text: no exponent, no trailing zeros, -0 -> 0."""
    d = _d(x)
    if not d.is_finite():
        msg = "number must be finite"
        raise ValueError(msg)
    if d == d.to_integral_value():
        return str(int(d))
    return format(d.normalize(), "f")


def _out(x: object) -> Decimal:
    """Output number: Decimal rounded to 10 places (ROUND_HALF_EVEN), trailing zeros removed."""
    d = _d(x)
    with localcontext(_CTX):
        if d.adjusted() < _OUT_MAX_ADJUSTED:
            d = d.quantize(_OUT_QUANTUM, rounding=ROUND_HALF_EVEN)
    return Decimal(_num_text(d))


def _dump(obj: object, out: list[str]) -> None:
    if obj is None:
        out.append("null")
    elif obj is True:
        out.append("true")
    elif obj is False:
        out.append("false")
    elif isinstance(obj, str):
        out.append(json.dumps(obj, ensure_ascii=False))
    elif isinstance(obj, (int, Decimal)):
        out.append(_num_text(obj))
    elif isinstance(obj, dict):
        _dump_dict(obj, out)
    elif isinstance(obj, (list, tuple)):
        out.append("[")
        for i, v in enumerate(obj):
            if i:
                out.append(",")
            _dump(v, out)
        out.append("]")
    else:
        msg = f"type {type(obj).__name__} is not allowed in EV JSON (binary floating point is forbidden)"
        raise TypeError(msg)


def _dump_dict(obj: dict[Any, Any], out: list[str]) -> None:
    if not all(isinstance(k, str) for k in obj):
        msg = "JSON keys must be strings"
        raise TypeError(msg)
    out.append("{")
    for i, k in enumerate(sorted(obj)):
        if i:
            out.append(",")
        out.append(json.dumps(k, ensure_ascii=False))
        out.append(":")
        _dump(obj[k], out)
    out.append("}")


def dumps(obj: object) -> str:
    """Stable JSON: sorted keys, no spaces, UTF-8 text, Decimal numbers written as JSON numbers."""
    out: list[str] = []
    _dump(obj, out)
    return "".join(out)


def sha256_canonical(obj: object) -> str:
    """sha256 of canonical JSON (C.6.3): independent of key order, CRLF/LF and number spelling (0.42 = 0.420)."""
    return hashlib.sha256(dumps(obj).encode("utf-8")).hexdigest()


def _ru(x: object) -> str:
    """Format a number for Russian text: decimal comma, minus sign U+2212."""
    t = _num_text(x).replace(".", ",")
    return "−" + t[1:] if t.startswith("-") else t


def _pct(x: object) -> str:
    """Share -> percent for text: 0.0504 -> '5,04%' (two places, ROUND_HALF_EVEN)."""
    with localcontext(_CTX):
        p = (_d(x) * _HUNDRED).quantize(_PCT_QUANTUM, rounding=ROUND_HALF_EVEN)
    return _ru(p) + "%"


def _pp(x: object) -> str:
    """Format a tolerance in percentage points for Russian text: 0.005 -> '0,5' followed by the RU unit."""
    with localcontext(_CTX):
        return _ru(_d(x) * _HUNDRED) + " п.п."


# ---------------------------------------------------------------- loading (C.3.3)

class _RefusedError(Exception):
    """Case refusal; the refusal code is the code of the first error."""

    def __init__(self, errors: list[JSON]) -> None:
        super().__init__(errors[0]["code"])
        self.code: str = errors[0]["code"]
        self.errors = errors


def _err(code: str, path: str, message_ru: str) -> JSON:
    return {"code": code, "path": path, "message_ru": message_ru}


def _reject_constant(name: str) -> None:
    msg = f"invalid number {name}"
    raise ValueError(msg)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> JSON:
    obj: JSON = {}
    for k, v in pairs:
        if k in obj:
            msg = f"key '{k}' is repeated in one object"
            raise ValueError(msg)
        obj[k] = v
    return obj


def parse_json(text: str) -> Any:  # noqa: ANN401 - any JSON value
    """JSON text -> object; fractions are Decimal (C.12.3); NaN, Infinity and repeated keys are errors."""
    return json.loads(text, parse_float=Decimal, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys)


@lru_cache(maxsize=1)
def _validator() -> Any:  # noqa: ANN401 - jsonschema validator
    jsonschema = importlib.import_module("jsonschema")
    schema = parse_json(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def _json_path(parts: Any) -> str:  # noqa: ANN401 - jsonschema path deque
    out = "$"
    for p in parts:
        out += f"[{p}]" if isinstance(p, int) else f".{p}"
    return out


def _find_foreign(obj: object, path: str = "$") -> str | None:
    """Path to the first value that is not a JSON type parsed by parse_json (e.g. a float), or None."""
    if obj is None or isinstance(obj, (bool, str, int, Decimal)):
        return None
    if isinstance(obj, dict):
        if not all(isinstance(k, str) for k in obj):
            return f"{path} (non-string key)"
        children = [(obj[k], f"{path}.{k}") for k in sorted(obj)]
    elif isinstance(obj, list):
        children = [(v, f"{path}[{i}]") for i, v in enumerate(obj)]
    else:
        return f"{path} ({type(obj).__name__})"
    return next((found for v, sub in children if (found := _find_foreign(v, sub))), None)


def _check_dates(case: JSON, errs: list[JSON]) -> None:
    def check(value: object, path: str) -> None:
        if isinstance(value, str) and len(value) == len("YYYY-MM-DD"):
            try:
                dt.date.fromisoformat(value)
            except ValueError:
                errs.append(_err("bad_date", path, f"{path}: даты {value} нет в календаре"))

    check(case["check_date"], "$.check_date")
    for i, s in enumerate(case["statements"]):
        check(s["date"], f"$.statements[{i}].date")
    for i, d in enumerate(case["documents"]):
        check(d["date"], f"$.documents[{i}].date")
        if "effective_date" in d:
            check(d["effective_date"], f"$.documents[{i}].effective_date")
        for j, b in enumerate(d["integrity"]):
            for k, ln in enumerate(b["lines"] or []):
                if "date" in ln:
                    check(ln["date"], f"$.documents[{i}].integrity[{j}].lines[{k}].date")


def _check_unique_ids(case: JSON, errs: list[JSON]) -> None:
    """L1: identifiers are unique."""
    for key, coll in (("company_id", "companies"), ("statement_id", "statements"), ("doc_id", "documents"),
                      ("claim_id", "claims")):
        seen: set[str] = set()
        for i, item in enumerate(case[coll]):
            if item[key] in seen:
                errs.append(_err("L1", f"$.{coll}[{i}].{key}", f"идентификатор {key} = «{item[key]}» повторяется"))
            seen.add(item[key])
    for i, d in enumerate(case["documents"]):
        blocks: set[str] = set()
        for j, b in enumerate(d["integrity"]):
            if b["block_id"] in blocks:
                errs.append(_err("L1", f"$.documents[{i}].integrity[{j}].block_id",
                                 f"блок «{b['block_id']}» повторяется в документе {d['doc_id']}"))
            blocks.add(b["block_id"])


def _check_case_flags(case: JSON, errs: list[JSON]) -> None:
    """L2 company references, L7 synthetic flag, L11 statement dates, L4 market window."""
    companies = {c["company_id"] for c in case["companies"]}
    for coll in ("statements", "documents", "claims"):
        for i, item in enumerate(case[coll]):
            if item["company_id"] not in companies:
                errs.append(_err("L2", f"$.{coll}[{i}].company_id", f"компании «{item['company_id']}» нет в companies"))
    synthetic_parts = any(c["synthetic"] for c in case["companies"]) or any(d["synthetic"] for d in case["documents"])
    if case["synthetic"] is False and synthetic_parts:
        errs.append(_err("L7", "$.synthetic",
                         "кейс помечен как не синтетический, а компании или документы — синтетические"))
    for i, s in enumerate(case["statements"]):
        if s["date"] > case["check_date"]:
            errs.append(_err("L11", f"$.statements[{i}].date",
                             f"заявление {s['statement_id']} датировано {s['date']}, позже даты проверки "
                             f"{case['check_date']}"))
    mc = case.get("market_context")
    if mc and mc["window"]["start"] > mc["window"]["end"]:
        errs.append(_err("L4", "$.market_context.window", "окно рынка: начало позже конца"))


def _check_claim_refs(case: JSON, claim: JSON, p: str, errs: list[JSON]) -> None:
    """L3 statement of the same company, L4 claim period."""
    st = next((s for s in case["statements"] if s["statement_id"] == claim["statement_id"]), None)
    if st is None:
        errs.append(_err("L3", f"{p}.statement_id", f"заявления «{claim['statement_id']}» нет"))
    elif st["company_id"] != claim["company_id"]:
        errs.append(_err("L3", f"{p}.statement_id",
                         f"заявление «{claim['statement_id']}» принадлежит компании {st['company_id']}, "
                         f"утверждение — компании {claim['company_id']}"))
    per = claim["metric"]["period"]
    if per["from"] > per["to"]:
        errs.append(_err("L4", f"{p}.metric.period", "период утверждения: начало позже конца"))
    if claim["type"] == "market_price_change" and per["from"] == per["to"]:
        errs.append(_err("L4", f"{p}.metric.period", "для изменения рыночной цены нужны два разных месяца"))


def _pass_through_pairs_ok(inputs: list[str]) -> bool:
    """L5: cost_share.X and cost_change.X come in pairs, each item once."""
    shares = [n.split(".", 1)[1] for n in inputs if n.startswith("cost_share.")]
    changes = [n.split(".", 1)[1] for n in inputs if n.startswith("cost_change.")]
    return len(shares) + len(changes) == len(inputs) and sorted(shares) == sorted(changes) \
        and len(set(shares)) == len(shares)


def _linked_ids(req: JSON) -> list[str]:
    """Explicit document links of a requirement (v0.2.2): doc_refs, or doc_id as a single link."""
    ids: list[str] = list(req.get("doc_refs", []))
    if "doc_id" in req and req["doc_id"] not in ids:
        ids.append(req["doc_id"])
    return ids


def _check_rule_inputs(ctype: str, req: JSON, rp: str, errs: list[JSON]) -> None:
    """L5, L9, L10: inputs and aggregation fit the rule and the claim type."""
    rule = req["rule"]
    if rule == "value_match" and not req["inputs"][0].startswith(VALUE_FIELD_PREFIX[ctype]):
        errs.append(_err("L9", f"{rp}.inputs",
                         f"для типа {ctype} поле должно начинаться с {VALUE_FIELD_PREFIX[ctype]}"))
    if rule == "pass_through_bound" and not _pass_through_pairs_ok(req["inputs"]):
        errs.append(_err("L5", f"{rp}.inputs",
                         "статьи cost_share.X и cost_change.X должны быть парными, каждая один раз"))
    if rule == "series_change":
        errs.extend(_err("L10", f"{rp}.aggregation", f"свёртка {req['aggregation']} не подходит к виду {kind}")
                    for kind in req["doc_kinds"] if AGGREGATION_BY_KIND.get(kind) != req["aggregation"])


def _check_requirement(ctype: str, req: JSON, rp: str, docs: dict[str, JSON], errs: list[JSON]) -> None:
    """L5, L8, L9, L10, L12 (link to a document absent from the case) for one required_evidence entry."""
    rule, allowed = req["rule"], ALLOWED[ctype]
    if rule == "market_context":
        if req["doc_kinds"]:
            errs.append(_err("L8", f"{rp}.doc_kinds", "у market_context документов нет: doc_kinds должен быть пустым"))
        return
    if rule not in allowed:
        errs.append(_err("L8", f"{rp}.rule", f"правило {rule} недопустимо для типа {ctype}"))
        return
    bad_kinds = sorted(set(req["doc_kinds"]) - allowed[rule])
    if bad_kinds:
        errs.append(_err("L8", f"{rp}.doc_kinds",
                         f"виды документов {', '.join(bad_kinds)} недопустимы для {rule} у типа {ctype}"))
    _check_rule_inputs(ctype, req, rp, errs)
    errs.extend(_err("L12", f"{rp}.doc_refs", f"документа {doc_id} в кейсе нет")
                for doc_id in sorted(_linked_ids(req)) if doc_id not in docs)


def _check_claim_rules(case: JSON, claim: JSON, p: str, errs: list[JSON]) -> None:
    reqs = claim["required_evidence"]
    allowed = ALLOWED[claim["type"]]
    if claim["type"] in SINGLE_REQUIREMENT_TYPES and (len(reqs) != 1 or reqs[0]["rule"] not in allowed):
        errs.append(_err("L8", f"{p}.required_evidence",
                         f"для типа {claim['type']} допустима ровно одна запись {next(iter(allowed))}"))
    docs = {d["doc_id"]: d for d in case["documents"]}
    for j, req in enumerate(reqs):
        _check_requirement(claim["type"], req, f"{p}.required_evidence[{j}]", docs, errs)


def _market_products(pair_id: str) -> set[str] | None:
    """Product and input names of an F3 catalog pair (for L6); None if the pair does not exist."""
    catalog = importlib.import_module("mc_mvp.catalog")      # lazy: the catalog reads the data snapshot
    for p in catalog.pairs():
        if p["id"] == pair_id:
            index = {s["id"]: s for s in catalog.list_series()}
            return {p["input_name_ru"], p["output_name_ru"], index[p["input_id"]]["product_ru"],
                    index[p["output_id"]]["product_ru"]}
    return None


def _check_market_claims(case: JSON, errs: list[JSON]) -> None:
    """L6: market_price_change needs market_context, a product of its pair and a period inside the window."""
    market = [(i, c) for i, c in enumerate(case["claims"]) if c["type"] == "market_price_change"]
    if not market:
        return
    mc = case.get("market_context")
    if not mc:
        errs.extend(_err("L6", f"$.claims[{i}].metric", "для изменения рыночной цены в кейсе нет market_context")
                    for i, _ in market)
        return
    try:
        names = _market_products(mc["pair_id"])
    except Exception as exc:  # noqa: BLE001 - catalog unavailable: refuse the case instead of guessing
        errs.append(_err("L6", "$.market_context.pair_id", f"каталог пар не читается: {exc}"))
        return
    if names is None:
        errs.append(_err("L6", "$.market_context.pair_id", f"пары «{mc['pair_id']}» нет в каталоге"))
        return
    w = mc["window"]
    for i, c in market:
        if c["metric"]["product"] not in names:
            errs.append(_err("L6", f"$.claims[{i}].metric.product",
                             f"товар «{c['metric']['product']}» не входит в пару {mc['pair_id']}"))
        per = c["metric"]["period"]
        if per["from"] < w["start"] or per["to"] > w["end"]:
            errs.append(_err("L6", f"$.claims[{i}].metric.period",
                             f"период утверждения вне окна {w['start']}…{w['end']}"))


def _semantic(case: JSON) -> list[JSON]:
    """Run checks L1-L12 and calendar dates; an empty list means the case is accepted."""
    errs: list[JSON] = []
    _check_dates(case, errs)
    _check_unique_ids(case, errs)
    _check_case_flags(case, errs)
    for i, c in enumerate(case["claims"]):
        _check_claim_refs(case, c, f"$.claims[{i}]", errs)
        _check_claim_rules(case, c, f"$.claims[{i}]", errs)
    _check_market_claims(case, errs)
    return errs


def _relpath(path: Path) -> str | None:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return None


def _refusal(code: str, errors: list[JSON]) -> JSON:
    first = errors[0]["message_ru"] if errors else code
    more = f" (и ещё ошибок: {len(errors) - 1})" if len(errors) > 1 else ""
    return {"status": "refused", "refusal_code": code, "refusal_reason": f"кейс не принят: {first}{more}",
            "errors": errors}


def _accept(obj: object, case_path: str | None, file_sha256: str | None) -> JSON:
    """Type check, schema, L1-L12. Raises _RefusedError."""
    foreign = _find_foreign(obj)
    if foreign:
        raise _RefusedError([_err("not_decimal", foreign,
                                  f"{foreign}: недопустимый тип значения; числа кейса — только Decimal или int")])
    errors = sorted(_validator().iter_errors(obj), key=lambda e: (_json_path(e.absolute_path), e.message))
    if errors:
        raise _RefusedError([_err("schema", _json_path(e.absolute_path), f"{_json_path(e.absolute_path)}: {e.message}")
                             for e in errors])
    if not isinstance(obj, dict):       # unreachable: the schema requires an object
        raise _RefusedError([_err("schema", "$", "$: кейс должен быть объектом")])
    sem = _semantic(obj)
    if sem:
        raise _RefusedError(sem)
    return {"status": "loaded", "case": obj, "case_path": case_path, "file_sha256": file_sha256,
            "case_sha256": sha256_canonical(obj)}


def load_case(path: str | Path) -> JSON:
    """Load and validate a case file; never raises.

    Returns {"status": "loaded", "case", "case_path", "file_sha256", "case_sha256"}
    or {"status": "refused", "refusal_code", "refusal_reason", "errors"}.
    """
    try:
        p = Path(path)
        raw = p.read_bytes()
    except (OSError, TypeError, ValueError) as exc:
        return _refusal("unreadable", [_err("unreadable", "$", f"файл кейса не читается: {exc}")])
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return _refusal("encoding", [_err("encoding", "$", f"файл кейса не в UTF-8: {exc}")])
    try:
        obj = parse_json(text)
    except (ValueError, RecursionError) as exc:
        return _refusal("bad_json", [_err("bad_json", "$", f"файл кейса — не корректный JSON: {exc}")])
    return _accept_safely(obj, _relpath(p), hashlib.sha256(raw).hexdigest())


def load_case_data(obj: object, case_path: str | None = None) -> JSON:
    """Already parsed case object (e.g. from parse_json) -> same result as load_case."""
    return _accept_safely(obj, case_path, None)


def _accept_safely(obj: object, case_path: str | None, file_sha256: str | None) -> JSON:
    try:
        return _accept(obj, case_path, file_sha256)
    except _RefusedError as exc:
        return _refusal(exc.code, exc.errors)
    except Exception as exc:  # noqa: BLE001 - contract: no exceptions leave the module
        return _refusal("internal", [_err("internal", "$", f"внутренняя ошибка проверки кейса: {exc}")])


def _as_loaded(case: object) -> JSON:
    if isinstance(case, dict) and case.get("status") in ("loaded", "refused") and ("case" in case or "errors" in case):
        return case
    if isinstance(case, (str, Path)):
        return load_case(case)
    return load_case_data(case)


# ---------------------------------------------------------------- doc_integrity (C.4.1, C.11.1 item 5, C.12.2)

class _Defects:
    def __init__(self) -> None:
        self.found: dict[str, list[str]] = {}

    def add(self, code: str, where: str, text: str) -> None:
        self.found.setdefault(code, []).append(f"{where}: {text}")


def _period_defects(doc: JSON, check_date: str, df: _Defects) -> None:
    period = doc.get("period")
    if period:
        if period["from"] > period["to"]:
            df.add("bad_period", "period", f"начало {period['from']} позже конца {period['to']}")
        # C.12.2 item 1: a contract's validity period may start after signing; this is not a defect.
        if doc["kind"] != "supply_contract" and doc["date"][:7] <= period["to"]:
            df.add("dated_before_period_end", "date",
                   f"документ от {doc['date']} не может содержать итог месяца {period['to']}")
    if doc["date"] > check_date:
        df.add("dated_after_check", "date", f"документ от {doc['date']} позже даты проверки {check_date}")
    # C.12.2 item 1: the validity period (valid_from..valid_to) may be later than the signing date; only its own
    # order is checked.
    valid_from, valid_to = doc.get("valid_from"), doc.get("valid_to")
    if valid_from and valid_to and valid_from > valid_to:
        df.add("bad_period", "valid_from", f"начало действия {valid_from} позже окончания {valid_to}")


def _in_period(doc: JSON, month: str) -> bool:
    period = doc.get("period")
    return period is None or period["from"] <= month <= period["to"]


def _block_state(doc: JSON, block: JSON, df: _Defects) -> str:
    bid, total, lines = block["block_id"], block["declared_total"], block["lines"]
    if total is None and lines is None:
        return "not_applicable"
    if total is None or lines is None or lines == []:
        df.add("incomplete", f"integrity.{bid}", "нет итога или строк")
        return "incomplete"
    complete = True
    for k, ln in enumerate(lines):
        where = f"integrity.{bid}.lines[{k}]"
        if ln["unit"] != total["unit"]:
            df.add("unit_mismatch", where, f"единица строки «{ln['unit']}», итога «{total['unit']}»")
            complete = False
        if ln["value"] is None:
            df.add("incomplete", where, "у строки нет значения")
            complete = False
        if "date" in ln and not _in_period(doc, ln["date"][:7]):
            df.add("date_out_of_period", where, f"дата {ln['date']} вне периода документа")
    if total["value"] is None:
        df.add("incomplete", f"integrity.{bid}.declared_total", "у итога нет значения")
        complete = False
    if not complete:
        return "incomplete"
    s = sum((_d(ln["value"]) for ln in lines), _ZERO)
    t = _d(total["value"])
    mismatch = (abs(s - t) > _SUM_TOLERANCE * abs(t)) if t != 0 else (s != 0)
    if mismatch:
        df.add("sum_mismatch", f"integrity.{bid}", f"сумма строк {_num_text(s)} при итоге {_num_text(t)}")
        return "mismatch"
    return "ok"


def _sum_check(doc: JSON, df: _Defects) -> str:
    states = [_block_state(doc, b, df) for b in doc["integrity"]]
    if not states or all(x == "not_applicable" for x in states):
        return "not_applicable"
    for state in ("mismatch", "incomplete"):
        if state in states:
            return state
    return "ok"


def _field_defects(doc: JSON, df: _Defects) -> None:
    shares: list[Decimal] = []
    fields = doc.get("fields") or {}
    for name in sorted(fields):
        value, unit = fields[name]["value"], fields[name]["unit"]
        is_share, is_change = name.startswith("cost_share."), name.split(".")[0].endswith("_change")
        if is_share and unit != "share":
            df.add("unit_mismatch", f"fields.{name}", f"доля в «{unit}», нужно share")
        if is_change and unit != "ratio":
            df.add("unit_mismatch", f"fields.{name}", f"изменение в «{unit}», нужно ratio")
        if value is None:
            df.add("null_value", f"fields.{name}", "значение не указано")
            continue
        v = _d(value)
        if is_share:
            if not _ZERO <= v <= _ONE:
                df.add("share_out_of_range", f"fields.{name}", f"доля {_num_text(v)} вне [0; 1]")
            shares.append(v)
        if is_change and v < -_ONE:
            df.add("change_below_minus_one", f"fields.{name}", f"изменение {_num_text(v)} меньше −1")
    total = sum(shares, _ZERO)
    if shares and total > _ONE:      # C.12.3 item 2: exact comparison, no tolerance
        df.add("share_sum_exceeds_one", "fields", f"сумма долей {_num_text(total)} больше 1")


def _cost_in_price_defects(doc: JSON, df: _Defects) -> None:
    """C.11.1 item 5: s_cost = unit cost / unit price, both from the document, must lie in (0; 1]."""
    fields = doc.get("fields") or {}
    cost, price = fields.get(COST_FIELD), fields.get(PRICE_FIELD)
    if cost is None or price is None or cost["value"] is None or price["value"] is None:
        return
    if cost["unit"] != price["unit"] or cost["unit"] in ("share", "ratio"):
        df.add("unit_mismatch", f"fields.{COST_FIELD}",
               f"себестоимость в «{cost['unit']}», цена в «{price['unit']}»: нужна одна денежная единица")
    c, p = _d(cost["value"]), _d(price["value"])
    if p <= 0:
        df.add("nonpositive_price", f"fields.{PRICE_FIELD}", f"цена {_num_text(p)} не больше нуля")
    elif c <= 0 or c > p:
        df.add("cost_share_out_of_range", f"fields.{COST_FIELD}",
               f"доля себестоимости в цене {_num_text(c)} / {_num_text(p)} вне (0; 1]")


def _series_row_defects(doc: JSON, k: int, r: JSON, df: _Defects) -> None:
    where, kind = f"series.rows[{k}]", doc["kind"]
    if not _in_period(doc, r["month"]):
        df.add("date_out_of_period", where, f"месяц {r['month']} вне периода документа")
    if r["qty"] is None:
        if kind != "invoice_series":      # invoice_series: quantity_missing in the rule, not a defect
            df.add("null_value", f"{where}.qty", "количество не указано")
    elif _d(r["qty"]) < 0:
        df.add("negative_quantity", f"{where}.qty", f"количество {_num_text(r['qty'])} меньше нуля")
    if kind != "invoice_series":
        return
    if r.get("price") is None:
        df.add("null_value", f"{where}.price", "цена не указана")
    elif _d(r["price"]) <= 0:
        df.add("nonpositive_price", f"{where}.price", f"цена {_num_text(r['price'])} не больше нуля")


def _series_defects(doc: JSON, df: _Defects) -> None:
    kind, s = doc["kind"], doc.get("series")
    if s is None or kind not in SERIES_KINDS:
        return
    if not s["qty_unit"]:
        df.add("unit_mismatch", "series.qty_unit", "не указана единица количества")
    if kind == "invoice_series" and not s["price_unit"]:
        df.add("unit_mismatch", "series.price_unit", "не указана единица цены")
    if kind != "invoice_series" and (s["price_unit"] is not None or any("price" in r for r in s["rows"])):
        df.add("unit_mismatch", "series.price_unit", f"у ряда {kind} цены нет")
    seen: set[tuple[str, object, object]] = set()
    for k, r in enumerate(s["rows"]):
        key = (r["month"], r.get("supplier"), r.get("row_id"))
        if key in seen:
            df.add("duplicate_row", f"series.rows[{k}]", f"строка {r['month']} повторяется")
        seen.add(key)
        _series_row_defects(doc, k, r, df)


def _notice_defects(doc: JSON, df: _Defects) -> None:
    if doc["kind"] != "price_notice":
        return
    for key in ("price_before", "price_after"):
        if _d(doc[key]) <= 0:
            df.add("nonpositive_price", key, f"цена {_num_text(doc[key])} не больше нуля")


def doc_integrity(doc: JSON, check_date: str) -> JSON:
    """Check the integrity of a whole document (C.4.1).

    Returns {"integrity": "ok"|"defective", "defects": [codes in table order], "defect_details": [{code, details_ru}],
    "sum_check": "not_applicable"|"ok"|"mismatch"|"incomplete"}.
    """
    df = _Defects()
    with localcontext(_CTX):
        _period_defects(doc, check_date, df)
        sum_check = _sum_check(doc, df)
        _field_defects(doc, df)
        _cost_in_price_defects(doc, df)
        _series_defects(doc, df)
        _notice_defects(doc, df)
    defects = [c for c in DEFECT_ORDER if c in df.found]
    return {"integrity": "defective" if defects else "ok", "defects": defects,
            "defect_details": [{"code": c, "details_ru": df.found[c]} for c in defects], "sum_check": sum_check}


# ---------------------------------------------------------------- comparison (C.4.2)

def _expected(metric: JSON) -> JSON:
    v, t, op = _d(metric["value"]), _d(metric["tolerance"]), metric["operator"]
    with localcontext(_CTX):
        if op == ">=":
            return {"operator": ">=", "value": v - t, "from": "claim.metric.value − tolerance"}
        if op == "<=":
            return {"operator": "<=", "value": v + t, "from": "claim.metric.value + tolerance"}
        return {"operator": "in", "value": [v - t, v + t], "from": "claim.metric.value ± tolerance"}


def _passes(x: Decimal, exp: JSON) -> bool:
    if exp["operator"] == ">=":
        return bool(x >= exp["value"])
    if exp["operator"] == "<=":
        return bool(x <= exp["value"])
    lo, hi = exp["value"]
    return bool(lo <= x <= hi)


def _expected_text(exp: JSON) -> str:
    if exp["operator"] == ">=":
        return f"не меньше {_pct(exp['value'])}"
    if exp["operator"] == "<=":
        return f"не больше {_pct(exp['value'])}"
    return f"от {_pct(exp['value'][0])} до {_pct(exp['value'][1])}"


def _expected_text_uz(exp: JSON) -> str:
    if exp["operator"] == ">=":
        return f"kamida {_pct(exp['value'])}"
    if exp["operator"] == "<=":
        return f"koʻpi bilan {_pct(exp['value'])}"
    return f"{_pct(exp['value'][0])} dan {_pct(exp['value'][1])} gacha"


def _out_expected(exp: JSON) -> JSON:
    v = exp["value"]
    return {**exp, "value": [_out(v[0]), _out(v[1])] if isinstance(v, list) else _out(v)}


class _DocNotes:
    """Per-document use for the ``documents`` block: used, or the reason code why not."""

    def __init__(self) -> None:
        self.notes: dict[str, tuple[bool, str | None]] = {}

    def note(self, doc_id: str, *, used: bool, reason: str | None = None) -> None:
        current = self.notes.get(doc_id)
        if current is None or (used and not current[0]):
            self.notes[doc_id] = (used, None if used else reason)


# ---------------------------------------------------------------- checks

@dataclass(frozen=True)
class _Ctx:
    """One required_evidence entry of one claim, with what every rule needs."""

    case: JSON
    claim: JSON
    index: int
    req: JSON
    exp: JSON
    integrity: dict[str, JSON]
    notes: _DocNotes


@dataclass(frozen=True)
class _Outcome:
    """A decided comparison (passed is True or False)."""

    passed: bool
    inputs: list[JSON]
    computed: JSON | None
    reason_ru: str
    reason_uz: str


def _geo_text(g: JSON) -> str:
    return f"{GEO_LEVEL_RU[g['level']]}: {g['name']}"


def _same_geo(a: JSON, b: JSON) -> bool:
    return bool(a["level"] == b["level"] and a["name"] == b["name"])


def _origin(src: JSON) -> JSON:
    """Copy the value origin from the case unchanged (Director's extension)."""
    return {k: _json_copy(src[k]) for k in ORIGIN_KEYS if k in src}


def _doc_ref(doc: JSON) -> JSON:
    return {"doc_id": doc["doc_id"], "date": doc["date"], "issuer": dict(doc["issuer"])}


def _field_input(doc: JSON, name: str) -> JSON:
    f = doc["fields"][name]
    return {"doc_id": doc["doc_id"], "field": name, "value": f["value"], "unit": f["unit"], "date": doc["date"],
            **_origin(f)}


def _decided(ctx: _Ctx, doc: JSON | None, out: _Outcome) -> JSON:
    return {"requirement_index": ctx.index, "rule": ctx.req["rule"], "doc": _doc_ref(doc) if doc else None,
            "inputs": out.inputs, "computed": out.computed, "expected": ctx.exp, "passed": out.passed,
            "null_reason": None, "reason_code": WITHIN_CLAIM if out.passed else OUTSIDE_CLAIM,
            "reason_ru": out.reason_ru, "reason_uz": out.reason_uz}


def _null(ctx: _Ctx, doc: JSON | None, reason: str, text_ru: str, inputs: list[JSON] | None = None) -> JSON:
    return {"requirement_index": ctx.index, "rule": ctx.req["rule"], "doc": _doc_ref(doc) if doc else None,
            "inputs": inputs or [], "computed": None, "expected": ctx.exp, "passed": None, "null_reason": reason,
            "reason_code": reason, "reason_ru": text_ru, "reason_uz": NULL_REASON_UZ[reason]}


def _verdict_text(ctx: _Ctx, *, ok: bool) -> str:
    where = "в пределах" if ok else "вне пределов"
    tolerance = _pp(ctx.claim["metric"]["tolerance"])
    return f"{where} заявленного ({_expected_text(ctx.exp)}, допуск {tolerance})"


def _value_match(ctx: _Ctx, doc: JSON) -> JSON:
    """Compare one document field with the claim (C.4.2)."""
    name = ctx.req["inputs"][0]
    f = doc["fields"][name]
    x = _d(f["value"])
    ok = _passes(x, ctx.exp)
    return _decided(ctx, doc, _Outcome(
        passed=ok, inputs=[_field_input(doc, name)],
        computed={"value": _out(x), "unit": f["unit"], "formula": f"{name} = {_num_text(x)}"},
        reason_ru=f"{name} по документу {doc['doc_id']}: {_pct(x)}, {_verdict_text(ctx, ok=ok)}",
        reason_uz=f"{doc['doc_id']} hujjati boʻyicha {name}: {_pct(x)}; tasdiq: {_expected_text_uz(ctx.exp)}"))


def _pass_through_items(inputs: list[str]) -> list[str]:
    items: list[str] = []
    for name in inputs:
        item = name.split(".", 1)[1]
        if item not in items:
            items.append(item)
    return items


def _pass_through_bound(ctx: _Ctx, doc: JSON) -> JSON:
    """Bound the items' contribution: B = s_cost x sum(share_i x change_i) (C.4.3 with RD-4, C.11.1)."""
    if ctx.claim["scope"] == "partial":
        return _null(ctx, doc, "scope_partial_not_checked",
                     "утверждение о частичном объяснении этим правилом не проверяется")
    if doc.get("share_basis") != "unit_cost_at_period_start":
        return _null(ctx, doc, "share_basis_not_unit_cost",
                     f"доли статей в документе {doc['doc_id']} указаны не от себестоимости единицы на начало периода")
    fields = doc["fields"]
    items = _pass_through_items(ctx.req["inputs"])
    inputs = [_field_input(doc, f"cost_share.{x}") for x in items]
    inputs += [_field_input(doc, f"cost_change.{x}") for x in items]
    inputs += [_field_input(doc, COST_FIELD), _field_input(doc, PRICE_FIELD)]
    cost, price = _d(fields[COST_FIELD]["value"]), _d(fields[PRICE_FIELD]["value"])
    if cost == price:
        # C.11.1 item 4: a default share of 1.0 is forbidden; such a document is not a source of s_cost.
        return _null(ctx, doc, "cost_share_in_price_missing",
                     f"в документе {doc['doc_id']} себестоимость единицы равна цене (доля 1,0): значение по умолчанию "
                     "не подставляется, нужна калькуляция себестоимости и цены единицы", inputs)
    terms = [(_d(fields[f"cost_share.{x}"]["value"]), _d(fields[f"cost_change.{x}"]["value"])) for x in items]
    raw = sum((s * c for s, c in terms), _ZERO)
    bound = cost * raw / price
    ok = _passes(bound, ctx.exp)
    formula = (f"{_num_text(cost)} / {_num_text(price)} × ("
               + " + ".join(f"{_num_text(s)} × {_num_text(c)}" for s, c in terms) + ")")
    return _decided(ctx, doc, _Outcome(
        passed=ok, inputs=inputs,
        computed={"value": _out(bound), "unit": "ratio", "formula": formula,
                  "cost_share_in_price": _out(cost / price), "cost_share_in_price_doc": doc["doc_id"],
                  "items_contribution": _out(raw)},
        reason_ru=f"вклад статей при пропорциональном переносе {_pct(bound)} (доля себестоимости в цене "
                  f"{_pct(cost / price)} по документу {doc['doc_id']}), {_verdict_text(ctx, ok=ok)}",
        reason_uz=f"mutanosib oʻtkazishda moddalar hissasi {_pct(bound)} ({doc['doc_id']} hujjati); "
                  f"tasdiq: {_expected_text_uz(ctx.exp)}"))


def _series_inputs(doc: JSON) -> list[JSON]:
    """Show the whole series to the specialist (C.4.4 item 5), with value origin."""
    s = doc["series"]
    out = []
    for r in s["rows"]:
        row = {"doc_id": doc["doc_id"], "month": r["month"], "qty": r["qty"], "qty_unit": s["qty_unit"]}
        if "price" in r:
            row.update(price=r["price"], price_unit=s["price_unit"])
        row.update({k: r[k] for k in ("supplier", "row_id") if k in r})
        row.update(_origin(r))
        out.append(row)
    return out


def _qty(rows: list[JSON]) -> Decimal:
    return sum((_d(r["qty"]) for r in rows), _ZERO)


SeriesResult = tuple[Decimal | None, JSON | None, str, str | None]   # (x, computed, text, null_reason)


def _weighted_change(rows0: list[JSON], rows1: list[JSON], months: tuple[str, str], price_unit: str) -> SeriesResult:
    """Compute qty_weighted_price: P(m) = sum(qty x price) / sum(qty); x = P(m1) / P(m0) - 1."""
    m0, m1 = months
    if any(r["qty"] is None for r in rows0 + rows1):
        text = f"нет количества по строкам за {m0} или {m1}; цена считается как средняя, взвешенная по количеству"
        return None, None, text, "quantity_missing"
    q0, q1 = _qty(rows0), _qty(rows1)
    if q0 == 0 or q1 == 0:
        return None, None, f"количество за {m0 if q0 == 0 else m1} равно нулю: средняя цена не определена", \
            "division_by_zero"
    p0 = sum((_d(r["qty"]) * _d(r["price"]) for r in rows0), _ZERO) / q0
    p1 = sum((_d(r["qty"]) * _d(r["price"]) for r in rows1), _ZERO) / q1
    x = p1 / p0 - _ONE

    def part(rows: list[JSON], q: Decimal) -> str:
        return "((" + " + ".join(f"{_num_text(r['qty'])}×{_num_text(r['price'])}" for r in rows) + f")/{_num_text(q)})"

    computed = {"value": _out(x), "unit": "ratio", "formula": f"{part(rows1, q1)} / {part(rows0, q0)} − 1",
                "aggregation": "qty_weighted_price", "price_unit": price_unit,
                "from": {"month": m0, "qty_weighted_price": _out(p0), "qty": _out(q0)},
                "to": {"month": m1, "qty_weighted_price": _out(p1), "qty": _out(q1)}}
    text = (f"средняя цена, взвешенная по количеству: {m0} — {_ru(_out(p0))}, {m1} — {_ru(_out(p1))} {price_unit}; "
            f"изменение {_pct(x)}")
    return x, computed, text, None


def _sum_change(rows0: list[JSON], rows1: list[JSON], months: tuple[str, str], qty_unit: str) -> SeriesResult:
    """Compute sum_qty: Q(m) = sum(qty); x = Q(m1) / Q(m0) - 1."""
    m0, m1 = months
    q0, q1 = _qty(rows0), _qty(rows1)
    if q0 == 0:
        return None, None, f"количество за {m0} равно нулю: изменение от нуля не определено", "division_by_zero"
    x = q1 / q0 - _ONE
    formula = ("(" + " + ".join(_num_text(r["qty"]) for r in rows1) + ") / ("
               + " + ".join(_num_text(r["qty"]) for r in rows0) + ") − 1")
    computed = {"value": _out(x), "unit": "ratio", "formula": formula, "aggregation": "sum_qty", "qty_unit": qty_unit,
                "from": {"month": m0, "qty": _out(q0)}, "to": {"month": m1, "qty": _out(q1)}}
    text = f"количество за месяц: {m0} — {_ru(q0)}, {m1} — {_ru(q1)} {qty_unit}; изменение {_pct(x)}"
    return x, computed, text, None


def _series_change(ctx: _Ctx, doc: JSON) -> JSON:
    """Compare a change over a series (C.4.4 with RD-2); price is quantity-weighted, never an unweighted mean."""
    s = doc["series"]
    months = (ctx.claim["metric"]["period"]["from"], ctx.claim["metric"]["period"]["to"])
    inputs = _series_inputs(doc)
    rows0 = [r for r in s["rows"] if r["month"] == months[0]]
    rows1 = [r for r in s["rows"] if r["month"] == months[1]]
    absent = [m for m, rows in zip(months, (rows0, rows1), strict=True) if not rows]
    if absent:
        return _null(ctx, doc, "series_point_missing",
                     f"в ряду документа {doc['doc_id']} нет строк за {', '.join(absent)}", inputs)
    if ctx.req["aggregation"] == "qty_weighted_price":
        x, computed, text, null_reason = _weighted_change(rows0, rows1, months, s["price_unit"])
    else:
        x, computed, text, null_reason = _sum_change(rows0, rows1, months, s["qty_unit"])
    if x is None or computed is None:
        return _null(ctx, doc, null_reason or "division_by_zero", f"в ряду документа {doc['doc_id']}: {text}", inputs)
    ok = _passes(x, ctx.exp)
    return _decided(ctx, doc, _Outcome(
        passed=ok, inputs=inputs, computed=computed,
        reason_ru=f"{text} по документу {doc['doc_id']}, {_verdict_text(ctx, ok=ok)}",
        reason_uz=f"{doc['doc_id']} hujjati qatori boʻyicha oʻzgarish {_pct(x)}; tasdiq: {_expected_text_uz(ctx.exp)}"))


RuleFn = Callable[[_Ctx, JSON], JSON]
RULES: dict[str, RuleFn] = {"value_match": _value_match, "pass_through_bound": _pass_through_bound,
                            "series_change": _series_change}

# C.4.5 item 3 (RD-1): F5 verdict -> (passed, null_reason).
F5_MAP: dict[str, tuple[bool | None, str | None]] = {
    "supported_within_limits": (True, None),
    "refuted": (False, None),
    "non_identifiable": (None, "f5_non_identifiable"),
    "depends_on_reading": (None, "f5_depends_on_reading"),
}


def _engine_number(x: object) -> Decimal:
    """Convert a number from an F5 answer to Decimal via its text form (no arithmetic outside Decimal)."""
    return x if isinstance(x, Decimal) else Decimal(repr(x))


def _f5_form(claim: JSON) -> JSON | None:
    """Map a claim to an F5 form (C.4.5 item 2); None if the condition cannot be expressed in F5."""
    m = claim["metric"]
    op, v, t = m["operator"], _d(m["value"]), _d(m["tolerance"])
    if op == ">=" and v >= 0:
        direction, qualifier = "up", "at_least"
    elif op == "<=" and v <= 0:
        direction, qualifier = "down", "at_least"
    elif op == "=":
        direction, qualifier = ("up" if v > 0 else "down" if v < 0 else "same"), "about"
    else:
        return None
    return {"product": m["product"], "period_a": m["period"]["to"], "period_b": m["period"]["from"],
            "direction": direction, "qualifier": qualifier, "unit": "percent",
            "magnitude": _num_text(abs(v) * _HUNDRED), "tolerance": _num_text(t * _HUNDRED)}


def _json_copy(obj: object) -> object:
    """Copy an F5 answer as JSON without changing its content: non-Decimal reals become Decimal via their text."""
    if obj is None or isinstance(obj, (bool, str, int, Decimal)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _json_copy(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_copy(v) for v in obj]
    if isinstance(obj, numbers.Real):
        d = Decimal(repr(obj))
        return d if d.is_finite() else repr(obj)
    return str(obj)


def _call_f5(form: JSON) -> JSON:
    claims_live = importlib.import_module("mc_mvp.claims_live")    # lazy: F5 reads the data snapshot
    try:
        res = claims_live.check(form)
    except Exception as exc:  # noqa: BLE001 - an F5 failure never becomes a verdict
        return {"status": "error", "refusal_reason": f"{type(exc).__name__}: {exc}"}
    return res if isinstance(res, dict) else {"status": "error", "refusal_reason": "F5 answer is not an object"}


def _f5_outcome(res: JSON) -> tuple[bool | None, str]:
    verdict = res.get("verdict") or {}
    if res.get("status") == "checked":
        passed, reason = F5_MAP.get(str(verdict.get("status")), (None, "f5_non_identifiable"))
        return passed, reason or ""
    if res.get("status") == "refused":
        return None, "f5_refused"
    return None, "f5_error"


def _f5_decided(ctx: _Ctx, res: JSON, *, passed: bool) -> JSON:
    verdict = res.get("verdict") or {}
    rec = res.get("recomputed") or {}
    computed, shown = None, ""
    if rec.get("value") is not None and rec.get("unit") in ("процент", "percent", "%"):
        x = _engine_number(rec["value"]) / _HUNDRED
        computed = {"value": _out(x), "unit": "ratio", "formula": f"F5 {verdict.get('id')}: {rec['value']} % / 100"}
        shown = f"изменение средней цены по рынку {_pct(x)}, "
    where = "в пределах" if passed else "вне пределов"
    return _decided(ctx, None, _Outcome(
        passed=passed, inputs=[], computed=computed,
        reason_ru=f"{shown}{where} заявленного ({_expected_text(ctx.exp)}); ответ F5: {verdict.get('label_ru')}",
        reason_uz=f"F5 javobi: {verdict.get('label_uz') or verdict.get('status')}"))


def _market_context(ctx: _Ctx) -> JSON:
    """Check a market claim through F5 (C.4.5 with RD-5): market_price_change with matching geography only."""
    claim, mc = ctx.claim, ctx.case.get("market_context")
    if claim["type"] != "market_price_change" or not mc:
        return _null(ctx, None, "aggregate_series_not_disclosing", "агрегированный ряд не раскрывает этот показатель")
    if not _same_geo(claim["geography"], mc["geography"]):
        return _null(ctx, None, "geography_mismatch",
                     f"агрегированный ряд ({_geo_text(mc['geography'])}) не раскрывает показатель для "
                     f"утверждения ({_geo_text(claim['geography'])})")
    form = _f5_form(claim)
    if form is None:
        return _null(ctx, None, "f5_inexpressible", "условие утверждения не выражается в форме F5")
    res = _call_f5(form)
    verdict = res.get("verdict") or {}
    passed, reason = _f5_outcome(res)
    if passed is None:
        detail = "".join(f": {x}" for x in (verdict.get("label_ru"), res.get("refusal_reason")) if x)
        ch = _null(ctx, None, reason, f"сверка с рынком (F5) не дала определённого результата{detail}")
    else:
        ch = _f5_decided(ctx, res, passed=passed)
    ch["f5"] = _json_copy(res)          # C.4.5 item 3: the original F5 answer, unchanged
    ch["f5_form"] = form
    ch["f5_summary"] = {"status": res.get("status"), "verdict_status": verdict.get("status"),
                        "verdict_id": verdict.get("id"), "verdict_label_ru": verdict.get("label_ru"),
                        "refusal_reason": res.get("refusal_reason")}
    return ch


# ---------------------------------------------------------------- document selection (C.4.0)

def _has_inputs(doc: JSON, req: JSON) -> bool:
    if req["rule"] == "series_change":
        return doc.get("series") is not None
    fields = doc.get("fields") or {}
    return all(name in fields for name in req.get("inputs", []))


def _period_ok(doc: JSON, claim: JSON, rule: str) -> bool:
    dp, cp = doc.get("period"), claim["metric"]["period"]
    if dp is None:
        return False
    if rule == "series_change":
        return bool(dp["from"] <= cp["from"] and dp["to"] >= cp["to"])
    return bool(dp["from"] == cp["from"] and dp["to"] == cp["to"])


def _kinds(ctx: _Ctx) -> str:
    return ", ".join(ctx.req["doc_kinds"]) or "—"


def _candidates(ctx: _Ctx) -> list[JSON] | JSON:
    """Step 1 (v0.2.2): the linked documents D, or one undecided check.

    Only explicit links count (doc_refs / doc_id); documents are never selected by kind.
    """
    claim = ctx.claim
    ids = _linked_ids(ctx.req)
    if not ids and not any(_linked_ids(r) for r in claim["required_evidence"]):   # claim level (Director 02.12)
        return _null(ctx, None, "no_linked_document",
                     "у утверждения нет ссылки на документ: связь с документами не подбирается автоматически")
    if not ids:   # the claim links documents, this requirement does not: no document of the needed kind
        return _null(ctx, None, "no_document",
                     f"у утверждения нет связанного документа вида {_kinds(ctx)} для этого требования")
    by_id = {d["doc_id"]: d for d in ctx.case["documents"]}
    linked = [by_id[i] for i in sorted(ids) if i in by_id]     # an absent id is refused at load (L12)
    kinds = ctx.req["doc_kinds"]
    for d in linked:
        if d["kind"] not in kinds:
            ctx.notes.note(d["doc_id"], used=False, reason="no_document")
    linked = [d for d in linked if d["kind"] in kinds]
    if not linked:
        return _null(ctx, None, "no_document",
                     f"среди связанных документов ({', '.join(sorted(ids))}) нет документа вида {_kinds(ctx)}")
    own = [d for d in linked if d["company_id"] == claim["company_id"]]
    for d in linked:
        if d not in own:
            ctx.notes.note(d["doc_id"], used=False, reason="wrong_company")
    if not own:
        d = linked[0]
        return _null(ctx, d, "wrong_company",
                     f"документ {d['doc_id']} относится к компании {d['company_id']}, утверждение — к компании "
                     f"{claim['company_id']}")
    return own


def _keep(ctx: _Ctx, docs: list[JSON], kept: list[JSON], reason: str) -> list[JSON]:
    for d in docs:
        if d not in kept:
            ctx.notes.note(d["doc_id"], used=False, reason=reason)
    return kept


def _with_inputs(ctx: _Ctx, docs: list[JSON]) -> list[JSON] | JSON:
    """Step 2: documents with the needed fields (and s_cost for pass_through_bound, C.11.1 item 3)."""
    rule = ctx.req["rule"]
    kept = _keep(ctx, docs, [d for d in docs if _has_inputs(d, ctx.req)], "missing_field")
    if not kept:
        what = "ряд" if rule == "series_change" else ", ".join(ctx.req.get("inputs", []))
        return _null(ctx, None, "missing_field", f"в документах вида {_kinds(ctx)} нет показателя: {what}")
    if rule == "pass_through_bound":
        priced = [d for d in kept if COST_FIELD in d["fields"] and PRICE_FIELD in d["fields"]]
        kept = _keep(ctx, kept, priced, "cost_share_in_price_missing")
        if not kept:
            return _null(ctx, None, "cost_share_in_price_missing",
                         "нужна калькуляция: себестоимость единицы и цена единицы из документа")
    return kept


def _in_claim_period(ctx: _Ctx, docs: list[JSON]) -> list[JSON] | JSON:
    """Step 3: documents whose period matches (or, for series, covers) the claim period."""
    rule = ctx.req["rule"]
    kept = _keep(ctx, docs, [d for d in docs if _period_ok(d, ctx.claim, rule)], "period_mismatch")
    if kept:
        return kept
    per = ctx.claim["metric"]["period"]
    shown = "; ".join(f"{d['doc_id']}: {d['period']['from']}…{d['period']['to']}" if d.get("period")
                      else f"{d['doc_id']}: без периода" for d in docs)
    verb = "не покрывает период" if rule == "series_change" else "не совпадает с периодом"
    return _null(ctx, None, "period_mismatch",
                 f"период документа ({shown}) {verb} утверждения {per['from']}…{per['to']}")


def _document_check(ctx: _Ctx, d: JSON) -> JSON:
    """Step 4: one check per document."""
    claim = ctx.claim
    reason, text = None, ""
    if not _same_geo(d["geography"], claim["geography"]):           # C.11.2 item 5
        reason = "geography_mismatch"
        text = f"документ относится к ({_geo_text(d['geography'])}), утверждение — к ({_geo_text(claim['geography'])})"
    elif ctx.integrity[d["doc_id"]]["integrity"] != "ok":   # units differing inside a document too (C.4.1)
        reason = "document_defective"
        defects = ", ".join(ctx.integrity[d["doc_id"]]["defects"])
        text = f"документ {d['doc_id']} не прошёл проверку целостности: {defects}"
    elif d["kind"] == "supply_contract" and claim["type"] == "supply_volume":    # C.12.2 item 2
        reason, text = "contract_terms_only", "договор подтверждает условия, а не факт поставки"
    if reason is not None:
        ctx.notes.note(d["doc_id"], used=False, reason=reason)
        return _null(ctx, d, reason, text)
    ch = RULES[ctx.req["rule"]](ctx, d)
    ctx.notes.note(d["doc_id"], used=ch["passed"] is not None, reason=ch["null_reason"])
    return ch


def _run_requirement(ctx: _Ctx) -> list[JSON]:
    """Select documents and run the checks for one required_evidence entry (C.4.0)."""
    if ctx.req["rule"] == "market_context":
        return [_market_context(ctx)]
    docs = _candidates(ctx)
    for step in (_with_inputs, _in_claim_period):
        if isinstance(docs, dict):
            return [docs]
        docs = step(ctx, docs)
    if isinstance(docs, dict):
        return [docs]
    return [_document_check(ctx, d) for d in docs]


# ---------------------------------------------------------------- status (C.5 with C.12.1)

def _group(checks: list[JSON]) -> dict[int, list[JSON]]:
    per_req: dict[int, list[JSON]] = {}
    for ch in checks:
        per_req.setdefault(ch["requirement_index"], []).append(ch)
    return per_req


def _status(claim: JSON, checks: list[JSON], docs: dict[str, JSON], statement: JSON) -> tuple[str, list[str]]:
    """-> (status, status_reasons)."""
    if any(ch["passed"] is False for ch in checks):
        return "contradicted", []                       # step 1: not subject to the filters
    n = len(claim["required_evidence"])
    per_req = _group(checks)
    ok = [i for i in sorted(per_req) if all(ch["passed"] is True for ch in per_req[i])]
    nodoc = [i for i in sorted(per_req) if len(per_req[i]) == 1 and per_req[i][0]["null_reason"] == "no_document"]
    if len(ok) == n:
        cand = "supported"
    elif n >= 2 and ok and len(ok) + len(nodoc) == n:   # noqa: PLR2004 - contract: at least two entries
        cand = "partially_supported"
    else:
        return "insufficient_data", []
    true_docs = [docs[ch["doc"]["doc_id"]] for i in ok for ch in per_req[i] if ch["doc"] is not None]
    if claim["type"] in SOURCE_FILTERED:
        foreign = [d for d in true_docs if d["issuer"]["type"] != "self"]
        if not foreign:
            return "insufficient_data", ["issuer_self_only"]         # RD-3 source filter
        if all(d["date"] > statement["date"] for d in foreign):      # C.12.1 item 3
            return "partially_supported", ["independent_confirmation_after_statement"]
    for i in ok:                                                     # C.5 date filter
        ds = [docs[ch["doc"]["doc_id"]] for ch in per_req[i] if ch["doc"] is not None]
        if ds and all(d["date"] > statement["date"] for d in ds):
            return "insufficient_data", ["only_post_statement_documents"]
    return cand, []


# ---------------------------------------------------------------- missing information (C.6.2)

def _missing_text(claim: JSON, req: JSON, reason: str) -> tuple[str, str] | None:
    per, m = claim["metric"]["period"], claim["metric"]
    period = f"{per['from']}…{per['to']}"
    kinds = ", ".join(req["doc_kinds"]) or "—"
    inputs = ", ".join(req.get("inputs", [])) or ("ряд" if req["rule"] == "series_change" else "—")
    data_for = f"данные по показателю {m['name']} ({_geo_text(claim['geography'])})"
    table = {
        "no_document": (f"документ вида {kinds} с показателем {inputs} за {period}",
                        "без него эту часть утверждения нечем сверить"),
        "missing_field": (f"документ вида {kinds} с показателем {inputs} за {period}",
                          "без него эту часть утверждения нечем сверить"),
        "period_mismatch": (f"тот же показатель за период утверждения {period}",
                            "показатель за другой период — другое число"),
        "wrong_company": (f"документ компании {claim['company_id']}",
                          "документ другой компании не относится к этому утверждению"),
        "share_basis_not_unit_cost": ("доли статей от себестоимости единицы на начало периода",
                                      "при другой базе долей расчёт вклада неверен"),
        "scope_partial_not_checked": ("—", "утверждение о частичном объяснении этим правилом не проверяется"),
        "series_point_missing": (f"строки ряда за {per['from']} и {per['to']}",
                                 "изменение считается по названным месяцам"),
        "quantity_missing": (f"количество по каждой строке за {per['from']} и {per['to']}",
                             "цена считается как средняя, взвешенная по количеству"),
        "division_by_zero": (f"ненулевое количество за {per['from']}", "изменение от нуля не определено"),
        "aggregate_series_not_disclosing": (data_for, "агрегированный ряд не раскрывает этот показатель"),
        "cost_share_in_price_missing": (f"калькуляция: себестоимость единицы и цена единицы за {per['from']}",
                                        ("без доли себестоимости в цене вклад статей в цену не определён; "
                                         "доля 1,0 по умолчанию не подставляется")),
        "geography_mismatch": (data_for, "документ или ряд относится к другой географии"),
        "contract_terms_only": (f"накладные или акт поставки за {period}",
                                "договор подтверждает условия, а не факт поставки"),
        "no_linked_document": (f"ссылка утверждения на документ вида {kinds} за {period}",
                               "связь утверждения с документами задаётся явно и не подбирается"),
        "unit_mismatch": (f"документ вида {kinds} с согласованными единицами",
                          "числа в разных единицах сравнивать нельзя"),
    }
    if reason.startswith("f5_"):
        return (f"рыночные данные за {per['from']} и {per['to']} по товару {m.get('product', '—')}",
                "сверка с рынком не дала определённого результата")
    return table.get(reason)


STATUS_REASON_MISSING = {
    "issuer_self_only": ("документ контрагента или независимый документ", "нужен документ контрагента или независимый"),
    # The C.5 text contains a stem forbidden by C.8.3 for insufficient_data; same meaning, allowed words.
    "only_post_statement_documents": ("документ, выпущенный не позже даты заявления",
                                      "документ, выпущенный после заявления, сам по себе заявление не подкрепляет"),
    "independent_confirmation_after_statement": (
        "документ контрагента или независимый документ, выпущенный не позже даты заявления",
        "подтверждение выпущено после заявления"),
}


class _Missing:
    def __init__(self) -> None:
        self.items: list[JSON] = []
        self._seen: set[tuple[str, str, str]] = set()

    def add(self, code: str, what: str, why: str) -> None:
        key = (code, what, why)
        if key not in self._seen:
            self._seen.add(key)
            self.items.append({"reason_code": code, "what_ru": what, "why_ru": why})


def _collect_missing(claim: JSON, checks: list[JSON], integrity: dict[str, JSON], status: str,
                     reasons: list[str]) -> list[JSON]:
    missing = _Missing()
    for ch in checks:
        reason = ch["null_reason"]
        if reason is None:
            continue
        if reason == "document_defective":
            doc_id = ch["doc"]["doc_id"]
            missing.add(reason, f"исправленный или полный документ {doc_id}",
                        f"документ не прошёл проверку целостности: {', '.join(integrity[doc_id]['defects'])}")
            continue
        text = _missing_text(claim, claim["required_evidence"][ch["requirement_index"]], reason)
        if text:
            missing.add(reason, *text)
    if any(r["rule"] == "pass_through_bound" for r in claim["required_evidence"]):
        missing.add(OTHER_COST_STRUCTURE, "структура остальных затрат за тот же период",
                    "без неё нельзя оценить, объясняют ли рост другие статьи")
    for r in reasons:
        missing.add(r, *STATUS_REASON_MISSING[r])
    if status in ("partially_supported", "insufficient_data") and not missing.items:
        missing.add(NO_DECISIVE_CHECK, "документы, по которым утверждение можно сверить",
                    "проверки не дали определённого результата")
    return missing.items


# ---------------------------------------------------------------- result per claim (C.6)

def _provenance_block(loaded: JSON, params: JSON) -> JSON:
    case, rel = loaded["case"], loaded.get("case_path")
    if rel:
        provenance = importlib.import_module("mc_mvp.provenance")
        prov: JSON = provenance.provenance({"case": rel}, params)
    else:
        prov = {"mvp_version": VERSION, "core_tag": CORE_TAG,
                "inputs": {"case": {"path": None, "sha256": loaded.get("file_sha256")}}, "params": params}
    prov.update({"ev_version": EV_VERSION, "rules_version": RULES_VERSION, "case_sha256": loaded["case_sha256"],
                 "docs_sha256": {d["doc_id"]: sha256_canonical(d) for d in case["documents"]}})
    return prov


def _note(code: str, **fmt: str) -> JSON:
    ru, uz = NOTES[code]
    return {"code": code, "text_ru": ru.format(**fmt), "text_uz": uz.format(**fmt)}


def _collect_notes(checks: list[JSON], documents: list[JSON], docs: dict[str, JSON], status: str,
                   reasons: list[str]) -> list[JSON]:
    notes = [_note("issued_after_statement", doc_id=e["doc_id"], date=docs[e["doc_id"]]["date"])
             for e in documents if e["issued_after_statement"]]
    decided = [docs[ch["doc"]["doc_id"]] for ch in checks if ch["passed"] is not None and ch["doc"]]
    if decided and all(d["issuer"]["type"] == "self" for d in decided):
        if status == "supported":
            notes.append(_note("self_documents_only_supported"))
        elif status == "contradicted":
            notes.append(_note("self_documents_only_contradicted"))
    if "independent_confirmation_after_statement" in reasons:
        notes.append(_note("independent_confirmation_after_statement"))
    return notes


def _scope_codes(claim: JSON) -> list[str]:
    rules = {r["rule"] for r in claim["required_evidence"]}
    codes = ["base"]
    codes += [r for r in ("pass_through_bound", "market_context") if r in rules]
    if claim["type"] in ("supply_volume", "demand_change"):
        codes.append("number_not_causality")
    return codes


def _documents_block(notes: _DocNotes, docs: dict[str, JSON], integrity: dict[str, JSON],
                     statement: JSON) -> list[JSON]:
    out: list[JSON] = []
    for doc_id in sorted(notes.notes):
        d, integ = docs[doc_id], integrity[doc_id]
        used, why = notes.notes[doc_id]
        validity: JSON = {k: d[k] for k in ("valid_from", "valid_to", "doc_sha256") if k in d}
        out.append({"doc_id": doc_id, "kind": d["kind"], "integrity": integ["integrity"],
                    "defects": list(integ["defects"]), "defect_details": integ["defect_details"],
                    "sum_check": integ["sum_check"], "used": used, "not_used_reason": None if used else why,
                    "issuer": dict(d["issuer"]), "geography": dict(d["geography"]),
                    "issued_after_statement": d["date"] > statement["date"],
                    **validity})
    return out


def _contradictions(claim: JSON, checks: list[JSON]) -> list[JSON]:
    return [{"requirement_index": ch["requirement_index"], "claim_field": "metric.value",
             "stated": _out(claim["metric"]["value"]),
             "computed": ch["computed"]["value"] if ch["computed"] else None,
             "docs": [ch["doc"]["doc_id"]] if ch["doc"] else [],
             "source": "market_f5" if ch["rule"] == "market_context" else "document"}
            for ch in checks if ch["passed"] is False]


def _inconsistent(checks: list[JSON]) -> list[JSON]:
    out = []
    for i, group in sorted(_group(checks).items()):
        t = [ch["doc"]["doc_id"] for ch in group if ch["passed"] is True and ch["doc"]]
        f = [ch["doc"]["doc_id"] for ch in group if ch["passed"] is False and ch["doc"]]
        if t and f:
            out.append({"requirement_index": i, "docs_true": t, "docs_false": f})
    return out


def _claim_result(loaded: JSON, claim: JSON) -> JSON:
    case = loaded["case"]
    docs = {d["doc_id"]: d for d in case["documents"]}
    statement = next(s for s in case["statements"] if s["statement_id"] == claim["statement_id"])
    integrity = {d["doc_id"]: doc_integrity(d, case["check_date"]) for d in case["documents"]}
    doc_notes = _DocNotes()
    checks: list[JSON] = []
    for i, req in enumerate(claim["required_evidence"]):
        ctx = _Ctx(case=case, claim=claim, index=i, req=req, exp=_expected(claim["metric"]), integrity=integrity,
                   notes=doc_notes)
        checks.extend(_run_requirement(ctx))
    status, reasons = _status(claim, checks, docs, statement)
    documents = _documents_block(doc_notes, docs, integrity, statement)
    notes = _collect_notes(checks, documents, docs, status, reasons)
    scope = [{"code": c, "text_ru": SCOPE_NOTES[c][0], "text_uz": SCOPE_NOTES[c][1]} for c in _scope_codes(claim)]
    market = claim["type"] == "market_price_change" and status in STATUS_LABELS_MARKET
    label_ru, label_uz = (STATUS_LABELS_MARKET if market else STATUS_LABELS)[status]
    m = claim["metric"]
    return {
        "claim_id": claim["claim_id"], "company_id": claim["company_id"], "statement_id": claim["statement_id"],
        "type": claim["type"], "geography": dict(claim["geography"]),
        "metric": {"name": m["name"], "unit": "ratio", "period": dict(m["period"]), "operator": m["operator"],
                   "value": _out(m["value"]), "tolerance": _out(m["tolerance"]), **_origin(m)},
        "status": status, "status_label_ru": label_ru, "status_label_uz": label_uz, "status_reasons": reasons,
        "checks": [{**ch, "expected": _out_expected(ch["expected"])} for ch in checks],
        "documents": documents,
        "contradictions": _contradictions(claim, checks), "inconsistent_documents": _inconsistent(checks),
        "missing": _collect_missing(claim, checks, integrity, status, reasons),
        "notes": notes, "notes_ru": [n["text_ru"] for n in notes], "notes_uz": [n["text_uz"] for n in notes],
        "scope_notes": scope, "scope_note_ru": " ".join(s["text_ru"] for s in scope),
        "scope_note_uz": " ".join(s["text_uz"] for s in scope), "uz_note": UZ_NOTE,
        "synthetic": case["synthetic"],
        "provenance": _provenance_block(loaded, {"claim_id": claim["claim_id"]}),
    }


def _internal_error(exc: Exception, **extra: str) -> JSON:
    return {"status": "error", **extra, "refusal_code": "internal",
            "refusal_reason": f"внутренняя ошибка EV: {type(exc).__name__}: {exc}", "errors": []}


def check_claim(case: object, claim_id: str) -> JSON:
    """Check one claim (C.6); never raises.

    ``case`` is a load_case result, a path, or a case object. Bad input gives {"status": "refused", ...}.
    """
    loaded = _as_loaded(case)
    if loaded["status"] != "loaded":
        return {**loaded, "claim_id": claim_id}
    claim = next((c for c in loaded["case"]["claims"] if c["claim_id"] == claim_id), None)
    if claim is None:
        return {"status": "refused", "claim_id": claim_id, "refusal_code": "unknown_claim",
                "refusal_reason": f"утверждения «{claim_id}» в кейсе нет", "errors": []}
    try:
        with localcontext(_CTX):
            return _claim_result(loaded, claim)
    except Exception as exc:  # noqa: BLE001 - contract: no exceptions leave the module
        return _internal_error(exc, claim_id=claim_id)


# ---------------------------------------------------------------- case summary (C.7)

def _company_status(statuses: list[str]) -> str:
    """Company roll-up (not defined in contract v0.2.1; rule COMPANY_RULE, pending the Director's confirmation)."""
    if "contradicted" in statuses:
        return "contradicted"
    if statuses and all(s == "supported" for s in statuses):
        return "supported"
    if all(s == "insufficient_data" for s in statuses):
        return "insufficient_data"
    return "partially_supported"


def _observations(case: JSON) -> list[JSON]:
    """C.7.2: price notices of at least two companies -> a table, no proximity assessment."""
    notices = sorted((d for d in case["documents"] if d["kind"] == "price_notice"),
                     key=lambda d: (str(d["company_id"]), str(d["effective_date"]), str(d["doc_id"])))
    if len({d["company_id"] for d in notices}) < 2:      # noqa: PLR2004 - contract: at least two companies
        return []
    rows = []
    for d in notices:
        before, after = _d(d["price_before"]), _d(d["price_after"])
        rows.append({"company_id": d["company_id"], "doc_id": d["doc_id"], "effective_date": d["effective_date"],
                     "change": _out(after / before - _ONE) if before > 0 else None})
    ru, uz = SCOPE_NOTES["observation"]
    return [{"kind": "price_notices", "code": "observation", "rows": rows, "text_ru": ru, "text_uz": uz}]


def _companies(case: JSON, results: list[JSON]) -> list[JSON]:
    out = []
    for comp in case["companies"]:
        own = [r for r in results if r["company_id"] == comp["company_id"]]
        if not own:
            continue
        st = _company_status([r["status"] for r in own])
        out.append({"company_id": comp["company_id"], "name_ru": comp["name_ru"], "synthetic": comp["synthetic"],
                    "status": st, "status_label_ru": STATUS_LABELS[st][0], "status_label_uz": STATUS_LABELS[st][1],
                    "claims": [{"claim_id": r["claim_id"], "status": r["status"]} for r in own]})
    return out


def _case_summary(loaded: JSON) -> JSON:
    c = loaded["case"]
    results = [_claim_result(loaded, cl) for cl in c["claims"]]
    integrity = {d["doc_id"]: doc_integrity(d, c["check_date"]) for d in c["documents"]}
    observations = _observations(c)
    missing, seen = [], set()
    for r in results:
        for m in r["missing"]:
            key = (m["reason_code"], m["what_ru"], m["why_ru"])
            if key not in seen:
                seen.add(key)
                missing.append(m)
    scope_codes = ["base"] + (["observation"] if observations else [])
    scope = [{"code": k, "text_ru": SCOPE_NOTES[k][0], "text_uz": SCOPE_NOTES[k][1]} for k in scope_codes]
    return {
        "status": "checked", "case_id": c["case_id"], "check_date": c["check_date"], "synthetic": c["synthetic"],
        "synthetic_note_ru": c.get("synthetic_note_ru"),
        "counts": {s: sum(1 for r in results if r["status"] == s) for s in STATUSES},
        "companies": _companies(c, results), "company_rule": COMPANY_RULE, "company_rule_ru": COMPANY_RULE_RU,
        "results": results,
        "defective_documents": [{"doc_id": k, "defects": v["defects"]} for k, v in sorted(integrity.items())
                                if v["defects"]],
        "missing": missing, "observations": observations,
        "scope_notes": scope, "scope_note_ru": " ".join(s["text_ru"] for s in scope),
        "scope_note_uz": " ".join(s["text_uz"] for s in scope), "uz_note": UZ_NOTE,
        "provenance": _provenance_block(loaded, {}),
    }


def check_case(case: object) -> JSON:
    """Summarize a case (C.7): all claim results, counts, company roll-up, defective documents; never raises.

    Not registered in the F7 case file or the journal. Bad input gives {"status": "refused", ...}.
    """
    loaded = _as_loaded(case)
    if loaded["status"] != "loaded":
        return loaded
    try:
        with localcontext(_CTX):
            return _case_summary(loaded)
    except Exception as exc:  # noqa: BLE001 - contract: no exceptions leave the module
        return _internal_error(exc)
