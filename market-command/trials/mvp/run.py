"""Прогон испытаний W2 против функций продукта (PROTOCOL.md). Только через обёртку heavy директора.

    python -m trials.mvp.run F5 [--sets T,F,C,E,S]

Пишет evidence/w2/mvp/trial_<F>.json. Функции нет в дереве — итог «ждёт функцию», продукт не подменяется.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import subprocess
import time

from . import common, stats


def _criterion(cid, k, n, rule, threshold=None, role="PASS/FAIL", note=""):
    """rule: 'zero' (0 расхождений), 'upper' (верхняя граница ≤ порога), 'lower' (нижняя ≥ порога)."""
    sh = stats.share(k, n)
    if n == 0:
        verdict = "не выполнено: нет случаев"
    elif rule == "zero":
        verdict = "PASS" if k == 0 else "FAIL"
    elif rule == "upper":
        verdict = "PASS" if sh["cp_upper_95"] <= threshold else "FAIL"
    elif rule == "lower":
        verdict = "PASS" if sh["cp_lower_95"] >= threshold else "FAIL"
    else:
        verdict = "справочно"
    if role != "PASS/FAIL":
        verdict = "справочно"
    return {"id": cid, "rule": rule, "threshold": threshold, "role": role, **sh, "result": verdict, "note": note}


def _total(criteria: list[dict]) -> str:
    res = [c["result"] for c in criteria if c["role"] == "PASS/FAIL"]
    if any(r == "FAIL" for r in res):
        return "FAIL"
    if all(r == "PASS" for r in res):
        return "PASS"
    return "не завершено: " + "; ".join(f"{c['id']} — {c['result']}" for c in criteria
                                        if c["role"] == "PASS/FAIL" and c["result"] != "PASS")


def _import(name: str):
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name:
            return None
        raise


# ---------------------------------------------------------------- F5

def run_f5_s(suffix: str = "", prev: dict | None = None, name: str = "F5") -> dict:
    """Набор S (канал B) — отдельной частью; T/F/C/E не перезапускаются (раздел 0: повторного прогона нет)."""
    from . import channel, gen_claims
    doc = prev if prev is not None else json.loads((common.EVIDENCE / "trial_F5.json").read_text(encoding="utf-8"))
    rec = common.check_frozen(write_if_absent=False)
    series = common.read_snapshot()
    cases = gen_claims.generate_s(rec["protocol_sha256"], series, suffix)
    obs_rel = "handoffs/w1/siat_1329_observations.json"
    real_doc = json.loads((common.ROOT / obs_rel).read_text(encoding="utf-8"))
    syn = gen_claims.synthetic_observations(real_doc, cases)
    sb = channel.make_sandbox()
    try:
        data = json.dumps(syn, ensure_ascii=False, indent=1).encode("utf-8")
        (sb / obs_rel).write_bytes(data)
        out = channel.run_calls(sb, [{"module": "mc_mvp.claims_live", "func": "check", "args": [c["form"]]}
                                     for c in cases], observe_opens=True)
    finally:
        channel.drop_sandbox(sb)
    rows = []
    for c, call in zip(cases, out["results"]):
        cls = gen_claims.classify(c, call)
        rows.append({"case": c, "class": cls, "error": None if call["ok"] else call.get("error")})
    definite = sum(1 for r in rows if (r["class"].get("observed") or {}).get("verdict") in gen_claims.DEFINITE)
    k = sum(1 for r in rows if not (r["class"]["pass"] and r["class"].get("value_ok")))
    crit = [c for c in doc["criteria"] if c["id"] != "F5-6"]
    if definite == 0:
        c6 = {"id": "F5-6", "rule": "zero", "role": "PASS/FAIL", "threshold": 0, "k": None, "n": len(rows),
              "result": "не выполнимо: канал", "note": "на синтетической передаче наблюдений ни одного определённого вердикта"}
    else:
        c6 = _criterion("F5-6", k, len(rows), "zero", note="синтетические границы оператора (канал B: подменена "
                        "передача наблюдений, у ячеек synthetic = true и новый content_hash)")
    crit.append(c6)
    crit.sort(key=lambda c: c["id"])
    doc["criteria"] = crit
    doc["result"] = _total(crit)
    doc["set_S"] = {"channel": "B", "replaced_file": obs_rel, "replaced_sha256": common.sha256_bytes(data),
                    "opened_by_function": out.get("opened"), "crash": out.get("crash"),
                    "inputs_sha256": common.sha256_obj([c["form"] for c in cases]),
                    "truth_sha256": common.sha256_obj([c["truth"] for c in cases]),
                    "run_at_trials_head": common.git("rev-parse", "HEAD"),
                    "mc_mvp_at_run": common.mvp_version(),
                    "verdicts": _count([str((r["class"].get("observed") or {}).get("verdict")) + "|" +
                                        str((r["class"].get("observed") or {}).get("status")) for r in rows]),
                    "by_kind": _count([r["case"]["truth"]["kind"] + ":" + ("ok" if r["class"]["pass"] else "FAIL")
                                       for r in rows])}
    doc.setdefault("failed_cases", {})["S"] = [r for r in rows if not (r["class"]["pass"] and r["class"].get("value_ok"))]
    return doc


def run_f5(sets: list[str], suffix: str = "") -> dict:
    from . import gen_claims
    if sets == ["S"] and not suffix:
        return run_f5_s()
    head = common.run_header("F5" + ("_v2" if suffix else ""))
    mod = _import("mc_mvp.claims_live")
    if mod is None:
        return {**head, "result": "ждёт функцию", "criteria": []}
    rec = common.check_frozen(write_if_absent=True)
    root = rec["protocol_sha256"]
    series = common.read_snapshot()
    gen = gen_claims.generate(root, series, suffix)
    fields_call = common.safe_call(mod.fields)
    fields_doc = fields_call.get("result") if fields_call["ok"] else None
    t0 = time.time()
    results = {}
    for sid in [s for s in ("T", "F", "C", "E") if s in sets]:
        rows = []
        for case in gen[sid]:
            call = common.safe_call(mod.check, dict(case["form"]))
            cls = gen_claims.classify(case, call)
            rows.append({"case": case, "class": cls, "seconds": round(call["seconds"], 4),
                         "error": None if call["ok"] else call.get("error")})
        results[sid] = rows
    elapsed = time.time() - t0

    def fails(sid, key="pass"):
        return [r for r in results.get(sid, []) if not r["class"].get(key, False)]

    tf = results.get("T", []) + results.get("F", [])
    crit = [
        _criterion("F5-1", sum(1 for r in tf if not r["class"]["pass"]), len(tf), "zero",
                   note="вердикт равен ожидаемому (T: supported_within_limits, F: refuted)"),
        _criterion("F5-2", sum(1 for r in tf if not r["class"].get("value_ok")), len(tf), "zero",
                   note="|пересчёт продукта − ручной| ≤ 1e-9·max(1,|x|)"),
        _criterion("F5-3", len(fails("C")), len(results.get("C", [])), "zero",
                   note="без покрытия нет определённого вердикта; отказ или non_identifiable"),
        _criterion("F5-4", len(fails("E")), len(results.get("E", [])), "zero", note="ошибка формы — отказ с причиной"),
    ]
    # F5-5: однозначность формы по справке fields()
    f55 = _form_unambiguous(fields_doc)
    crit.append({"id": "F5-5", "rule": "да/нет", "role": "PASS/FAIL", "threshold": "да",
                 "result": "PASS" if f55["ok"] else "FAIL", "note": f55["note"], "k": None, "n": None})
    crit.append({"id": "F5-6", "rule": "zero", "role": "PASS/FAIL", "threshold": 0, "k": None, "n": None,
                 "result": "не выполнено: канал B для передачи наблюдений не построен в этом прогоне",
                 "note": "набор S (синтетический снимок) — PASS/FAIL, если канал есть (PROTOCOL 3.1)"})
    # справочно: совпадает ли формальная запись продукта с прочтением формы испытателем
    formal_obs = {}
    for r in tf:
        f = r["class"].get("observed", {}).get("formal")
        q = r["case"]["form"]["qualifier"]
        key = f"{q}/{r['case']['form']['direction']}"
        op = f.get("operator") if isinstance(f, dict) else None
        formal_obs.setdefault(key, {}).setdefault(str(op), 0)
        formal_obs[key][str(op)] += 1
    doc = {**head, "frozen_protocol": rec,
           "mapping_note": "протокол: A — база, B — текущий; форма F5: period_a — текущий, period_b — база "
                           "(по справке fields(): «Период B (база сравнения)»)",
           "fields_sha256": common.sha256_obj(fields_doc) if fields_doc is not None else None,
           "inputs_sha256": {sid: common.sha256_obj([c["form"] for c in gen[sid]]) for sid in gen},
           "truth_sha256": {sid: common.sha256_obj([c["truth"] for c in gen[sid]]) for sid in gen},
           "snapshot_csv_sha256": common.sha256_file(common.ROOT / common.SNAPSHOT_CSV),
           "cases": {sid: len(v) for sid, v in results.items()}, "elapsed_s": round(elapsed, 1),
           "criteria": crit, "result": _total(crit),
           "formal_operators_by_qualifier": formal_obs,
           "failed_cases": {sid: [r for r in rows if not r["class"].get("pass") or
                                  (sid in ("T", "F") and not r["class"].get("value_ok"))]
                            for sid, rows in results.items()},
           "verdicts_by_set": {sid: _count([str(r["class"].get("observed", {}).get("verdict")) + "|" +
                                            str(r["class"].get("observed", {}).get("status")) for r in rows])
                               for sid, rows in results.items()}}
    if suffix:
        doc["code_version"] = {"git_head": common.git("rev-parse", "HEAD"), "mc_mvp_VERSION": common.mvp_version()["VERSION"],
                               "seed_suffix": suffix}
        doc = run_f5_s(suffix, doc)
    return doc


def _count(xs):
    out = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))


def _form_unambiguous(fields_doc) -> dict:
    if not isinstance(fields_doc, dict):
        return {"ok": False, "note": "fields() не вернул описание формы"}
    by = {f.get("id"): f for f in fields_doc.get("fields", []) if isinstance(f, dict)}
    need = ("direction", "magnitude", "qualifier", "tolerance")
    miss = [k for k in need if k not in by]
    if miss:
        return {"ok": False, "note": f"нет полей {miss}"}
    q = by["qualifier"]
    vals = {v.get("value") for v in q.get("values", [])}
    hint_q, hint_t = q.get("hint_ru", ""), by["tolerance"].get("hint_ru", "")
    ok = (vals >= {"about", "at_least", "at_most"} and "допуск" in hint_q.lower()
          and ("пусто" in hint_t.lower() or "по умолчанию" in hint_t.lower()))
    return {"ok": ok, "note": f"qualifier: {sorted(vals)}; подсказка: «{hint_q}»; допуск: «{hint_t}»; "
                              f"величина: «{by['magnitude'].get('hint_ru', '')}»"}


# ---------------------------------------------------------------- F6

def run_f6(sets: list[str], v2: bool = False) -> dict:
    from . import gen_blindspot as gb
    head = common.run_header("F6" + ("_v2" if v2 else ""))
    mod = _import("mc_mvp.blindspot_live")
    if mod is None:
        return {**head, "result": "ждёт функцию", "criteria": []}
    rec = common.check_frozen(write_if_absent=True)
    gen = (gb.generate_v2 if v2 else gb.generate)(rec["protocol_sha256"], [s for s in gb.SETS if s in sets])
    fields_call = common.safe_call(mod.fields)
    accepts_protocol_files = False
    if fields_call["ok"]:
        names = {f.get("name") for f in fields_call["result"] if isinstance(f, dict)}
        accepts_protocol_files = bool(names & {"frame", "log", "results", "frame_file", "protocol_log",
                                               "protocol_check", "protocol_journal"})
    t0 = time.time()
    rows = {}
    for sid, cases in gen.items():
        out = []
        for c in cases:
            call = common.safe_call(mod.check, dict(c["claim"]))
            ob = gb.observed(call)
            row = {"case": c, "observed": ob, "seconds": round(call["seconds"], 4)}
            if sid == "D":
                rq = common.safe_call(mod.required_n, dict(c["claim"]))
                row["required_n"] = (rq["result"].get("required_n") if rq["ok"] and isinstance(rq["result"], dict)
                                     else "сбой: " + rq.get("error", "?"))
            exp = c["truth"]["expected"]
            st = ob.get("status")
            if not ob["ok"]:
                ok, why = False, "сбой продукта: " + ob["error"]
            elif exp == "refused":
                ok = st == "refused" and isinstance(ob.get("reason"), str) and ob["reason"].strip() != ""
                why = "" if ok else f"нет отказа с причиной (статус {st})"
            elif exp == "no_definite":
                ok = st not in gb.DEFINITE and st is not None
                why = "" if ok else f"определённый вердикт при нарушении: {st}"
            else:
                ok = st == exp
                why = "" if ok else f"статус {st}, по предрегистрации ожидался {exp} (предпосылки только заявлены)"
                if sid == "D" and row.get("required_n") != c["truth"]["required_n"]:
                    ok = False
                    why = (why + "; " if why else "") + \
                        f"нужный объём {row.get('required_n')} ≠ точному {c['truth']['required_n']}"
            row["pass"], row["why"] = ok, why
            if exp not in ("refused", "no_definite") and ob["ok"]:
                row["agrees_if_declared"] = st == c["truth"]["status_if_declared"]
            out.append(row)
        rows[sid] = out
    elapsed = time.time() - t0

    def nfail(sid):
        return sum(1 for r in rows.get(sid, []) if not r["pass"])

    d = rows.get("D", [])
    req_mism = sum(1 for r in d if r.get("required_n") != r["case"]["truth"]["required_n"])
    st_mism = sum(1 for r in d if r["observed"].get("status") != r["case"]["truth"]["expected"])
    crit = [
        _criterion("F6-1", nfail("D"), len(d), "zero",
                   note=f"статус ≠ ожидаемому (журнал проверен → точный S1; без журнала → insufficient_evidence): {st_mism}; нужный объём ≠ точному: {req_mism}"),
    ]
    na = "не применимо: нет канала проверки протокола (функция принимает только заявленное устройство)"
    for cid, sid, target in (("F6-2", "B1", "supported_within_limits"), ("F6-3", "B2", "refuted")):
        rs = rows.get(sid, [])
        k = sum(1 for r in rs if r["observed"].get("status") == target)
        c = _criterion(cid, k, len(rs), "upper", 0.075)
        if not accepts_protocol_files:
            c.update(result=na, note=f"измерено при принятых заявлениях (справочно): {target} {k} из {len(rs)}")
        crit.append(c)
    crit += [
        _criterion("F6-4", nfail("V"), len(rows.get("V", [])), "zero", note="при нарушении протокола нет определённого вердикта"),
        _criterion("F6-5", nfail("U"), len(rows.get("U", [])), "zero", note="ошибка формы — отказ с причиной"),
    ]
    # справочно
    b3 = rows.get("B3", [])
    info = {}
    for truth in (True, False):
        sub = [r for r in b3 if r["case"]["truth"]["claim_true"] == truth]
        info[f"B3_claim_{'true' if truth else 'false'}"] = {
            st: stats.share(sum(1 for r in sub if r["observed"].get("status") == st), len(sub))
            for st in ("supported_within_limits", "refuted", "insufficient_evidence")}
    agree = [r for sid in ("D", "B1", "B2", "B3") for r in rows.get(sid, []) if "agrees_if_declared" in r]
    info["status_vs_exact_S1_if_declared_accepted"] = stats.share(
        sum(1 for r in agree if not r["agrees_if_declared"]), len(agree))
    info["declared_not_verified_flag_on_definite"] = _count(
        [str(r["observed"].get("declared_not_verified")) for sid in rows for r in rows[sid]
         if r["observed"].get("status") in gb.DEFINITE])
    crit.append({"id": "F6-6", "role": "справочно", "result": "справочно", "rule": None, "threshold": None,
                 "k": None, "n": len(b3), "note": "доли в биномиальной смеси B3 по истине", "values": info})
    doc = {**head, "frozen_protocol": rec, "accepts_protocol_files": accepts_protocol_files,
           "code_version": {"git_head": common.git("rev-parse", "HEAD"), "mc_mvp_VERSION": common.mvp_version()["VERSION"],
                            "seed_suffix": "_r2" if v2 else ""},
           "fields_sha256": common.sha256_obj(fields_call.get("result")) if fields_call["ok"] else None,
           "inputs_sha256": {sid: common.sha256_obj([c["claim"] for c in gen[sid]]) for sid in gen},
           "truth_sha256": {sid: common.sha256_obj([c["truth"] for c in gen[sid]]) for sid in gen},
           "cases": {sid: len(v) for sid, v in rows.items()}, "elapsed_s": round(elapsed, 1),
           "criteria": crit, "result": _total(crit),
           "statuses_by_set": {sid: _count([str(r["observed"].get("status")) for r in rs]) for sid, rs in rows.items()},
           "failed_cases": {sid: [r for r in rs if not r["pass"]][:2000] for sid, rs in rows.items()}}
    return doc


# ---------------------------------------------------------------- F4

OBS_REL = "handoffs/w1/siat_1329_observations.json"
F4_DEFINITE = ("resolved_within_limits", "model_rejected")


def _f4_obs_doc(base: dict, index: dict, replace: dict) -> dict:
    """Передача наблюдений канала A: ячейки replace[товар][месяц] = значение (synthetic = true, новый content_hash)
    или None (запись удалена). Остальные записи - те же объекты, что в реальной передаче."""
    from mc_contracts import hashing
    recs = []
    for i, r in enumerate(base["records"]):
        key = index.get(i)
        rep = replace.get(key[0], {}) if key else {}
        if key and key[1] in rep:
            v = rep[key[1]]
            if v is None:
                continue
            r = dict(r, value=round(v, 2), synthetic=True, method="synthetic_generator")
            r.pop("content_hash", None)
            r["content_hash"] = hashing.content_hash(r)
        recs.append(r)
    return dict(base, records=recs)


def _f4_index(base: dict) -> dict:
    out = {}
    for i, r in enumerate(base["records"]):
        if r.get("type") == "observation":
            out[i] = (r["entity"]["product"], r["observed_period"]["start"][:7])
    return out


def _f4_available(mod, draw: float) -> list[str]:
    keys = sorted(mod.DATA)          # допустимые значения формы - по справке функции (DATA в docstring/модуле)
    bits = int(draw * 2 ** len(keys))
    return [k for i, k in enumerate(keys) if bits >> i & 1]


def _f4_summary(call: dict) -> dict:
    """Что видит специалист: поля ответа, нужные критериям; сбой продукта - ok = False."""
    if not call["ok"]:
        return {"ok": False, "error": call["error"]}
    r = call["result"]
    if not isinstance(r, dict) or "status" not in r:
        return {"ok": False, "error": "ответ не словарь со статусом"}
    v = r.get("verdict") if isinstance(r.get("verdict"), dict) else {}
    sm = r.get("summary") if isinstance(r.get("summary"), dict) else {}
    pl = r.get("plan") if isinstance(r.get("plan"), dict) else {}
    rr = r.get("refusal_reason")
    return {"ok": True, "status": r["status"], "reason": rr if isinstance(rr, str) else json.dumps(rr, ensure_ascii=False)
            if rr else None, "verdict": v.get("status"), "answer": v.get("answer"), "stop": sm.get("stop_condition"),
            "measurement_ids": sm.get("measurement_ids"), "data_basis": sm.get("data_basis"), "plan": pl,
            "changes": {k: c.get("value") for k, c in (sm.get("changes") or {}).items()}}


def _f4_plan_costs(plan: dict, msr_cost: dict, available: list[str], data_of: dict) -> list[str]:
    """F4-3: объявленные стоимости. cost_to_obtain - сумма объявленных стоимостей ещё не имеющихся у специалиста
    данных набора (справка функции: «сколько стоит недостающее»)."""
    bad = []
    if not isinstance(plan, dict) or "sets" not in plan:
        return ["нет плана с наборами"]
    spent = sum(msr_cost[m] for m in ("msr_retail_price", "msr_upstream_cost"))
    if plan.get("budget") != 7.0:
        bad.append(f"budget {plan.get('budget')} != 7.0")
    if plan.get("spent") != spent:
        bad.append(f"spent {plan.get('spent')} != {spent}")
    if plan.get("remaining") != 7.0 - spent:
        bad.append(f"remaining {plan.get('remaining')} != {7.0 - spent}")
    for st in plan["sets"]:
        tot = 0
        for it in st.get("items", []):
            if it.get("declared_cost") != msr_cost.get(it.get("measurement")):
                bad.append(f"{it.get('measurement')}: declared_cost {it.get('declared_cost')} != "
                           f"{msr_cost.get(it.get('measurement'))}")
            if data_of.get(it.get("measurement")) not in available:
                tot += msr_cost.get(it.get("measurement"), 0)
        if st.get("cost_to_obtain") != tot:
            bad.append(f"{st.get('measurements')}: cost_to_obtain {st.get('cost_to_obtain')} != {tot}")
    return bad


def _f4_would_resolve_w2(world: dict, xp: float) -> dict:
    """F4-7: таблица W2 mc_devsim/joint_table.json; объём и маржа - без шума по истинному миру, цена - с шумом."""
    from . import gen_investigate as gi
    t = json.loads((common.ROOT / "mc_devsim" / "joint_table.json").read_text(encoding="utf-8"))
    vars_ = t["header"]["variables"]
    labels = {"msr_retail_price": set(gi.outcome_set(xp)),
              "msr_sales_volume": set(gi.outcome_set(world["changes"]["sales_volume"], 1.0, 0.0)),
              "msr_margin_share": set(gi.outcome_set(world["changes"]["margin_share"], 0.005, 0.0))}
    q = gi.declared.QUESTION
    cls = {h: a["label"] for a in q["answers"] for h in a["hypothesis_ids"]}
    alive = [h for h in cls if any(all(r[vars_.index(v)] in s for v, s in labels.items()) for r in t["table"][h])]
    ans = {cls[h] for h in alive}
    det = len(ans) == 1
    return {"determinate": det, "correct": det and next(iter(ans)) == world["true_answer"]}


def run_f4(sets: list[str], suffix: str = "") -> dict:
    from . import gen_investigate as gi
    head = common.run_header("F4" + ("_v2" if suffix else ""))
    mod = _import("mc_mvp.investigate")
    if mod is None:
        return {**head, "result": "ждёт функцию", "criteria": []}
    rec = common.check_frozen(write_if_absent=True)
    series = common.read_snapshot()
    gen = gi.generate(rec["protocol_sha256"], series, [s for s in gi.SETS if s in sets], suffix)
    base = json.loads((common.ROOT / OBS_REL).read_text(encoding="utf-8"))
    idx = _f4_index(base)
    msr_cost = {m["id"]: m["cost"] for m in gi.declared.MEASUREMENTS}
    data_of = {v["measurement"]: k for k, v in mod.DATA.items()}
    rp = {p["id"]: p for p in gi.real_pairs()["pairs"]}
    t0 = time.time()
    rows: dict = {}
    for sid, cases in gen.items():
        out = []
        for c in cases:
            if sid == "U":
                call = common.safe_call(mod.run, c["pair_id"], c["start"], c["end"], c["available"])
                ob = _f4_summary(call)
                rr = ob.get("reason") if ob["ok"] else None
                ok = ob["ok"] and ob["status"] == "refused" and isinstance(rr, str) and rr.strip() != ""
                out.append({"id": c["id"], "kind": c["error"], "input": {k: c[k] for k in ("pair_id", "start", "end", "available")},
                            "observed": {k: ob.get(k) for k in ("ok", "error", "status", "reason", "verdict")},
                            "ok": ok, "seconds": round(call["seconds"], 4)})
                continue
            doc = _f4_obs_doc(base, idx, c["replace"])
            p = rp[c["pair_id"]]
            ov = {p["product"]: c["replace"][p["product"]].get(c["end"]), p["input"]: c["replace"][p["input"]].get(c["end"])}
            avail = _f4_available(mod, c["available_draw"]) if sid == "A" else []
            call = common.safe_call(mod.run, c["pair_id"], c["start"], c["end"], list(avail), observations=doc)
            ob = _f4_summary(call)
            row = {"id": c["id"], "kind": c["kind"], "pair_id": c["pair_id"], "start": c["start"], "end": c["end"],
                   "available": avail, "replaced_cells": c["replace"], "world": c.get("world"),
                   "seconds": round(call["seconds"], 4)}
            if sid == "M":
                reason = ob.get("reason") if ob["ok"] else None
                if not ob["ok"]:
                    ok, why = False, "сбой продукта: " + ob["error"]
                elif ob["status"] == "refused":
                    ok = isinstance(reason, str) and reason.strip() != ""
                    why = "" if ok else "отказ без причины"
                else:
                    ok = False       # без отказа причины нет: расследование выполнено при отсутствующем значении
                    why = f"при отсутствующем значении ({c['missing']}) расследование выполнено: вердикт {ob['verdict']}, без отказа и причины"
                row.update(missing=c["missing"], observed={k: ob.get(k) for k in ("ok", "error", "status", "reason", "verdict", "answer")},
                           ok=ok, why=why)
                row["definite"] = ob["ok"] and ob.get("verdict") in F4_DEFINITE
                out.append(row)
                continue
            # D и A: цена и вход в окне по значениям, которые увидит продукт (после округления до 0,01)
            out0 = {p["product"]: base_val(series, p["product"], c["start"]), p["input"]: base_val(series, p["input"], c["start"])}
            xp, xc = gi.pct(out0[p["product"]], round(ov[p["product"]], 2)), gi.pct(out0[p["input"]], round(ov[p["input"]], 2))
            ex = gi.expected_verdict(xp, xc)
            M = gi.mstar.derive(gi.expected_case_doc(xp, xc), "spec")
            row.update(xp=xp, xc=xc, expected={"status": ex["status"], "stop": ex["stop"], "M_star": ex["M_star"]},
                       observed={k: ob.get(k) for k in ("ok", "error", "status", "reason", "verdict", "answer", "stop",
                                                        "measurement_ids", "data_basis", "changes")})
            if ob["ok"]:
                row["f1_ok"] = (ob["status"] == "ok" and ob["verdict"] == ex["status"] and ob["stop"] == ex["stop"]
                                and sorted(ob["measurement_ids"] or []) == ex["M_star"])
                definite = ob["verdict"] in F4_DEFINITE
                derived_ok = definite and ob["verdict"] == ex["status"] and (
                    row["world"] is None or ob["answer"] == row["world"]["true_answer"])
                row["f2_bad"] = definite and not derived_ok
                row["f3_bad"] = _f4_plan_costs(ob["plan"], msr_cost, avail, data_of) if ob["status"] == "ok" else ["нет плана"]
                got = sorted(sorted(s_.get("measurements", [])) for s_ in (ob["plan"] or {}).get("sets", []))
                row["f8_bad"] = []
                if got != sorted(M["minimal_sets"]):
                    row["f8_bad"].append(f"наборы {got} != {sorted(M['minimal_sets'])}")
                for s_ in (ob["plan"] or {}).get("sets", []):
                    for it in s_.get("items", []):
                        want = data_of.get(it.get("measurement")) in avail
                        if it.get("marked_available") != want:
                            row["f8_bad"].append(f"{it.get('measurement')}: marked_available {it.get('marked_available')} != {want}")
                    want_all = all(data_of.get(it.get("measurement")) in avail for it in s_.get("items", []))
                    if s_.get("all_marked_available") != want_all:
                        row["f8_bad"].append(f"{s_.get('measurements')}: all_marked_available {s_.get('all_marked_available')} != {want_all}")
            else:
                row.update(f1_ok=False, f2_bad=False, f3_bad=["сбой продукта"], f8_bad=["сбой продукта"])
            if sid == "D" and row["world"] is not None:
                row["would_resolve_w2"] = _f4_would_resolve_w2(row["world"], xp)
            out.append(row)
        rows[sid] = out
    elapsed = time.time() - t0
    crit = []
    d, a, m_, u = rows.get("D", []), rows.get("A", []), rows.get("M", []), rows.get("U", [])
    if d:
        crit.append(_criterion("F4-1", sum(not r["f1_ok"] for r in d), len(d), "zero",
                               note="статус вердикта, условие остановки, список «что поможет» как множество - против mc_devsim.mstar"))
    dam = d + a + m_
    if dam:
        k2 = sum(bool(r.get("f2_bad")) or r.get("definite", False) or
                 (r["observed"].get("verdict") == "model_rejected") for r in dam)
        crit.append(_criterion("F4-2", k2, len(dam), "zero",
                               note="resolved_within_limits без вывода по правилам или с неверным ответом; model_rejected"))
    da = d + a
    if da:
        crit.append(_criterion("F4-3", sum(bool(r["f3_bad"]) for r in da), len(da), "zero",
                               note="объявленные стоимости измерений, бюджет, потрачено, остаток, стоимость недостающего"))
    if m_:
        crit.append(_criterion("F4-4", sum(not r["ok"] for r in m_), len(m_), "zero",
                               note="значения нет в месяце окна: отказ с причиной или вердикт без определённого ответа с причиной"))
    if u:
        crit.append(_criterion("F4-5", sum(not r["ok"] for r in u), len(u), "zero", note="ошибка пользователя - отказ с причиной"))
    # F4-6: записанные окна W3
    g_rows = []
    for nm, s_, e_ in (("real_bread_flour1_202110_202210", "2021-10", "2022-10"),
                       ("real_bread_flour1_202210_202310", "2022-10", "2023-10")):
        if "G" not in sets:
            break
        rec_doc = json.loads((common.ROOT / "handoffs" / "w3" / f"{nm}.json").read_text(encoding="utf-8"))
        v = [r for r in rec_doc["records"] if r["type"] == "verdict"][0]
        listed = sorted((v.get("what_would_suffice") or {}).get("measurement_ids") or
                        v.get("measurements_that_would_identify") or [])
        call = common.safe_call(mod.run, "bread_flour1", s_, e_, [])
        ob = _f4_summary(call)
        bad = []
        if not ob["ok"]:
            bad.append(ob["error"])
        else:
            if ob["verdict"] != v["status"]:
                bad.append(f"статус {ob['verdict']} != {v['status']}")
            if ob["stop"] != rec_doc["stop_condition"]:
                bad.append(f"stop {ob['stop']} != {rec_doc['stop_condition']}")
            if sorted(ob["measurement_ids"] or []) != listed:
                bad.append(f"список {ob['measurement_ids']} != {listed}")
        g_rows.append({"id": nm, "start": s_, "end": e_, "bad": bad, "recorded_sha256": common.sha256_file(
            common.ROOT / "handoffs" / "w3" / f"{nm}.json")})
    if g_rows:
        crit.append(_criterion("F4-6", sum(bool(r["bad"]) for r in g_rows), len(g_rows), "zero", note="записанные реальные окна W3"))
    # справочно F4-7, F4-8
    ww = [r for r in d if "would_resolve_w2" in r]
    if ww:
        det = sum(r["would_resolve_w2"]["determinate"] for r in ww)
        cor = sum(r["would_resolve_w2"]["correct"] for r in ww)
        crit.append({"id": "F4-7", "role": "справочно", "result": "справочно", "rule": None, "threshold": None,
                     "k": cor, "n": len(ww), **{"share": stats.share(cor, len(ww))},
                     "note": f"миры D (kind=world): определённый и верный ответ при точных объёме и марже и шуме цены: {cor} из {len(ww)}; "
                             f"определённый, но неверный: {det - cor}; таблица mc_devsim/joint_table.json"})
    if a:
        crit.append({"id": "F4-8", "role": "справочно", "result": "справочно", "rule": None, "threshold": None,
                     "k": sum(bool(r["f8_bad"]) for r in a), "n": len(a),
                     "note": "наборы плана и отметки «есть данные» против независимого вывода; семантика отметки по справке функции "
                             "(available: cost, volume, margin; отметка без чисел - «могу получить»)"})
    if suffix:      # повтор: только F4-1...F4-6 (справочные F4-7, F4-8 не публикуются)
        crit = [c for c in crit if c["id"] not in ("F4-7", "F4-8")]
    doc_ = {**head, "frozen_protocol": rec, "channel": "A",
            "code_version": {"git_head": common.git("rev-parse", "HEAD"), "mc_mvp_VERSION": common.mvp_version()["VERSION"],
                             "seed_suffix": suffix},
            "channel_note": "документированный параметр investigate.run(..., observations=словарь) - передача наблюдений W1 с подменёнными "
                            "ячейками (synthetic = true) или удалёнными записями (набор M)",
            "base_observations": {"path": OBS_REL, "sha256": common.sha256_file(common.ROOT / OBS_REL)},
            "cases": {sid: len(v_) for sid, v_ in rows.items()}, "elapsed_s": round(elapsed, 1),
            "inputs_sha256": {sid: common.sha256_obj([{k: c[k] for k in c if k != "world"} for c in cs])
                              for sid, cs in gen.items()},
            "truth_sha256": {sid: common.sha256_obj([c.get("world") for c in cs]) for sid, cs in gen.items()},
            "criteria": crit, "result": _total(crit),
            "verdicts_by_set": {sid: _count([str(r["observed"].get("status")) + "|" + str(r["observed"].get("verdict"))
                                             for r in rs]) for sid, rs in rows.items()},
            "data_basis_by_set": {sid: _count([str(r["observed"].get("data_basis")) for r in rs if "data_basis" in r["observed"]])
                                  for sid, rs in rows.items()},
            "failed_cases": {
                "D": [r for r in d if not r["f1_ok"] or r.get("f2_bad") or r["f3_bad"]],
                "A": [r for r in a if not r["f1_ok"] or r.get("f2_bad") or r["f3_bad"]],
                "M": [r for r in m_ if not r["ok"] or r.get("definite")],
                "U": [r for r in u if not r["ok"]], "G": [r for r in g_rows if r["bad"]]}}
    return doc_


def base_val(series: dict, product: str, month: str) -> float:
    return series[product]["values"][month]


# ---------------------------------------------------------------- F9

F9_SCREENS = ("workbench", "investigation", "proof", "blindspot", "signals", "limits", "journal", "monitor")
F9_CMD = ["python3", "-m", "mc_demo.serve", "--port", "{port}"]       # demo/README.md, «Запуск»
F9_STATUS = "/view/workbench?lang=ru&w.fn=status"                     # экран «Состояние и журнал» (F9)


def _f9_discover(port: int) -> dict:
    """Обход страниц работающего сервера: экраны, имена параметров формы, кнопки функций (без чтения кода)."""
    import re
    from . import f9
    names, fn_buttons, forms = set(), [], {}
    for scr in F9_SCREENS:
        st, body, _ = f9.get(port, f"/view/{scr}?lang=ru")
        t = body.decode("utf-8", "replace")
        ns = set(re.findall(r'data-param="([^"]+)"', t))
        for m in re.finditer(r'data-drop="([^"]+)"', t):
            ns |= set(m.group(1).split())
        names |= ns
        forms[f"/view/{scr}"] = sorted(ns)
        if scr == "workbench":
            for m in re.finditer(r'<button[^>]*data-param="w\.fn"[^>]*data-v="([^"]+)"[^>]*>.*?<code>([^<]+)</code>', t, re.S):
                fn_buttons.append({"v": m.group(1), "code": m.group(2)})
    allp = sorted(names | {"lang", "theme", "screen"})
    forms["/"] = allp
    forms["/view/workbench"] = sorted(set(forms["/view/workbench"]) | {"lang"})
    forms["/origin"] = ["set", "id", "lang"]
    forms["/health"] = []
    return {"forms": forms, "fn_buttons": fn_buttons, "param_names": allp}


def _f9_installs(tree_commit: str, probes: list[str], repeats: int = 3) -> list[dict]:
    from . import f9
    out = []
    for i in range(repeats):
        r = f9.clean_install(tree_commit, F9_CMD, 8765, F9_STATUS, probes)
        out.append(r)
    return out


def _f9_judge_install(r: dict, fn_requests: list[dict]) -> dict:
    """Условия (1)-(5) PROTOCOL 5.1. Невыполненное условие - запись с причиной."""
    miss = {}
    if "crash" in r:
        return {c: "прогон не состоялся: " + r["crash"][-300:] for c in ("1", "2", "3", "4", "5")}
    ls = r.get("listening_after_s")
    socks = r.get("listen_sockets") or []
    own = [x for x in socks if x.endswith(":%04X" % 8765)]
    if ls is None or ls > 60:
        miss["1"] = f"сервер не слушал за 60 с (listening_after_s = {ls})"
    elif own and any(not x.startswith("0100007F") for x in own):
        miss["1"] = f"слушает не только 127.0.0.1: {own}"
    elif not own:
        miss["1"] = f"сокет порта 8765 в /proc/net/tcp не найден: {socks}"
    body = r.get("status_body_head") or ""
    head = r.get("server_output_head") or ""
    if "Самопроверка пройдена" not in body:
        miss["2"] = "на странице состояния нет «Самопроверка пройдена»"
    elif "самопроверка PASS" not in head:
        miss["2"] = "итог самопроверки не напечатан при старте"
    if r.get("status_code") != 200:
        miss["3"] = f"страница состояния: {r.get('status_code')}"
    jl = r.get("journal_lines")
    if not isinstance(jl, list):
        miss["4"] = f"журнала нет: {jl}"
    else:
        why = []
        if not any(e.get("event") in ("start", "startup", "server_start") or e.get("function") in ("start", "startup", "server_start")
                   or (isinstance(e.get("params"), dict) and e["params"].get("event") == "server_start") for e in jl):
            why.append("в журнале нет записи о старте сервера")
        by = _count([str(e.get("function")) for e in jl])
        need = _count([q["code"] for q in fn_requests])
        for code, n in need.items():
            if by.get(code, 0) < n:
                why.append(f"{code}: вызовов {n}, записей {by.get(code, 0)}")
        if why:
            miss["4"] = "; ".join(why)
    ex = r.get("exit_after_sigterm_s")
    if ex is None or ex > 10:
        miss["5"] = f"процесс не завершился за 10 с после SIGTERM ({ex})"
    return miss


def run_f9(sets: list[str], suffix: str = "", name: str | None = None) -> dict:
    from . import f9
    head = common.run_header(name or ("F9" + ("_v2" if suffix else "")))
    rec = common.check_frozen(write_if_absent=True)
    root = rec["protocol_sha256"]
    tree_ref = "HEAD"
    t0 = time.time()
    tree = f9.export_tree(tree_ref)
    port = 18765
    doc: dict = {**head, "frozen_protocol": rec, "tree": tree_ref, "tree_commit": common.git("rev-parse", tree_ref),
                 "command": " ".join(F9_CMD), "status_path": F9_STATUS, "criteria": []}
    crit = doc["criteria"]
    srv = None
    try:
        srv = f9.start_server(tree, F9_CMD, port, F9_STATUS)
        disc = _f9_discover(port)
        doc["discovered"] = {"forms": disc["forms"], "fn_buttons": disc["fn_buttons"]}
        # F7 («Дело») без отмеченных шагов функцию не вызывает (страница-просмотр: «В деле пока нет шагов») -
        # запись в журнале для такого запроса не ожидается; F9 - сама страница состояния
        no_call = ("F9", "F7") if suffix else ("F9",)
        fn_probes = [f"/view/workbench?lang=ru&w.fn={b['v']}" for b in disc["fn_buttons"] if b["code"] not in no_call]
        fn_reqs = [b for b in disc["fn_buttons"] if b["code"] not in no_call]
        if "I" in sets:
            inst = _f9_installs(tree_ref, fn_probes + [F9_STATUS])
            judged = [_f9_judge_install(r, fn_reqs) for r in inst]
            n_cond = 5 * len(inst)
            k = sum(len(j) for j in judged)
            crit.append(_criterion("F9-1", k, n_cond, "zero", note="невыполненные условия (1)-(5) PROTOCOL 5.1 по 3 установкам"))
            doc["set_I"] = [{"unmet": j, "outbound": r.get("outbound"), "interfaces": r.get("interfaces"),
                             "listening_after_s": r.get("listening_after_s"), "exit_after_sigterm_s": r.get("exit_after_sigterm_s"),
                             "probes": r.get("probes"), "server_output_head": (r.get("server_output_head") or "")[:600],
                             "journal_functions": _count([str(e.get("function")) for e in r.get("journal_lines", [])])
                             if isinstance(r.get("journal_lines"), list) else r.get("journal_lines"),
                             "journal_sample": (r.get("journal_lines") or [])[:2] if isinstance(r.get("journal_lines"), list) else None,
                             "changed_files": r.get("changed_files")} for r, j in zip(inst, judged)]
        if "H" in sets:
            reqs = f9.fuzz_requests(root, disc["forms"], sorted(disc["forms"]), 3000, suffix)
            resp, bad_alive, slow, max_s = [], [], 0, 0.0
            for i, rq in enumerate(reqs):
                r = f9.send(port, rq)
                resp.append({**rq, **r, "target_hex_sha256": common.sha256_bytes(rq["target"].encode("utf-8", "surrogateescape")),
                             "target": rq["target"].encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")})
                if i % 50 == 49 and not f9.server_alive(port, F9_STATUS):
                    bad_alive.append(i)
            if not f9.server_alive(port, F9_STATUS):
                bad_alive.append("конец")
            alive = srv.poll() is None
            def bad2(r):
                return r["status"] is None or r["status"] >= 500 or (r["seconds"] or 0) > 5
            f2 = [r for r in resp if bad2(r)]
            k2 = len(f2) + len(bad_alive) + (0 if alive else 1)
            crit.append(_criterion("F9-2", k2, len(resp), "zero",
                                   note=f"5xx, обрывы, ответы дольше 5 с: {len(f2)}; проверок страницы состояния не 200: {len(bad_alive)}; "
                                        f"процесс сервера жив в конце: {alive}"))
            mut = [r for r in resp if r["method"] not in ("GET", "HEAD")]
            f3 = [r for r in mut if r["status"] is not None and 200 <= r["status"] < 300]
            crit.append(_criterion("F9-3", len(f3), len(mut), "zero", note="изменяющие методы (POST, PUT, DELETE, PATCH): ответы 2xx"))
            xs = [r for r in resp if r["xss"]]
            f4 = [r for r in xs if r.get("xss_reflected")]
            crit.append(_criterion("F9-4", len(f4), len(xs), "zero", note="маркер <script>w2xss()</script> в теле ответа без экранирования"))
            doc["set_H"] = {"requests": len(resp), "by_method": _count([r["method"] for r in resp]),
                            "by_status": _count([str(r["status"]) for r in resp]), "max_seconds": round(max((r["seconds"] or 0) for r in resp), 3),
                            "inputs_sha256": common.sha256_obj([[q["method"], q["target"].encode("utf-8", "surrogateescape").hex()] for q in reqs]),
                            "failed": f2, "mutating_2xx": f3, "xss_reflected": f4, "status_page_failures_at": bad_alive}
        else:
            reqs = []
    finally:
        if srv is not None:
            srv.terminate()
            try:
                srv.wait(10)
            except Exception:
                srv.kill()
        subprocess.run(["rm", "-rf", str(tree)])
    if "X" in sets:
        funcs = [("mc_mvp.screening_live", "run", 4), ("mc_mvp.investigate", "run", 4), ("mc_mvp.claims_live", "check", 1),
                 ("mc_mvp.blindspot_live", "check", 1), ("mc_mvp.blindspot_live", "required_n", 1)]
        calls = f9.garbage_calls(root, funcs, 2000, suffix)
        mods = {m: importlib.import_module(m) for m, _, _ in funcs}
        bad, by = [], {}
        for c in calls:
            call = common.safe_call(getattr(mods[c["module"]], c["func"]), *c["args"])
            ok, why = f9.judge_call(call)
            key = f"{c['module']}.{c['func']}"
            by.setdefault(key, [0, 0])
            by[key][0] += 1
            if not ok:
                by[key][1] += 1
                bad.append({"i": c["i"], "call": key, "args": repr(c["args"])[:400], "why": why})
        crit.append(_criterion("F9-5", len(bad), len(calls), "zero", note="исключения, ответы не словарь, отказ без причины"))
        doc["set_X"] = {"calls": len(calls), "by_function": {k: {"n": v[0], "bad": v[1]} for k, v in by.items()},
                        "inputs_sha256": common.sha256_obj([[c["module"], c["func"], repr(c["args"])] for c in calls]),
                        "failed": bad}
    doc["elapsed_s"] = round(time.time() - t0, 1)
    doc["code_version"] = {"git_head": common.git("rev-parse", "HEAD"), "mc_mvp_VERSION": common.mvp_version()["VERSION"],
                           "seed_suffix": suffix}
    doc["result"] = _total(crit)
    return doc


def run_f5v2r(sets):      # регрессия формы: те же наборы и зёрна, что F5_v2 (суффикс _r2)
    d = run_f5(sets, "_r2")
    d["regression_of"] = "trial_F5_v2.json"
    return d


def run_f4v2(sets):
    return run_f4(sets, "_r2")


def run_f9v2(sets):
    return run_f9(sets, "_r2")


def run_f9v3(sets):      # повтор F9 на текущей версии продукта: зёрна H и X с суффиксом _r3, критерии и пороги прежние
    return run_f9(sets, "_r3", "F9_v3")


# ---------------------------------------------------------------- F3

PARTS = common.EVIDENCE / "parts"


def _close(a, b, rel=1e-7, ab=1e-9) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= max(ab, rel * max(abs(a), abs(b)))


class _RefCache:
    def __init__(self):
        from . import screen_ref
        self.ref = screen_ref
        self.memo = {}

    def family(self, pairs: list[dict]) -> list[dict]:
        res = []
        for p in pairs:
            key = (p["pair_id"], p["months"][0], p["months"][-1], tuple(p["output_price"]), tuple(p["input_price"]))
            if key not in self.memo:
                self.memo[key] = self.ref.screen_pair(p)
            res.append(dict(self.memo[key]))
        adj = self.ref.holm([r["p_value"] for r in res], len(res))
        for r, a in zip(res, adj):
            r["p_adjusted"] = a
            if r["status"] != "insufficient_data":
                r["status"] = "signal" if a <= self.ref.DECLARED["alpha"] else "no_signal"
        return res


def _f3_compare(call: dict, fam: list[dict], idx: int = 0) -> dict:
    """Ответ продукта против эталона по SPEC §14. Возвращает {"ok", "why", "observed", "expected"}."""
    exp = fam[idx]
    e_status = "refused" if exp["status"] == "insufficient_data" else exp["status"]
    expected = {"status": e_status, "n": exp["n_months_used"], "n_up": exp["n_input_up"], "n_down": exp["n_input_down"],
                "reasons": exp["reasons"], "cpt_up": exp["cpt_up"], "cpt_down": exp["cpt_down"],
                "asymmetry": exp["asymmetry"], "p_value": exp["p_value"], "p_adjusted": exp["p_adjusted"],
                "count_ge": exp["count_ge"], "near_ties": exp["near_ties"],
                "family_near_ties": sum((r["near_ties"] or 0) for r in fam)}
    if not call["ok"]:
        return {"ok": False, "why": "сбой продукта: " + call["error"], "observed": None, "expected": expected}
    r = call["result"]
    if not isinstance(r, dict) or "status" not in r:
        return {"ok": False, "why": "ответ не словарь со статусом", "observed": None, "expected": expected}
    st = r.get("statistics") or {}
    bs = st.get("bootstrap") or {}
    rr = r.get("refusal_reason") if isinstance(r.get("refusal_reason"), dict) else {}
    ob = {"status": r.get("status"), "n": st.get("n_months_used"), "n_up": st.get("n_input_up"),
          "n_down": st.get("n_input_down"), "cpt_up": st.get("cpt_up"), "cpt_down": st.get("cpt_down"),
          "asymmetry": st.get("asymmetry"), "p_value": r.get("p_value"), "p_adjusted": r.get("p_adjusted"),
          "count_ge": bs.get("count_ge"), "family_size": (r.get("holm") or {}).get("family_size"),
          "refusal_code": rr.get("code"), "reasons": rr.get("reasons"),
          "calibration_present": isinstance(r.get("calibration"), dict)}
    why = []
    if ob["status"] != e_status:
        why.append(f"статус {ob['status']} ≠ {e_status}")
    if (ob["n"], ob["n_up"], ob["n_down"]) != (expected["n"], expected["n_up"], expected["n_down"]):
        why.append(f"n/n_up/n_down {(ob['n'], ob['n_up'], ob['n_down'])} ≠ {(expected['n'], expected['n_up'], expected['n_down'])}")
    if e_status != "refused" and ob["status"] != "refused":
        for k in ("cpt_up", "cpt_down", "asymmetry"):
            if not _close(ob[k], expected[k]):
                why.append(f"{k} {ob[k]} ≠ {expected[k]}")
        nt = expected["near_ties"] or 0
        if not isinstance(ob["count_ge"], int) or abs(ob["count_ge"] - expected["count_ge"]) > nt:
            why.append(f"count_ge {ob['count_ge']} ≠ {expected['count_ge']} (near_ties {nt})")
        elif nt == 0 and not _close(ob["p_value"], expected["p_value"], 0, 1e-12):
            why.append(f"p {ob['p_value']} ≠ {expected['p_value']}")
        if expected["family_near_ties"] == 0 and not _close(ob["p_adjusted"], expected["p_adjusted"], 1e-9, 1e-12):
            why.append(f"p_adjusted {ob['p_adjusted']} ≠ {expected['p_adjusted']}")
        if ob["family_size"] != len(fam):
            why.append(f"семья {ob['family_size']} ≠ {len(fam)}")
        if isinstance(ob["p_adjusted"], (int, float)) and (ob["status"] == "signal") != (ob["p_adjusted"] <= 0.05):
            why.append("статус не согласован с p_adjusted")
    return {"ok": not why, "why": "; ".join(why), "observed": ob, "expected": expected}


def _write_part(func: str, sid: str, doc: dict) -> None:
    PARTS.mkdir(parents=True, exist_ok=True)
    (PARTS / f"{func}_{sid}.json").write_text(json.dumps(common.jsonable(doc), ensure_ascii=False, indent=0,
                                                          allow_nan=False) + "\n", encoding="utf-8")


def _f3_world_sets(mod, rec, series, sids, real_csv, refc, tmp, suffix: str = ""):
    from . import channel, gen_screen as gs
    out = {}
    for sid in sids:
        cases = gs.generate(rec["protocol_sha256"], series, sets=[sid], suffix=suffix)[sid]
        rows = []
        for c in cases:
            data = channel.synthetic_csv(real_csv, gs.csv_replace(c))
            path = tmp / (c["id"].replace(":", "_") + ".csv")
            path.write_bytes(data)
            call = common.safe_call(mod.run, gs.INPUT_PRODUCT, gs.OUTPUT_PRODUCT, gs.FIRST, gs.LAST,
                                    tidy_path=str(path))
            ov = {gs.OUTPUT_PRODUCT: channel.parsed_values(data, gs.OUTPUT_PRODUCT),
                  gs.INPUT_PRODUCT: channel.parsed_values(data, gs.INPUT_PRODUCT)}
            fam = refc.family(gs.family_pairs(series, gs.FIRST, gs.LAST, ov))
            cmp_ = _f3_compare(call, fam)
            rows.append({"id": c["id"], "truth": c["truth"], "csv_sha256": common.sha256_bytes(data),
                         "seconds": round(call["seconds"], 4), **cmp_})
            path.unlink()
        out[sid] = rows
    return out


def run_f3(sets: list[str], suffix: str = "", name: str = "F3") -> dict:
    import inspect
    import tempfile
    from pathlib import Path
    from . import channel, gen_screen as gs
    head = common.run_header(name)
    pf = "F3" if not suffix else "F3v2"       # префикс файлов частей: прежние части F3 не затрагиваются
    mod = _import("mc_mvp.screening_live")
    if mod is None:
        return {**head, "result": "ждёт функцию", "criteria": []}
    rec = common.check_frozen(write_if_absent=True)
    root = rec["protocol_sha256"]
    series = common.read_snapshot()
    real_csv = common.ROOT / common.SNAPSHOT_CSV
    channel_kind = "A" if "tidy_path" in inspect.signature(mod.run).parameters else "B"
    if channel_kind != "A":
        raise SystemExit("канал B для F3 не реализован в этом прогоне: нужен параметр tidy_path")
    refc = _RefCache()
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="w2_f3_") as td:
        tmp = Path(td)
        world_sids = [s for s in sets if s in gs.SIZES]
        res = _f3_world_sets(mod, rec, series, world_sids, real_csv, refc, tmp, suffix)
        for sid, rows in res.items():
            _write_part(pf, sid, {"set": sid, "protocol_sha256": root, "channel": channel_kind,
                                    "trials_head": common.git("rev-parse", "HEAD"), "mc_mvp": common.mvp_version(),
                                    "rows": rows})
        if "R" in sets:
            rows = []
            for c in gs.generate_r(root, series, suffix):
                rep = {gs.OUTPUT_PRODUCT: dict(zip(c["months"], c["output_price"])),
                       gs.INPUT_PRODUCT: dict(zip(c["months"], c["input_price"]))}
                data = channel.synthetic_csv(real_csv, rep)
                path = tmp / (c["id"].replace(":", "_") + ".csv")
                path.write_bytes(data)
                call = common.safe_call(mod.run, gs.INPUT_PRODUCT, gs.OUTPUT_PRODUCT, c["start"], c["end"],
                                        tidy_path=str(path))
                ov = {gs.OUTPUT_PRODUCT: channel.parsed_values(data, gs.OUTPUT_PRODUCT),
                      gs.INPUT_PRODUCT: channel.parsed_values(data, gs.INPUT_PRODUCT)}
                fam = refc.family(gs.family_pairs(series, c["start"], c["end"], ov))
                cmp_ = _f3_compare(call, fam)
                refused_ok = (cmp_["observed"] or {}).get("status") == "refused" if cmp_["observed"] else False
                rows.append({"id": c["id"], "kind": c["kind"], "start": c["start"], "end": c["end"],
                             "removed": c.get("removed"), "csv_sha256": common.sha256_bytes(data),
                             "refused_flag_ok": refused_ok == (cmp_["expected"]["status"] == "refused"),
                             "reasons_ok": (sorted((cmp_["observed"] or {}).get("reasons") or []) ==
                                            sorted(cmp_["expected"]["reasons"])) if refused_ok else None, **cmp_})
                path.unlink()
            _write_part(pf, "R", {"set": "R", "protocol_sha256": root, "rows": rows,
                                    "trials_head": common.git("rev-parse", "HEAD")})
        if "U" in sets:
            rows = []
            for c in gs.generate_u(root):
                a = c["call"]
                call = common.safe_call(mod.run, a["input_id"], a["output_id"], a["start"], a["end"])
                r = call.get("result") if call["ok"] else None
                rr = r.get("refusal_reason") if isinstance(r, dict) else None
                text = (rr.get("text") if isinstance(rr, dict) else rr) if rr else None
                ok = call["ok"] and isinstance(r, dict) and r.get("status") == "refused" and \
                    isinstance(text, str) and text.strip() != ""
                rows.append({"id": c["id"], "call": a, "kind": c["kind"], "ok": ok,
                             "observed": {"status": r.get("status") if isinstance(r, dict) else None,
                                          "reason": rr}, "error": None if call["ok"] else call["error"]})
            _write_part(pf, "U", {"set": "U", "protocol_sha256": root, "rows": rows})
        if "G" in sets or "W" in sets:
            cat = _import("mc_mvp.catalog")
            prs = {p["id"]: p for p in cat.pairs()}
            rp = json.loads((common.ROOT / "mc_model" / "real_pairs.json").read_text(encoding="utf-8"))["pairs"]
            recorded = {s_["pair_id"]: s_ for s_ in json.loads((common.ROOT / "handoffs/w9/signals_1329.json")
                                                             .read_text(encoding="utf-8"))["signals"]}
            for sid in [x for x in ("G", "W") if x in sets]:
                wins = [(gs.FIRST, gs.LAST)] if sid == "G" else [(a, b) for a in gs.W_STARTS for b in gs.W_ENDS]
                rows = []
                for (a, b) in wins:
                    fam = refc.family(gs.family_pairs(series, a, b))
                    for idx, p in enumerate(rp):
                        cp = prs[p["id"]]
                        call = common.safe_call(mod.run, cp["input_id"], cp["output_id"], a, b)
                        cmp_ = _f3_compare(call, fam, idx)
                        row = {"id": f"F3:{sid}:{p['id']}:{a}:{b}", "pair_id": p["id"], "start": a, "end": b, **cmp_}
                        if sid == "G":
                            w9 = recorded[p["id"]]
                            ob = cmp_["observed"] or {}
                            w9why = []
                            st9 = "refused" if w9["status"] == "insufficient_data" else w9["status"]
                            if ob.get("status") != st9:
                                w9why.append(f"статус {ob.get('status')} ≠ W9 {st9}")
                            for k_ in ("cpt_up", "cpt_down", "asymmetry", "p_value", "p_adjusted"):
                                if not _close(ob.get(k_), w9[k_]):
                                    w9why.append(f"{k_} {ob.get(k_)} ≠ W9 {w9[k_]}")
                            if (ob.get("n"), ob.get("n_up"), ob.get("n_down")) != \
                                    (w9["n_months_used"], w9["n_input_up"], w9["n_input_down"]):
                                w9why.append("n ≠ W9")
                            row["w9_ok"], row["w9_why"] = not w9why, "; ".join(w9why)
                        rows.append(row)
                _write_part(pf, sid, {"set": sid, "protocol_sha256": root, "rows": rows})
        # контроль кэша: 20 миров N1 заново в отдельном процессе
        if "N1" in sets:
            ctrl = []
            for c in gs.generate(root, series, sets=["N1"], stop=20, suffix=suffix)["N1"]:
                data = channel.synthetic_csv(real_csv, gs.csv_replace(c))
                path = tmp / ("ctrl_" + c["id"].replace(":", "_") + ".csv")
                path.write_bytes(data)
                sub = channel.run_calls(common.ROOT, [{"module": "mc_mvp.screening_live", "func": "run",
                                                       "args": [gs.INPUT_PRODUCT, gs.OUTPUT_PRODUCT, gs.FIRST, gs.LAST],
                                                       "kwargs": {"tidy_path": str(path)}}])
                r = sub["results"][0]
                ctrl.append({"id": c["id"], "status": (r.get("result") or {}).get("status") if r["ok"] else None,
                             "p_value": (r.get("result") or {}).get("p_value") if r["ok"] else None})
                path.unlink()
            _write_part(pf, "control", {"set": "control", "rows": ctrl})
    return _f3_merge(head, rec, channel_kind, time.time() - t0, pf)


def _f3_merge(head, rec, channel_kind, elapsed, pf: str = "F3") -> dict:
    from . import gen_screen as gs
    parts = {}
    for p in sorted(PARTS.glob(pf + "_*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("protocol_sha256", rec["protocol_sha256"]) != rec["protocol_sha256"]:
            raise SystemExit(f"часть {p.name} от другой редакции протокола")
        parts[d["set"]] = d
    for sid, n in list(gs.SIZES.items()) + [("R", sum(gs.R_SIZE.values())), ("U", gs.U_SIZE)]:
        if sid in parts:
            ids = sorted(int(r["id"].split(":")[2]) for r in parts[sid]["rows"])
            if ids != list(range(n)):
                raise SystemExit(f"набор {sid}: индексы не полны — объединение не делается")
    rows = {sid: d["rows"] for sid, d in parts.items()}

    def sig(r):   # сбой продукта = провал случая: для доли ложных сигналов — в числитель, для мощности — нет
        ob = r.get("observed")
        return (ob is None) or ob.get("status") == "signal"

    def det(r):
        ob = r.get("observed")
        return ob is not None and ob.get("status") == "signal"

    crit = []
    nulls = [r for s_ in ("N1", "N2", "N3") for r in rows.get(s_, [])]
    if all(s_ in rows for s_ in ("N1", "N2", "N3")):
        crit.append(_criterion("F3-1", sum(sig(r) for r in nulls), len(nulls), "upper", 0.075,
                               note="signal / все миры N1+N2+N3; сбой продукта считается ложным сигналом"))
    else:
        crit.append({"id": "F3-1", "role": "PASS/FAIL", "result": "не выполнено: наборы N1–N3 не прогнаны",
                     "k": None, "n": None, "rule": "upper", "threshold": 0.075})
    if "P1" in rows:
        crit.append(_criterion("F3-2", sum(det(r) for r in rows["P1"]), len(rows["P1"]), "lower", 0.50,
                               note="signal / все миры P1; сбой продукта — не обнаружено"))
    else:
        crit.append({"id": "F3-2", "role": "PASS/FAIL", "result": "не выполнено: P1 не прогнан", "k": None, "n": None,
                     "rule": "lower", "threshold": 0.5})
    agree_sets = [s_ for s_ in list(gs.SIZES) + ["R", "W"] if s_ in rows]
    agree = [r for s_ in agree_sets for r in rows[s_]]
    all_needed = all(s_ in rows for s_ in list(gs.SIZES) + ["R", "W"])
    c3 = _criterion("F3-3", sum(not r["ok"] for r in agree), len(agree), "zero",
                    note="совпадение с эталоном SPEC §14 по наборам " + ",".join(agree_sets))
    if not all_needed:
        c3["result"] = "не выполнено: не все наборы прогнаны"
    crit.append(c3)
    if "R" in rows:
        crit.append(_criterion("F3-4", sum(not r["refused_flag_ok"] for r in rows["R"]), len(rows["R"]), "zero",
                               note="флаг refused против эталона"))
    if "U" in rows:
        crit.append(_criterion("F3-5", sum(not r["ok"] for r in rows["U"]), len(rows["U"]), "zero",
                               note="отказ с непустой причиной"))
    if "G" in rows:
        crit.append(_criterion("F3-6", sum(not (r["w9_ok"] and r["ok"]) for r in rows["G"]), len(rows["G"]), "zero",
                               note="против записанных сигналов W9 и эталона"))
    crit.append(_f3_calibration_check())
    info = {sid: stats.share(sum(det(r) for r in rs), len(rs)) for sid, rs in rows.items() if sid in gs.SIZES}
    info["refused_by_set"] = {sid: sum(1 for r in rs if (r.get("observed") or {}).get("status") == "refused")
                              for sid, rs in rows.items() if sid in gs.SIZES}
    crit.append({"id": "F3-8", "role": "справочно", "result": "справочно", "rule": None, "threshold": None,
                 "k": None, "n": None, "note": "доля signal по каждому набору", "values": info})
    if "R" in rows:
        rr = [r for r in rows["R"] if r.get("reasons_ok") is not None]
        crit.append({"id": "F3-9", "role": "справочно", "result": "справочно", "rule": None, "threshold": None,
                     "k": sum(not r["reasons_ok"] for r in rr), "n": len(rr), "note": "коды причин отказа против эталона"})
    ctrl = parts.get("control", {}).get("rows", [])
    if ctrl and "N1" in rows:
        byid = {r["id"]: r for r in rows["N1"]}
        diff = [c["id"] for c in ctrl if (byid[c["id"]].get("observed") or {}).get("status") != c["status"] or
                (byid[c["id"]].get("observed") or {}).get("p_value") != c["p_value"]]
        cache_control = {"worlds": len(ctrl), "differ": diff}
    else:
        cache_control = None
    doc = {**head, "frozen_protocol": rec, "channel": channel_kind,
           "channel_note": "канал A: документированный параметр run(..., tidy_path=...) (docstring screening_live)",
           "elapsed_s_this_run": round(elapsed, 1), "cases": {sid: len(v) for sid, v in rows.items()},
           "criteria": crit, "result": _total(crit), "cache_control": cache_control,
           "parts": {sid: {"trials_head": d.get("trials_head"), "mc_mvp": d.get("mc_mvp")} for sid, d in parts.items()},
           "inputs_sha256": {sid: common.sha256_obj([r.get("csv_sha256") or r.get("call") or r["id"] for r in rs])
                             for sid, rs in rows.items()},
           "failed_cases": {sid: [r for r in rs if not r.get("ok", True) or r.get("w9_ok") is False]
                            for sid, rs in rows.items() if sid != "control"}}
    return doc


def _f3_calibration_check() -> dict:
    """F3-7: ссылки calibration на существующие файлы и числа, которые в файле есть (по ответу на реальном окне)."""
    mod = _import("mc_mvp.screening_live")
    call = common.safe_call(mod.run, "flour_first", "bread_first", "2021-01", "2026-10")
    problems, checked = [], 0
    cal = (call.get("result") or {}).get("calibration") if call["ok"] else None
    if not isinstance(cal, dict):
        return {"id": "F3-7", "role": "PASS/FAIL", "result": "FAIL", "k": 1, "n": 1, "rule": "zero",
                "threshold": 0, "note": "нет calibration в ответе"}
    paths = []

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("path"), str):
                paths.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(cal)
    src = (cal.get("source") or {}).get("path")
    src_doc = None
    for ref in paths:
        p = common.ROOT / ref["path"]
        checked += 1
        if not p.exists():
            problems.append(f"нет файла {ref['path']}")
            continue
        if ref.get("sha256") and common.sha256_file(p) != ref["sha256"]:
            problems.append(f"sha256 {ref['path']} не совпадает")
    if src and (common.ROOT / src).exists():
        src_doc = json.loads((common.ROOT / src).read_text(encoding="utf-8"))
    triples = []

    def walk2(o):
        if isinstance(o, dict):
            if "numerator" in o and "denominator" in o:
                triples.append(o)
            for v in o.values():
                walk2(v)
        elif isinstance(o, list):
            for v in o:
                walk2(v)
    walk2(cal)
    pool = []
    walk_pool = []

    def walk3(o):
        if isinstance(o, dict):
            if "numerator" in o and "denominator" in o:
                pool.append(o)
            for v in o.values():
                walk3(v)
        elif isinstance(o, list):
            for v in o:
                walk3(v)
    if src_doc is not None:
        walk3(src_doc)
    for t in triples:
        checked += 1
        hit = any(q.get("numerator") == t["numerator"] and q.get("denominator") == t["denominator"] and
                  (t.get("upper_95") is None or _close(q.get("upper_95"), t.get("upper_95"), 1e-12, 1e-15))
                  for q in pool)
        if not hit:
            problems.append(f"в {src} нет числа {t.get('numerator')}/{t.get('denominator')} "
                            f"(граница {t.get('upper_95')}) — {t.get('what') or t.get('world')}")
    del walk_pool
    return {"id": "F3-7", "role": "PASS/FAIL", "rule": "zero", "threshold": 0, **stats.share(len(problems), checked),
            "result": "PASS" if not problems else "FAIL", "note": "; ".join(problems[:20]) or
            f"проверено ссылок и чисел: {checked}"}


def run_f5v2(sets):
    return run_f5(sets, "_r2")


def run_f3v2(sets):      # повтор F3 на текущей версии продукта: зёрна миров N/S/P и R с суффиксом _r3, критерии и пороги прежние
    return run_f3(sets, "_r3", "F3_v2")


def run_f6v2(sets):
    return run_f6(sets, True)


def run_f9v4(sets):      # повтор F9 после T-RDY-2 (DEMO журналируемая функция): зёрна H и X с суффиксом _r4, правило «код кнопки - запись» и пороги прежние
    return run_f9(sets, "_r4", "F9_v4")


RUNNERS = {"F9_v4": (run_f9v4, ("I", "H", "X")), "F9_v3": (run_f9v3, ("I", "H", "X")), "F3_v2": (run_f3v2, ("N1", "N2", "N3", "S1", "S2", "S3", "P1", "P2", "P3", "P4", "R", "U", "G", "W")), "F5_v2r": (run_f5v2r, ("T", "F", "C", "E")), "F4_v2": (run_f4v2, ("D", "A", "M", "U", "G")), "F9_v2": (run_f9v2, ("I", "H", "X")), "F5_v2": (run_f5v2, ("T", "F", "C", "E")), "F6_v2": (run_f6v2, ("D", "B1", "B2", "B3", "V", "U")),
           "F4": (run_f4, ("D", "A", "M", "U", "G")),
           "F5": (run_f5, ("T", "F", "C", "E")),
           "F9": (run_f9, ("I", "H", "X")),
           "F6": (run_f6, ("D", "B1", "B2", "B3", "V", "U")),
           "F3": (run_f3, ("N1", "N2", "N3", "S1", "S2", "S3", "P1", "P2", "P3", "P4", "R", "U", "G", "W"))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("func", choices=sorted(RUNNERS))
    ap.add_argument("--sets", default=None)
    a = ap.parse_args(argv)
    fn, default_sets = RUNNERS[a.func]
    sets = a.sets.split(",") if a.sets else list(default_sets)
    doc = fn(sets)
    p = common.write_evidence(a.func, doc)
    print(json.dumps({"function": a.func, "result": doc["result"],
                      "criteria": [(c["id"], c["result"], c.get("k"), c.get("n")) for c in doc["criteria"]],
                      "evidence": str(p.relative_to(common.ROOT))}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
