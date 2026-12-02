"""Построители маленьких кейсов EV для тестов test_evidence_*.py (тестов в этом файле нет).

Числа задаются строками и переводятся в Decimal: вещественные числа в кейс не попадают.
"""
from __future__ import annotations

import copy
from decimal import Decimal

GEO_X = {"level": "company", "name": "Вымышленная компания X"}
SELF_X = {"type": "self", "name": "Вымышленная компания X"}
SUPPLIER = {"type": "counterparty", "name": "Вымышленный поставщик"}
AUDITOR = {"type": "independent", "name": "Вымышленный аудитор"}

D = Decimal


def base_case() -> dict:
    """Компания X, одно заявление, один документ контрагента, одно утверждение cost_level (value_match)."""
    return copy.deepcopy({
        "schema": "mc_mvp.evidence_case/0.2",
        "case_id": "ev_test_case",
        "synthetic": True,
        "synthetic_note_ru": "Тестовый вымышленный кейс.",
        "check_date": "2026-11-25",
        "companies": [{"company_id": "X", "name_ru": "Вымышленная компания X", "synthetic": True}],
        "statements": [{"statement_id": "X-S1", "company_id": "X", "date": "2026-11-12", "text_ru": "…"}],
        "documents": [doc("X-D1", fields={"cost_change.flour": val("0.125", "ratio")})],
        "claims": [claim("X-C1")],
    })


def val(value, unit):
    return {"value": None if value is None else D(value), "unit": unit}


def doc(doc_id, *, kind="cost_breakdown", date="2026-11-05", issuer=None, period=("2025-10", "2026-10"),
        fields=None, series=None, integrity=None, company="X", geography=None, **extra) -> dict:
    d = {"doc_id": doc_id, "company_id": company, "kind": kind, "date": date, "synthetic": True,
         "issuer": dict(issuer or SUPPLIER), "geography": dict(geography or GEO_X), "integrity": integrity or []}
    if period is not None:
        d["period"] = {"from": period[0], "to": period[1]}
    if fields is not None:
        d["fields"] = fields
    if series is not None:
        d["series"] = series
    d.update(extra)
    return d


def claim(claim_id, *, ctype="cost_level", op="=", value="0.125", tol="0.005", period=("2025-10", "2026-10"),
          reqs=None, company="X", statement="X-S1", geography=None, **extra) -> dict:
    c = {"claim_id": claim_id, "company_id": company, "statement_id": statement, "type": ctype, "text_ru": "…",
         "geography": dict(geography or GEO_X),
         "metric": {"name": "test_metric", "unit": "ratio", "period": {"from": period[0], "to": period[1]},
                    "operator": op, "value": D(value), "tolerance": D(tol)},
         "required_evidence": reqs if reqs is not None else
         [{"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"]}]}
    c.update(extra)
    return c


def series(rows, *, qty_unit="t", price_unit="UZS/kg"):
    out = []
    for r in rows:
        row = {"month": r[0], "qty": None if r[1] is None else D(r[1])}
        if len(r) > 2:
            row["price"] = None if r[2] is None else D(r[2])
        if len(r) > 3:
            row["supplier"] = r[3]
        out.append(row)
    return {"qty_unit": qty_unit, "price_unit": price_unit, "rows": out}


def block(block_id, total, lines, unit="UZS/kg"):
    return {"block_id": block_id,
            "declared_total": None if total is None else val(total, unit),
            "lines": None if lines is None else [{"label_ru": f"строка {i}", "value": None if v is None else D(v),
                                                   "unit": unit} for i, v in enumerate(lines)]}


def walk_strings(obj):
    """Все строки выхода рекурсивно (ключи и значения)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from walk_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from walk_strings(v)
