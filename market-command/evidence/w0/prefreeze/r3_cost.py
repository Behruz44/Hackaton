"""W0, предзаморозочный аудит: расход ядра после недостижимости ответа (R3) и разложение критерия core_cost.

    cd <корень репозитория>
    python evidence/w0/prefreeze/r3_cost.py --set <каталог набора с inputs/ и truth/> --outputs <выходы ядра> \
        --recorded evidence/w2/open_large_core_0_4_0.json --out evidence/w0/prefreeze/r3_cost.json

    python evidence/w0/prefreeze/r3_cost.py --model-states <выход.json>
    python evidence/w0/prefreeze/r3_cost.py --replay-files <выход.json> <передача ядра> ...

Набор и выходы ядра получаются командой оценщика (на HEAD 8f095d1 это даёт побайтно те же выходы, что записаны):
    python -m mc_devsim.run_open --core-dir . --work <tmp> --large-seed 20261128 --large-n 3000 --report-dir <tmp>

Метод (код продукта не меняется и не перезапускается, читаются только файлы):
1. Порядок выполнения измерений — из записей ядра: допущения вердикта «измерение <id>: ...» идут в порядке
   выполнения (mc_core/engine.py, _verdict); сверяется с метками as_of расчётов исхода.
2. Для каждого префикса выполненных измерений состояние вопроса пересчитывается правилами самого ядра
   (mc_core.rules: C, M*, информативность, K по D8) по исходам, которые ядро записало, и следствиям гипотез из
   выхода ядра. Состояния: R1 (C пусто), resolved (один класс ответа), attainable (M* не пуст), unattainable
   (C не пусто, классов больше одного, M* пуст — R7, если бы остановка была разрешена).
3. Момент недостижимости — первый префикс в состоянии unattainable. Измерения после него — «после недостижимости».
   Недостижимость поглощающая (из неё возможен только переход в R1); это проверяется, а не предполагается.
4. Независимая сверка тех же состояний и K — реализацией оценщика W2 (mc_devsim.mstar.derive, режим spec) на
   документе выхода, в котором невыполненные на этом шаге измерения возвращены в статус candidate.
5. Принуждение контрактом: для каждого измерения после недостижимости проверяется, что оно входило в K (R3:
   K не пусто — остановка запрещена). Дополнительно валидатор контрактов 0.3.2 запускается на документе,
   обрезанном в момент недостижимости: код E_STOP по stop_condition означает, что остановка там запрещена.
6. Базовая стратегия «самое дешёвое первым» — как у оценщика (mc_devsim.oracle.cheapest_first); её шаги
   пересчитываются тем же способом (п. 2) на тех же следствиях гипотез, чтобы разделить её расход так же.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from math import inf
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from mc_contracts import calc  # noqa: E402
from mc_contracts.validate import validate  # noqa: E402
from mc_core import rules, signatures  # noqa: E402
from mc_devsim import evaluate as ev, mstar, oracle  # noqa: E402
from mc_devsim.manifest import tree_hash  # noqa: E402

ALPHA = 0.05
ASSUMPTION_PREFIX = "измерение "
# сообщение валидатора 0.3.2 о преждевременной остановке передачи (mc_contracts/validate.py, правило R3, находка W7 Q59);
# другое E_STOP по stop_condition («из записей выводится ...») означает несовпадение условия, а не запрет остановки
PREMATURE = "E_STOP stop_condition: преждевременная остановка"


def cp_upper(x: int, n: int):
    if n == 0:
        return None
    return calc.compute("clopper_pearson_upper", calc.VERSION, [x, n], {"alpha": ALPHA})


def frac(x: int, n: int) -> dict:
    return {"numerator": x, "denominator": n, "upper_95": cp_upper(x, n)}


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


class Scenario:
    """Записи одного выхода ядра, нужные для пересчёта состояния по префиксам."""

    def __init__(self, doc: dict, strict: bool = True):
        self.doc = doc
        recs = {r["id"]: r for r in doc["records"]}
        q = doc["case"]["questions"][0]
        self.cls = {h: a["label"] for a in q["answers"] for h in a["hypothesis_ids"]}
        self.hyps = {h: rules.joint_rows(recs[h]["implications"], recs[h].get("joint_implications")) for h in self.cls}
        self.msrs = {r["id"]: r for r in doc["records"]
                     if r["type"] == "measurement" and r["resolution"]["type"] == "sign"}
        self.budget = doc["case"]["budget"]["amount"] if doc["case"]["budget"] is not None else inf
        self.proxy = {m for m, r in self.msrs.items() if r.get("indicator") == "proxy"}
        verdict = next(r for r in doc["records"] if r["type"] == "verdict" and r["subject"]["type"] == "question")
        self.verdict = verdict
        self.order = [a[len(ASSUMPTION_PREFIX):].split(":", 1)[0] for a in verdict["assumptions"]
                      if a.startswith(ASSUMPTION_PREFIX)]
        executed = {m for m, r in self.msrs.items() if r["status"] == "executed"}
        # сверка порядка по времени расчёта исхода
        by_time = sorted(executed, key=lambda m: (recs[self.msrs[m]["outcome"]["calculation_id"]]["as_of"], m))
        self.order_source = "verdict.assumptions"
        if set(self.order) != executed or len(self.order) != len(executed):
            if strict:
                raise AssertionError(f"{doc['case']['id']}: порядок из допущений {self.order} не совпадает с выполненными {sorted(executed)}")
            self.order, self.order_source = by_time, "calculation.as_of"   # передача не от ядра (эталон генератора W0)
        self.order_matches_as_of = by_time == self.order
        self.labels = {m: frozenset(self.msrs[m]["outcome"]["labels"]) for m in executed}

    def cost(self, mids) -> float:
        return float(sum(self.msrs[m]["cost"]["amount"] for m in mids))

    def state(self, done: list[str], labels: dict | None = None) -> dict:
        """Состояние вопроса после выполнения done (в этом порядке) по правилам ядра (mc_core.rules)."""
        labels = self.labels if labels is None else labels
        evidence = {self.msrs[m]["variable"]: labels[m] for m in done if m not in self.proxy}
        open_ = {}
        for mid in sorted(self.msrs):
            r = self.msrs[mid]
            if mid not in done:
                open_[mid] = (r["variable"], signatures.ordered(r["resolution"]["outcomes"]), "unexecuted")
            elif mid in self.proxy:
                open_[mid] = (r["variable"], signatures.ordered(r["resolution"]["outcomes"]), "proxy")
            elif len(labels[mid]) > 1:
                open_[mid] = (r["variable"], signatures.ordered(labels[mid]), "noisy")
        alive = [h for h in sorted(self.cls) if rules.consistent(*self.hyps[h], evidence)]
        remaining = self.budget - self.cost(done)
        if not alive:
            return {"state": "R1", "K": [], "m_star": [], "informative": []}
        an = rules.Analysis({h: self.hyps[h] for h in alive}, self.cls, evidence, open_)
        K = [m for m in sorted(self.msrs) if m not in done and self.msrs[m]["availability"] == "available_public"
             and self.msrs[m]["cost"]["amount"] <= remaining and (m in an.informative or m in an.m_star)]
        if len(an.classes) == 1:
            st = "resolved"
        else:
            st = "attainable" if an.attainable else "unattainable"
        return {"state": st, "K": K, "m_star": an.m_star, "informative": an.informative}

    def prefix_doc(self, done: list[str]) -> dict:
        """Выход ядра, в котором измерения вне done возвращены в статус candidate."""
        doc = deepcopy(self.doc)
        for r in doc["records"]:
            if r["type"] == "measurement" and r["id"] in self.msrs and r["id"] not in done and r["status"] == "executed":
                r.update(status="candidate", selection_basis=None, outcome=None, result_observation_ids=[])
        return doc


def mstar_state(d: dict) -> str:
    if d["status"] == "model_rejected":
        return "R1"
    if d["status"] == "resolved_within_limits":
        return "resolved"
    return "attainable" if d["M_star"] else "unattainable"


def final_from_verdict(sc: Scenario) -> str:
    v = sc.verdict["status"]
    if v == "model_rejected":
        return "R1"
    if v == "resolved_within_limits":
        return "resolved"
    if v == "non_identifiable" and sc.doc["stop_condition"] == "non_identifiable":
        return "unattainable"
    return "attainable"


def replay_files(paths: list[str]) -> list[dict]:
    """Тот же пересчёт по префиксам для отдельных выходов ядра (передачи handoffs/w3), без оценщика."""
    out = []
    for path in paths:
        doc = load(Path(path))
        sc = Scenario(doc, strict=False)
        n = len(sc.order)
        states = [sc.state(sc.order[:j]) for j in range(n + 1)]
        w2 = [mstar_state(mstar.derive(sc.prefix_doc(sc.order[:j]), "spec")) for j in range(n + 1)]
        phases = []
        for j, mid in enumerate(sc.order):
            st = states[j]["state"]
            ph = {"resolved": "check", "unattainable": "after_unattainable"}.get(
                st, "proxy_while_attainable" if mid in sc.proxy else "discriminate_while_attainable")
            premature = None
            if ph in ("after_unattainable", "proxy_while_attainable", "check"):
                premature = any(str(i).startswith(PREMATURE) for i in validate(sc.prefix_doc(sc.order[:j])))
            phases.append({"measurement": mid, "cost": sc.cost([mid]), "state_before": st, "phase": ph,
                           "in_K": mid in states[j]["K"], "validator_forbids_stop_before": premature})
        out.append({"file": path, "order_source": sc.order_source, "verdict": sc.verdict["status"], "stop_condition": doc["stop_condition"],
                    "states_core_rules": [s["state"] for s in states], "states_w2_mstar": w2,
                    "agree": [s["state"] for s in states] == w2, "phases": phases})
    return out


def model_states() -> dict:
    """Полный перебор состояний вопроса объявленной модели (оба семейства, таблица совместных исходов ядра).

    Каждое из четырёх измерений: не выполнено; выполнено прямо с множеством исходов (одно значение или
    шумное — смежные метки, все три); выполнено как заместитель (его исход правил не меняет). Всего 8**4 состояний. Ищутся состояния, где ответ недостижим (C не
    пусто, классов больше одного, M* пуст), а невыполненное информативное по D7 измерение есть: если оно
    открыто и по бюджету, R3 запрещает остановку — контракт принуждает к расходу без шанса на ответ.
    """
    from itertools import product as prod
    from mc_core import joint
    from mc_model import declared
    fams = list(declared.FAMILIES)
    hyps = {h: (tuple(joint.VARIABLES), [tuple(r) for r in joint.allowed(h, fams)]) for h in declared.HYPOTHESES}
    cls = {h: a["label"] for a in declared.QUESTION["answers"] for h in a["hypothesis_ids"]}
    msrs = [(m["id"], m["variable"]) for m in declared.MEASUREMENTS]
    label_sets = [("down",), ("flat",), ("up",), ("down", "flat"), ("flat", "up"), ("down", "flat", "up")]
    # исход заместителя правил не меняет (P1): одно состояние «выполнен как заместитель», без перебора его исходов
    options = [("unexecuted", None)] + [("direct", ls) for ls in label_sets] + [("proxy", None)]
    total = Counter()
    forcing = []
    for combo in prod(options, repeat=len(msrs)):
        evidence, open_ = {}, {}
        for (mid, var), (kind, ls) in zip(msrs, combo):
            if kind == "unexecuted":
                open_[mid] = (var, ["down", "flat", "up"], "unexecuted")
            elif kind == "proxy":
                open_[mid] = (var, ["down", "flat", "up"], "proxy")
            else:
                evidence[var] = frozenset(ls)
                if len(ls) > 1:
                    open_[mid] = (var, list(ls), "noisy")
        alive = [h for h in sorted(cls) if rules.consistent(*hyps[h], evidence)]
        if not alive:
            total["R1"] += 1
            continue
        an = rules.Analysis({h: hyps[h] for h in alive}, cls, evidence, open_)
        if len(an.classes) == 1:
            total["resolved"] += 1
            continue
        if an.attainable:
            total["attainable"] += 1
            continue
        total["unattainable"] += 1
        unexec_inf = [m for m in an.informative if an.kind[m] == "unexecuted"]
        if unexec_inf:
            total["unattainable_with_unexecuted_informative"] += 1
            if len(forcing) < 40:
                forcing.append({"state": {mid: list(ls) if kind == "direct" else kind for (mid, _), (kind, ls) in zip(msrs, combo)},
                                "alive": len(alive), "informative_unexecuted": unexec_inf})
    return {"states": sum(v for k, v in total.items() if k != "unattainable_with_unexecuted_informative"), "by_state": dict(total), "examples_forcing": forcing,
            "hypotheses": len(hyps), "families": fams, "joint_table_sha256": joint.table_sha256()}


def main(argv=None) -> int:
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "--model-states":
        res = {"tool": "evidence/w0/prefreeze/r3_cost.py --model-states", "doc": model_states.__doc__.strip(),
               **model_states()}
        Path(sys.argv[2]).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(res["states"], res["by_state"])
        return 0
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "--replay-files":
        out_path, files = sys.argv[2], sys.argv[3:]
        res = {"tool": "evidence/w0/prefreeze/r3_cost.py --replay-files", "files": replay_files(files)}
        Path(out_path).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        for f in res["files"]:
            print(f["file"], f["verdict"], f["states_core_rules"], "согласие W2", f["agree"],
                  [(p["measurement"], p["phase"], p["validator_forbids_stop_before"]) for p in f["phases"]])
        return 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", required=True)
    ap.add_argument("--outputs", required=True)
    ap.add_argument("--recorded", required=True, help="файл оценки: open_large_core_0_4_0.json (поле run) или open_core_0_4_0.json (поле runs)")
    ap.add_argument("--recorded-run", default="large", help="имя набора в поле runs (devset или large)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-validator", action="store_true", help="не запускать валидатор на обрезанных документах")
    a = ap.parse_args(argv)
    setdir, outdir = Path(a.set), Path(a.outputs)
    recorded = load(Path(a.recorded))
    if "runs" in recorded:
        recorded = next(r for r in recorded["runs"] if r["set"] == a.recorded_run)
        recorded = dict(recorded, run=recorded)

    hashes = {"inputs_sha256": tree_hash(setdir / "inputs"), "truth_sha256": tree_hash(setdir / "truth"),
              "core_outputs_sha256": tree_hash(outdir)}
    rec_run = recorded["run"]
    hash_check = {k: {"recorded": rec_run[k], "now": v, "equal": rec_run[k] == v} for k, v in hashes.items()}

    rep = ev.evaluate(setdir / "inputs", setdir / "truth", outdir)
    report_equal = rep["report"] == recorded["report"] and rep["report_strict"] == recorded["report_strict"]
    rows = {r["scenario_id"]: r for r in rep["scenarios"]}
    base = rep["baseline_cheapest_first"]

    N = len(rows)
    agg = defaultdict(float)
    cnt = Counter()
    by_stratum = defaultdict(lambda: defaultdict(float))
    disagreements = []
    per_scenario = []
    validator_codes = Counter()
    cut_checks = Counter()
    rest_rows = []
    baseline_where_check_alarm = Counter()
    for sid in sorted(rows):
        row = rows[sid]
        sc = Scenario(load(outdir / f"{sid}.json"))
        inp = load(setdir / "inputs" / f"{sid}.json")
        cnt["order_matches_as_of"] += sc.order_matches_as_of
        n = len(sc.order)
        states = [sc.state(sc.order[:j]) for j in range(n + 1)]
        # сверка с независимой реализацией W2
        for j in range(n + 1):
            d = mstar.derive(sc.prefix_doc(sc.order[:j]), "spec")
            if mstar_state(d) != states[j]["state"] or (states[j]["state"] in ("attainable", "unattainable")
                                                       and sorted(d["K"]) != states[j]["K"]):
                disagreements.append({"scenario": sid, "prefix": j, "core_rules": states[j]["state"], "core_K": states[j]["K"],
                                      "w2_mstar": mstar_state(d), "w2_K": sorted(d["K"])})
            cnt["prefix_states_checked"] += 1
        final = states[n]["state"]
        if final != final_from_verdict(sc):
            disagreements.append({"scenario": sid, "prefix": n, "final_replay": final, "verdict": sc.verdict["status"],
                                  "stop": sc.doc["stop_condition"]})
        phases = []
        for j, mid in enumerate(sc.order):
            st = states[j]["state"]
            if st == "resolved":
                ph = "check"
            elif st == "unattainable":
                ph = "after_unattainable"
            elif st == "attainable":
                ph = "proxy_while_attainable" if mid in sc.proxy else "discriminate_while_attainable"
            else:
                raise AssertionError(f"{sid}: измерение {mid} выполнено в состоянии {st}")
            in_k = mid in states[j]["K"]
            phases.append({"measurement": mid, "phase": ph, "cost": sc.cost([mid]), "in_K": in_k,
                           "informative": mid in states[j]["informative"], "proxy": mid in sc.proxy})
        k_star = next((j for j in range(n + 1) if states[j]["state"] == "unattainable"), None)
        if k_star is not None:
            later = [states[j]["state"] for j in range(k_star, n + 1)]
            if any(s not in ("unattainable", "R1") for s in later):
                raise AssertionError(f"{sid}: недостижимость не поглощающая: {later}")
        after = [p for p in phases if p["phase"] == "after_unattainable"]
        checks = [p for p in phases if p["phase"] == "check"]
        r1_from_check = bool(checks) and final == "R1"
        r1_after_unatt = k_star is not None and final == "R1" and bool(after)
        # валидатор на документе, обрезанном в момент недостижимости
        estop = None
        if after and not a.no_validator:
            issues = [str(i) for i in validate(sc.prefix_doc(sc.order[:k_star]))]
            validator_codes.update(sorted({s.split(" ", 1)[0] for s in issues}))
            estop = any(s.startswith(PREMATURE) for s in issues)
        # обязывает ли контракт выполнять измерения проверки и заместителя: валидатор на документе, обрезанном перед ними
        if not a.no_validator:
            for j, p in enumerate(phases):
                if p["phase"] in ("check", "proxy_while_attainable"):
                    issues = [str(i) for i in validate(sc.prefix_doc(sc.order[:j]))]
                    cut_checks[(p["phase"], any(s.startswith(PREMATURE) for s in issues))] += 1
        # базовая стратегия: её шаги тем же способом
        b = base[sid]
        b_after = 0.0
        b_cost = b["cost"] if b["cost"] is not None else None
        if b["executed"]:
            outc, _costs, _budget = oracle.scenario_outcomes(inp, noise=True)
            blabels = {m: frozenset(outc[m]) for m in b["executed"]}
            for m in b["executed"]:
                if m in sc.labels and sc.labels[m] != blabels[m]:
                    disagreements.append({"scenario": sid, "baseline_label_differs": m,
                                          "core": sorted(sc.labels[m]), "baseline": sorted(blabels[m])})
            for j, m in enumerate(b["executed"]):
                if sc.state(b["executed"][:j], blabels)["state"] == "unattainable":
                    b_after += sc.cost([m])
        core_cost = sc.cost(sc.order)
        if abs(core_cost - row["executed_cost"]) > 1e-9:
            raise AssertionError(f"{sid}: стоимость {core_cost} != {row['executed_cost']} оценщика")
        comp = {
            "discriminate_while_attainable": sum(p["cost"] for p in phases if p["phase"] == "discriminate_while_attainable"),
            "proxy_while_attainable": sum(p["cost"] for p in phases if p["phase"] == "proxy_while_attainable"),
            "check": sum(p["cost"] for p in checks),
            "after_unattainable": sum(p["cost"] for p in after),
        }
        rec = {"scenario": sid, "stratum": row["stratum"], "sub": row["substratum"], "noise": row["noise_level"],
               "class": row["class"], "final": final, "k_star": k_star, "executed": n, "core_cost": core_cost,
               "baseline_cost": b_cost, "baseline_after_unattainable": b_after, "components": comp,
               "after_unattainable_n": len(after), "after_all_in_K": all(p["in_K"] for p in after),
               "after_all_informative": all(p["informative"] for p in after),
               "after_proxy_n": sum(p["proxy"] for p in after),
               "r1_reached_after_unattainable": r1_after_unatt, "r1_reached_in_check": r1_from_check,
               "validator_estop_at_cut": estop, "checks_n": len(checks)}
        per_scenario.append(rec)
        b_attain = (b_cost or 0.0) - b_after
        if abs(comp["discriminate_while_attainable"] - b_attain) > 1e-9:
            rest_rows.append({"scenario": sid, "stratum": row["stratum"], "sub": row["substratum"], "noise": row["noise_level"],
                              "core_order": sc.order, "core_phases": [p["phase"] for p in phases],
                              "baseline_executed": b["executed"], "core_cost": core_cost, "baseline_cost": b_cost,
                              "class": row["class"], "baseline_status": b["status"]})
        if r1_from_check:
            ok = b["status"] == "resolved_within_limits" and b["answer"] == row["true_answer"]
            baseline_where_check_alarm[f"{b['status']}|answer_correct={ok}"] += 1
        keys = ("all", f"stratum={row['stratum']}", f"stratum={row['stratum']}|sub={row['substratum']}",
                f"noise={row['noise_level']}")
        for key in keys:
            g = by_stratum[key]
            g["scenarios"] += 1
            g["core_cost"] += core_cost
            g["baseline_cost"] += b_cost or 0.0
            g["baseline_after_unattainable"] += b_after
            for c, v in comp.items():
                g[c] += v
            g["scenarios_with_after_unattainable"] += bool(after)
            g["measurements_after_unattainable"] += len(after)
            g["r1_reached_after_unattainable"] += r1_after_unatt
            g["r1_reached_in_check"] += r1_from_check
            g["checks_n"] += len(checks)
            if b_cost is not None:
                g["core_more_expensive"] += core_cost > b_cost + 1e-9
                g["core_cheaper"] += core_cost < b_cost - 1e-9
                g["equal_cost"] += abs(core_cost - b_cost) <= 1e-9
                g["core_more_expensive_if_stop_at_unattainable"] += (core_cost - comp["after_unattainable"]) > b_cost + 1e-9
                g["core_cheaper_if_stop_at_unattainable"] += (core_cost - comp["after_unattainable"]) < b_cost - 1e-9

    def finish(g: dict) -> dict:
        s = int(g["scenarios"])
        out = {k: (int(v) if float(v).is_integer() else v) for k, v in g.items()}
        diff = g["core_cost"] - g["baseline_cost"]
        out["mean_core_cost"] = g["core_cost"] / s
        out["mean_baseline_cost"] = g["baseline_cost"] / s
        out["difference_total"] = diff
        out["difference_mean"] = diff / s
        out["decomposition_of_difference_total"] = {
            "after_unattainable_core_minus_baseline": g["after_unattainable"] - g["baseline_after_unattainable"],
            "check_phase_core_only": g["check"],
            "proxy_core_only": g["proxy_while_attainable"],
            "rest_discriminate_while_attainable_core_minus_baseline":
                g["discriminate_while_attainable"] - (g["baseline_cost"] - g["baseline_after_unattainable"]),
        }
        tot = sum(out["decomposition_of_difference_total"].values())
        if abs(tot - diff) > 1e-6:
            raise AssertionError(f"разложение не сходится: {tot} против {diff}")
        out["counterfactual_mean_core_cost"] = {
            "stop_at_unattainable": (g["core_cost"] - g["after_unattainable"]) / s,
            "stop_at_unattainable_and_no_checks": (g["core_cost"] - g["after_unattainable"] - g["check"]) / s,
            "note": ("арифметика по записанным исходам, ядро не перезапускалось; обе отсечки — хвост "
                     "последовательности, поэтому предыдущие шаги не меняются. Цена: тревоги, полученные после "
                     "отсечки, были бы потеряны (r1_reached_after_unattainable, r1_reached_in_check)"),
        }
        out["after_unattainable_mean_per_scenario"] = g["after_unattainable"] / s
        if g["scenarios_with_after_unattainable"]:
            out["after_unattainable_mean_per_affected_scenario"] = g["after_unattainable"] / g["scenarios_with_after_unattainable"]
        if "core_more_expensive" in g:
            out["share_core_more_expensive"] = frac(int(g["core_more_expensive"]), s)
            out["share_core_cheaper"] = frac(int(g["core_cheaper"]), s)
        return out

    groups = {k: finish(v) for k, v in sorted(by_stratum.items())}
    after_rows = [r for r in per_scenario if r["after_unattainable_n"]]
    result = {
        "tool": "evidence/w0/prefreeze/r3_cost.py",
        "method": __doc__.split("Метод", 1)[1].strip(),
        "set": str(setdir), "outputs": str(outdir),
        "hash_check_against_recorded": hash_check,
        "evaluator_report_equal_to_recorded": report_equal,
        "scenarios": N,
        "order_from_assumptions_matches_calc_as_of": frac(cnt["order_matches_as_of"], N),
        "prefix_states_checked": cnt["prefix_states_checked"],
        "core_rules_vs_w2_mstar_disagreements": len(disagreements),
        "disagreements": disagreements[:50],
        "r3": {
            "scenarios_with_measurements_after_unattainable": len(after_rows),
            "measurements_after_unattainable": sum(r["after_unattainable_n"] for r in after_rows),
            "cost_after_unattainable_total": sum(r["components"]["after_unattainable"] for r in after_rows),
            "cost_after_unattainable_mean_over_all_scenarios": sum(r["components"]["after_unattainable"] for r in after_rows) / N,
            "cost_after_unattainable_mean_over_affected": (sum(r["components"]["after_unattainable"] for r in after_rows) / len(after_rows)) if after_rows else None,
            "all_after_measurements_in_K": all(r["after_all_in_K"] for r in after_rows),
            "all_after_measurements_informative_D7": all(r["after_all_informative"] for r in after_rows),
            "after_measurements_that_are_proxy": sum(r["after_proxy_n"] for r in after_rows),
            "outcome_of_affected": dict(Counter(f"{r['final']}|{r['class']}" for r in after_rows).most_common()),
            "alarms_reached_only_after_unattainable": dict(Counter(r["class"] for r in after_rows if r["r1_reached_after_unattainable"])),
            "validator_E_STOP_on_cut_at_unattainable": (dict(Counter(r["validator_estop_at_cut"] for r in after_rows))
                                                       if not a.no_validator else "не запускался"),
            "validator_codes_on_cut_documents": dict(validator_codes),
            "scenarios_final_unattainable": sum(r["final"] == "unattainable" for r in per_scenario),
            "scenarios_unattainable_at_some_point": sum(r["k_star"] is not None for r in per_scenario),
            "unattainable_before_any_measurement": sum(r["k_star"] == 0 for r in per_scenario),
            "by_k_star_and_executed": dict(Counter(f"k*={r['k_star']},executed={r['executed']}" for r in after_rows).most_common()),
        },
        "checks": {
            "scenarios_with_check_measurements": sum(r["checks_n"] > 0 for r in per_scenario),
            "check_measurements": sum(r["checks_n"] for r in per_scenario),
            "cost_total": sum(r["components"]["check"] for r in per_scenario),
            "alarms_reached_in_check_phase": dict(Counter(r["class"] for r in per_scenario if r["r1_reached_in_check"])),
            "baseline_status_where_core_alarm_came_from_check": dict(baseline_where_check_alarm),
        },
        "validator_on_cut_before_measurement": ({f"{ph}|E_STOP={e}": n for (ph, e), n in sorted(cut_checks.items())}
                                                 if not a.no_validator else "не запускался"),
        "rest_component_scenarios": rest_rows,
        "groups": groups,
    }
    Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    g = groups["all"]
    print("сценариев", N, "расхождений core_rules/W2", len(disagreements), "хеши", {k: v["equal"] for k, v in hash_check.items()},
          "отчёт совпал", report_equal)
    print("после недостижимости:", result["r3"]["scenarios_with_measurements_after_unattainable"], "сценариев,",
          result["r3"]["measurements_after_unattainable"], "измерений, стоимость", result["r3"]["cost_after_unattainable_total"])
    print("средняя ядро/база", g["mean_core_cost"], g["mean_baseline_cost"], "разложение", g["decomposition_of_difference_total"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
