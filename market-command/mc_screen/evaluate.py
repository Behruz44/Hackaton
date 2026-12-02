"""Измерения на собственных синтетических мирах W9 (только разработка).

    python -m mc_screen.evaluate --worlds null --n 500 --seed-base 0 --config mc_screen/declared.json -o <отчёт.json>
    python -m mc_screen.evaluate --worlds null_base --family 7 --n 500 ...      # семейство из 7 нулевых пар
    python -m mc_screen.evaluate --worlds null --set bootstrap.block_length=6 ...   # вариант конфигурации при настройке

Это НЕ независимая оценка процедуры: миры написаны автором процедуры. Независимую оценку выполняет W2
своим закрытым набором. Отчёт содержит только числа случаев и одностороннюю верхнюю 95% границу
Клоппера–Пирсона; доля без границы в выводы не идёт.

Один «мир» — один запуск скрининга: при --family 1 в запуске одна пара, при --family m — m пар одного мира.
Основная процедура, B1 и B2 считаются на одних и тех же мирах.
"""
from __future__ import annotations

import argparse
import copy
import json
import multiprocessing
import time
from pathlib import Path

from mc_contracts import calc
from mc_contracts.hashing import canonical, sha256_hex

from . import PROCEDURE_VERSION, synth
from .screen import load_json, screen

GROUPS = {"null": synth.NULL_WORLDS, "stress": synth.STRESS_NULL_WORLDS, "alt": synth.ALT_WORLDS}
RULES = ("main", "b1", "b2")
STATUSES = ("signal", "no_signal", "insufficient_data")


def cp_upper(x: int, n: int) -> float | None:
    if n == 0:
        return None
    return round(calc.compute("clopper_pearson_upper", calc.VERSION, [x, n], {"alpha": 0.05}), 6)


def _apply(config: dict, assignments: list[str]) -> dict:
    out = copy.deepcopy(config)
    for item in assignments:
        path, _, raw = item.partition("=")
        node = out
        *parents, leaf = path.split(".")
        for key in parents:
            node = node[key]
        if leaf not in node:
            raise KeyError(f"в конфигурации нет поля {path}")
        node[leaf] = json.loads(raw)
    return out


def _one_run(task) -> dict:
    world_name, seed, family, config = task
    world = synth.WORLDS[world_name]
    pairs = [synth.generate_pair(world, seed * family + j, pair_id=f"{world_name}_{seed}_{j}") for j in range(family)]
    out = screen(synth.make_input(pairs), config)
    per_pair = [{"main": s["status"], "b1": s["details"]["baselines"]["b1"]["status"],
                 "b2": s["details"]["baselines"]["b2"]["status"]} for s in out["signals"]]
    return {rule: [p[rule] for p in per_pair] for rule in RULES}


def _tally(world: synth.World, runs: list[dict], family: int) -> dict:
    row = {"world": world.name, "symmetric_truth": world.symmetric, "runs": len(runs), "pairs_per_run": family}
    for rule in RULES:
        pair_counts = {s: sum(r[rule].count(s) for r in runs) for s in STATUSES}
        with_signal = sum(1 for r in runs if "signal" in r[rule])
        row[rule] = {
            "pairs": pair_counts,
            "runs_with_signal": with_signal,
            "runs_with_signal_cp_upper95": cp_upper(with_signal, len(runs)),
        }
    return row


def evaluate(world_names: list[str], n: int, seed_base: int, family: int, config: dict, jobs: int) -> list[dict]:
    rows = []
    for name in world_names:
        tasks = [(name, seed_base + i, family, config) for i in range(n)]
        if jobs > 1:
            with multiprocessing.Pool(jobs) as pool:
                runs = pool.map(_one_run, tasks, chunksize=max(1, n // (jobs * 8)))
        else:
            runs = [_one_run(t) for t in tasks]
        rows.append(_tally(synth.WORLDS[name], runs, family))
    return rows


def _names(selection: list[str]) -> list[str]:
    names = []
    for item in selection:
        if item == "all":
            names += list(synth.WORLDS)
        elif item in GROUPS:
            names += [w.name for w in GROUPS[item]]
        elif item in synth.WORLDS:
            names.append(item)
        else:
            raise SystemExit(f"неизвестный мир или группа: {item}")
    return names


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_screen.evaluate")
    ap.add_argument("--worlds", nargs="+", required=True, help="null | stress | alt | all | имена миров")
    ap.add_argument("--n", type=int, default=500, help="число запусков на мир")
    ap.add_argument("--seed-base", type=int, default=0)
    ap.add_argument("--family", type=int, default=1, help="пар в одном запуске")
    ap.add_argument("--config", required=True)
    ap.add_argument("--set", action="append", default=[], metavar="путь=значение",
                    help="изменить поле конфигурации (только для настройки; результат помечается)")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("-o", "--output")
    a = ap.parse_args(argv)
    declared = load_json(a.config)
    config = _apply(declared, a.set)
    started = time.time()
    rows = evaluate(_names(a.worlds), a.n, a.seed_base, a.family, config, a.jobs)
    report = {
        "what": "собственные синтетические миры W9; не независимая оценка процедуры",
        "synthetic": True,
        "procedure_version": PROCEDURE_VERSION,
        "config_sha256": "sha256:" + sha256_hex(canonical(config)),
        "config_is_declared": not a.set,
        "config_overrides": a.set,
        "seed_base": a.seed_base, "runs_per_world": a.n, "pairs_per_run": a.family,
        "bound": "односторонняя верхняя 95% граница Клоппера–Пирсона для доли запусков с хотя бы одним сигналом",
        "worlds": rows,
    }
    for r in rows:
        print(f"{r['world']:26s} " + "  ".join(
            f"{rule}: {r[rule]['runs_with_signal']}/{r['runs']} (<= {r[rule]['runs_with_signal_cp_upper95']})"
            f" insuff {r[rule]['pairs']['insufficient_data']}" for rule in RULES))
    print(f"время {time.time() - started:.0f} с")
    if a.output:
        Path(a.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
