"""Сборка выходов набора 1329: прежнее имя команды. Всё делает mc_data.build_siat.

    python -m mc_data.build_siat_1329 [--check]      # то же, что python -m mc_data.build_siat --dataset 1329 [--check]
"""
from __future__ import annotations

import sys

from . import build_siat
from .common import run


def main(argv: list[str] | None = None) -> int:
    return build_siat.main(["--dataset", "1329", *(sys.argv[1:] if argv is None else argv)])


if __name__ == "__main__":
    raise SystemExit(run(main))
