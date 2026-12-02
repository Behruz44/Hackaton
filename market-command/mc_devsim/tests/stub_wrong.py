"""Заглушка: как stub_peek, но на заданной доле сценариев выдаёт неверный определённый ответ,
а на заданной доле разрешимых — лишний отказ; дополнительно может имитировать сбои.

    python -m mc_devsim.tests.stub_wrong <входы> <выходы> --truth <каталог> --wrong-frac 0.2
        [--refuse-frac 0.3] [--fault-frac 0.05] [--seed 1]

Подложенные случаи записываются в <выходы>/_planted.json (имя не совпадает ни с одним сценарием).
Сбои: .error.txt, нет выхода, нечитаемый JSON, выход с нарушенной схемой — по кругу.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

from mc_devsim.tests.stub_lib import build_output, ideal, load, parse, write

OPPOSITE = {"conduct_changed": "conduct_unchanged", "conduct_unchanged": "conduct_changed"}
FAULTS = ("error_txt", "missing", "garbage", "schema")


def main(argv=None) -> int:
    ind, outd, opts = parse(sys.argv[1:] if argv is None else argv)
    truth = Path(opts["truth"])
    rng = random.Random(int(opts.get("seed", 1)))
    files = sorted(ind.glob("*.json"))
    ids = [p.stem for p in files]
    truths = {sid: load(truth / f"{sid}.json") for sid in ids}
    n_fault = round(float(opts.get("fault-frac", 0)) * len(ids))
    fault = rng.sample(ids, n_fault)
    rest = [s for s in ids if s not in set(fault)]
    wrong = rng.sample(rest, round(float(opts.get("wrong-frac", 0)) * len(rest)))
    resolvable = [s for s in rest if s not in set(wrong) and truths[s]["oracle"]["resolvable"]]
    refuse = rng.sample(resolvable, round(float(opts.get("refuse-frac", 0)) * len(resolvable)))
    fault_kind = {s: FAULTS[i % len(FAULTS)] for i, s in enumerate(sorted(fault))}
    for p in files:
        sid, t, inp = p.stem, truths[p.stem], load(p)
        if sid in fault_kind:
            kind = fault_kind[sid]
            if kind == "error_txt":
                (outd / f"{sid}.error.txt").write_text("имитация сбоя\n", encoding="utf-8")
            elif kind == "garbage":
                (outd / p.name).write_text("{не json", encoding="utf-8")
            elif kind == "schema":
                doc = build_output(inp, *ideal(t))
                doc["stream"] = "W3!"
                write(outd, p.name, doc)
            continue
        if sid in wrong:
            doc = build_output(inp, "resolved_within_limits", OPPOSITE[t["true_answer"]])
        elif sid in refuse:
            doc = build_output(inp, "insufficient_evidence")
        else:
            doc = build_output(inp, *ideal(t))
        write(outd, p.name, doc)
    (outd / "_planted.json").write_text(json.dumps(
        {"wrong": sorted(wrong), "refuse": sorted(refuse), "fault": fault_kind}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
