"""Волна 3 (контракты 0.3.0, ядро 0.4.0): реальные входы, выходы handoffs/w3, замер скорости, сборка отчёта.

    python -m mc_core.tests.wave3 inputs --observations <siat_1329_observations.json>   # evidence/w3/inputs/*.json
    python -m mc_core.tests.wave3 handoffs                                             # handoffs/w3/*.json
    python -m mc_core.tests.wave3 speed --before-tree <git archive ed5ac06> --out evidence/w3/speed_0_4_0.json
    python -m mc_core.tests.wave3 reference --out evidence/w3/reference_check.json
    python -m mc_core.tests.wave3 projections --out evidence/w3/joint/projections.json
    python -m mc_core.tests.wave3 probe --out evidence/w3/validator_probe.json

Скорость «прежним способом» (как в fifth_iteration.py): пакетный режим mc_core.batch в отдельном процессе на
одном наборе регрессионных входов, время по часам вместе с запуском интерпретатора, по одному прогону. Прежняя
сборка запускается в своём дереве целиком (её mc_contracts 0.2.5 и mc_model), входы для неё строятся её же
генератором с тем же зерном: в этом дереве прежнее ядро с валидатором 0.3.0 работать не может.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mc_contracts import calc
from mc_contracts.validate import validate
from mc_core import joint, signatures
from mc_core.engine import run_case, verdict_of
from mc_core.files import dump
from mc_model import declared, real_case
from mc_model.scenario import example

from . import reference
from .helpers import ROOT, STREAMS, VECTORS, load, vector
from .inputs import DEFAULT_SEED, make_inputs

HANDOFFS = ROOT / "handoffs" / "w3"
REAL_INPUTS = ROOT / "evidence" / "w3" / "inputs"
REAL_WINDOWS = (("bread_flour1", "2022-10"), ("bread_flour1", "2023-10"))
REAL_CREATED_AT = "2026-11-25T19:10:00Z"          # как у прежних реальных входов evidence/w3/inputs

_REGRESSION = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from mc_core.tests.fifth_iteration import regression_inputs
out = Path(sys.argv[2])
for name, doc in regression_inputs().items():
    (out / f"{name}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(len(list(out.glob("*.json"))))
'''


def sha(path: Path) -> str:
    return "sha256:" + __import__("hashlib").sha256(path.read_bytes()).hexdigest()


def write_inputs(observations: Path) -> list[str]:
    index = real_case.index_observations(json.loads(observations.read_text(encoding="utf-8")))
    config = real_case.load_pairs()
    written = []
    for pair_id, t1 in REAL_WINDOWS:
        pair = next(p for p in config["pairs"] if p["id"] == pair_id)
        doc = real_case.build_case(index, pair, t1, REAL_CREATED_AT, config)
        name = doc["case"]["id"][len("case_"):] + ".json"
        (REAL_INPUTS / name).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(name)
    return written


def sources() -> dict[str, tuple[str, dict]]:
    out = {f"{name}.json": (f"fixtures/streams/w3.in.{name}.json", vector(name)) for name in VECTORS}
    out["example_model.json"] = ("python -m mc_model.scenario --example <файл>", example())
    for path in sorted(REAL_INPUTS.glob("*.json")):
        out[path.name] = (f"evidence/w3/inputs/{path.name}", load(path))
    return out


def write_handoffs() -> list[dict]:
    expected = load(STREAMS / "expected.json")
    for old in HANDOFFS.glob("*.json"):
        old.unlink()
    rows = []
    for file_name, (source, doc) in sources().items():
        out = run_case(doc)
        path = HANDOFFS / file_name
        path.write_text(dump(out), encoding="utf-8")
        v = verdict_of(out)
        want = expected.get(source.rsplit("/", 1)[-1])
        rows.append({"file": f"handoffs/w3/{file_name}", "sha256": sha(path), "input": source,
                     "schema_version": out["schema_version"], "core_version": v["computed_by"]["version"],
                     "validator_issues": [str(i) for i in validate(load(path))],
                     "status": v["status"], "stop_condition": out["stop_condition"], "answer": v["answer"],
                     "expected": want and {"status": want["status"], "stop_condition": want["stop_condition"]},
                     "matches_expected": None if want is None else
                     (v["status"], out["stop_condition"]) == (want["status"], want["stop_condition"])})
    return rows


def batch(tree: Path, src: Path, dst: Path, pythonpath: Path) -> tuple[str, float]:
    env = dict(os.environ, PYTHONPATH=str(pythonpath))
    started = time.perf_counter()
    done = subprocess.run([sys.executable, "-m", "mc_core.batch", str(src), str(dst)], cwd=tree, env=env,
                          capture_output=True, text=True)
    seconds = time.perf_counter() - started
    if done.returncode != 0:
        raise SystemExit(f"пакет в {tree}: код {done.returncode}: {done.stderr}")
    return done.stdout.strip(), seconds


def speed(before_tree: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        result, seen = {}, {}
        for label, tree in (("previous", before_tree.resolve()), ("current", ROOT)):
            src, dst = tmp / f"in_{label}", tmp / f"out_{label}"
            src.mkdir()
            made = subprocess.run([sys.executable, "-c", _REGRESSION, str(tree), str(src)], cwd=tree,
                                  env=dict(os.environ, PYTHONPATH=str(tree)), capture_output=True, text=True)
            if made.returncode != 0:
                raise SystemExit(f"входы для {label}: {made.stderr}")
            n = int(made.stdout.strip())
            summary, seconds = batch(tree, src, dst, tree)
            failures = collections.Counter(p.read_text(encoding="utf-8").splitlines()[0] for p in dst.glob("*.error.txt"))
            outcomes = {}
            for path in dst.glob("*.json"):
                out = load(path)
                v = verdict_of(out)
                outcomes[path.stem] = (v["status"], out["stop_condition"], v["answer"])
            seen[label] = outcomes
            result[label] = {"tree": "git archive ed5ac06 (распакован во временный каталог)" if label == "previous"
                             else "рабочий каталог потока",
                             "inputs": n, "batch_summary": summary, "wall_seconds": round(seconds, 3),
                             "failures_by_kind": dict(failures),
                             "scenarios_per_second": calc.compute("ratio", calc.VERSION, [n, seconds], {})}
    result["outcome_changes"] = outcome_changes(seen["previous"], seen["current"])
    result["slowdown_factor"] = calc.compute("ratio", calc.VERSION, [result["current"]["wall_seconds"],
                                                                      result["previous"]["wall_seconds"]], {})
    result["method"] = ("как в fifth_iteration.py: mc_core.batch одним процессом на регрессионном наборе входов "
                        "(300 сценариев модели, 300 случайных таблиц, 100 несинтетических копий, векторы, пример, "
                        "реальные входы), время по часам вместе с запуском интерпретатора, по одному прогону каждой "
                        "сборки подряд на общей машине; прежняя сборка — в своём дереве со своим валидатором и "
                        "своими входами (тот же генератор и зерно). Попутный замер, не измерение с повторами")
    return result


def outcome_changes(previous: dict, current: dict) -> dict:
    """Что стало с каждым регрессионным входом: переходы (было → стало) и, для 300 сценариев модели, верность ответа."""
    truth = {name: t["true_answer"] for name, _, t in make_inputs(300, DEFAULT_SEED)}
    truth.update({f"n{name[1:]}": a for name, a in list(truth.items())[:100]})
    common = sorted(set(previous) & set(current))
    trans = collections.Counter(("{} / {}".format(*previous[n][:2]) + (f" : {previous[n][2]}" if previous[n][2] else ""),
                                 "{} / {}".format(*current[n][:2]) + (f" : {current[n][2]}" if current[n][2] else ""))
                                for n in common if previous[n] != current[n])

    def grade(o, t):
        if o[0] == "resolved_within_limits":
            return "correct" if o[2] == t else "wrong"
        return "alarm" if o[0] == "model_rejected" else "refusal"
    graded = {label: collections.Counter(grade(outs[n], truth[n]) for n in truth if n in outs)
              for label, outs in (("previous", previous), ("current", current))}
    worse = sorted(n for n in truth if n in previous and n in current
                   and grade(previous[n], truth[n]) == "correct" and grade(current[n], truth[n]) != "correct")
    return {"inputs_in_both": len(common), "changed": sum(trans.values()),
            "transitions": [{"previous": a, "current": b, "inputs": k} for (a, b), k in trans.most_common()],
            "model_scenarios_by_grade": {k: dict(v) for k, v in graded.items()},
            "previously_correct_now_not": worse,
            "grade_note": "истина известна только для сценариев модели (s0000–s0299 и несинтетические копии n0000–n0099); "
                          "correct/wrong — определённый ответ против истинного, refusal — отказ, alarm — model_rejected"}


def reference_check() -> dict:
    """Сверка ядра с переборным эталоном: тот же расчёт, что в test_rules_030, с распределением правил."""
    from .test_rules_030 import SEED_FILE, compare, random_case
    cfg = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    rng = random.Random(cfg["seed"])
    by_rule, bad, invalid = collections.Counter(), [], 0
    for i in range(cfg["cases"]):
        out = run_case(random_case(rng, f"x{i:05d}"), self_check=False)
        invalid += bool(validate(out))
        by_rule[reference.expected(out)["rule"]] += 1
        problems = compare(out)
        if problems:
            bad.append({"case": i, "problems": problems})
    n = cfg["cases"]
    return {"what": "ядро против переборного эталона правил 0.3.0 (mc_core/tests/reference.py) на случайных малых делах",
            "command": "python -m mc_core.tests.wave3 reference", "seed_file": "mc_core/tests/reference_seed.json",
            "seed": cfg["seed"], "cases": n, "by_expected_rule": dict(sorted(by_rule.items())),
            "mismatches": len(bad), "outputs_failing_validator": invalid, "examples": bad[:5],
            "mismatch_rate_upper_bound": {
                "function": f"clopper_pearson_upper@{calc.VERSION}", "inputs": [len(bad), n], "params": {"alpha": 0.05},
                "confidence": 0.95,
                "value": calc.compute("clopper_pearson_upper", calc.VERSION, [len(bad), n], {"alpha": 0.05})},
            "reading": "граница относится к распределению генератора случайных дел, не к делам объявленной модели "
                       "и не к реальным окнам"}


def validator_probe(cases: int = 800, seed: int = 1234) -> dict:
    """Порчи верных выходов ядра, которые валидатор 0.3.0 обязан отклонить: список не равен M* (убрано одно
    измерение / добавлено открытое вне M*), условие остановки другого правила из R4/R5/RP, implication_index
    null вместо номера и наоборот, исключённая гипотеза помечена согласованной."""
    import copy
    from mc_contracts.hashing import content_hash
    from .test_rules_030 import random_case
    rng = random.Random(seed)
    stats, missed = collections.Counter(), []
    stops = ("budget_exhausted", "noise_limited", "proxy_limited")

    def check(kind, bad, i):
        caught = bool(validate(bad))
        stats[(kind, caught)] += 1
        if not caught:
            missed.append({"case": i, "kind": kind})

    for i in range(cases):
        out = run_case(random_case(rng, f"q{i:04d}"))
        exp = reference.expected(out)
        if exp["list"] is not None:
            msrs = [r["id"] for r in out["records"] if r["type"] == "measurement" and r["resolution"]["type"] == "sign"]
            extra = [m for m in msrs if m not in exp["list"]]
            for kind, lst in (("list_drop", exp["list"][1:]) if exp["list"] else (None, None),
                              ("list_add", sorted(exp["list"] + extra[:1])) if extra else (None, None)):
                if kind is None:
                    continue
                bad = copy.deepcopy(out)
                v = verdict_of(bad)
                if v["status"] == "insufficient_evidence":
                    v["what_would_suffice"]["measurement_ids"] = lst
                else:
                    v["measurements_that_would_identify"] = lst
                v["content_hash"] = content_hash(v)
                check(kind, bad, i)
        if exp["stop"] in stops:
            for other in stops:
                if other != exp["stop"]:
                    bad = copy.deepcopy(out)
                    bad["stop_condition"] = other
                    check("stop_other_rule", bad, i)
        for h in [r for r in out["records"] if r["type"] == "hypothesis" and r["eliminated_by"]]:
            bad = copy.deepcopy(out)
            hb = next(r for r in bad["records"] if r["id"] == h["id"])
            joint_only = h["eliminated_by"]["implication_index"] is None
            hb["eliminated_by"]["implication_index"] = 0 if joint_only else None
            hb["content_hash"] = content_hash(hb)
            check("implication_index_null_to_0" if joint_only else "implication_index_to_null", bad, i)
            bad = copy.deepcopy(out)
            hb = next(r for r in bad["records"] if r["id"] == h["id"])
            hb["state"], hb["eliminated_by"] = "consistent", None
            hb["content_hash"] = content_hash(hb)
            check("eliminated_marked_consistent", bad, i)
    return {"what": "порчи верных выходов ядра на случайных малых делах; валидатор 0.3.0 обязан отклонить каждую",
            "command": "python -m mc_core.tests.wave3 probe --out evidence/w3/validator_probe.json",
            "seed": seed, "cases": cases,
            "corruptions": sum(stats.values()), "rejected": sum(n for (k, c), n in stats.items() if c),
            "by_kind": {f"{k}:{'rejected' if c else 'ACCEPTED'}": n for (k, c), n in sorted(stats.items())},
            "accepted_examples": missed[:5]}


def projections() -> dict:
    """Проекции совместной таблицы против прежней таблицы знаков: каждое расхождение с объяснением."""
    old = signatures.load_frozen()
    new = joint.load_frozen()
    doc = json.loads(Path(joint.FROZEN_PATH).read_text(encoding="utf-8"))
    rows, extra, missing = [], 0, 0
    for f in declared.FAMILIES:
        for h in declared.HYPOTHESES:
            proj = dict(joint.projections([tuple(r) for r in new[f][h]]))
            for v in signatures.VARIABLES:
                a, b = set(old[f][h][v]), set(proj[v])
                if a != b:
                    rows.append({"family": f, "hypothesis": h, "variable": v, "old": signatures.ordered(a),
                                 "new": signatures.ordered(b), "only_old": signatures.ordered(a - b),
                                 "only_new": signatures.ordered(b - a)})
                    extra += len(b - a)
                    missing += len(a - b)
    return {"what": "проекции mc_core/joint_table.json на переменные против mc_core/signature_table.json",
            "joint_table_sha256": joint.table_sha256(),
            "signature_table_sha256": "sha256:" + __import__("hashlib").sha256(signatures.FROZEN_PATH.read_bytes()).hexdigest(),
            "cells": len(declared.FAMILIES) * len(declared.HYPOTHESES) * len(signatures.VARIABLES),
            "cells_differing": len(rows), "outcomes_only_in_new": extra, "outcomes_only_in_old": missing,
            "differences": rows, "joint_totals": {k: doc[k] for k in ("grids", "grid_nodes", "cover_boxes",
                                                                       "combinations", "combinations_by_caution")}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.tests.wave3")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inputs")
    p.add_argument("--observations", required=True)
    sub.add_parser("handoffs")
    p = sub.add_parser("speed")
    p.add_argument("--before-tree", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("reference")
    p.add_argument("--out", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--out", required=True)
    p = sub.add_parser("projections")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    dumpf = lambda doc, path: Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if a.cmd == "inputs":
        print(write_inputs(Path(a.observations)))
    elif a.cmd == "handoffs":
        for row in write_handoffs():
            print(row["file"], row["status"], row["stop_condition"], row["matches_expected"], len(row["validator_issues"]), row["sha256"])
    elif a.cmd == "speed":
        doc = speed(Path(a.before_tree))
        dumpf(doc, a.out)
        print(json.dumps({k: doc[k] for k in ("previous", "current", "slowdown_factor")}, ensure_ascii=False))
    elif a.cmd == "reference":
        doc = reference_check()
        dumpf(doc, a.out)
        print(doc["cases"], doc["by_expected_rule"], doc["mismatches"], doc["mismatch_rate_upper_bound"]["value"])
    elif a.cmd == "probe":
        doc = validator_probe()
        dumpf(doc, a.out)
        print(doc["corruptions"], doc["rejected"], doc["by_kind"])
    else:
        doc = projections()
        dumpf(doc, a.out)
        print(doc["cells_differing"], doc["outcomes_only_in_new"], doc["outcomes_only_in_old"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
