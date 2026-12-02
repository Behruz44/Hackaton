"""PROOF ENGINE: проверка количественного утверждения по наблюдениям входного документа.

Вход — передача потока (handoff) с наблюдениями и утверждением со статусом unverified и формальной
записью. Выход — та же передача с добавленными расчётом, доказательством и вердиктом. Языковая модель
не используется: формализация берётся из входа, все числа считает реестр mc_contracts.calc.

Порядок работы по одному утверждению:
  1. два и более прочтения -> depends_on_reading, расчёт не выполняется (ST-1);
  2. подбор входов по области утверждения (formal.scope): из числовых наблюдений последней ревизии берутся
     те, что лежат в периоде и в базовом периоде области; остальные наблюдения набора в расчёт не входят;
  3. правила осей до расчёта; расчёт функцией реестра, если данные покрывают область и ни одно правило
     его не запретило;
  4. правила оси formula_correctness; статус по правилу ST-2..ST-4.

Движок не читает часов: as_of расчёта и issued_at вердикта выводятся из входа либо задаются явно.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate

from . import ENGINE, VERSION
from . import axes as ax
from . import scope as sc

SYNTHETIC_LIMIT = "синтетические данные: вердикт относится к синтетическому набору, а не к реальному рынку"
REAL_SOURCE_LIMIT = ("реальные данные: подлинность источника проверена только как совпадение наблюдений с доверенной передачей; "
                     "сырой файл источника и условия его использования движок не проверял")
REAL_UNCHECKED_LIMIT = "реальные данные: подлинность источника не проверялась, доверенная передача наблюдений не указана"
SCOPE_LIMIT = ("область утверждения (formal.scope) записана человеком по тексту утверждения; движок текст не читает "
               "и не проверяет, что область записана верно")
NUMBER_ONLY_LIMIT = "вердикт относится только к числовой величине; причины изменения и правовая квалификация не оцениваются"
SCOPE_ASSUMPTION = "область утверждения (formal.scope) верно передаёт текст утверждения"
REVISION_ASSUMPTION = "во входном документе присутствуют последние ревизии наблюдений области"


class EngineError(Exception):
    """Внутренний инвариант нарушен: выход не прошёл самопроверку валидатором."""


class InputError(EngineError):
    """Вход непригоден: не передача потока, не проходит валидатор или as_of раньше данных."""

    def __init__(self, message: str, issues: list[str] | None = None):
        super().__init__(message)
        self.issues = issues or []


def seal(record: dict) -> dict:
    body = {k: v for k, v in record.items() if k != "content_hash"}
    body["content_hash"] = content_hash(body)
    return body


def _new_id(prefix: str, suffix: str, taken: set[str]) -> str:
    """Свободный идентификатор вида <prefix>_<suffix>; при занятости добавляется номер."""
    candidate, n = f"{prefix}_{suffix}", 1
    while candidate in taken:
        n += 1
        tail = f"_{n}"
        candidate = f"{prefix}_{suffix[:60 - len(tail)]}{tail}"
    taken.add(candidate)
    return candidate


# ---------- какие утверждения проверяются ----------

def skip_reason(claim: dict, judged: set[str]) -> str | None:
    """Причина, по которой утверждение не проверяется; None — проверяется."""
    if claim["epistemic_status"] != "unverified":
        return f"статус {claim['epistemic_status']}: проверяются только утверждения со статусом unverified"
    if claim["claim_type"] not in ax.DIRECT_CLAIMS:
        return f"тип {claim['claim_type']} вне области PROOF ENGINE"
    if claim["stated_by"]["kind"] == "system":
        return "утверждение заявлено системой: по контракту его расчёт выполняется до заявления, PROOF ENGINE его не перепроверяет"
    if claim["id"] in judged:
        return "по утверждению во входе уже есть вердикт; пересмотр вердиктов в эту поставку не входит"
    if claim["calculation_id"] is not None or claim["evidence_ids"]:
        return "утверждение уже несёт расчёт или доказательства; повторная проверка в эту поставку не входит"
    if len(claim["readings"]) >= 2:
        return None
    if claim["formal"] is None:
        return "нет формальной записи (formal)"
    return None


# ---------- подбор входов ----------

def select_inputs(claim: dict, observations: list[dict], trusted: ax.Trusted | None = None) -> ax.Context:
    """Входы расчёта по области утверждения. Вне области ничего не берётся; при неполных данных входов нет."""
    ctx = ax.Context(claim=claim, trusted=trusted)
    formal = claim["formal"]
    metric = formal["metric"]
    if metric not in ax.METRICS:
        ctx.undetermined = f"для метрики {metric} правило подбора входов не задано"
        return ctx
    ids = {o["id"] for o in observations}
    replaced = {o["supersedes"] for o in observations if o["supersedes"] in ids}
    heads = [o for o in observations if o["id"] not in replaced]                 # SEL-1: только последние ревизии
    ctx.superseded = sorted(replaced)
    ctx.categorical = sorted(o["id"] for o in heads if o["value"] is None)
    numeric = [o for o in heads if o["value"] is not None]                       # SEL-2: только числовые наблюдения
    scope = formal.get("scope")
    if scope is None:
        ctx.undetermined = "область утверждения (formal.scope) не задана"
        return ctx
    sel = ctx.selection = sc.select(scope, numeric)                              # SEL-3: наблюдения внутри области
    if sel.problems:
        ctx.undetermined = "область утверждения непригодна для метрики"
    elif not sel.covered:
        ctx.undetermined = "данные набора не покрывают область утверждения"
    elif not sel.single:
        ctx.undetermined = "в периоде области несколько наблюдений"
    else:                                                                        # SEL-4: роли задаёт область
        ctx.base, ctx.current = sel.base[0], sel.current[0]
    return ctx


def load_trusted(path: str) -> ax.Trusted:
    """Доверенная передача наблюдений из файла: sha256 файла и content_hash каждой записи."""
    data = Path(path).read_bytes()
    doc = json.loads(data.decode("utf-8"))
    hashes = {r["id"]: r["content_hash"] for r in doc["records"] if r.get("type") == "observation"}
    return ax.Trusted(label=Path(path).name, sha256=hashlib.sha256(data).hexdigest(), records=len(hashes), hashes=hashes)


def default_as_of(claim: dict, observations: list[dict]) -> str:
    """Самый ранний момент, когда всё содержимое входа уже получено: не раньше утверждения и каждого retrieved_at."""
    return max([claim["stated_at"], *(o["retrieved_at"] for o in observations)])


# ---------- проверка одного утверждения ----------

def _reading_verdict(claim: dict, vid: str, issued_at: str) -> dict:
    listed = "; ".join(f"{r['id']}: {r['text']}" for r in claim["readings"])
    return _verdict(vid, claim, ax.DEPENDS_ON_READING, ax.reading_axes(len(claim["readings"])), issued_at,
                    limits=[f"утверждение допускает несколько прочтений ({len(claim['readings'])}): {listed}",
                            "пересчёт не выполнялся: вердикт не означает ни поддержки, ни опровержения"],
                    assumptions=[], calc_id=None, ev_id=None, data_basis="none", blocking_reason=None)


def _verdict(vid, claim, status, axes, issued_at, *, limits, assumptions, calc_id, ev_id, data_basis, blocking_reason):
    return seal({
        "type": "verdict", "id": vid, "subject": {"type": "claim", "id": claim["id"]},
        "status": status, "answer": None, "axes": axes,
        "error_control": {"method": "recomputation" if calc_id else "none", "alpha": None, "prespecified": True,
                          "family_size": 1, "stopping_rule": None, "preconditions": []},
        "computed_by": {"engine": ENGINE, "version": VERSION},
        "calculation_ids": [calc_id] if calc_id else [], "evidence_ids": [ev_id] if ev_id else [],
        "assumptions": assumptions, "limits": limits,
        "what_would_suffice": None, "blocking_reason": blocking_reason,
        "measurements_that_would_identify": [],
        "data_basis": data_basis, "supersedes": None, "issued_at": issued_at,
        "not_a_legal_finding": True,
    })


def verify_claim(claim: dict, observations: list[dict], taken: set[str], *, as_of: str, trusted: ax.Trusted | None = None,
                 pre_rules: dict | None = None, post_rules: dict | None = None) -> dict:
    """Возвращает {"claim", "calculation", "evidence", "verdict", "status"}; calculation и evidence могут быть None."""
    suffix = claim["id"][len("clm_"):]
    vid = _new_id("vrd", suffix, taken)
    if len(claim["readings"]) >= 2:                                               # ST-1
        verdict = _reading_verdict(claim, vid, as_of)
        return {"claim": claim, "calculation": None, "evidence": None, "verdict": verdict, "status": verdict["status"]}

    ctx = select_inputs(claim, observations, trusted)
    findings = ax.run_rules(ax.PRE_CALC_RULES if pre_rules is None else pre_rules, ctx)
    ctx.calc_blockers = sorted({f.rule for f in findings if f.blocks_calc})
    metric = claim["formal"]["metric"]
    calc_rec = ev_rec = None
    if ctx.base is not None and not ctx.calc_blockers:
        try:
            ctx.calc_value = calc.compute(metric, calc.VERSION, [ctx.current["value"], ctx.base["value"]], {})
        except (calc.CalcError, ArithmeticError) as exc:
            ctx.calc_error = f"{type(exc).__name__}: {exc}"
        else:
            ctx.calc_unit = ax.result_unit(metric, ctx.base["unit"])
            calc_rec = seal({
                "type": "calculation", "id": _new_id("calc", suffix, taken),
                "function": {"name": metric, "version": calc.VERSION},
                "inputs": [ctx.current["id"], ctx.base["id"]], "params": {}, "as_of": as_of,
                "output": {"value": ctx.calc_value, "unit": ctx.calc_unit},
            })
            ev_rec = seal({
                "type": "evidence", "id": _new_id("ev", suffix, taken),
                "items": [ctx.base["id"], ctx.current["id"], calc_rec["id"]],
                # в контракте у доказательства один период: записывается отрезок, объемлющий оба периода области
                "coverage": {"product": ctx.base["entity"]["product"], "regions": [ctx.base["entity"]["region"]],
                             "period": {"start": min(ctx.base["observed_period"]["start"], ctx.current["observed_period"]["start"]),
                                        "end": max(ctx.base["observed_period"]["end"], ctx.current["observed_period"]["end"])}},
                "provenance": {"independence_group": "+".join(sorted({ctx.base["source"]["name"], ctx.current["source"]["name"]})),
                               "attestation": "none", "attested_by": None},
            })
    findings += ax.run_rules(ax.POST_CALC_RULES if post_rules is None else post_rules, ctx)
    axes = ax.combine(findings)
    status = ax.decide(axes, ctx.value_verdict)

    limits, assumptions, data_basis = [], [], "none"
    if calc_rec is not None:
        flags = {ctx.base["synthetic"], ctx.current["synthetic"]}
        data_basis = "mixed" if len(flags) == 2 else "synthetic" if True in flags else "real"
        assumptions = [SCOPE_ASSUMPTION, REVISION_ASSUMPTION]
        limits.append(f"пересчёт относится к наблюдениям набора: {ctx.base['variable']}, {ctx.base['entity']['product']}, "
                      f"{ctx.base['entity']['region']}, период {sc.span(ctx.current['observed_period'])} "
                      f"к периоду {sc.span(ctx.base['observed_period'])}")
    if ctx.pair is not None and any(o["synthetic"] for o in ctx.pair):
        limits.insert(0, SYNTHETIC_LIMIT)
    if ctx.pair is not None and any(not o["synthetic"] for o in ctx.pair):
        limits.insert(0, REAL_SOURCE_LIMIT if trusted is not None else REAL_UNCHECKED_LIMIT)
    limits += [SCOPE_LIMIT, NUMBER_ONLY_LIMIT]
    if ctx.superseded:
        limits.append(f"замещённые ревизии наблюдений в расчёт не входят: {ctx.superseded}")
    if ctx.categorical:
        limits.append(f"категориальные наблюдения в расчёт не входят: {ctx.categorical}")

    blocking = None
    if status == ax.NON_IDENTIFIABLE:
        stuck = [f"{a} = {axes[a]['result']}: {axes[a]['note']}" for a in ax.AXES
                 if axes[a]["result"] in (ax.FAIL, ax.NOT_ASSESSED)]
        lead, sel = "", ctx.selection
        if sel is not None and not sel.problems and not sel.single:              # коротко: чего не хватает; подробно — в оси охвата
            missing = sc.missing_text(sel)
            lead = (f"Данные набора не покрывают область утверждения, не хватает {missing}. " if missing
                    else "В периоде области несколько наблюдений, правило сведения их к одному значению не задано. ")
        blocking = lead + "Определённый вердикт невозможен. " + " | ".join(stuck)

    out_claim = claim                                                            # UPD-3: без определённого вердикта запись не меняется
    if status in (ax.SUPPORTED, ax.REFUTED):                                     # UPD-1, UPD-2
        out_claim = seal({**claim, "calculation_id": calc_rec["id"], "evidence_ids": [ev_rec["id"]],
                          "epistemic_status": "computed" if status == ax.SUPPORTED else "unverified"})
    verdict = _verdict(vid, claim, status, axes, as_of, limits=limits, assumptions=assumptions,
                       calc_id=calc_rec["id"] if calc_rec else None, ev_id=ev_rec["id"] if ev_rec else None,
                       data_basis=data_basis, blocking_reason=blocking)
    return {"claim": out_claim, "calculation": calc_rec, "evidence": ev_rec, "verdict": verdict, "status": status}


# ---------- документ целиком ----------

def verify_document(doc: dict, *, as_of: str | None = None, self_check: bool = True,
                    trusted: ax.Trusted | None = None) -> tuple[dict, list[dict]]:
    """Проверяет все подходящие утверждения передачи. Возвращает (выходной документ, отчёт по утверждениям).

    Отчёт: по записи на утверждение — {"claim_id", "action": "verified" | "skipped", "status", "reason"}.
    trusted — доверенная передача наблюдений для сверки несинтетических входов (правило SA-3).
    """
    if not isinstance(doc, dict) or "stream" not in doc:
        raise InputError("ожидается передача потока (handoff): объект с полями schema_version, stream, records")
    found = [str(i) for i in validate(doc)]
    if found:
        raise InputError("вход не проходит валидатор контрактов", found)

    if as_of is not None:
        try:
            datetime.strptime(as_of, "%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError):
            raise InputError(f"as_of={as_of!r}: ожидается время UTC вида 2026-11-12T10:00:00Z") from None

    records = doc["records"]
    observations = [r for r in records if r["type"] == "observation"]
    judged = {r["subject"]["id"] for r in records if r["type"] == "verdict" and r["subject"]["type"] == "claim"}
    taken = {r["id"] for r in records}
    out_records, report = [], []
    for record in records:
        if record["type"] != "claim":
            out_records.append(deepcopy(record))
            continue
        reason = skip_reason(record, judged)
        if reason is not None:
            out_records.append(deepcopy(record))
            report.append({"claim_id": record["id"], "action": "skipped", "status": None, "reason": reason})
            continue
        floor = default_as_of(record, observations)
        if as_of is not None and as_of < floor:
            raise InputError(f"as_of={as_of} раньше содержимого входа: для {record['id']} допустимо не раньше {floor}")
        result = verify_claim(deepcopy(record), observations, taken, as_of=as_of or floor, trusted=trusted)
        out_records += [r for r in (result["calculation"], result["evidence"], result["claim"], result["verdict"]) if r is not None]
        report.append({"claim_id": record["id"], "action": "verified", "status": result["status"], "reason": None})

    out = {"schema_version": SCHEMA_VERSION, "stream": "w4", "direction": "out",
           "note": f"PROOF ENGINE {VERSION}: расчёт, доказательство, утверждение и вердикт по правилам mc_proof/axes.md"}
    if "case" in doc:
        out["case"] = deepcopy(doc["case"])
    out["records"] = out_records
    if self_check:
        broken = [str(i) for i in validate(out)]
        if broken:
            raise EngineError("выход не прошёл валидатор контрактов: " + "; ".join(broken))
    return out, report
