"""Независимая запись правила C1 контракта 0.3.0 («Область утверждения») по тексту спецификации.

Не использует mc_proof.scope: покрытие считается перебором дней. Нужна, чтобы сверять выходы движка с правилом,
не опираясь на код движка, и чтобы сравнить результат с валидатором 0.3.0, когда он проверяет C1 сам.

Правило: вердикт supported_within_limits, а также refuted без проваленных осей, по утверждению о величине,
пороге или сравнении допустим, только если (1) область задана; (2) каждое наблюдение основания вердикта лежит
в области; (3) наблюдения каждого региона покрывают каждый день периода и базового периода области.
"""
from __future__ import annotations

from datetime import date, timedelta

DIRECT = ("descriptive_quantity", "threshold", "comparative")


def _day(s: str) -> date:
    return date(int(s[:4]), int(s[5:7]), int(s[8:10]))


def _days(period: dict) -> set[date]:
    start, end = _day(period["start"]), _day(period["end"])
    return {start + timedelta(days=k) for k in range((end - start).days + 1)}


def basis_observations(verdict: dict, claim: dict, records: dict) -> list[dict]:
    """Наблюдения основания вердикта: замыкание расчётов и доказательств вердикта и утверждения."""
    stack = [*verdict["calculation_ids"], *verdict["evidence_ids"], *claim["evidence_ids"]]
    if claim["calculation_id"]:
        stack.append(claim["calculation_id"])
    seen, found = set(), {}
    while stack:
        rid = stack.pop()
        if rid in seen or rid not in records:
            continue
        seen.add(rid)
        record = records[rid]
        if record["type"] == "observation":
            found[rid] = record
        elif record["type"] == "calculation":
            stack += record["inputs"]
        elif record["type"] == "evidence":
            stack += record["items"]
    return [found[k] for k in sorted(found)]


def applies(verdict: dict, claim: dict, every_refuted: bool = False) -> bool:
    if claim["claim_type"] not in DIRECT:
        return False
    if verdict["status"] == "supported_within_limits":
        return True
    if verdict["status"] != "refuted":
        return False
    return every_refuted or not any(axis["result"] == "fail" for axis in verdict["axes"].values())


def violations(doc: dict, every_refuted: bool = False) -> list[str]:
    """Нарушения C1 в документе. every_refuted=True проверяет и опровержения с проваленной осью (свойство движка)."""
    records = {r["id"]: r for r in doc["records"]}
    out = []
    for verdict in (r for r in doc["records"] if r["type"] == "verdict" and r["subject"]["type"] == "claim"):
        claim = records.get(verdict["subject"]["id"])
        if claim is None or not applies(verdict, claim, every_refuted):
            continue
        scope = (claim["formal"] or {}).get("scope")
        if scope is None:
            out.append(f"{verdict['id']}: область утверждения не задана")
            continue
        periods = [scope["period"]] + ([scope["base_period"]] if scope["base_period"] is not None else [])
        basis = basis_observations(verdict, claim, records)
        for obs in basis:
            seen = _days(obs["observed_period"])
            if obs["variable"] != scope["variable"]:
                out.append(f"{verdict['id']}: {obs['id']} — переменная вне области")
            if obs["entity"]["region"] not in scope["regions"]:
                out.append(f"{verdict['id']}: {obs['id']} — регион вне области")
            if scope["product"] is not None and obs["entity"]["product"] != scope["product"]:
                out.append(f"{verdict['id']}: {obs['id']} — товар вне области")
            if not any(seen <= _days(p) for p in periods):
                out.append(f"{verdict['id']}: {obs['id']} — период не лежит целиком ни в одном периоде области")
        for region in scope["regions"]:
            for period in periods:
                wanted, got = _days(period), set()
                for obs in basis:
                    seen = _days(obs["observed_period"])
                    if obs["entity"]["region"] == region and seen <= wanted:
                        got |= seen
                if got != wanted:
                    out.append(f"{verdict['id']}: регион {region}, период {period['start']}..{period['end']} покрыт не полностью")
    return out
