"""Свойства движка на случайных (детерминированных) входах.

Условия определённого вердикта переписаны здесь заново, прямо по входному документу и без кода правил
(в том числе без mc_proof.scope: покрытие периода считается перебором дней).
Сверка идёт в обе стороны: поддержка и опровержение допустимы только при выполненных условиях, а при
выполненных условиях движок обязан выдать определённый вердикт. Каждый выход дополнительно сверяется с
независимой записью правила C1 контракта. Общая ошибка в самих условиях (одинаково понятая в правилах и
здесь) этой сверкой не обнаруживается.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate
from mc_proof.defects import Rnd
from mc_proof.engine import verify_document
from mc_proof.tests import c1_check
from mc_proof.tests.helpers import hypothesis_record

N_DOCS = 3000
AUG, SEP, OCT = ("2026-08-01", "2026-08-31"), ("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-10-31")
PERIODS = [AUG, SEP, OCT, ("2025-10-01", "2025-10-31"), ("2026-09-24", "2026-09-30"), ("2026-10-01", "2026-10-07"),
           ("2026-10-08", "2026-10-31"), ("2026-09-15", "2026-10-14"), ("2026-09-01", "2026-10-31")]
AVAILABLE = ["2026-11-05T12:00:00Z", "2026-11-11T12:00:00Z", "2026-11-20T12:00:00Z"]
PRODUCTS = ["товар X (синтетика)", "товар X (синтетика), сорт 2"]
PERCENT_SPELLINGS = {"процент", "%"}
CAUSAL = "Цена выросла из-за роста издержек."
PLAIN = "Цена изменилась на заявленную величину."


def seal(record: dict) -> dict:
    record["content_hash"] = content_hash(record)
    return record


def per(p) -> dict:
    return {"start": p[0], "end": p[1]}


def observation(i: int, r: Rnd, period, coherent: bool) -> dict:
    def pick(name, usual, rare):
        return usual if coherent or r.randint(f"{i}/{name}/rare", 0, 5) else r.pick(f"{i}/{name}", rare)

    at = pick("at", AVAILABLE[0], AVAILABLE)
    return {
        "type": "observation", "id": f"obs_{i}", "variable": pick("variable", "retail_price", ["retail_price", "wholesale_cost"]),
        "entity": {"product": pick("product", PRODUCTS[0], PRODUCTS), "region": pick("region", "region_a", ["region_a", "region_b"])},
        "value": r.pick(f"{i}/value", [100, 120, 125.5, 80] if coherent else [100, 120, 125.5, 80, 0, -5]),
        "category": None, "unit": pick("unit", "UZS/кг", ["UZS/кг", "UZS/т", "процент", "%"]),
        "observed_period": per(period),
        "source": {"name": "synthetic_property_test", "ref": f"property/{i}", "license": None},
        "published_at": None, "retrieved_at": at, "available_at": at, "availability_basis": "retrieved_at",
        "declared_lag_days": None, "revision": 0, "supersedes": None,
        "method": pick("method", "synthetic_generator", ["synthetic_generator", "audit_sample"]),
        "raw_ref": {"sha256": "sha256:" + "0" * 64, "locator": f"property/{i}"},
        "uncertainty": pick("uncertainty", None, [None, {"kind": "interval", "low": 1, "high": 2}]),
        "epistemic_status": pick("epistemic", "observed", ["observed", "unverified"]),
        "synthetic": pick("synthetic", True, [True, False]),
    }


def scope_for(r: Rnd):
    """Область утверждения: чаще «октябрь к сентябрю, товар X, регион A», реже — другая или непригодная."""
    scope = {"variable": "retail_price", "product": PRODUCTS[0], "regions": ["region_a"], "period": per(OCT), "base_period": per(SEP)}
    kind = r.pick("scope/kind", ["usual"] * 9 + ["null", "aug_base", "year_base", "region_b", "product_2", "no_product",
                                                 "two_regions", "no_base", "overlap", "week", "swapped", "variable"])
    if kind == "null":
        return None
    scope.update({
        "aug_base": {"base_period": per(AUG)}, "year_base": {"base_period": per(PERIODS[3])}, "region_b": {"regions": ["region_b"]},
        "product_2": {"product": PRODUCTS[1]}, "no_product": {"product": None}, "two_regions": {"regions": ["region_a", "region_b"]},
        "no_base": {"base_period": None}, "overlap": {"base_period": per(PERIODS[7])}, "week": {"period": per(PERIODS[5])},
        "swapped": {"period": per(SEP), "base_period": per(OCT)}, "variable": {"variable": "wholesale_cost"},
    }.get(kind, {}))
    return scope


def fitted_formal(r: Rnd, heads: list[dict], scope) -> dict:
    """Запись, подогнанная под пересчёт «в лоб» по наблюдениям области: в половине случаев верная, в половине нет."""
    metric = r.pick("fit/metric", ["pct_change", "pct_change", "difference"])
    cur = base = None
    if scope is not None and scope["base_period"] is not None:
        named = lambda p: [o for o in heads if o["observed_period"] == p and o["entity"]["region"] in scope["regions"]]
        cur, base = (named(scope["period"]) or [None])[0], (named(scope["base_period"]) or [None])[0]
    unit = r.pick("fit/percent", ["процент", "%"]) if metric == "pct_change" else (base["unit"] if base else "UZS/кг")
    try:
        x = calc.compute(metric, calc.VERSION, [cur["value"], base["value"]], {}) if cur and base else 20.0
    except calc.CalcError:
        x = 20.0
    holds, operator = r.randint("fit/holds", 0, 1) == 1, r.pick("fit/operator", ["eq", "eq", "le", "ge", "in"])
    shift = 0.0 if holds else r.pick("fit/shift", [3.0, -3.0])
    value, interval, tolerance = round(x + shift, 2), None, 0.05
    if operator == "le":
        value, tolerance = round(x + (1.0 if holds else -1.0), 2), 0.0
    elif operator == "ge":
        value, tolerance = round(x - (1.0 if holds else -1.0), 2), 0.0
    elif operator == "in":
        value, interval, tolerance = None, [round(x - 1.0 + shift, 2), round(x + 1.0 + shift, 2)], 0.0
    return {"metric": metric, "population": "свободный текст", "unit": unit, "operator": operator,
            "value": value, "interval": interval, "tolerance": tolerance}


def document(n: int) -> dict:
    r = Rnd("property", n)
    scope = scope_for(r)
    coherent = r.randint("coherent", 0, 3) > 0                                   # три четверти — согласованная основа с редкими порчами
    wanted = [SEP, OCT]
    if scope is not None and coherent:
        wanted = [tuple(p.values()) for p in (scope["base_period"], scope["period"]) if p is not None]
    extra = r.randint("extra", 0, 3) if r.randint("extra/any", 0, 2) == 0 else 0
    periods = (wanted if r.randint("count/usual", 0, 6) else wanted[:r.randint("count", 0, 1)]) + \
              [r.pick(f"extra/{k}", PERIODS) for k in range(extra)]
    observations = [observation(i, r, p, coherent and (i >= len(wanted) or r.randint(f"{i}/spoil", 0, 7) > 0)) for i, p in enumerate(periods)]
    if scope is not None and coherent:                                           # сущность наблюдений следует области
        for o in observations[:len(wanted)]:
            if r.randint(f"{o['id']}/entity", 0, 9):
                o["variable"] = scope["variable"]
                o["entity"] = {"product": scope["product"] or PRODUCTS[0], "region": scope["regions"][0]}
    for k in range(extra):                                                       # лишние наблюдения — обычно другой ряд
        o = observations[len(periods) - extra + k]
        if r.randint(f"{o['id']}/far", 0, 2):
            o["entity"] = {"product": r.pick(f"{o['id']}/p", PRODUCTS), "region": r.pick(f"{o['id']}/r", ["region_a", "region_b"])}
    if observations and r.randint("revise", 0, 5) == 0:                          # ревизия одного из наблюдений
        old = r.pick("revise/which", observations)
        late = r.randint("revise/late", 0, 1) == 1
        observations.append({**old, "id": f"obs_{len(observations)}", "revision": 1, "supersedes": old["id"],
                             "value": r.pick("revise/value", [100, 120, 90]),
                             "retrieved_at": AVAILABLE[2] if late else old["retrieved_at"],
                             "available_at": AVAILABLE[2] if late else old["available_at"]})
    if r.randint("categorical", 0, 9) == 0:
        observations.append({**observation(90, r, OCT, True), "value": None, "category": "высокий"})
    operator = r.pick("operator", ["eq", "eq", "le", "ge", "in"])
    formal = {
        "metric": r.pick("metric", ["pct_change", "pct_change", "difference", "ratio"]), "population": "свободный текст",
        "unit": r.pick("unit", ["процент", "процент", "%", "UZS/кг", "процентный пункт"]), "operator": operator,
        "value": None if operator == "in" or r.randint("value/none", 0, 9) == 0 else r.pick("value", [20.0, 25.0, 25.5, -20.0, 5.5, 0.0]),
        "interval": r.pick("interval", [[0.0, 30.0], [-30.0, 0.0], [30.0, 20.0], None]) if operator == "in" else None,
        "tolerance": r.pick("tolerance", [0.0, 0.05, 1.0]),
    }
    if r.randint("fit", 0, 3) > 0:                                               # три четверти утверждений подогнаны под числа набора
        heads = [o for o in observations if o["id"] not in {x["supersedes"] for x in observations} and o["value"] is not None]
        formal = fitted_formal(r, heads, scope)
    formal["scope"] = scope
    readings = [{"id": f"r{k}", "text": f"прочтение {k}"} for k in range(r.pick("readings", [0] * 7 + [1, 2]))]
    claim = {
        "type": "claim", "id": "clm_property", "text": CAUSAL if r.randint("causal", 0, 14) == 0 else PLAIN,
        "claim_type": "descriptive_quantity", "quantitative": True, "formal": formal, "calculation_id": None,
        "evidence_ids": [], "hypothesis_ids": ["hyp_cost"] if r.randint("hypothesis", 0, 19) == 0 else [],
        "epistemic_status": "unverified", "stated_by": {"kind": "external", "name": "вымышленный отчёт"},
        "stated_at": r.pick("stated_at", ["2026-11-12T08:00:00Z"] * 4 + ["2026-11-08T08:00:00Z"]), "readings": readings,
    }
    order = sorted(observations, key=lambda o: Rnd("property", n, "order", o["id"]).randint("k", 0, 10 ** 9))
    # передача потока самодостаточна (валидатор 0.2.1, Q8): гипотеза, на которую ссылается утверждение, лежит рядом
    linked = [hypothesis_record(hid) for hid in claim["hypothesis_ids"]]
    return {"schema_version": SCHEMA_VERSION, "stream": "w4", "direction": "in",
            "records": [*(seal(o) for o in order), *linked, seal(claim)]}


# ---------- независимая запись условий определённого вердикта ----------

def _day(s: str) -> date:
    return date(int(s[:4]), int(s[5:7]), int(s[8:10]))


def _days(period: dict) -> set:
    start, end = _day(period["start"]), _day(period["end"])
    return {start + timedelta(days=k) for k in range((end - start).days + 1)}


def _percent(unit: str) -> bool:
    return unit.strip().casefold() in PERCENT_SPELLINGS


def oracle(doc: dict) -> tuple[bool, bool | None]:
    """(допустим ли определённый вердикт, выполняется ли формальная запись на пересчёте)."""
    observations = [r for r in doc["records"] if r["type"] == "observation"]
    claim = next(r for r in doc["records"] if r["type"] == "claim")
    formal = claim["formal"]
    if len(claim["readings"]) >= 2 or claim["hypothesis_ids"] or "из-за" in claim["text"]:
        return False, None
    if formal["metric"] not in ("pct_change", "difference"):
        return False, None
    scope = formal["scope"]
    if scope is None or scope["product"] is None or len(scope["regions"]) != 1 or scope["base_period"] is None:
        return False, None
    want_cur, want_base = _days(scope["period"]), _days(scope["base_period"])
    if not want_cur or not want_base or want_cur & want_base:
        return False, None
    replaced = {o["supersedes"] for o in observations}
    mine = [o for o in observations if o["id"] not in replaced and o["value"] is not None
            and o["variable"] == scope["variable"] and o["entity"]["product"] == scope["product"]
            and o["entity"]["region"] == scope["regions"][0]]
    in_cur = [o for o in mine if _days(o["observed_period"]) <= want_cur]
    in_base = [o for o in mine if _days(o["observed_period"]) <= want_base]
    if len(in_cur) != 1 or len(in_base) != 1:
        return False, None
    cur, base = in_cur[0], in_base[0]
    if _days(cur["observed_period"]) != want_cur or _days(base["observed_period"]) != want_base:
        return False, None
    for o in (base, cur):
        if (not o["synthetic"] or o["epistemic_status"] != "observed" or o["method"] == "audit_sample"
                or o["uncertainty"] is not None or o["available_at"] > claim["stated_at"]):
            return False, None
    if not (base["unit"] == cur["unit"] or (_percent(base["unit"]) and _percent(cur["unit"]))):
        return False, None
    if formal["metric"] == "pct_change":
        if base["value"] <= 0:
            return False, None
        unit_ok = _percent(formal["unit"])
    else:
        unit_ok = (formal["unit"] == "процентный пункт") if _percent(base["unit"]) else (formal["unit"] == base["unit"])
    if not unit_ok:
        return False, None
    op, tol = formal["operator"], formal["tolerance"]
    if op == "in":
        if formal["interval"] is None or formal["interval"][0] > formal["interval"][1]:
            return False, None
    elif formal["value"] is None:
        return False, None
    x = calc.compute(formal["metric"], calc.VERSION, [cur["value"], base["value"]], {})
    if op == "in":
        return True, formal["interval"][0] - tol <= x <= formal["interval"][1] + tol
    if op == "eq":
        return True, abs(x - formal["value"]) <= tol
    return True, (x <= formal["value"] + tol) if op == "le" else (x >= formal["value"] - tol)


def test_determinate_verdicts_agree_with_independently_written_conditions():
    statuses, disagreements, c1 = Counter(), [], []
    for n in range(N_DOCS):
        doc = document(n)
        assert validate(doc) == [], n                                            # вход набора обязан быть пригодным
        out, report = verify_document(doc)                                       # самопроверка выхода включена
        (item,) = report
        status = item["status"]
        statuses[status] += 1
        allowed, holds = oracle(doc)
        if status == "supported_within_limits" and not (allowed and holds is True):
            disagreements.append((n, status))
        if status == "refuted" and not (allowed and holds is False):
            disagreements.append((n, status))
        if allowed and status not in ("supported_within_limits", "refuted"):
            disagreements.append((n, f"отказ при выполненных условиях: {status}"))
        c1 += [(n, v) for v in c1_check.violations(out, every_refuted=True)]
    assert disagreements == []
    assert c1 == []                                                              # определённые вердикты соблюдают правило C1
    # набор не вырожден: встречаются все четыре статуса в заметном числе
    assert statuses["supported_within_limits"] >= 150 and statuses["refuted"] >= 150
    assert statuses["non_identifiable"] >= 600 and statuses["depends_on_reading"] >= 150
    assert sum(statuses.values()) == N_DOCS
