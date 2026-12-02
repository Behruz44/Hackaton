"""python -m mc_verify.differential → evidence/w7/differential.json

Сравнивает множество кодов mc_verify с множеством кодов валидатора-чёрного-ящика и с expected.json
на каждом файле fixtures/valid, fixtures/invalid, fixtures/streams. Каждое расхождение получает
разбор из ANALYSIS; расхождение без разбора помечается «не разобрано» и роняет тест.
"""
import copy
import hashlib
import json
import sys
from pathlib import Path

from .blackbox import ROOT, run_validator_doc, run_validator_file
from .canon import rechain_journal, rehash_records
from .checker import NOT_IMPLEMENTED, check_document, check_file

FIX = ROOT / "fixtures"
OUT = ROOT / "evidence" / "w7" / "differential.json"


def _load(p):
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def probe_r3_verdict_without_stop():
    """Минимальный пример к разбору E_STOP__premature_stop...: R3 выполняется, остановки нет, вердикт по вопросу есть."""
    d = _load(FIX / "valid" / "bundle_valid.json")
    for r in d["records"]:
        if r["id"] == "msr_firm_margin":
            r["availability"] = "available_public"
    d["journal"] = [e for e in d["journal"] if e["action"] != "stopped"]
    rehash_records(d)
    rechain_journal(d)
    return d


def _probe(base, edit, rechain=True):
    def fn():
        d = _load(FIX / base)
        edit(d)
        rehash_records(d)
        if rechain and "journal" in d:
            rechain_journal(d)
        return d
    return fn


def _rec(d, rid):
    return next(r for r in d["records"] if r["id"] == rid)


def _drop(d, rid):
    d["records"] = [r for r in d["records"] if r["id"] != rid]


def _set(d, rid, path, value):
    o = _rec(d, rid)
    for k in path[:-1]:
        o = o[k]
    o[path[-1]] = value


def _lag0(d):
    o = _rec(d, "obs_price_a_oct")
    o["declared_lag_days"], o["available_at"] = 0, "2026-10-31T00:00:00Z"


def _external_claim_no_calc(d):
    c = copy.deepcopy(_rec(d, "clm_index"))
    c.update(id="clm_probe_external", stated_by={"kind": "external", "name": "probe"}, epistemic_status="unverified", calculation_id=None)
    d["records"].append(c)
    d["journal"][2]["refs"].append("clm_probe_external")


# Минимальные примеры для неоднозначных мест: одна правка корректного файла, хеши пересчитаны.
PROBES = {
    "probe_r3_verdict_without_stop": (
        probe_r3_verdict_without_stop,
        "bundle_valid.json: msr_firm_margin.availability requires_request → available_public; запись stopped удалена",
        "E_VERDICT_RULE (README 0.2.1, Q1)"),
    "probe_handoff_missing_ref": (
        _probe("streams/w3.out.base.json", lambda d: _drop(d, "obs_price_a_oct")),
        "w3.out.base.json: удалено наблюдение obs_price_a_oct, на которое ссылаются расчёты и доказательства",
        "E_REF (README 0.2.1, Q8)"),
    "probe_external_quantitative_claim_without_calc": (
        _probe("valid/bundle_valid.json", _external_claim_no_calc),
        "bundle_valid.json: добавлено внешнее непроверенное количественное утверждение без calculation_id и без вердикта",
        "нарушения нет: unverified может не иметь расчёта (README 0.2.1, Q9)"),
    "probe_claim_tolerance_absolute": (
        _probe("valid/bundle_valid.json", lambda d: _set(d, "clm_index", ["formal", "value"], 114.7)),
        "bundle_valid.json: clm_index (системное) formal.value 114.56 → 114.7 при tolerance 0.01 (абсолютное отклонение 0.136, относительное 0.0012)",
        "E_CALC_MISMATCH: tolerance — абсолютный допуск (README 0.2.1, Q10)"),
    "probe_available_at_equal_period_end": (
        _probe("valid/bundle_valid.json", _lag0),
        "bundle_valid.json: obs_price_a_oct declared_lag_days 10 → 0, available_at = 2026-10-31T00:00:00Z (дата end)",
        "нарушения нет: конец периода — дата end, 00:00 UTC (README 0.2.1, Q11)"),
    "probe_budget_other_unit": (
        _probe("valid/bundle_valid.json", lambda d: _set(d, "msr_wholesale_cost", ["cost", "unit"], "записей")),
        "bundle_valid.json: стоимость выполненного msr_wholesale_cost в единице «записей», бюджет в «условных единицах»",
        "E_BUDGET: стоимость знакового измерения — в единице бюджета (README 0.2.1, Q12)"),
    "probe_consistent_without_tests": (
        _probe("streams/w3.in.base.json", lambda d: _set(d, "hyp_cost", ["state"], "consistent")),
        "w3.in.base.json: hyp_cost open → consistent, хотя ни одно измерение не выполнено",
        "нарушения нет: допустимы open и consistent (README 0.2.1, Q13)"),
    "probe_retrieved_before_available": (
        _probe("valid/bundle_valid.json", lambda d: _set(d, "obs_price_a_oct", ["retrieved_at"], "2026-11-09T00:00:00Z")),
        "bundle_valid.json: obs_price_a_oct (basis=declared_lag, available_at 2026-11-10) retrieved_at → 2026-11-09T00:00:00Z",
        "E_AVAIL (README 0.2.1, Q6)"),
    "probe_status_vs_availability": (
        _probe("valid/bundle_valid.json", lambda d: _set(d, "msr_firm_margin", ["status"], "unavailable")),
        "bundle_valid.json: msr_firm_margin.status candidate → unavailable при availability = requires_request",
        "E_MSR_STATE (README 0.2.1, Q2)"),
}

ANALYSIS = {
    "E_STOP__premature_stop_with_affordable_measurement.json": {
        "class": "предполагаемая ошибка валидатора (непоследовательность); expected.json перечисляет только E_STOP",
        "difference": "mc_verify сообщает E_STOP и E_VERDICT_RULE (вердикт vrd_cost_only выпущен при выполненном R3); валидатор и expected.json — только E_STOP",
        "readme_quote": "R3 | Есть невыполненное информативное измерение с `available_public` и стоимостью в пределах остатка бюджета | остановка и вердикт запрещены | —",
        "reading_mc_verify": "запрещены и остановка, и вердикт по вопросу: вердикт при R3 — E_VERDICT_RULE, остановка при R3 — E_STOP; оба нарушения независимы",
        "reading_validator": "в этом файле при R3 сообщается только остановка (E_STOP)",
        "why_validator_suspected": "на минимальном примере probe_r3_verdict_without_stop (то же состояние записей, но без записи stopped) валидатор сам сообщает E_VERDICT_RULE для того же вердикта. "
                                   "Одно и то же нарушение вердикта сообщается или нет в зависимости от наличия остановки — так спецификация не говорит.",
        "probe": "probe_r3_verdict_without_stop",
        "decision": "реализация не подгоняется. Возможно, валидатор намеренно подавляет вторичные коды, чтобы в фикстуре был один код; тогда это надо записать в README. Вопрос — questions.md (Q1).",
        "status_0_2_3": "закрыто: валидатор 0.2.3 сообщает оба кода; на фикстурах 0.2.3 расхождения нет",
    },
}


def stream_expectations():
    exp = _load(FIX / "streams" / "expected.json")
    out = {}
    for inp, e in exp.items():
        ref = _load(FIX / "streams" / e["reference_output"])
        subj_type, subj_id = ("question", e["question"]) if "question" in e else ("claim", e["claim"])
        vs = [r for r in ref["records"] if r["type"] == "verdict" and r["subject"] == {"type": subj_type, "id": subj_id}]
        live = [v for v in vs if v["id"] not in {x["supersedes"] for x in vs if x["supersedes"]}]
        got_status = live[0]["status"] if len(live) == 1 else None
        res = {
            "input": inp, "reference_output": e["reference_output"], "subject": subj_id,
            "expected_status": e["status"], "reference_status": got_status,
            "status_matches": got_status == e["status"],
        }
        if "stop_condition" in e:
            res["expected_stop_condition"] = e["stop_condition"]
            res["reference_stop_condition"] = ref.get("stop_condition")
            res["stop_matches"] = ref.get("stop_condition") == e["stop_condition"]
            # собственный вывод R1–R7 по эталонному выходу
            ch = check_document(ref)
            d = ch.derive_question(subj_id)
            res["mc_verify_derived"] = {"rule": d["rule"], "status": d["status"], "stop": d["stop"], "named": sorted(d["named"])}
            res["mc_verify_derivation_matches"] = d["status"] == e["status"] and d["stop"] == e["stop_condition"]
        out[inp] = res
    return out


def run():
    files = []
    for sub in ("valid", "invalid", "streams"):
        for p in sorted((FIX / sub).glob("*.json")):
            if p.name == "expected.json":
                continue
            files.append((sub, p))
    expected_invalid = _load(FIX / "invalid" / "expected.json")
    rows, divergences = [], []
    for sub, p in files:
        ch = check_file(p)
        mine = sorted({f.code for f in ch.findings})
        rc, bb, lines = run_validator_file(p)
        if sub == "invalid":
            exp = sorted(expected_invalid.get(p.name, ["<нет в expected.json>"]))
        else:
            exp = []  # корректные пакеты и эталонные передачи: нарушений не ожидается
        row = {
            "file": f"fixtures/{sub}/{p.name}",
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "expected_codes": exp,
            "mc_verify_codes": mine,
            "validator_codes": sorted(bb),
            "validator_output": lines,
            "mc_verify_findings": [f.line() for f in ch.findings],
            "mc_verify_vs_validator": "совпадает" if set(mine) == bb else "расхождение",
            "mc_verify_vs_expected": "совпадает" if mine == exp else "расхождение",
            "validator_vs_expected": "совпадает" if sorted(bb) == exp else "расхождение",
            "expected_code_found_by_mc_verify": (set(exp) <= set(mine)) if exp else None,
        }
        if set(mine) != bb or mine != exp or sorted(bb) != exp:
            a = ANALYSIS.get(p.name)
            row["analysis"] = a if a else {"class": "не разобрано"}
            divergences.append(row["file"])
        rows.append(row)
    probes = {}
    for name, (fn, desc, reading) in PROBES.items():
        doc = fn()
        ch = check_document(doc)
        rc, bb, lines = run_validator_doc(doc)
        mine = {f.code for f in ch.findings}
        probes[name] = {"description": desc, "mc_verify_reading": reading,
                        "mc_verify": [f.line() for f in ch.findings] or ["OK"], "validator": lines,
                        "agree_on_violation": bool(mine) == bool(bb), "same_codes": mine == bb}
    from .attainability import PROBES as APROBES, build_probe
    attain = {}
    for name, (fn, _) in APROBES.items():
        doc, ders = build_probe(name)
        mine = [f.line() for f in check_document(doc).findings] or ["OK"]
        rc, bb, lines = run_validator_doc(doc)
        attain[name] = {"description": (fn.__doc__ or "").strip(), "mc_verify_derivation": ders,
                        "mc_verify": mine, "validator": lines,
                        "agree_on_violation": (mine == ["OK"]) == (not bb)}
    unexplained = [r["file"] for r in rows if r.get("analysis", {}).get("class") == "не разобрано"]
    report = {
        "what": "Дифференциальное испытание mc_verify против валидатора mc_contracts.validate (чёрный ящик) и expected.json",
        "iteration": "2: валидатор 0.2.3, README с уточнениями 0.2.1; mc_verify реализует их по тексту README",
        "previous_iteration": "1: 69 файлов, 1 расхождение (E_STOP__premature_stop..., Q1) — закрыто в 0.2.3",
        "command": "python -m mc_verify.differential",
        "files_compared": len(rows),
        "files_by_dir": {s: sum(1 for r in rows if r["file"].startswith(f"fixtures/{s}/")) for s in ("valid", "invalid", "streams")},
        "skipped_files": ["fixtures/invalid/expected.json", "fixtures/streams/expected.json (метаданные, не пакеты; статусы сверены в stream_expectations)"],
        "divergences_count": len(divergences),
        "divergent_files": divergences,
        "unexplained_divergences": unexplained,
        "mc_verify_vs_validator_mismatches": sum(1 for r in rows if r["mc_verify_vs_validator"] != "совпадает"),
        "mc_verify_vs_expected_mismatches": sum(1 for r in rows if r["mc_verify_vs_expected"] != "совпадает"),
        "validator_vs_expected_mismatches": sum(1 for r in rows if r["validator_vs_expected"] != "совпадает"),
        "invalid_files_where_expected_code_found_by_mc_verify": sum(1 for r in rows if r["expected_code_found_by_mc_verify"]),
        "invalid_files_total": sum(1 for r in rows if r["file"].startswith("fixtures/invalid/")),
        "stream_expectations": stream_expectations(),
        "probes": probes,
        "attainability_probes_0_2_5": attain,
        "caveat": "Совпадение двух реализаций, написанных по одной спецификации, не доказывает правильность самих правил: "
                  "обе могут разделять ошибку спецификации. Совпадение снижает только риск ошибки реализации на этих файлах.",
        "rules_not_implemented_in_mc_verify": NOT_IMPLEMENTED,
        "files": rows,
    }
    return report


def main():
    rep = run()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"сравнено файлов: {rep['files_compared']}, расхождений: {rep['divergences_count']}, без разбора: {len(rep['unexplained_divergences'])}")
    for f in rep["divergent_files"]:
        print("  расхождение:", f)
    print("записано:", OUT)
    return 1 if rep["unexplained_divergences"] else 0


if __name__ == "__main__":
    sys.exit(main())
