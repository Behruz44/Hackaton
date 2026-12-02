"""Company statement -> proposed claims -> specialist confirmation -> checks by the rules.

AI extracts, the rules decide, the specialist confirms:

    p = extract_claims(text, "ru", "recorded")       # claims with verbatim quotes (or the rule parser's fields)
    r = confirm_and_check(p, company="A", text=text)  # market context (claims_live) and documents (EV)

- **Extraction.** ``recorded`` (default) takes a recorded real model answer; ``live`` calls the Claude Code CLI
  (only when the operator allowed it) and falls back to the recorded answer; with no record for the text the
  rule parser ``mc_mvp.claims_text`` proposes the fields (``source = rules``). ``rules`` asks the rule parser
  directly. Every model field passes ``mc_ai.fields`` (quote verbatim in the text, number in the quote).
- **Market context.** The rules turn a confirmed claim into the F5 form of ``mc_mvp.claims_live`` (catalog product
  by the rule parser, months, direction, magnitude, unit, qualifier) and run the frozen engine on the snapshot.
  A field the rules cannot fill is listed in ``missing``; then the market check does not run.
- **Documents.** The claim takes the evidence plan of the same claim type of the chosen company from the EV demo
  case (``required_evidence``, metric name, tolerance); its value, operator and text come from the statement.
  ``mc_mvp.evidence.check_claim`` gives the status. Without a plan for that type and subject EV does not run.

mc_ai never produces a status: claims_live and EV compute them.
"""

from __future__ import annotations

import copy
import json
import threading
from collections import OrderedDict
from decimal import Decimal
from typing import Any, NoReturn

from . import fields
from . import pipeline as pl
from . import textcheck as tc
from .extractor import (
    Extractor,
    ExtractorUnavailableError,
    FallbackExtractor,
    Json,
    RecordedExtractor,
    RecordNotFoundError,
    sha256_text,
)

FORMAT = "mc_ai.statement/1"
MODES = ("recorded", "rules", "live")
LANGS = ("ru", "uz")
MAX_CHARS = 2000
JOURNAL_FUNCTION = "AIS"
OPERATOR_QUALIFIER = {"=": "about", ">=": "at_least", "<=": "at_most"}
PASS_THROUGH = "cost_pass_through"  # noqa: S105 - claim type, not a password
PERCENT_UNIT = "ratio"
ABSOLUTE_UNITS = ("UZS/kg", "UZS")
# EV plan subject: metric name of a case claim -> word stems the claim's product or text must contain (RU, UZ)
PLAN_SUBJECT = {"flour_purchase_price_change": ("мук", "un"), "flour_supply_change": ("мук", "un"),
                "retail_price_change": ("хлеб", "non")}
_CACHE_SIZE = 32
_HUNDRED = Decimal(100)
REQUIRED_MARKET = ("product", "period_a", "period_b", "direction", "magnitude", "unit")   # claims_text.REQUIRED


class StatementError(ValueError):
    """Input the function cannot work with: code and interface message (Russian)."""

    def __init__(self, code: str, message_ru: str) -> None:
        """Keep the code and the interface message."""
        super().__init__(code)
        self.code, self.message_ru = code, message_ru


def _fail(code: str, message_ru: str) -> NoReturn:
    raise StatementError(code, message_ru)


# ---------------------------------------------------------------- extraction

def _rules_claims(text: str, lang: str) -> list[Json]:
    """One claim from the rule parser: F5 fields with the source fragments as quotes."""
    from mc_mvp import claims_text  # noqa: PLC0415 - mc_ai -> mc_mvp only, loaded on use

    parsed = claims_text.parse(text, lang)
    spans = parsed.get("spans") or {}
    items = [{"path": f"market.{k}", "value": v, "unit": None, "label": None,
              "quote": (spans.get(k) or {}).get("text"), "accepted": True, "reason_code": None, "reason_ru": None,
              "note": None} for k, v in sorted((parsed.get("fields") or {}).items())]
    return [{"index": 0, "accepted": items, "rejected": [], "rules_status": parsed.get("status"),
             "rules_notes": list(parsed.get("confidence_notes") or [])}]


def _from_rules(text: str, lang: str, fallback: Json | None) -> Json:
    return {"source": "rules", "model": None, "prompt_version": None, "answer_sha256": None,
            "claims": _rules_claims(text, lang), "fallback": fallback}


_cache: OrderedDict[str, Json] = OrderedDict()
_cache_lock = threading.Lock()


def _live(text: str, extractor: Extractor | None) -> Json:
    """Live claims, made once per text in this process (page reloads reuse them)."""
    key = sha256_text(text)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return copy.deepcopy(hit)
        out = (extractor or FallbackExtractor()).extract_claims(text)
        _cache[key] = out
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
        return copy.deepcopy(out)


def _model(text: str, lang: str, mode: str, extractor: Extractor | None) -> Json:
    try:
        out = _live(text, extractor) if mode == "live" else (extractor or RecordedExtractor()).extract_claims(text)
    except RecordNotFoundError:
        # live mode reaches here only after the live call failed (FallbackExtractor tried the recorded answer)
        after = "live_unavailable" if mode == "live" else None
        return _from_rules(text, lang, {"code": "no_record", "mode": "rules", "after": after})
    except ExtractorUnavailableError as exc:
        return _from_rules(text, lang, {"code": exc.code, "mode": "rules", "after": None})
    return {"source": out["source"], "model": out.get("model"), "prompt_version": out.get("prompt_version"),
            "answer_sha256": out.get("answer_sha256"), "claims": out["claims"], "fallback": out.get("fallback")}


def _validate(text: object, lang: str, mode: str, *, live_allowed: bool) -> str:
    if mode not in MODES:
        _fail("unknown_mode", f"режим {mode!r} не из списка {', '.join(MODES)}")
    if mode == "live" and not live_allowed:
        _fail("live_off", "режим live включает оператор при запуске сервера")
    if lang not in LANGS:
        _fail("bad_lang", "язык текста: ru или uz")
    if not isinstance(text, str) or not text.strip():
        _fail("no_text", "вставьте текст заявления")
    if len(text) > MAX_CHARS:
        _fail("too_long", f"текст заявления длиннее {MAX_CHARS} знаков")
    return text


def extract_claims(text: str, lang: str, mode: str = "recorded", *, live_allowed: bool = False,
                   extractor: Extractor | None = None) -> Json:
    """Propose the claims of a statement: accepted and rejected fields per claim plus what the rules derive."""
    text = _validate(text, lang, mode, live_allowed=live_allowed)
    raw = _from_rules(text, lang, None) if mode == "rules" else _model(text, lang, mode, extractor)
    claims = [_derive({**c, "accepted": _spans(c["accepted"], text), "rejected": _spans(c["rejected"], text)}, lang)
              for c in raw["claims"]]
    markers = tc.instruction_markers(text)
    return {"format": FORMAT, "mode": mode, "lang": lang, "text_sha256": sha256_text(text), **raw,
            "claims": claims, "text_warnings": [fields.warning("instruction_like_text", "; ".join(markers[:3]))]
            if markers else []}


def _spans(items: list[Json], text: str) -> list[Json]:
    out = []
    for f in items:
        span = tc.quote_span(f.get("quote"), text)
        out.append({**f, "span": list(span) if span else None})
    return out


# ---------------------------------------------------------------- rules: market form and EV plan

def _values(claim: Json) -> Json:
    return {f["path"]: f for f in claim["accepted"]}


def _catalog_product(by_path: Json, lang: str) -> tuple[str | None, str | None]:
    """Catalog product of the claim: the rule parser on the claim text, else one similar catalog name."""
    from mc_mvp import claims_live, claims_text  # noqa: PLC0415 - mc_ai -> mc_mvp only, loaded on use

    for path in ("text_ru", "metric.product"):
        f = by_path.get(path)
        if f is not None:
            product = (claims_text.parse(str(f["value"]), lang).get("fields") or {}).get("product")
            if product:
                return product, f"product_by_rules:{path}"
    named = by_path.get("metric.product")
    if named is None:
        return None, None
    names = [c["value"] for c in claims_live.fields()["fields"][0]["values"]]
    similar = claims_live.similar_products(str(named["value"]), names)
    return (similar[0], "product_similar") if len(similar) == 1 else (None, None)


def _periods(by_path: Json, lang: str, form: Json, notes: list[str]) -> None:
    """Months: period.to is A (current), period.from is B (base); else the rule parser on the claim text."""
    from mc_mvp import claims_text  # noqa: PLC0415 - mc_ai -> mc_mvp only, loaded on use

    a, b = by_path.get("metric.period.to"), by_path.get("metric.period.from")
    if a is not None and b is not None:
        form["period_a"], form["period_b"] = a["value"], b["value"]
        return
    text = by_path.get("text_ru")
    got = (claims_text.parse(str(text["value"]), lang).get("fields") or {}) if text else {}
    if got.get("period_a") and got.get("period_b"):
        form["period_a"], form["period_b"] = got["period_a"], got["period_b"]
        notes.append("periods_by_rules")


def market_form(claim: Json, lang: str) -> Json:
    """F5 form of mc_mvp.claims_live for a claim, with the fields the rules could not fill."""
    from mc_mvp import claims_live  # noqa: PLC0415 - mc_ai -> mc_mvp only, loaded on use

    by_path, notes = _values(claim), []
    if any(p.startswith("market.") for p in by_path):          # rule parser fields: already the F5 form
        parsed = {p.removeprefix("market."): f["value"] for p, f in by_path.items() if p.startswith("market.")}
        return {"form": parsed, "missing": [k for k in REQUIRED_MARKET if k not in parsed], "notes": ["rules_parser"]}
    form: Json = {}
    product, how = _catalog_product(by_path, lang)
    if product:
        form["product"] = product
        notes.append(how or "")
    geo = by_path.get("geography")
    regions = claims_live.fields()["snapshot"]["regions"]
    geography_ok = geo is None or any(tc.normalize(str(geo["value"])).lower() in r.lower() for r in regions)
    if geo is None:
        notes.append("geography_not_named")
    _periods(by_path, lang, form, notes)
    value = by_path.get("metric.value")
    if value is not None:
        v = Decimal(str(value["value"]))
        unit = value.get("unit")
        form["direction"] = "up" if v > 0 else ("down" if v < 0 else "same")
        if unit == PERCENT_UNIT:
            form["unit"], form["magnitude"] = "percent", float(abs(v) * _HUNDRED)
        elif unit in ABSOLUTE_UNITS:
            form["unit"], form["magnitude"] = "absolute", float(abs(v))
    op, kind = by_path.get("metric.operator"), by_path.get("type")
    if kind is not None and kind["value"] == PASS_THROUGH:
        form["qualifier"] = "about"  # '>=' is the EV bound of the pass-through, not a qualifier of the price change
        notes.append("qualifier_about_for_pass_through")
    else:
        form["qualifier"] = OPERATOR_QUALIFIER.get(str(op["value"]), "about") if op else "about"
    missing = [k for k in REQUIRED_MARKET if k not in form]
    if not geography_ok:
        missing.insert(0, "geography_outside_snapshot")
    return {"form": form, "missing": missing, "notes": [n for n in notes if n]}


def _plan(case: Json, company: str | None, by_path: Json) -> tuple[Json | None, str | None]:
    """EV plan: the company's case claim of the same type whose subject matches; else the reason it is missing."""
    if company is None:
        return None, "no_company"
    kind = by_path.get("type")
    if kind is None:
        return None, "no_type"
    words = " ".join(str(by_path[p]["value"]) for p in ("text_ru", "metric.product") if p in by_path).lower()
    for c in case["claims"]:
        if c["company_id"] != company or c["type"] != kind["value"]:
            continue
        stems = PLAN_SUBJECT.get(c["metric"]["name"])
        if stems is None or any(s in words for s in stems):
            return c, None
    return None, "no_evidence_plan"


def ev_claim(case: Json, company: str | None, claim: Json, claim_id: str) -> tuple[Json | None, Json]:
    """EV claim for a confirmed statement claim, built on the company's evidence plan; and how it was built."""
    by_path = _values(claim)
    plan, reason = _plan(case, company, by_path)
    if plan is None:
        return None, {"reason": reason}
    out = copy.deepcopy(plan)
    out["claim_id"], notes = claim_id, []
    if "text_ru" in by_path:
        out["text_ru"] = str(by_path["text_ru"]["value"])
    if "metric.value" in by_path:
        out["metric"]["value"] = Decimal(str(by_path["metric.value"]["value"]))
    else:
        notes.append("value_from_plan")
    if "metric.operator" in by_path:
        out["metric"]["operator"] = str(by_path["metric.operator"]["value"])
    a, b = by_path.get("metric.period.from"), by_path.get("metric.period.to")
    if a is not None and b is not None:
        out["metric"]["period"] = {"from": a["value"], "to": b["value"]}
    else:
        notes.append("period_from_plan")
    return out, {"reason": None, "plan_claim_id": plan["claim_id"], "notes": notes}


# ---------------------------------------------------------------- confirmation and checks

def _derive(claim: Json, lang: str) -> Json:
    by_path = _values(claim)
    kind = by_path.get("type")
    return {**claim, "market": market_form(claim, lang), "type": kind["value"] if kind else None}


def _market(claim: Json) -> Json:
    from mc_mvp import claims_live  # noqa: PLC0415 - mc_ai -> mc_mvp only, loaded on use

    m = claim["market"]
    if m["missing"]:
        return {"status": "not_run", "missing": m["missing"], "verdict": None, "recomputed": None}
    r = claims_live.check(m["form"])
    verdict = r.get("verdict") or {}
    return {"status": r["status"], "missing": list(r.get("missing") or []), "refusal_reason": r.get("refusal_reason"),
            "verdict": verdict.get("status"), "label_ru": verdict.get("label_ru"),
            "recomputed": (r.get("recomputed") or {}).get("value")}


def _ev(claims: list[Json], company: str | None) -> list[Json]:
    from mc_mvp import evidence  # noqa: PLC0415 - mc_ai -> mc_mvp only, loaded on use

    case = pl.build_case([])
    built = [ev_claim(case, company, c, f"{company or 'X'}-AI{c['index'] + 1}") for c in claims]
    case["claims"] += [b for b, _ in built if b is not None]
    loaded = evidence.load_case_data(case) if any(b for b, _ in built) else None
    refused = isinstance(loaded, dict) and loaded.get("status") == "refused"
    out = []
    for b, how in built:
        if b is None or refused:
            out.append({"status": "not_run", "reason": how.get("reason") or "case_refused", "claim_id": None})
            continue
        r = evidence.check_claim(loaded, b["claim_id"])
        out.append({"status": r.get("status"), "claim_id": b["claim_id"], "plan_claim_id": how["plan_claim_id"],
                    "notes": how["notes"], "status_reasons": list(r.get("status_reasons") or []),
                    "missing": [m.get("reason_code") for m in r.get("missing") or []]})
    return out


def confirm_and_check(proposal: Json, rejected: list[int] | None = None, *, company: str | None) -> Json:
    """Check the claims the specialist kept (all but `rejected`): market context and documents."""
    kept = [c for c in proposal["claims"] if c["index"] not in set(rejected or [])]
    ev = _ev(kept, company)
    results = [{"index": c["index"], "market": _market(c), "ev": e} for c, e in zip(kept, ev, strict=True)]
    return {"format": FORMAT, "company": company, "kept": [c["index"] for c in kept],
            "rejected_by_specialist": sorted(set(rejected or [])), "results": results}


def journal_params(proposal: Json, *, live_allowed: bool, checked: Json | None = None) -> Json:
    """Flat scalar params for the mc_demo journal line: mode, model, text sha256, answer hash and outcomes."""
    fb = proposal.get("fallback") or {}
    model = proposal.get("model")
    out: Json = {"event": "ais_check" if checked else "ais_propose", "mode": proposal["mode"],
                 "live_allowed": live_allowed, "lang": proposal["lang"], "source": proposal["source"],
                 "model": model if isinstance(model, str) else None, "prompt_version": proposal.get("prompt_version"),
                 "text_sha256": proposal["text_sha256"], "answer_sha256": proposal.get("answer_sha256"),
                 "fallback": fb.get("code"), "claims": len(proposal["claims"])}
    if checked:
        out["company"] = checked["company"]
        out["rejected_by_specialist"] = len(checked["rejected_by_specialist"])
        out["market"] = ", ".join(f"{r['index']}={r['market']['verdict'] or r['market']['status']}"
                                  for r in checked["results"])
        out["ev"] = ", ".join(f"{r['index']}={r['ev']['status']}" for r in checked["results"])
    return out


def plain(obj: Any) -> Any:  # noqa: ANN401 - any JSON value
    """JSON types only (Decimal -> number as in the source answer)."""
    return json.loads(json.dumps(obj, ensure_ascii=False, default=lambda d: float(d) if isinstance(d, Decimal)
                                 else str(d)))
