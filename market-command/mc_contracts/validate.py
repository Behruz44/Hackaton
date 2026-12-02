"""Валидатор контрактов v0.

Запуск:
    python -m mc_contracts.validate bundle.json          # полный пакет
    python -m mc_contracts.validate w3.out.json          # передача потока (handoff)

Код возврата 0 — нарушений нет, 1 — есть. Каждая строка: КОД путь: сообщение.

Валидатор проверяет форму, ссылочную целостность, воспроизводимость расчётов,
правила статусов и логическую выводимость статусов из записей (R1–R7, S1–S3
в README). Он НЕ проверяет, верны ли экономические следствия гипотез и честно
ли получена выборка: это задачи независимого оценщика (W2) и проверки (W7).
"""
from __future__ import annotations

from itertools import combinations, product

import json
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import inf
from pathlib import Path

from jsonschema import Draft202012Validator

from . import calc
from .hashing import GENESIS, content_hash, entry_hash

SCHEMA_PATH = Path(__file__).with_name("contracts.schema.json")
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

CODES = (
    "E_SCHEMA", "E_DUP_ID", "E_HASH", "E_REF", "E_AVAIL", "E_PIT",
    "E_CALC_REQUIRED", "E_CALC_UNKNOWN_FN", "E_CALC_MISMATCH", "E_EPISTEMIC",
    "E_HYP_STATE", "E_MSR_STATE", "E_VERDICT_RULE",
    "E_JOURNAL_SEQ", "E_JOURNAL_CHAIN", "E_REVISION", "E_STOP", "E_UNJOURNALED", "E_BUDGET", "E_SCOPE",
)

AXES = ("source_authenticity", "data_quality", "formula_correctness",
        "statistical_sufficiency", "coverage_match", "causal_interpretation")
STAT_METHODS = {"exact_binomial", "exact_hypergeometric", "confidence_sequence"}
DIRECT_CLAIMS = {"descriptive_quantity", "threshold", "comparative"}
CLAIM_STATUSES = {"supported_within_limits", "refuted", "insufficient_evidence",
                  "non_identifiable", "depends_on_reading"}
QUESTION_STATUSES = {"resolved_within_limits", "insufficient_evidence",
                     "non_identifiable", "model_rejected"}
DETERMINATE = {"supported_within_limits", "resolved_within_limits"}
# Предпосылки, без которых статистическая гарантия метода не действует (S1).
REQUIRED_PRECONDITIONS = {
    "exact_hypergeometric": ("frame_committed_before_seed", "sample_matches_committed_draw",
                             "fixed_n_no_interim_looks", "reference_procedure_error_free"),
    "confidence_sequence": ("frame_committed_before_seed", "sample_matches_committed_draw",
                            "boundary_fixed_before_data", "reference_procedure_error_free"),
}
# Эти предпосылки протоколом выборки не проверяются: допустим статус declared, они обязаны быть названы.
MAY_BE_DECLARED = {"reference_procedure_error_free"}
JOURNAL_ACTION_FOR = {
    "observation": {"observation_added"},
    "claim": {"claim_stated"},
    "hypothesis": {"hypothesis_added"},
}


@dataclass(frozen=True)
class Issue:
    code: str
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.code} {self.path}: {self.message}"


def _sub_validator(defname: str) -> Draft202012Validator:
    return Draft202012Validator(
        {"$schema": SCHEMA["$schema"], "$ref": f"#/$defs/{defname}", "$defs": SCHEMA["$defs"]}
    )


_TOP = Draft202012Validator(SCHEMA)
_SUB = {name: _sub_validator(name) for name in (
    "observation", "calculation", "evidence", "claim", "hypothesis",
    "measurement", "verdict", "handoff")}


def _ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def _d(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _satisfies(formal: dict, x: float) -> bool:
    tol = formal["tolerance"]
    op = formal["operator"]
    if op == "in":
        lo, hi = formal["interval"]
        return lo - tol <= x <= hi + tol
    v = formal["value"]
    if op == "eq":
        return abs(x - v) <= tol
    if op == "le":
        return x <= v + tol
    return x >= v - tol


def validate(doc: dict) -> list[Issue]:
    """Проверяет полный пакет или передачу потока (определяется по наличию case)."""
    partial = isinstance(doc, dict) and "stream" in doc
    issues: list[Issue] = []

    def add(code: str, path: str, message: str) -> None:
        issues.append(Issue(code, path, message))

    # нечисла ломают канонизацию и сравнения: отклоняются до любых других проверок (находка W4)
    def bad_numbers(obj, path="$"):
        if isinstance(obj, float) and (obj != obj or obj in (inf, -inf)):
            add("E_SCHEMA", path, "NaN и бесконечность не допускаются")
        elif isinstance(obj, dict):
            for k, val in obj.items():
                bad_numbers(val, f"{path}/{k}")
        elif isinstance(obj, list):
            for j, val in enumerate(obj):
                bad_numbers(val, f"{path}[{j}]")

    bad_numbers(doc)
    if issues:
        return issues

    # ---------- 1. схема ----------
    top = _SUB["handoff"] if partial else _TOP
    for e in top.iter_errors(doc):
        add("E_SCHEMA", "/".join(map(str, e.absolute_path)) or "$", e.message)
    if issues:
        return issues
    for i, r in enumerate(doc["records"]):
        for e in _SUB[r["type"]].iter_errors(r):
            tail = "/".join(map(str, e.absolute_path))
            add("E_SCHEMA", f"records[{i}]({r.get('id')})" + (f"/{tail}" if tail else ""), e.message)
    if issues:
        return issues

    records = doc["records"]
    journal = [] if partial else doc["journal"]
    case = doc.get("case")

    # даты и метки времени должны быть настоящими, а не только совпадать с шаблоном
    def check_times(obj, path):
        if isinstance(obj, dict):
            for k, v in obj.items():
                check_times(v, f"{path}/{k}")
        elif isinstance(obj, list):
            for j, v in enumerate(obj):
                check_times(v, f"{path}[{j}]")
        elif isinstance(obj, str):
            try:
                if len(obj) == 20 and obj[10] == "T" and obj.endswith("Z"):
                    _ts(obj)
                elif len(obj) == 10 and obj[4] == "-" and obj[7] == "-" and obj[:4].isdigit():
                    _d(obj)
            except ValueError:
                add("E_SCHEMA", path, f"несуществующая дата или время: {obj}")

    check_times(doc, "$")
    if issues:
        return issues

    # ---------- 2. идентификаторы ----------
    recs: dict[str, dict] = {}
    seen: set[str] = set()
    extra_ids: list[tuple[str, str]] = []
    if case:
        extra_ids.append((case["id"], "case/id"))
        extra_ids += [(q["id"], "case/questions") for q in case["questions"]]
        extra_ids += [(f["id"], "case/declared_families") for f in case["declared_families"]]
    extra_ids += [(j["id"], f"journal[{i}]") for i, j in enumerate(journal)]
    for i, r in enumerate(records):
        if r["id"] in seen:
            add("E_DUP_ID", f"records[{i}]", f"повтор идентификатора {r['id']}")
        else:
            seen.add(r["id"])
            recs[r["id"]] = r
    for rid, path in extra_ids:
        if rid in seen:
            add("E_DUP_ID", path, f"повтор идентификатора {rid}")
        seen.add(rid)

    question_ids = {q["id"] for q in case["questions"]} if case else set()
    family_ids = {f["id"] for f in case["declared_families"]} if case else set()

    # ---------- 3. хеши ----------
    for i, r in enumerate(records):
        if content_hash(r) != r["content_hash"]:
            add("E_HASH", f"records[{i}]({r['id']})", "content_hash не соответствует содержимому")

    # ---------- ссылки ----------
    def ref(rid, types, path):
        """Возвращает запись или None; сообщает E_REF. Передача потока тоже обязана содержать все записи, на которые ссылается."""
        r = recs.get(rid)
        if r is None:
            add("E_REF", path, f"ссылка на отсутствующую запись {rid}")
            return None
        if r["type"] not in types:
            add("E_REF", path, f"{rid}: ожидался тип {sorted(types)}, найден {r['type']}")
            return None
        return r

    # ---------- 4. наблюдения ----------
    for r in records:
        if r["type"] != "observation":
            continue
        p = f"{r['id']}"
        basis, avail = r["availability_basis"], r["available_at"]
        end = _d(r["observed_period"]["end"])
        if _d(r["observed_period"]["start"]) > end:
            add("E_AVAIL", p, "начало периода наблюдения позже конца")
        if basis == "published_at":
            if r["published_at"] is None or avail != r["published_at"]:
                add("E_AVAIL", p, "basis=published_at требует available_at == published_at")
        elif basis == "declared_lag":
            lag = r["declared_lag_days"]
            if lag is None or _ts(avail).date() != end + timedelta(days=lag):
                add("E_AVAIL", p, "basis=declared_lag требует available_at == конец периода + declared_lag_days")
        elif avail != r["retrieved_at"]:
            add("E_AVAIL", p, "basis=retrieved_at требует available_at == retrieved_at")
        if _ts(avail).date() < end:
            add("E_AVAIL", p, "available_at раньше конца наблюдаемого периода")
        if r["retrieved_at"] < avail:
            add("E_AVAIL", p, "retrieved_at раньше available_at: данные получены до того, как стали доступны")
        if r["published_at"] is not None and r["retrieved_at"] < r["published_at"]:
            add("E_AVAIL", p, "retrieved_at раньше published_at")
        if r["supersedes"] is not None:
            prev = ref(r["supersedes"], {"observation"}, f"{p}/supersedes")
            if prev is not None and prev["revision"] >= r["revision"]:
                add("E_AVAIL", p, "ревизия должна быть больше ревизии замещаемого наблюдения")

    # ---------- 5. расчёты ----------
    values: dict[str, float] = {}
    visiting: set[str] = set()

    def eval_calc(cid: str):
        """Значение расчёта для зависимых проверок: пересчитанное, если возможно, иначе заявленное."""
        if cid in values:
            return values[cid]
        c = recs[cid]
        declared = c["output"]["value"]
        if cid in visiting:
            add("E_REF", cid, "циклическая зависимость расчётов")
            return declared
        visiting.add(cid)
        ins, ok = [], True
        for j, rid in enumerate(c["inputs"]):
            src = ref(rid, {"observation", "calculation"}, f"{cid}/inputs[{j}]")
            if src is None:
                ok = False
                continue
            if src["type"] == "observation":
                if src["value"] is None:
                    add("E_REF", f"{cid}/inputs[{j}]", f"{rid}: категориальное наблюдение не может быть входом расчёта")
                    ok = False
                    continue
                ins.append(src["value"])
                t = src["available_at"]
            else:
                ins.append(eval_calc(rid))
                t = src["as_of"]
            if t > c["as_of"]:
                add("E_PIT", cid, f"вход {rid} доступен с {t}, позже as_of расчёта {c['as_of']}")
        fn = c["function"]
        if not calc.known(fn["name"], fn["version"]):
            add("E_CALC_UNKNOWN_FN", cid, f"функции {fn['name']}@{fn['version']} нет в реестре")
            ok = False
        result = declared
        if ok:
            try:
                got = calc.compute(fn["name"], fn["version"], ins, c["params"])
            except calc.CalcError as exc:
                add("E_CALC_MISMATCH", cid, f"расчёт невыполним: {exc}")
            else:
                if not calc.close(declared, got):
                    add("E_CALC_MISMATCH", cid, f"заявлено {declared}, пересчёт даёт {got}")
                result = got
        visiting.discard(cid)
        values[cid] = result
        return result

    for r in records:
        if r["type"] == "calculation":
            eval_calc(r["id"])

    def obs_closure(ids) -> tuple[set[str], bool]:
        """Наблюдения, на которые транзитивно опираются записи; второй элемент — все ли ссылки найдены."""
        out: set[str] = set()
        complete = True
        stack, done = list(ids), set()
        while stack:
            rid = stack.pop()
            if rid in done:
                continue
            done.add(rid)
            r = recs.get(rid)
            if r is None:
                complete = False
            elif r["type"] == "observation":
                out.add(rid)
            elif r["type"] == "calculation":
                stack += r["inputs"]
            elif r["type"] == "evidence":
                stack += r["items"]
        return out, complete

    # ---------- производные факты: исходы измерений, согласованные гипотезы ----------
    hyps = [r for r in records if r["type"] == "hypothesis"]
    msrs = [r for r in records if r["type"] == "measurement"]

    def msr_labels(m):
        """Исходы выполненного знакового измерения: по пересчёту, иначе по записи."""
        if m["status"] != "executed" or m["resolution"]["type"] != "sign" or m["outcome"] is None:
            return None
        c = recs.get(m["outcome"]["calculation_id"])
        if (c is not None and c["type"] == "calculation" and c["function"]["name"] == "outcome_set_sign"
                and isinstance(values.get(c["id"]), int)):
            return calc.decode_sign_mask(values[c["id"]])
        return set(m["outcome"]["labels"])

    labels = {m["id"]: msr_labels(m) for m in msrs}

    def predicted(h, m):
        """Допустимые исходы гипотезы по переменной измерения; без объявленного следствия — все исходы."""
        for imp in h["implications"]:
            if imp["variable"] == m["variable"]:
                return set(imp["predicted"]), True
        return set(m["resolution"]["outcomes"]), False

    def is_proxy(m):
        """P1: измерение-заместитель записывается как сигнал и гипотез не исключает."""
        return m.get("indicator") == "proxy"

    def joint_problem(h):
        """D1: почему запись joint_implications некорректна; None — корректна или отсутствует."""
        ji = h.get("joint_implications")
        if not ji:
            return None
        variables = [imp["variable"] for imp in h["implications"]]
        if len(set(variables)) != len(variables):
            return None  # о повторе переменной сообщается отдельно
        if sorted(ji["variables"]) != sorted(variables):
            return "variables не совпадают с переменными следствий"
        if any(len(row) != len(ji["variables"]) for row in ji["allowed"]):
            return "строка allowed не той длины, что variables"
        for i, var in enumerate(ji["variables"]):
            want = set(next(imp["predicted"] for imp in h["implications"] if imp["variable"] == var))
            if {row[i] for row in ji["allowed"]} != want:
                return f"проекция allowed на {var} не равна predicted этой переменной"
        return None

    def joint_of(h):
        """D1: переменные гипотезы и множество допустимых сочетаний исходов по ним."""
        variables = [imp["variable"] for imp in h["implications"]]
        ji = h.get("joint_implications")
        shaped = (ji and len(set(variables)) == len(variables) and sorted(ji["variables"]) == sorted(variables)
                  and all(len(row) == len(variables) for row in ji["allowed"]))
        if shaped:  # при несовпадении проекции (E_HYP_STATE) дальнейший вывод идёт по объявленным строкам
            at = {var: i for i, var in enumerate(ji["variables"])}
            return variables, {tuple(row[at[var]] for var in variables) for row in ji["allowed"]}
        return variables, set(product(*[imp["predicted"] for imp in h["implications"]]))

    JOINT = {h["id"]: joint_of(h) for h in hyps}

    def consistent_with(h, ev):
        """D3: существует допустимое сочетание, согласованное со свидетельством ev (переменная -> исходы)."""
        variables, rows = JOINT[h["id"]]
        held = [(i, ev[var]) for i, var in enumerate(variables) if var in ev]
        return any(all(row[i] in labs for i, labs in held) for row in rows)

    def evidence_of(done):
        """D2: свидетельство выполненных прямых знаковых измерений из множества done."""
        ev: dict[str, set] = {}
        for m in msrs:
            got = labels[m["id"]] if m["id"] in done else None
            if got is None or is_proxy(m):
                continue
            ev[m["variable"]] = (ev[m["variable"]] & got) if m["variable"] in ev else set(got)
        return ev

    def refuters(h):
        """Выполненные прямые измерения, каждое из которых в одиночку противоречит следствию гипотезы."""
        out = []
        for m in msrs:
            got = labels[m["id"]]
            if got is None or is_proxy(m):
                continue
            want, declared = predicted(h, m)
            if declared and not (want & got):
                out.append(m)
        return out

    refuted_by = {h["id"]: refuters(h) for h in hyps}
    ev_now = evidence_of({m["id"] for m in msrs})
    excluded = {h["id"]: not consistent_with(h, ev_now) for h in hyps}

    # ---------- 6. доказательства ----------
    for r in records:
        if r["type"] == "evidence":
            for j, rid in enumerate(r["items"]):
                ref(rid, {"observation", "calculation"}, f"{r['id']}/items[{j}]")

    # ---------- 7. утверждения ----------
    for r in records:
        if r["type"] != "claim":
            continue
        p = r["id"]
        c = ref(r["calculation_id"], {"calculation"}, f"{p}/calculation_id") if r["calculation_id"] else None
        for j, rid in enumerate(r["evidence_ids"]):
            ref(rid, {"evidence"}, f"{p}/evidence_ids[{j}]")
        for j, rid in enumerate(r["hypothesis_ids"]):
            ref(rid, {"hypothesis"}, f"{p}/hypothesis_ids[{j}]")
        if r["quantitative"]:
            if r["formal"] is None:
                add("E_CALC_REQUIRED", p, "количественное утверждение без формальной записи (formal)")
            if r["calculation_id"] is None and r["epistemic_status"] != "unverified":
                add("E_CALC_REQUIRED", p, "количественное утверждение без ссылки на воспроизводимый расчёт")
        elif r["epistemic_status"] == "computed" and r["calculation_id"] is None:
            add("E_EPISTEMIC", p, "статус computed без расчёта")
        if r["epistemic_status"] == "observed" and not r["evidence_ids"]:
            add("E_EPISTEMIC", p, "статус observed без доказательств")
        if r["stated_by"]["kind"] == "system":
            if c is not None and c["as_of"] > r["stated_at"]:
                add("E_PIT", p, "системное утверждение сделано раньше, чем выполнен его расчёт")
            obs, _ = obs_closure(r["evidence_ids"])
            late = sorted(o for o in obs if recs[o]["available_at"] > r["stated_at"])
            if late:
                add("E_PIT", p, f"системное утверждение опирается на данные, недоступные на момент заявления: {late}")
            if (c is not None and r["quantitative"] and r["formal"] is not None
                    and r["claim_type"] in DIRECT_CLAIMS and not _satisfies(r["formal"], values[c["id"]])):
                add("E_CALC_MISMATCH", p, f"расчёт {c['id']} = {values[c['id']]} не соответствует заявленной величине")

    # ---------- 8. гипотезы ----------
    for r in records:
        if r["type"] != "hypothesis":
            continue
        p = r["id"]
        if case:
            for fid in r["model_family_ids"]:
                if fid not in family_ids:
                    add("E_REF", f"{p}/model_family_ids", f"семейство {fid} не объявлено в case")
        variables = [imp["variable"] for imp in r["implications"]]
        if len(variables) != len(set(variables)):
            add("E_HYP_STATE", p, "у гипотезы несколько следствий для одной переменной")
        el = r["eliminated_by"]
        if r["state"] == "eliminated":
            if el is None:
                add("E_HYP_STATE", p, "гипотеза исключена без указания наблюдения и следствия")
            else:
                for j, rid in enumerate(el["observation_ids"]):
                    ref(rid, {"observation"}, f"{p}/eliminated_by/observation_ids[{j}]")
                if el["implication_index"] is not None and el["implication_index"] >= len(r["implications"]):
                    add("E_HYP_STATE", p, "implication_index вне списка следствий")
        elif el is not None:
            add("E_HYP_STATE", p, f"eliminated_by задано при состоянии {r['state']}")
        problem = joint_problem(r)
        if problem:
            add("E_HYP_STATE", p, f"joint_implications: {problem}")
        against = refuted_by[r["id"]]
        if excluded[r["id"]] and r["state"] != "eliminated":
            cause = f"исход измерения {against[0]['id']} вне предсказанного множества" if against \
                else "исходы выполненных измерений вместе не входят в допустимые сочетания"
            add("E_HYP_STATE", p, f"{cause}: гипотеза должна быть исключена")
        if r["state"] == "eliminated" and el is not None:
            idx, cited = el["implication_index"], set(el["observation_ids"])
            if against:
                proven = idx is not None and idx < len(r["implications"]) and any(
                    m["variable"] == r["implications"][idx]["variable"]
                    and cited <= obs_closure([m["outcome"]["calculation_id"]])[0]
                    for m in against)
                if not proven and (idx is None or idx < len(r["implications"])):
                    add("E_HYP_STATE", p, "исключение не подтверждается: указанные наблюдения не противоречат указанному следствию")
            elif excluded[r["id"]]:
                own = {imp["variable"] for imp in r["implications"]}
                pool: set[str] = set()
                for m in msrs:
                    if labels[m["id"]] is not None and not is_proxy(m) and m["variable"] in own:
                        pool |= obs_closure([m["outcome"]["calculation_id"]])[0]
                if idx is not None or not cited or not cited <= pool:
                    add("E_HYP_STATE", p, "исключение совместными исходами: implication_index должен быть null, "
                                          "а наблюдения — из выполненных прямых измерений переменных гипотезы")
            else:
                add("E_HYP_STATE", p, "исключение не подтверждается: гипотеза согласована с выполненными прямыми измерениями")

    # ---------- 9. измерения ----------
    for r in records:
        if r["type"] != "measurement":
            continue
        p = r["id"]
        for j, d in enumerate(r["discriminates"]):
            for rid in d["pair"]:
                ref(rid, {"hypothesis"}, f"{p}/discriminates[{j}]")
        for j, rid in enumerate(r["result_observation_ids"]):
            ref(rid, {"observation"}, f"{p}/result_observation_ids[{j}]")
        sb = r["selection_basis"]
        if sb is not None:
            for j, rid in enumerate(sb["alternatives"]):
                ref(rid, {"measurement"}, f"{p}/selection_basis/alternatives[{j}]")
        st = r["status"]
        if (st == "unavailable") != (r["availability"] == "unavailable"):
            add("E_MSR_STATE", p, "status=unavailable и availability=unavailable должны совпадать")
        if st in ("selected", "executed") and sb is None:
            add("E_MSR_STATE", p, "измерение выбрано без обоснования выбора (selection_basis)")
        if st in ("candidate", "unavailable") and sb is not None:
            add("E_MSR_STATE", p, "обоснование выбора задано для невыбранного измерения")
        if st == "executed" and not r["result_observation_ids"]:
            add("E_MSR_STATE", p, "измерение выполнено без наблюдений-результатов")
        if st != "executed" and r["result_observation_ids"]:
            add("E_MSR_STATE", p, "наблюдения-результаты заданы для невыполненного измерения")
        res, out = r["resolution"], r["outcome"]
        if res["type"] == "sign":
            if not set(res["outcomes"]) <= set(calc.SIGN_BITS):
                add("E_MSR_STATE", p, "знаковое измерение допускает только исходы down, flat, up")
            if res["dead_zone"] is None or res["noise_halfwidth"] is None:
                add("E_MSR_STATE", p, "dead_zone и noise_halfwidth знакового измерения объявляются заранее")
        if st == "executed" and res["type"] == "sign":
            if out is None:
                add("E_MSR_STATE", p, "выполненное знаковое измерение без исхода (outcome)")
            else:
                oc = ref(out["calculation_id"], {"calculation"}, f"{p}/outcome")
                if oc is not None and oc["function"]["name"] != "outcome_set_sign":
                    add("E_MSR_STATE", p, "исход должен быть получен функцией outcome_set_sign")
                elif oc is not None:
                    if (oc["params"].get("dead_zone") != res["dead_zone"]
                            or oc["params"].get("noise_halfwidth") != res["noise_halfwidth"]):
                        add("E_MSR_STATE", p, "пороги расчёта исхода не совпадают с объявленными в измерении")
                    if isinstance(values[oc["id"]], int) and calc.decode_sign_mask(values[oc["id"]]) != set(out["labels"]):
                        add("E_CALC_MISMATCH", p, f"исходы {sorted(out['labels'])} не совпадают с расчётом {oc['id']}")
                    if not obs_closure([oc["id"]])[0] <= set(r["result_observation_ids"]):
                        add("E_MSR_STATE", p, "исход рассчитан не по наблюдениям-результатам этого измерения")
                if not set(out["labels"]) <= set(res["outcomes"]):
                    add("E_MSR_STATE", p, "исход вне объявленного списка исходов")
        elif out is not None:
            add("E_MSR_STATE", p, "исход задан для невыполненного или незнакового измерения")
        for j, d in enumerate(r["discriminates"]):
            a, b = recs.get(d["pair"][0]), recs.get(d["pair"][1])
            if a and b and a["type"] == b["type"] == "hypothesis":
                pa, pb = predicted(a, r)[0], predicted(b, r)[0]
                derived = "no" if pa == pb else "yes" if not (pa & pb) else "outcome_dependent"
                if d["separable"] != derived:
                    add("E_MSR_STATE", p, f"discriminates[{j}]: заявлено {d['separable']}, из следствий гипотез выводится {derived}")

    sign_variable: dict[str, str] = {}
    for r in msrs:
        if r["resolution"]["type"] == "sign":
            if r["variable"] in sign_variable:
                add("E_MSR_STATE", r["id"], f"переменная {r['variable']} уже измеряется знаковым измерением {sign_variable[r['variable']]}")
            else:
                sign_variable[r["variable"]] = r["id"]

    # ---------- 10. вердикты ----------
    verdicts = [r for r in records if r["type"] == "verdict"]
    superseded = {v["supersedes"] for v in verdicts if v["supersedes"]}
    live = [v for v in verdicts if v["id"] not in superseded]
    by_subject: dict[tuple, list[str]] = {}
    for v in live:
        by_subject.setdefault((v["subject"]["type"], v["subject"]["id"]), []).append(v["id"])
    for subj, ids in by_subject.items():
        if len(ids) > 1:
            add("E_VERDICT_RULE", subj[1], f"несколько действующих вердиктов по одному предмету: {sorted(ids)}")

    def verdict_basis(v) -> tuple[set[str], bool]:
        ids = list(v["calculation_ids"]) + list(v["evidence_ids"])
        if v["subject"]["type"] == "claim":
            cl = recs.get(v["subject"]["id"])
            if cl is None:
                return obs_closure(ids)[0], False
            ids += cl["evidence_ids"] + ([cl["calculation_id"]] if cl["calculation_id"] else [])
        return obs_closure(ids)

    def check_scope(v, claim):
        """C1: область утверждения задана, наблюдения основания лежат в ней и покрывают оба периода."""
        p = v["id"]
        scope = (claim["formal"] or {}).get("scope")
        if scope is None:
            add("E_SCOPE", p, f"вердикт {v['status']} по утверждению {claim['id']} без области утверждения (formal.scope)")
            return
        periods = [("period", scope["period"])] + ([("base_period", scope["base_period"])] if scope["base_period"] else [])

        def inside(o, per):
            return per["start"] <= o["observed_period"]["start"] and o["observed_period"]["end"] <= per["end"]

        basis, _ = verdict_basis(v)
        outside = []
        for oid in sorted(basis):
            o = recs[oid]
            if (o["variable"] != scope["variable"] or o["entity"]["region"] not in scope["regions"]
                    or (scope["product"] is not None and o["entity"]["product"] != scope["product"])
                    or not any(inside(o, per) for _, per in periods)):
                outside.append(oid)
        if outside:
            add("E_SCOPE", p, f"наблюдения основания вне области утверждения: {outside[:5]}"
                              + (f" и ещё {len(outside) - 5}" if len(outside) > 5 else ""))
        for name, per in periods:
            for region in scope["regions"]:
                spans = sorted((_d(recs[o]["observed_period"]["start"]), _d(recs[o]["observed_period"]["end"]))
                               for o in basis if o not in outside and recs[o]["entity"]["region"] == region
                               and inside(recs[o], per))
                reached = _d(per["start"])
                for start, end in spans:
                    if start > reached:
                        break
                    reached = max(reached, end + timedelta(days=1))
                if reached <= _d(per["end"]):
                    add("E_SCOPE", p, f"наблюдения региона {region} не покрывают {name} "
                                      f"{per['start']}..{per['end']}: нет данных с {reached.isoformat()}")

    for v in verdicts:
        p = v["id"]
        st, subj = v["status"], v["subject"]
        claim = None
        if subj["type"] == "claim":
            if not subj["id"].startswith("clm_"):
                add("E_REF", f"{p}/subject", "предмет типа claim должен ссылаться на clm_*")
            else:
                claim = ref(subj["id"], {"claim"}, f"{p}/subject")
            if st not in CLAIM_STATUSES:
                add("E_VERDICT_RULE", p, f"статус {st} недопустим для утверждения")
        else:
            if not subj["id"].startswith("q_"):
                add("E_REF", f"{p}/subject", "предмет типа question должен ссылаться на q_*")
            elif case and subj["id"] not in question_ids:
                add("E_REF", f"{p}/subject", f"вопрос {subj['id']} не объявлен в case")
            if st not in QUESTION_STATUSES:
                add("E_VERDICT_RULE", p, f"статус {st} недопустим для вопроса")
        calcs = [ref(rid, {"calculation"}, f"{p}/calculation_ids[{j}]") for j, rid in enumerate(v["calculation_ids"])]
        for j, rid in enumerate(v["evidence_ids"]):
            ref(rid, {"evidence"}, f"{p}/evidence_ids[{j}]")
        for j, rid in enumerate(v["measurements_that_would_identify"]):
            ref(rid, {"measurement"}, f"{p}/measurements_that_would_identify[{j}]")

        wws, ec, axes = v["what_would_suffice"], v["error_control"], v["axes"]

        if st in DETERMINATE:
            bad = [a for a in AXES if axes[a]["result"] in ("fail", "not_assessed")]
            if bad:
                add("E_VERDICT_RULE", p, f"определённый вердикт при непройденных или непроверенных осях: {bad}")
            if not v["limits"]:
                add("E_VERDICT_RULE", p, "вердикт «в пределах ограничений» без перечня ограничений")
            if ec["method"] == "none":
                add("E_VERDICT_RULE", p, "определённый вердикт без метода контроля ошибки")
            if ec["method"] in STAT_METHODS and (ec["alpha"] is None or not ec["prespecified"]):
                add("E_VERDICT_RULE", p, "статистический вердикт требует alpha и заранее зафиксированного протокола")
            if wws is not None or v["blocking_reason"] is not None:
                add("E_VERDICT_RULE", p, "определённый вердикт не содержит what_would_suffice и blocking_reason")
        if st == "resolved_within_limits" and v["answer"] is None:
            add("E_VERDICT_RULE", p, "resolved_within_limits без ответа (answer)")
        if st != "resolved_within_limits" and v["answer"] is not None:
            add("E_VERDICT_RULE", p, "поле answer допустимо только при resolved_within_limits")
        if st == "refuted":
            if not v["calculation_ids"] and not any(axes[a]["result"] == "fail" for a in AXES):
                add("E_VERDICT_RULE", p, "refuted без расчёта и без непройденной оси")
        if st == "insufficient_evidence":
            if wws is None or (not wws["measurement_ids"] and wws["required_n"] is None):
                add("E_VERDICT_RULE", p, "insufficient_evidence обязан указать, каких данных хватило бы")
            if v["blocking_reason"] is not None:
                add("E_VERDICT_RULE", p, "insufficient_evidence не совмещается с blocking_reason (это статус non_identifiable)")
        elif wws is not None and st not in DETERMINATE:
            add("E_VERDICT_RULE", p, f"what_would_suffice задано при статусе {st}")
        if st in ("non_identifiable", "model_rejected"):
            if v["blocking_reason"] is None:
                add("E_VERDICT_RULE", p, f"{st} обязан назвать блокирующую причину")
        elif v["blocking_reason"] is not None and st not in DETERMINATE and st != "insufficient_evidence":
            add("E_VERDICT_RULE", p, f"blocking_reason задано при статусе {st}")
        if st == "depends_on_reading" and claim is not None and len(claim["readings"]) < 2:
            add("E_VERDICT_RULE", p, "depends_on_reading требует не менее двух прочтений утверждения")

        pre = {x["name"]: x for x in ec["preconditions"]}
        if len(pre) != len(ec["preconditions"]):
            add("E_VERDICT_RULE", p, "предпосылка гарантии указана дважды")
        for x in ec["preconditions"]:
            if x["status"] == "verified" and x["evidence_ref"] is None:
                add("E_VERDICT_RULE", p, f"предпосылка {x['name']} помечена verified без evidence_ref")
        guarantee_ok = None  # None — метод не статистический
        if ec["method"] in REQUIRED_PRECONDITIONS:
            need = REQUIRED_PRECONDITIONS[ec["method"]]
            absent = [n for n in need if n not in pre]
            if absent:
                add("E_VERDICT_RULE", p, f"не указаны предпосылки гарантии: {absent}")
            guarantee_ok = not absent and all(
                pre[n]["status"] == "verified" or (n in MAY_BE_DECLARED and pre[n]["status"] == "declared")
                for n in need)
        elif ec["method"] == "exact_binomial":
            guarantee_ok = bool(pre) and all(x["status"] in ("verified", "declared") for x in pre.values())
        if guarantee_ok is False and st in ("supported_within_limits", "refuted", "resolved_within_limits"):
            add("E_VERDICT_RULE", p, "статистическая гарантия неприменима: предпосылки не проверены или нарушены")
        if ec["method"] == "exact_hypergeometric" and claim is not None and claim["claim_type"] == "detector_performance":
            by_fn: dict[str, list] = {}
            for c in calcs:
                if c is not None:
                    by_fn.setdefault(c["function"]["name"], []).append(c)
            ps, pr = by_fn.get("hypergeom_support_pvalue", []), by_fn.get("hypergeom_refute_pvalue", [])
            if len(ps) != 1 or len(pr) != 1 or ec["alpha"] is None:
                add("E_VERDICT_RULE", p, "вердикт по детектору ссылается ровно на одно p-значение поддержки, одно опровержения и задаёт alpha")
            else:
                level = ec["alpha"] / ec["family_size"]
                p_s, p_r = values[ps[0]["id"]], values[pr[0]["id"]]
                derived = ("insufficient_evidence" if not guarantee_ok
                           else "supported_within_limits" if p_s <= level
                           else "refuted" if p_r <= level else "insufficient_evidence")
                if st != derived:
                    add("E_VERDICT_RULE", p, f"статус {st} не следует из расчётов и предпосылок: должен быть {derived}")
                # Порог обоих p-значений должен быть выведен из заявленной величины: иначе расчёты проверяют другое утверждение.
                formal = claim["formal"]
                thresholds = {i for pc in (ps[0], pr[0]) for i in pc["inputs"]
                              if i in recs and recs[i]["type"] == "calculation"
                              and recs[i]["function"]["name"] == "fnr_threshold_count"}
                if formal is not None:
                    if len(thresholds) != 1:
                        add("E_CALC_MISMATCH", p, "p-значения поддержки и опровержения должны использовать один расчёт порога fnr_threshold_count")
                    else:
                        tau = recs[next(iter(thresholds))]["params"].get("tau")
                        if formal["operator"] != "le" or formal["value"] is None or tau is None or not calc.close(tau, formal["value"]):
                            add("E_CALC_MISMATCH", p,
                                f"порог tau={tau} расчёта не равен заявленной величине утверждения {claim['id']}: расчёты проверяют другое утверждение")

        if wws is not None:
            for j, rid in enumerate(wws["measurement_ids"]):
                ref(rid, {"measurement"}, f"{p}/what_would_suffice/measurement_ids[{j}]")
            if wws["required_n"] is not None:
                if wws["required_n_calculation_id"] is None:
                    add("E_CALC_REQUIRED", p, "required_n без ссылки на воспроизводимый расчёт")
                else:
                    rc = ref(wws["required_n_calculation_id"], {"calculation"}, f"{p}/what_would_suffice")
                    if rc is not None and not calc.close(values[rc["id"]], wws["required_n"]):
                        add("E_CALC_MISMATCH", p, f"required_n={wws['required_n']} не совпадает с расчётом {values[rc['id']]}")

        if claim is not None and st == "supported_within_limits":
            if claim["epistemic_status"] not in ("observed", "computed", "model_estimate"):
                add("E_EPISTEMIC", p, f"поддержано утверждение со статусом {claim['epistemic_status']}")
            if claim["quantitative"]:
                if claim["calculation_id"] is None or claim["calculation_id"] not in v["calculation_ids"]:
                    add("E_VERDICT_RULE", p, "вердикт не ссылается на расчёт количественного утверждения")
                elif (claim["claim_type"] in DIRECT_CLAIMS and claim["formal"] is not None
                      and claim["calculation_id"] in values
                      and not _satisfies(claim["formal"], values[claim["calculation_id"]])):
                    add("E_VERDICT_RULE", p, "поддержано утверждение, которому противоречит пересчёт")
            if claim["claim_type"] == "detector_performance" and ec["method"] not in STAT_METHODS:
                add("E_VERDICT_RULE", p, "качество детектора поддерживается только статистическим методом с контролем ошибки")

        if (claim is not None and st == "refuted" and claim["quantitative"] and claim["claim_type"] in DIRECT_CLAIMS
                and claim["formal"] is not None and claim["calculation_id"] in values
                and _satisfies(claim["formal"], values[claim["calculation_id"]])
                and not any(axes[a]["result"] == "fail" for a in AXES)):
            add("E_VERDICT_RULE", p, "опровергнуто утверждение, которое пересчёт подтверждает, и ни одна ось не провалена")

        if (claim is not None and claim["claim_type"] in DIRECT_CLAIMS
                and (st == "supported_within_limits"
                     or (st == "refuted" and axes["coverage_match"]["result"] != "fail"))):
            # 0.3.1: опровержение обязано быть посчитано по данным области, какие бы оси ни были провалены,
            # кроме случая, когда провалена сама ось соответствия охвата
            check_scope(v, claim)

        for c in calcs:
            if c is not None and c["as_of"] > v["issued_at"]:
                add("E_PIT", p, f"расчёт {c['id']} выполнен позже выдачи вердикта")
        basis, complete = verdict_basis(v)
        late = sorted(o for o in basis if recs[o]["available_at"] > v["issued_at"])
        if late:
            add("E_PIT", p, f"вердикт опирается на данные, недоступные на момент выдачи: {late}")
        if complete:
            flags = {recs[o]["synthetic"] for o in basis}
            expected = "none" if not flags else "mixed" if len(flags) == 2 else "synthetic" if True in flags else "real"
            if v["data_basis"] != expected:
                add("E_EPISTEMIC", p, f"data_basis={v['data_basis']}, по составу наблюдений должно быть {expected}")

        if v["supersedes"] is not None:
            old = ref(v["supersedes"], {"verdict"}, f"{p}/supersedes")
            if old is not None and old["subject"] != subj:
                add("E_VERDICT_RULE", p, "пересмотр вердикта по другому предмету")

    # S2: семейство прогонов — все статистические вердикты одного утверждения делят один уровень alpha
    runs: dict[str, list] = {}
    for v in verdicts:
        if v["subject"]["type"] == "claim" and v["error_control"]["method"] in STAT_METHODS:
            runs.setdefault(v["subject"]["id"], []).append(v)
    for cid, vs in sorted(runs.items()):
        alphas = {v["error_control"]["alpha"] for v in vs}
        share = sum(1 / v["error_control"]["family_size"] for v in vs)
        if len(vs) > 1 and len(alphas) != 1:
            add("E_VERDICT_RULE", cid, f"статистические вердикты одного утверждения объявляют разные alpha: {sorted(map(str, alphas))}")
        if share > 1 + 1e-9:
            add("E_VERDICT_RULE", cid, f"семейство прогонов: сумма 1/family_size по {len(vs)} статистическим вердиктам равна "
                                       f"{share:.4g} > 1 — суммарный уровень ошибки превышает объявленный alpha")

    if not partial:
        # ---------- 11. журнал ----------
        prev = GENESIS
        for i, j in enumerate(journal):
            p = f"journal[{i}]({j['id']})"
            if j["seq"] != i + 1:
                add("E_JOURNAL_SEQ", p, f"ожидался seq={i + 1}, найден {j['seq']}")
            if i and j["at"] < journal[i - 1]["at"]:
                add("E_JOURNAL_SEQ", p, "время записи раньше предыдущей")
            if j["prev_hash"] != prev:
                add("E_JOURNAL_CHAIN", p, "prev_hash не совпадает с хешем предыдущей записи")
            if entry_hash(j) != j["entry_hash"]:
                add("E_JOURNAL_CHAIN", p, "entry_hash не соответствует содержимому записи")
            prev = j["entry_hash"]
            for rid in j["refs"]:
                if rid.startswith("q_"):
                    if rid not in question_ids:
                        add("E_REF", p, f"вопрос {rid} не объявлен в case")
                elif rid not in recs:
                    add("E_REF", p, f"ссылка на отсутствующую запись {rid}")
            if (j["action"] == "stopped") != (j["stop_condition"] is not None):
                add("E_STOP", p, "stop_condition задаётся только и обязательно при действии stopped")
            if j["action"] == "stopped" and i != len(journal) - 1:
                add("E_STOP", p, "запись stopped должна быть последней")

        def entries(action: str, rid: str) -> list[int]:
            return [i for i, j in enumerate(journal) if j["action"] == action and rid in j["refs"]]

        for r in records:
            rid, t = r["id"], r["type"]
            if t in JOURNAL_ACTION_FOR:
                if not any(entries(a, rid) for a in JOURNAL_ACTION_FOR[t]):
                    add("E_UNJOURNALED", rid, f"запись типа {t} не отражена в журнале")
            if t == "hypothesis" and r["state"] == "eliminated" and not entries("hypothesis_eliminated", rid):
                add("E_UNJOURNALED", rid, "исключение гипотезы не отражено в журнале")
            if t == "measurement" and r["status"] in ("selected", "executed"):
                sel = entries("measurement_selected", rid)
                if not sel:
                    add("E_UNJOURNALED", rid, "выбор измерения не отражён в журнале")
                if r["status"] == "executed":
                    ex = entries("measurement_executed", rid)
                    if not ex:
                        add("E_UNJOURNALED", rid, "выполнение измерения не отражено в журнале")
                    elif sel and ex[0] < sel[0]:
                        add("E_MSR_STATE", rid, "измерение выполнено раньше, чем обоснован его выбор")
            if t == "verdict":
                action = "verdict_revised" if r["supersedes"] else "verdict_issued"
                mine = entries(action, rid)
                if not mine:
                    add("E_UNJOURNALED", rid, f"вердикт не отражён в журнале действием {action}")
                if r["supersedes"] and r["supersedes"] in recs and recs[r["supersedes"]]["type"] == "verdict":
                    old = recs[r["supersedes"]]
                    new_obs, _ = verdict_basis(r)
                    old_obs, _ = verdict_basis(old)
                    old_at = (entries("verdict_issued", old["id"]) + entries("verdict_revised", old["id"]) or [-1])[0]
                    new_at = mine[0] if mine else len(journal)
                    corrected = any(old_at < i <= new_at for i in entries("error_corrected", old["id"]))
                    if not (new_obs - old_obs) and not corrected:
                        add("E_REVISION", rid, "вердикт пересмотрен без новых наблюдений и без записи error_corrected")

    # ---------- 12. вывод статуса по вопросу из записей (R1–R7) ----------
    if case is None:
        return issues
    budget = case["budget"]
    sign_msrs = [m for m in msrs if m["resolution"]["type"] == "sign"]
    executed_now = {m["id"] for m in msrs if m["status"] == "executed"}

    def spent_by(done):
        return sum(m["cost"]["amount"] for m in msrs
                   if m["id"] in done and budget is not None and m["cost"]["unit"] == budget["unit"])

    if budget is not None:
        for m in sign_msrs:
            if m["cost"]["unit"] != budget["unit"]:
                add("E_BUDGET", m["id"], "стоимость знакового измерения задана не в единице бюджета")
        if spent_by(executed_now) > budget["amount"]:
            add("E_BUDGET", "case/budget", f"стоимость выполненных измерений {spent_by(executed_now)} превышает бюджет {budget['amount']}")

    answer_class: dict[str, dict[str, str]] = {}
    for q in case["questions"]:
        cls: dict[str, str] = {}
        for a in q["answers"]:
            for hid in a["hypothesis_ids"]:
                if hid not in recs or recs[hid]["type"] != "hypothesis":
                    if not partial:
                        add("E_REF", f"case/questions({q['id']})", f"ответ {a['label']} ссылается на отсутствующую гипотезу {hid}")
                elif hid in cls:
                    add("E_REF", f"case/questions({q['id']})", f"гипотеза {hid} отнесена к двум ответам")
                else:
                    cls[hid] = a["label"]
        answer_class[q["id"]] = cls

    def derive(q, done):
        """Статус и условие остановки по правилам R1–R7, RP редакции 0.3.0 для измерений из множества done."""
        cls = answer_class[q["id"]]
        if not cls:
            return None
        ev = evidence_of(done)
        open_: dict[str, tuple] = {}                    # D4: измерение, возможные исходы, вид
        for m in sign_msrs:
            got = labels[m["id"]] if m["id"] in done else None
            outcomes = set(m["resolution"]["outcomes"])
            if got is None:
                open_[m["id"]] = (m, outcomes, "pending")
            elif is_proxy(m):
                open_[m["id"]] = (m, outcomes, "proxy")
            elif len(got) > 1:
                open_[m["id"]] = (m, set(got), "noisy")

        alive = [h for h in hyps if h["id"] in cls and consistent_with(h, ev)]
        if not alive:
            return {"status": "model_rejected", "stop": "model_rejected"}                                  # R1
        answers = {cls[h["id"]] for h in alive}
        if len(answers) == 1:
            return {"status": "resolved_within_limits", "stop": "protocol_complete", "answer": answers.pop()}  # R2

        def narrowed(assign):
            e = dict(ev)
            for mid, lab in assign:
                e[open_[mid][0]["variable"]] = {lab}
            return e

        def sufficient(S):                              # D5
            for profile in product(*[sorted(open_[i][1]) for i in S]):
                e = narrowed(zip(S, profile))
                if len({cls[h["id"]] for h in alive if consistent_with(h, e)}) == 1:
                    return True
            return False

        minimal: list[tuple] = []                       # D6: минимальные по включению достаточные наборы
        order = sorted(open_)
        for size in range(1, len(order) + 1):
            for S in combinations(order, size):
                if not any(set(k) <= set(S) for k in minimal) and sufficient(S):
                    minimal.append(S)
        mstar = {i for S in minimal for i in S}

        pairs = [(a, b) for i, a in enumerate(alive) for b in alive[i + 1:] if cls[a["id"]] != cls[b["id"]]]

        def admissible(h, mid):                         # D7
            return frozenset(lab for lab in open_[mid][1] if consistent_with(h, narrowed([(mid, lab)])))

        def informative(mid):
            return any(admissible(a, mid) != admissible(b, mid) for a, b in pairs)

        remaining = inf if budget is None else budget["amount"] - spent_by(done)
        public = {i for i, (m, _, kind) in open_.items() if kind == "pending" and m["availability"] == "available_public"}
        candidates = {i for i in public if open_[i][0]["cost"]["amount"] <= remaining and (i in mstar or informative(i))}
        if candidates:
            return {"status": "continue", "next": candidates}                                               # R3
        if not mstar:
            return {"status": "non_identifiable", "stop": "non_identifiable", "identify": set()}           # R7
        kinds = {open_[i][2] for i in mstar}
        if mstar & public:
            return {"status": "insufficient_evidence", "stop": "budget_exhausted", "suffice": mstar}       # R4
        if "noisy" in kinds:
            return {"status": "insufficient_evidence", "stop": "noise_limited", "suffice": mstar}          # R5
        if "proxy" in kinds:
            return {"status": "insufficient_evidence", "stop": "proxy_limited", "suffice": mstar}          # RP
        return {"status": "non_identifiable", "stop": "data_unavailable", "identify": mstar}               # R6

    def check_question_verdict(v, d):
        if d["status"] == "continue":
            add("E_VERDICT_RULE", v["id"], f"вердикт выдан, хотя в пределах бюджета доступно информативное измерение {sorted(d['next'])}")
            return
        if v["status"] != d["status"]:
            add("E_VERDICT_RULE", v["id"], f"статус {v['status']} не следует из записей: по гипотезам и измерениям должен быть {d['status']}")
            return
        if d["status"] == "resolved_within_limits" and v["answer"] != d["answer"]:
            add("E_VERDICT_RULE", v["id"], f"ответ {v['answer']!r} не совпадает с выводимым {d['answer']!r}")
        if d["status"] == "insufficient_evidence" and v["what_would_suffice"] is not None:
            named = set(v["what_would_suffice"]["measurement_ids"])
            if named != d["suffice"]:
                add("E_VERDICT_RULE", v["id"], f"what_would_suffice.measurement_ids должен равняться каноническому списку {sorted(d['suffice'])}")
        if d["status"] == "non_identifiable":
            named = set(v["measurements_that_would_identify"])
            if d["identify"] and named != d["identify"]:
                add("E_VERDICT_RULE", v["id"], f"measurements_that_would_identify должен равняться каноническому списку {sorted(d['identify'])}")
            if not d["identify"] and named:
                add("E_VERDICT_RULE", v["id"], "ответ недостижим ни при каком исходе оставшихся измерений: список measurements_that_would_identify должен быть пуст")

    stops = [j for j in journal if j["action"] == "stopped"]
    live_q = {v["subject"]["id"]: v for v in live if v["subject"]["type"] == "question"}
    derived_stops: set[str] = set()
    for q in case["questions"]:
        d = derive(q, executed_now)
        if d is None:
            continue
        if d["status"] == "continue":
            if stops:
                add("E_STOP", "journal", f"преждевременная остановка по {q['id']}: в пределах бюджета доступно информативное измерение {sorted(d['next'])}")
            elif partial and doc.get("stop_condition") is not None:
                # 0.3.2 (находка W7 Q59): передача объявляет остановку, хотя правило R3 требует продолжать
                add("E_STOP", "stop_condition", f"преждевременная остановка по {q['id']}: в пределах бюджета доступно измерение {sorted(d['next'])}")
        else:
            derived_stops.add(d["stop"])
        if q["id"] in live_q:
            check_question_verdict(live_q[q["id"]], d)

    # пересмотренный вердикт обязан был следовать из записей на момент своего выпуска
    if not partial:
        questions = {q["id"]: q for q in case["questions"]}
        for v in verdicts:
            if v["id"] not in superseded or v["subject"]["type"] != "question" or v["subject"]["id"] not in questions:
                continue
            issued = entries("verdict_issued", v["id"]) + entries("verdict_revised", v["id"])
            if not issued:
                continue
            done = {m["id"] for m in msrs if any(i < issued[0] for i in entries("measurement_executed", m["id"]))}
            d = derive(questions[v["subject"]["id"]], done)
            if d is not None:
                check_question_verdict(v, d)

    if partial and doc.get("stop_condition") is not None:
        cond = doc["stop_condition"]
        allowed = (derived_stops - {"protocol_complete"}) or derived_stops
        if allowed and cond not in allowed:
            add("E_STOP", "stop_condition", f"stop_condition={cond}, из записей выводится {sorted(allowed)}")
    if stops:
        missing = sorted(question_ids - set(live_q))
        if missing:
            add("E_STOP", "journal", f"остановка без действующего вердикта по вопросам: {missing}")
        cond = stops[-1]["stop_condition"]
        allowed = (derived_stops - {"protocol_complete"}) or derived_stops
        if cond is not None and allowed and cond not in allowed:
            add("E_STOP", "journal", f"stop_condition={cond}, из записей выводится {sorted(allowed)}")

    return issues


def codes(doc: dict) -> set[str]:
    return {i.code for i in validate(doc)}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    doc = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    found = validate(doc)
    for issue in found:
        print(issue)
    if not found:
        print("OK")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
