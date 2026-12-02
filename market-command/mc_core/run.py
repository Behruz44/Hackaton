"""Один сценарий:  python -m mc_core.run <вход.json> <выход.json> [--max-checks N]

Код возврата 0 — выход записан; 1 — сценарий не обработан (причина в stderr, выход не пишется);
2 — неверные аргументы.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .engine import verdict_of
from .files import add_options, error_text, options, process


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.run", description="Ядро различения гипотез: один сценарий")
    ap.add_argument("input", help="вход: передача потока W3, направление in")
    ap.add_argument("output", help="выход: передача потока W3, направление out")
    add_options(ap)
    a = ap.parse_args(argv)
    src, dst = Path(a.input), Path(a.output)
    opts = options(ap, a)
    if src.resolve() == dst.resolve():
        ap.error("выход совпадает со входом")
    try:
        out = process(src, dst, **opts)
    except Exception as exc:  # любой сбой сценария — код 1 и причина, без частично записанного выхода
        if dst.is_file():
            dst.unlink()
        sys.stderr.write(error_text(exc))
        return 1
    v = verdict_of(out)
    print(f"{v['status']} {out['stop_condition']}" + (f" {v['answer']}" if v["answer"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
