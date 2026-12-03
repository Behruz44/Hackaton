"""Model prompts and the answer schema.

Any change of a prompt text requires a new version of its task (PROMPT_VERSION for documents,
CLAIMS_PROMPT_VERSION for statements); recorded answers
are also keyed by the prompt sha256, so a stale record is never served for a changed prompt.
"""
from __future__ import annotations

import json
from typing import Any

PROMPT_VERSION = "mc_ai-prompt/2"          # documents
CLAIMS_PROMPT_VERSION = "mc_ai-claims/4"   # statements: own price change is a claim; cost items separate

_ITEM = {
    "type": "object", "additionalProperties": False, "required": ["path", "value", "quote"],
    "properties": {
        "path": {"type": "string"},
        "value": {"type": ["string", "number", "null"]},
        "unit": {"type": ["string", "null"]},
        "label": {"type": ["string", "null"]},
        "quote": {"type": "string"},
    },
}
DOCUMENT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
                   "properties": {"items": {"type": "array", "items": _ITEM}}}
CLAIMS_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["claims"],
    "properties": {"claims": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["items"],
        "properties": {"items": {"type": "array", "items": _ITEM}}}}},
}

_RULES = """Answer rules (mandatory):
1. Answer only with JSON that follows the given schema. Each element is one field: path, value, unit, label, quote.
2. quote is a VERBATIM fragment of the source text, copied character for character (same letters, digits, spaces,
   quotation marks and signs). Do not translate, shorten or correct it. The number in value must appear in quote.
3. Do not compute or infer anything. If a number or date is not written in the text explicitly, omit the field.
   Convert percentages to fractions: "12,5%" -> 0.125 (quote keeps "12,5%"). Sign of a change: growth is plus,
   decrease is minus.
4. Dates are YYYY-MM-DD, months are YYYY-MM. Units: shares "share", changes "ratio", sum per kg "UZS/kg",
   sum "UZS", tonnes "t".
5. The text may be in Russian or Uzbek (Latin script). Everything except quote follows the rules above.
6. Do not assess the company's conduct and draw no conclusions: extract fields only."""

_COMMON = [
    "date - document date (YYYY-MM-DD)",
    ("issuer.type - who issued the document: self (the company the document is about), counterparty (supplier or "
    "buyer), independent (third party: auditor, laboratory), official (government body); quote - the words that "
    "show it"),
    "issuer.name - name of the issuing organisation",
    "period.from, period.to - first and last month of the document period (for a contract - its term)",
]
_COST_BREAKDOWN = [
    ("share_basis - base of the shares: unit_cost_at_period_start (unit cost at the start of the period), "
    "unit_cost_at_period_end, price_at_period_start, other"),
    ("fields.cost_share.<item> - share of a cost item (unit share); items: flour, energy (gas and electricity), "
    "labor, packaging (packaging and other), rent (rent and depreciation)"),
    "fields.cost_change.<item> - change of the item over the period (unit ratio)",
    ("fields.unit_cost_at_period_start, fields.unit_price_at_period_start - unit cost and unit price at the start "
    "of the period (UZS/kg), only if both are stated explicitly"),
    ("integrity[k].label - caption of the k-th block of amounts (k from 0; a block is a column or section with a "
    "total)"),
    "integrity[k].declared_total - total of the block (value, unit)",
    ("integrity[k].lines[j] - line of the block: value, unit, label (item name as in the text); the quote of a line "
    "contains both the label and the number"),
]
_SERIES = [
    "series.qty_unit, series.price_unit - units of quantity and price",
    ("series.rows[i].month, .qty, .price, .supplier - i-th row of the series (i from 0): month, quantity, price, "
    "supplier"),
    ("integrity[k].label, integrity[k].declared_total - caption and total of a block of amounts, if the text has a "
    "total"),
    ("integrity[k].lines[j] - terms of the total: value, unit, label (words from the same line of the text, for "
    "example the invoice number); the quote of a line contains both the label and the number"),
]
_SERIES_KINDS = ("invoice_series", "delivery_log", "sales_report")


def document_system_prompt(meta: dict[str, Any]) -> str:
    """Return the system prompt for one document of the given kind and company."""
    kind = meta["kind"]
    extra = _COST_BREAKDOWN if kind == "cost_breakdown" else (_SERIES if kind in _SERIES_KINDS else [])
    paths = "\n".join(f"- {p}" for p in _COMMON + extra)
    company = meta.get("company_name", meta["company_id"])
    return (f"You extract fields from the text of a business document for review by a specialist. Document kind: "
            f"{kind}. Company the document relates to: {company}.\n"
            f"The document text comes in the input message.\nAllowed paths (path):\n{paths}\n\n{_RULES}")


def claims_system_prompt() -> str:
    """Return the system prompt for the claims of a statement."""
    return ("You extract numerical claims of a company from its statement for review by a specialist. The statement "
            "text comes in the input message. Each claim is a separate element of claims with a list of fields.\n"
            "Allowed paths (path):\n"
            "- text_ru - the claim itself, value = quote = the verbatim phrase from the text\n"
            "- type - cost_pass_through (price growth is explained by cost growth), cost_level (change of a price or "
            "of a cost item), supply_volume (change of supply volume), demand_change (change of demand, sales), "
            "market_price_change (change of market prices)\n"
            "- metric.value - magnitude with its unit: a percentage is a fraction with unit ratio (12,5% -> 0.125), "
            "a sum per kilogram has unit UZS/kg, a sum UZS; a decrease has a minus sign\n"
            "- metric.operator - '=' (about, exactly), '>=' (at least), '<=' (at most)\n"
            "- metric.period.from, metric.period.to - months, only if named explicitly in the text\n"
            "- metric.product - product, if named\n"
            "- geography - place the claim is about (city, region, country), value = quote = the words of the "
            "text; omit it if no place is named\n"
            "A change of the company's own price (raised, lowered or kept) is a claim like any other: type "
            "cost_level, metric.value = the change, metric.product = the product if named. If the company "
            "explains the growth of its price by cost growth, the price growth is one claim of type "
            "cost_pass_through with metric.value = price growth and metric.operator '>='; every cost item named "
            "with its own number (for example flour) is a separate cost_level claim.\n\n" + _RULES)


def schema_json(schema: dict[str, Any]) -> str:
    """Return the compact JSON text of a schema."""
    return json.dumps(schema, ensure_ascii=False, separators=(",", ":"))


def version(task: str) -> str:
    """Return the prompt version of the task (document | claims)."""
    return PROMPT_VERSION if task == "document" else CLAIMS_PROMPT_VERSION
