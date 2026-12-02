"""Заглушка: подглядывает в файл истины и ведёт себя как оракул.

    python -m mc_devsim.tests.stub_peek <входы> <выходы> --truth <каталог истины>

Разрешимо по оракулу — верный ответ и выполненные измерения самого дешёвого разрешающего подмножества;
обнаружимое противоречие в слое с законной тревогой — model_rejected; иначе insufficient_evidence.
"""
from __future__ import annotations

import sys
from pathlib import Path

from mc_devsim.tests.stub_lib import build_output, ideal, load, parse, write


def main(argv=None) -> int:
    ind, outd, opts = parse(sys.argv[1:] if argv is None else argv)
    truth = Path(opts["truth"])
    for p in sorted(ind.glob("*.json")):
        status, answer, executed = ideal(load(truth / p.name))
        write(outd, p.name, build_output(load(p), status, answer, executed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
