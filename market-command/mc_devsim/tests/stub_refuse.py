"""Заглушка: всегда отказ non_identifiable.  python -m mc_devsim.tests.stub_refuse <входы> <выходы>"""
from __future__ import annotations

import sys

from mc_devsim.tests.stub_lib import build_output, load, parse, write


def main(argv=None) -> int:
    ind, outd, _ = parse(sys.argv[1:] if argv is None else argv)
    for p in sorted(ind.glob("*.json")):
        write(outd, p.name, build_output(load(p), "non_identifiable"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
