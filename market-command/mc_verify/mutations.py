"""Программные мутации корректных пакетов и сравнение вердиктов mc_verify и валидатора.

python -m mc_verify.mutations → evidence/w7/mutation_differential.json

Каждая мутация меняет одно место (или одно согласованное место) корректного пакета. Хеши записей
и цепочка журнала пересчитываются, если нарушение не про хеш. Сравнивается вердикт «есть нарушение
или нет» у mc_verify и у чёрного ящика; дополнительно — множества кодов.
"""
import copy
import json
import sys
from pathlib import Path

from .blackbox import ROOT, run_validator_doc
from .canon import rechain_journal, rehash_records
from .checker import check_document

FIX = ROOT / "fixtures" / "valid"
OUT = ROOT / "evidence" / "w7" / "mutation_differential.json"

LABEL_SETS = [["up"], ["flat"], ["down"], ["flat", "up"], ["down", "flat"], ["down", "up"], ["down", "flat", "up"]]
STATUSES = ["supported_within_limits", "refuted", "resolved_within_limits", "insufficient_evidence", "non_identifiable",
            "model_rejected", "depends_on_reading"]
STOPS = ["protocol_complete", "budget_exhausted", "noise_limited", "data_unavailable", "non_identifiable", "model_rejected"]
INT_FN = {"outcome_set_sign", "fnr_threshold_count", "hypergeom_upper_bound", "hypergeom_min_n_support"}


def _rec(doc, rid):
    for r in doc["records"]:
        if r["id"] == rid:
            return r
    raise KeyError(rid)


def _shift_ts(ts, hours):
    import datetime as dt
    t = dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ") + dt.timedelta(hours=hours)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Gen:
    def __init__(self):
        self.items = []

    def add(self, base, kind, desc, doc, fix_hash=True, fix_chain=True):
        if fix_hash:
            rehash_records(doc)
        if fix_chain:
            rechain_journal(doc)
        self.items.append({"base": base, "kind": kind, "change": desc, "doc": doc,
                           "hashes_recomputed": fix_hash, "journal_rechained": fix_chain})


CP_CASES = [(411, 500), (0, 5000), (4990, 5000), (2500, 10000), (12, 100000), (99999, 100000), (50, 200), (500, 500), (3, 40)]


def _cp_doc(orig, x, n, value):
    """Корректный пакет + два наблюдения (x, n) и расчёт clopper_pearson_upper с заданным выходом."""
    from .calc import clopper_pearson_upper  # noqa: F401  (значение передаётся снаружи)
    d = copy.deepcopy(orig)
    tmpl = _rec(d, "obs_audit_positive_k")
    for oid, v in (("obs_cp_x", x), ("obs_cp_n", n)):
        o = copy.deepcopy(tmpl)
        o["id"], o["value"] = oid, v
        o["source"]["ref"] = o["raw_ref"]["locator"] = f"fixtures/raw/{oid}.json"
        d["records"].append(o)
    calc = copy.deepcopy(_rec(d, "calc_m_upper"))
    calc.update(id="calc_cp_upper", function={"name": "clopper_pearson_upper", "version": "0.2.0"},
                inputs=["obs_cp_x", "obs_cp_n"], params={"alpha": 0.05}, output={"value": value, "unit": "доля"})
    d["records"].append(calc)
    for e in d["journal"]:
        if e["action"] == "observation_added" and "obs_audit_positive_k" in e["refs"]:
            e["refs"] += ["obs_cp_x", "obs_cp_n"]
    return d


def generate():
    g = Gen()
    from .calc import clopper_pearson_upper
    base0 = json.loads((FIX / "bundle_valid.json").read_text(encoding="utf-8"))
    from .attainability import attain_mutations
    for base, desc, doc, variant, rule in attain_mutations():
        g.add(base, "attainability_" + variant, desc, doc)
    for x, n in CP_CASES:
        u = clopper_pearson_upper([x, n], {"alpha": 0.05})
        for label, val in (("значение mc_verify", u), ("точечная доля x/n", x / n), ("значение ×(1+1e-6)", u * (1 + 1e-6))):
            g.add("bundle_valid.json", "clopper_pearson_large_n",
                  f"добавлен calc_cp_upper = clopper_pearson_upper([{x}, {n}], alpha=0.05), выход: {label} = {val!r}",
                  _cp_doc(base0, x, n, val))
    for path in sorted(FIX.glob("*.json")):
        base = path.name
        orig = json.loads(path.read_text(encoding="utf-8"))
        recs = orig["records"]

        def mut(fn, kind, desc, **kw):
            d = copy.deepcopy(orig)
            fn(d)
            g.add(base, kind, desc, d, **kw)

        # 1. значение расчёта
        for r in recs:
            if r["type"] != "calculation":
                continue
            v = r["output"]["value"]
            nv = v + 1 if r["function"]["name"] in INT_FN else (v * 1.001 if v != 0 else 0.001)
            mut(lambda d, i=r["id"], nv=nv: _rec(d, i)["output"].__setitem__("value", nv),
                "calc_value", f"{r['id']}.output.value {v} -> {nv}")
        # 1b. значение наблюдения-входа (расчёты не пересчитаны)
        for r in recs:
            if r["type"] == "observation" and isinstance(r["value"], (int, float)):
                nv = r["value"] * 2 if r["value"] else 1
                mut(lambda d, i=r["id"], nv=nv: _rec(d, i).__setitem__("value", nv),
                    "observation_value", f"{r['id']}.value {r['value']} -> {nv}")
        # 2. исход измерения
        for r in recs:
            if r["type"] == "measurement" and r["outcome"]:
                for ls in LABEL_SETS:
                    if sorted(ls) != sorted(r["outcome"]["labels"]):
                        mut(lambda d, i=r["id"], ls=ls: _rec(d, i)["outcome"].__setitem__("labels", list(ls)),
                            "outcome_labels", f"{r['id']}.outcome.labels {r['outcome']['labels']} -> {ls}")
        # 3. состояние гипотезы
        for r in recs:
            if r["type"] != "hypothesis":
                continue
            for st in ("open", "consistent", "eliminated"):
                if st == r["state"]:
                    continue
                mut(lambda d, i=r["id"], st=st: _rec(d, i).__setitem__("state", st),
                    "hypothesis_state", f"{r['id']}.state {r['state']} -> {st} (eliminated_by без изменений)")
            if r["state"] == "eliminated":
                def f(d, i=r["id"]):
                    h = _rec(d, i)
                    h["state"], h["eliminated_by"] = "consistent", None
                mut(f, "hypothesis_state", f"{r['id']}: eliminated -> consistent, eliminated_by -> null")
                def f2(d, i=r["id"]):
                    h = _rec(d, i)
                    idx = h["eliminated_by"]["implication_index"]
                    # 0.3.0: null (исключение совместными исходами) → указать следствие 0; иначе — следующее
                    h["eliminated_by"]["implication_index"] = 0 if idx is None else (idx + 1) % len(h["implications"])
                mut(f2, "hypothesis_state", f"{r['id']}.eliminated_by.implication_index сдвинут на следующее следствие")
            else:
                def f3(d, i=r["id"]):
                    h = _rec(d, i)
                    h["state"] = "eliminated"
                    h["eliminated_by"] = {"observation_ids": ["obs_cost_a_sep", "obs_cost_a_oct"], "implication_index": 0,
                                          "reason": "мутация: исключение без противоречия"}
                mut(f3, "hypothesis_state", f"{r['id']}: {r['state']} -> eliminated с eliminated_by по издержкам")
        # 4. статус вердикта
        for r in recs:
            if r["type"] != "verdict":
                continue
            for st in STATUSES:
                if st != r["status"]:
                    mut(lambda d, i=r["id"], st=st: _rec(d, i).__setitem__("status", st),
                        "verdict_status", f"{r['id']}.status {r['status']} -> {st}")
        # 5. условие остановки
        for k, e in enumerate(orig["journal"]):
            if e["action"] != "stopped":
                continue
            for sc in STOPS + [None]:
                if sc != e["stop_condition"]:
                    mut(lambda d, k=k, sc=sc: d["journal"][k].__setitem__("stop_condition", sc),
                        "stop_condition", f"journal[{k}].stop_condition {e['stop_condition']} -> {sc}")
        # 6. предпосылки гарантии
        for r in recs:
            if r["type"] == "verdict" and r["error_control"]["preconditions"]:
                for j, p in enumerate(r["error_control"]["preconditions"]):
                    for st in ("verified", "declared", "violated", "not_checked"):
                        if st == p["status"]:
                            continue
                        def f(d, i=r["id"], j=j, st=st):
                            pp = _rec(d, i)["error_control"]["preconditions"][j]
                            pp["status"] = st
                            if st == "verified" and not pp["evidence_ref"]:
                                pp["evidence_ref"] = "fixtures/raw/sampling_protocol_check.json"
                        mut(f, "precondition", f"{r['id']}.preconditions[{p['name']}] {p['status']} -> {st}")
                def fdrop(d, i=r["id"]):
                    _rec(d, i)["error_control"]["preconditions"].pop(0)
                mut(fdrop, "precondition", f"{r['id']}: удалена предпосылка {r['error_control']['preconditions'][0]['name']}")
        # 7. пороги
        for r in recs:
            if r["type"] == "measurement" and r["resolution"]["dead_zone"] is not None:
                dz, nh = r["resolution"]["dead_zone"], r["resolution"]["noise_halfwidth"]
                mut(lambda d, i=r["id"], v=dz * 2: _rec(d, i)["resolution"].__setitem__("dead_zone", v),
                    "threshold", f"{r['id']}.resolution.dead_zone {dz} -> {dz * 2} (расчёт исхода не изменён)")
                mut(lambda d, i=r["id"], v=nh + 0.5: _rec(d, i)["resolution"].__setitem__("noise_halfwidth", v),
                    "threshold", f"{r['id']}.resolution.noise_halfwidth {nh} -> {nh + 0.5} (расчёт исхода не изменён)")
                if r["outcome"]:
                    cid = r["outcome"]["calculation_id"]

                    def fboth(d, i=r["id"], cid=cid, v=dz * 1.5):
                        _rec(d, i)["resolution"]["dead_zone"] = v
                        _rec(d, cid)["params"]["dead_zone"] = v
                    mut(fboth, "threshold_consistent", f"{r['id']} и {cid}: dead_zone {dz} -> {dz * 1.5} согласованно (выход расчёта не изменён)")
        for r in recs:
            if r["type"] == "calculation":
                for key, nv in (("tau", 0.25), ("alpha", 0.1)):
                    if key in r["params"]:
                        mut(lambda d, i=r["id"], key=key, nv=nv: _rec(d, i)["params"].__setitem__(key, nv),
                            "threshold", f"{r['id']}.params.{key} {r['params'][key]} -> {nv} (выход не изменён)")
        for r in recs:
            if r["type"] == "verdict" and r["error_control"]["alpha"] is not None:
                for nv in (0.01, 0.5):
                    mut(lambda d, i=r["id"], nv=nv: _rec(d, i)["error_control"].__setitem__("alpha", nv),
                        "threshold", f"{r['id']}.error_control.alpha {r['error_control']['alpha']} -> {nv}")
                mut(lambda d, i=r["id"]: _rec(d, i)["error_control"].__setitem__("family_size", 2),
                    "threshold", f"{r['id']}.error_control.family_size 1 -> 2")
        # 8. бюджет
        for amt in (0, 1, 2, 3, 6, 7, 100, None):
            if orig["case"]["budget"] is not None and amt == orig["case"]["budget"]["amount"]:
                continue

            def fb(d, amt=amt):
                if amt is None:
                    d["case"]["budget"] = None
                else:
                    d["case"]["budget"]["amount"] = amt
            mut(fb, "budget", f"case.budget.amount -> {amt}")
        for r in recs:
            if r["type"] == "measurement":
                for nc in (0, 3, 6):
                    if nc != r["cost"]["amount"]:
                        mut(lambda d, i=r["id"], nc=nc: _rec(d, i)["cost"].__setitem__("amount", nc),
                            "measurement_cost", f"{r['id']}.cost.amount {r['cost']['amount']} -> {nc}")
        # 9. доступность
        for r in recs:
            if r["type"] == "measurement":
                for av in ("available_public", "requires_request", "requires_audit", "unavailable"):
                    if av != r["availability"]:
                        mut(lambda d, i=r["id"], av=av: _rec(d, i).__setitem__("availability", av),
                            "measurement_availability", f"{r['id']}.availability {r['availability']} -> {av}")
        for r in recs:
            if r["type"] == "observation":
                mut(lambda d, i=r["id"]: _rec(d, i).__setitem__("available_at", _shift_ts(_rec(d, i)["available_at"], 48)),
                    "available_at", f"{r['id']}.available_at +48 ч")
        # 10. время расчётов и вердиктов
        for r in recs:
            if r["type"] == "calculation":
                mut(lambda d, i=r["id"]: _rec(d, i).__setitem__("as_of", _shift_ts(_rec(d, i)["as_of"], -30 * 24)),
                    "pit", f"{r['id']}.as_of −30 сут")
            if r["type"] == "verdict":
                mut(lambda d, i=r["id"]: _rec(d, i).__setitem__("issued_at", _shift_ts(_rec(d, i)["issued_at"], -30 * 24)),
                    "pit", f"{r['id']}.issued_at −30 сут")
        # 11. порядок журнала
        J = orig["journal"]
        for k in range(len(J) - 1):
            def fs(d, k=k):
                j = d["journal"]
                j[k], j[k + 1] = j[k + 1], j[k]
                for n, e in enumerate(j):
                    e["seq"] = n + 1
            mut(fs, "journal_order", f"journal[{k}] <-> journal[{k + 1}] (seq перенумерован, цепочка пересчитана)")
        mut(lambda d: d["journal"][3].__setitem__("at", _shift_ts(d["journal"][3]["at"], -24)),
            "journal_order", "journal[3].at −24 ч (раньше предыдущей записи)")
        # 12. хеш без пересчёта
        for idx in (0, len(recs) - 1):
            mut(lambda d, idx=idx: d["records"][idx].__setitem__("content_hash", "sha256:" + "1" * 64),
                "hash", f"records[{idx}].content_hash подменён", fix_hash=False)
        mut(lambda d: d["journal"][2].__setitem__("reason", "переписано"), "hash", "journal[2].reason изменён без пересчёта цепочки",
            fix_hash=False, fix_chain=False)
        # 14. утверждения, эпистемика, основание данных, пересмотр (поставка 2)
        for r in recs:
            if r["type"] == "claim":
                if r["formal"] and r["formal"]["value"] is not None:
                    nv = r["formal"]["value"] * 1.1
                    mut(lambda d, i=r["id"], nv=nv: _rec(d, i)["formal"].__setitem__("value", nv),
                        "claim_value", f"{r['id']}.formal.value {r['formal']['value']} -> {nv}")
                for es in ("observed", "computed", "model_estimate", "assumption", "unverified"):
                    if es != r["epistemic_status"]:
                        mut(lambda d, i=r["id"], es=es: _rec(d, i).__setitem__("epistemic_status", es),
                            "claim_epistemic", f"{r['id']}.epistemic_status {r['epistemic_status']} -> {es}")
            if r["type"] == "verdict":
                for db in ("real", "synthetic", "mixed", "none"):
                    if db != r["data_basis"]:
                        mut(lambda d, i=r["id"], db=db: _rec(d, i).__setitem__("data_basis", db),
                            "data_basis", f"{r['id']}.data_basis {r['data_basis']} -> {db}")
                if r["supersedes"]:
                    mut(lambda d, i=r["id"]: _rec(d, i).__setitem__("supersedes", None),
                        "supersedes", f"{r['id']}.supersedes -> null")
        # 15. уточнения 0.2.1: retrieved_at, единица стоимости, два следствия на переменную
        for r in recs:
            if r["type"] == "observation":
                mut(lambda d, i=r["id"]: _rec(d, i).__setitem__("retrieved_at", _shift_ts(_rec(d, i)["available_at"], -1)),
                    "retrieved_at", f"{r['id']}.retrieved_at = available_at − 1 ч")
            if r["type"] == "measurement":
                mut(lambda d, i=r["id"]: _rec(d, i)["cost"].__setitem__("unit", "записей" if _rec(d, i)["cost"]["unit"] != "записей" else "условных единиц"),
                    "cost_unit", f"{r['id']}.cost.unit заменена")
            if r["type"] == "hypothesis":
                def fdup(d, i=r["id"]):
                    h = _rec(d, i)
                    h["implications"].append(copy.deepcopy(h["implications"][0]))
                mut(fdup, "implication_dup", f"{r['id']}: продублировано следствие implications[0]")
        # 16. Q20 (0.2.4): p-значения опираются на разные расчёты порога
        if any(r["id"] == "calc_m_star" for r in recs) and any(r["id"] == "calc_refute_pvalue" for r in recs):
            for tau in (0.2, 0.25):
                def fsplit(d, tau=tau):
                    from .calc import fnr_threshold_count, refute_pvalue_exact
                    m2 = copy.deepcopy(_rec(d, "calc_m_star"))
                    m2["id"], m2["params"] = "calc_m_star_b", {"tau": tau}
                    t1 = _rec(d, m2["inputs"][0])["value"]
                    m2["output"]["value"] = fnr_threshold_count([t1], {"tau": tau})
                    d["records"].append(m2)
                    rp = _rec(d, "calc_refute_pvalue")
                    rp["inputs"] = rp["inputs"][:3] + ["calc_m_star_b"]
                    vals = [_rec(d, x)["value"] for x in rp["inputs"][:3]]
                    rp["output"]["value"] = float(refute_pvalue_exact(*[int(v) for v in vals], m2["output"]["value"]))
                mut(fsplit, "fnr_split", f"calc_refute_pvalue опирается на отдельный calc_m_star_b (tau={tau}), выходы пересчитаны")
        # 13. контрольные мутации без семантики (нарушения не ожидается)
        mut(lambda d: d["journal"][1].__setitem__("reason", "другая формулировка причины"), "control", "journal[1].reason: текст изменён, цепочка пересчитана")
        for r in recs:
            if r["type"] == "verdict":
                mut(lambda d, i=r["id"]: _rec(d, i)["limits"].append("дополнительное ограничение (контроль)"),
                    "control", f"{r['id']}.limits: добавлено ограничение")
    return g.items


def run():
    items = generate()
    rows = []
    for n, it in enumerate(items):
        ch = check_document(it["doc"])
        mine = sorted({f.code for f in ch.findings})
        rc, bb, lines = run_validator_doc(it["doc"])
        rows.append({
            "n": n, "base": it["base"], "kind": it["kind"], "change": it["change"],
            "hashes_recomputed": it["hashes_recomputed"], "journal_rechained": it["journal_rechained"],
            "mc_verify_violation": bool(mine), "validator_violation": bool(bb),
            "mc_verify_codes": mine, "validator_codes": sorted(bb),
            "mc_verify_findings": [f.line() for f in ch.findings], "validator_output": lines,
        })
    return rows


def summarize(rows, analysis):
    dis = [r for r in rows if r["mc_verify_violation"] != r["validator_violation"]]
    code_dis = [r for r in rows if r["mc_verify_violation"] == r["validator_violation"] and r["mc_verify_codes"] != r["validator_codes"]]
    by_kind = {}
    for r in rows:
        k = by_kind.setdefault(r["kind"], {"mutations": 0, "both_violation": 0, "both_ok": 0, "verdict_disagreements": 0, "code_set_differences": 0})
        k["mutations"] += 1
        if r["mc_verify_violation"] and r["validator_violation"]:
            k["both_violation"] += 1
        elif not r["mc_verify_violation"] and not r["validator_violation"]:
            k["both_ok"] += 1
        else:
            k["verdict_disagreements"] += 1
        if r["mc_verify_codes"] != r["validator_codes"]:
            k["code_set_differences"] += 1
    dis_out = []
    for r in dis + code_dis:
        a = None
        for key, val in analysis.items():
            if key(r):
                a = val
                break
        x = {k: r[k] for k in ("n", "base", "kind", "change", "mc_verify_codes", "validator_codes", "mc_verify_findings", "validator_output")}
        x["type"] = "вердикт различается" if r in dis else "вердикт совпадает, множества кодов различаются"
        x["minimal_example"] = f"fixtures/valid/{r['base']} + одна правка: {r['change']}" + ("" if not r["hashes_recomputed"] else "; content_hash и цепочка журнала пересчитаны")
        x["analysis"] = a or {"class": "не разобрано"}
        dis_out.append(x)
    return {
        "what": "Мутации корректных пакетов fixtures/valid/*.json: вердикт «есть нарушение» mc_verify против валидатора-чёрного-ящика",
        "command": "python -m mc_verify.mutations",
        "mutations_total": len(rows),
        "verdict_disagreements": len(dis),
        "code_set_differences_with_same_verdict": len(code_dis),
        "both_found_violation": sum(1 for r in rows if r["mc_verify_violation"] and r["validator_violation"]),
        "both_found_no_violation": sum(1 for r in rows if not r["mc_verify_violation"] and not r["validator_violation"]),
        "by_kind": by_kind,
        "unexplained": sum(1 for x in dis_out if x["analysis"].get("class") == "не разобрано"),
        "disagreements": dis_out,
        "caveat": "Мутация без нарушения у обеих реализаций не доказывает, что нарушения нет: обе следуют одной спецификации. "
                  "Совпадение вердиктов снижает только риск ошибки реализации на этих мутациях.",
        "all_mutations": [{k: r[k] for k in ("n", "base", "kind", "change", "mc_verify_codes", "validator_codes")} for r in rows],
    }


def main():
    from .mutation_analysis import ANALYSIS
    rows = run()
    rep = summarize(rows, ANALYSIS)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"мутаций: {rep['mutations_total']}, расхождений вердикта: {rep['verdict_disagreements']}, "
          f"различий множеств кодов: {rep['code_set_differences_with_same_verdict']}, без разбора: {rep['unexplained']}")
    print("записано:", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
