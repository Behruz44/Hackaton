"""Builders of small EV cases and the result-schema fixture for test_evidence_*.py (this file has no tests).

Numbers are given as strings and converted to Decimal: no binary floats enter a case.
``validate_ev_outputs`` is an autouse fixture: every test module of EV imports it, so every output of
``evidence.check_claim`` and ``evidence.check_case`` in those tests is validated against
``schemas/evidence_result.schema.json``.
"""
from __future__ import annotations

import copy
from decimal import Decimal
from functools import lru_cache
from typing import TYPE_CHECKING, Any

import jsonschema
import pytest

from mc_mvp import evidence as ev

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

JSON = dict[str, Any]

GEO_X = {"level": "company", "name": "Fictional company X"}
SELF_X = {"type": "self", "name": "Fictional company X"}
SUPPLIER = {"type": "counterparty", "name": "Fictional supplier"}
AUDITOR = {"type": "independent", "name": "Fictional auditor"}

D = Decimal


def val(value: str | None, unit: str) -> JSON:
    return {"value": None if value is None else D(value), "unit": unit}


def doc(  # noqa: PLR0913 - test builder, keyword-only options
        doc_id: str, *, kind: str = "cost_breakdown", date: str = "2026-11-05", issuer: JSON | None = None,
        period: tuple[str, str] | None = ("2025-10", "2026-10"), fields: JSON | None = None,
        series: JSON | None = None, integrity: list[JSON] | None = None, company: str = "X",
        geography: JSON | None = None, **extra: Any) -> JSON:
    d: JSON = {"doc_id": doc_id, "company_id": company, "kind": kind, "date": date, "synthetic": True,
               "issuer": dict(issuer or SUPPLIER), "geography": dict(geography or GEO_X),
               "integrity": integrity or []}
    if period is not None:
        d["period"] = {"from": period[0], "to": period[1]}
    if fields is not None:
        d["fields"] = fields
    if series is not None:
        d["series"] = series
    d.update(extra)
    return d


def claim(  # noqa: PLR0913 - test builder, keyword-only options
        claim_id: str, *, ctype: str = "cost_level", op: str = "=", value: str = "0.125", tol: str = "0.005",
          period: tuple[str, str] = ("2025-10", "2026-10"), reqs: list[JSON] | None = None, company: str = "X",
          statement: str = "X-S1", geography: JSON | None = None, **extra: Any) -> JSON:
    c: JSON = {"claim_id": claim_id, "company_id": company, "statement_id": statement, "type": ctype,
               "text_ru": "…", "geography": dict(geography or GEO_X),
               "metric": {"name": "test_metric", "unit": "ratio", "period": {"from": period[0], "to": period[1]},
                          "operator": op, "value": D(value), "tolerance": D(tol)},
               "required_evidence": reqs if reqs is not None else
               [{"rule": "value_match", "inputs": ["cost_change.flour"], "doc_kinds": ["cost_breakdown"],
                 "doc_refs": ["X-D1"]}]}
    c.update(extra)
    return c


def base_case() -> JSON:
    """Company X, one statement, one counterparty document, one cost_level claim (value_match)."""
    return copy.deepcopy({
        "schema": "mc_mvp.evidence_case/0.2",
        "case_id": "ev_test_case",
        "synthetic": True,
        "synthetic_note_ru": "Test case, fictional.",
        "check_date": "2026-11-25",
        "companies": [{"company_id": "X", "name_ru": "Fictional company X", "synthetic": True}],
        "statements": [{"statement_id": "X-S1", "company_id": "X", "date": "2026-11-12", "text_ru": "…"}],
        "documents": [doc("X-D1", fields={"cost_change.flour": val("0.125", "ratio")})],
        "claims": [claim("X-C1")],
    })


def series(rows: Sequence[tuple[str | None, ...]], *, qty_unit: str = "t", price_unit: str | None = "UZS/kg") -> JSON:
    """rows: (month, qty[, price[, supplier]]) with numbers as strings or None."""
    out = []
    for r in rows:
        row: JSON = {"month": r[0], "qty": None if r[1] is None else D(r[1])}
        if len(r) > 2:
            row["price"] = None if r[2] is None else D(r[2])
        if len(r) > 3:
            row["supplier"] = r[3]
        out.append(row)
    return {"qty_unit": qty_unit, "price_unit": price_unit, "rows": out}


def block(block_id: str, total: str | None, lines: Sequence[str | None] | None, unit: str = "UZS/kg") -> JSON:
    return {"block_id": block_id,
            "declared_total": None if total is None else val(total, unit),
            "lines": None if lines is None else [{"label_ru": f"line {i}", "value": None if v is None else D(v),
                                                   "unit": unit} for i, v in enumerate(lines)]}


def walk_strings(obj: object) -> Iterator[str]:
    """Every string of an output, recursively (keys and values)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from walk_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from walk_strings(v)


def reason_codes(result: JSON) -> list[str]:
    """reason_code of every check, in order."""
    return [ch["reason_code"] for ch in result["checks"]]


def missing_codes(result: JSON) -> list[str]:
    return [m["reason_code"] for m in result["missing"]]


def note_codes(result: JSON) -> list[str]:
    return [n["code"] for n in result["notes"]]


# ---------- result schema (contract part, C.6 / C.7)

@lru_cache(maxsize=1)
def result_validator() -> jsonschema.Draft202012Validator:
    schema = ev.parse_json(ev.RESULT_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def result_errors(out: object) -> list[str]:
    """Schema violations of one EV output, as readable lines (empty list: valid)."""
    errors = sorted(result_validator().iter_errors(out), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in errors]


def assert_valid_result(out: object) -> None:
    errors = result_errors(out)
    assert not errors, "; ".join(errors[:20])


@pytest.fixture(autouse=True)
def validate_ev_outputs(monkeypatch: pytest.MonkeyPatch) -> list[JSON]:
    """Validate every check_claim / check_case output of the test against the result schema."""
    seen: list[JSON] = []

    def checked(fn: Callable[..., JSON]) -> Callable[..., JSON]:
        def wrapper(*args: Any, **kwargs: Any) -> JSON:
            out = fn(*args, **kwargs)
            assert_valid_result(out)
            seen.append(out)
            return out
        return wrapper

    monkeypatch.setattr(ev, "check_claim", checked(ev.check_claim))
    monkeypatch.setattr(ev, "check_case", checked(ev.check_case))
    return seen
