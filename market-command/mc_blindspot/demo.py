"""Синтетическая демонстрация W5: семейство из двух прогонов.

    python -m mc_blindspot.demo [--root <каталог>]

Сценарий: первая проверка утверждения (вход fixtures/streams/w5.in.insufficient.json, n = 300) даёт
отказ; повторная проверка — новая выборка той же совокупности по новому протоколу, объёмом, который
назвал первый вердикт. Оба прогона входят в одно семейство: в design_fixed каждого протокола до зерна
записан family_size = 2, уровень на прогон alpha / 2.

Для каждого прогона создаются согласованные с наблюдениями входа синтетические список записей, журнал
протокола и результаты проверки (evidence/w5/protocol/<id>/), для повторного — ещё и вход
(evidence/w5/inputs/), затем выполняются те же команды, что и у пользователя:

    python -m mc_blindspot.verify_protocol ...             -> evidence/w5/protocol_check_<id>.json
    python -m mc_blindspot.run ... [--prior <первый выход>] -> handoffs/w5/<id>.json

Список, зерно и результаты порождены одним генератором. Это показывает механику протокола, но не
честность выборки: зерно, выбранное проверяемой стороной, её не доказывает. В настоящей проверке зерно
выдаёт сторона, не готовившая список (для демонстрации — W7), после фиксации списка и объёма.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import protocol, run, verify_protocol
from .synthetic import det_bytes, det_hex, honest_protocol, make_ids, next_run_input
from .verdict import VARIABLES, verdicts
from .verify_protocol import ROOT

ALPHA = 0.05
FAMILY = 2                           # первая проверка и одна повторная после отказа
FIRST, REPEAT = "detector_insufficient", "detector_supported"
REPEAT_INPUT = "evidence/w5/inputs/w5.in.repeat_run.json"
# Зерно первого прогона то же, что в прежних поставках: его выборка не менялась, изменился только дизайн
# (family_size = 2). Зерно повторного прогона новое: это новая выборка, а не продолжение прежнего жребия.
RUNS = {
    FIRST: {"run": 1, "input": "fixtures/streams/w5.in.insufficient.json", "prior": None, "day": "2026-11-10",
            "seed_label": "mc_blindspot.demo/1",
            "as_of": "2026-11-13T10:00:00Z", "issued_at": "2026-11-13T11:00:00Z"},   # время как в образцах W0
    REPEAT: {"run": 2, "input": REPEAT_INPUT, "prior": f"handoffs/w5/{FIRST}.json", "day": "2026-11-14",
             "seed_label": "mc_blindspot.demo/2",
             "as_of": "2026-11-16T10:00:00Z", "issued_at": "2026-11-16T11:00:00Z"},
}
REPEAT_AVAILABLE_AT = "2026-11-16T09:00:00Z"


def protocol_dir(root: Path, protocol_id: str) -> Path:
    return Path(root) / "evidence" / "w5" / "protocol" / protocol_id


def build_protocol_files(protocol_id: str, input_doc: dict) -> tuple[dict, dict, dict]:
    """Список, журнал и результаты, согласованные с наблюдениями входа (N0, n, k)."""
    value = {key: next(int(r["value"]) for r in input_doc["records"]
                       if r["type"] == "observation" and r["variable"] == variable)
             for key, variable in VARIABLES.items()}
    ids = make_ids(value["N0"])
    label = RUNS[protocol_id]["seed_label"]
    seed = det_hex(label, protocol_id, "seed")
    sample = protocol.draw(ids, seed, value["n"])
    positives = frozenset(sorted(sample, key=lambda rid: det_bytes(label, protocol_id, "positive", rid))[:value["k"]])
    return honest_protocol(protocol_id, ids, seed, value["n"], ALPHA, FAMILY, positives, RUNS[protocol_id]["day"])


def repeat_input(first_input: dict, first_output: dict) -> dict:
    """Вход повторной проверки: объём — тот, что назвал первый вердикт; пропусков в новой выборке нет."""
    (verdict,) = verdicts(first_output)
    return next_run_input(first_input, verdict["what_would_suffice"]["required_n"], 0, 2, REPEAT, REPEAT_AVAILABLE_AT)


def commands(protocol_id: str) -> list[list[str]]:
    """Аргументы команд verify_protocol и run для одного прогона демонстрации (пути от корня)."""
    spec = RUNS[protocol_id]
    folder = f"evidence/w5/protocol/{protocol_id}"
    run_args = [spec["input"], f"handoffs/w5/{protocol_id}.json",
                "--protocol-check", f"evidence/w5/protocol_check_{protocol_id}.json"]
    if spec["prior"]:
        run_args += ["--prior", spec["prior"]]
    run_args += ["--as-of", spec["as_of"], "--issued-at", spec["issued_at"]]
    return [["--frame", f"{folder}/frame.json", "--log", f"{folder}/protocol_log.json",
             "--results", f"{folder}/audit_results.json"], run_args]


def resolve(args: list[str], root: Path) -> list[str]:
    """Пути команд: входы из fixtures берутся из репозитория, всё остальное — под корнем root."""
    out, flags_with_time = [], {"--as-of", "--issued-at"}
    previous = None
    for a in args:
        if a.startswith("--") or previous in flags_with_time:
            out.append(a)
        else:
            out.append(str((ROOT if a.startswith("fixtures/") else root) / a))
        previous = a
    return out


def build(root: Path = ROOT) -> int:
    root = Path(root)
    first_input = json.loads((ROOT / RUNS[FIRST]["input"]).read_text(encoding="utf-8"))
    for protocol_id in (FIRST, REPEAT):
        if protocol_id == REPEAT:
            first_output = json.loads((root / "handoffs" / "w5" / f"{FIRST}.json").read_text(encoding="utf-8"))
            input_doc = repeat_input(first_input, first_output)
            protocol.write_json(root / REPEAT_INPUT, input_doc)
        else:
            input_doc = first_input
        frame, log, results = build_protocol_files(protocol_id, input_doc)
        folder = protocol_dir(root, protocol_id)
        protocol.write_json(folder / "frame.json", frame)
        protocol.write_json(folder / "protocol_log.json", log)
        protocol.write_json(folder / "audit_results.json", results)
        verify_args, run_args = commands(protocol_id)
        code = verify_protocol.main([*resolve(verify_args, root), "--root", str(root)])
        if code != 0:
            return code
        code = run.main([*resolve(run_args, root), "--root", str(root)])
        if code != 0:
            return code
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_blindspot.demo", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(ROOT), help="куда писать evidence/w5 и handoffs/w5; входы берутся из репозитория")
    args = ap.parse_args(argv)
    return build(Path(args.root))


if __name__ == "__main__":
    sys.exit(main())
