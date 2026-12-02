"""Открытая часть бенчмарка скрининга одной командой: генерация миров, сверка с манифестом, оценка.

    python -m mc_devsim.screening.run_open --work <каталог> --report <файл>
        [--method-dir <каталог W9> --method-cmd "python -m mc_screen.run" --config <файл>]

Без --method-dir — только правила B1 и B2 W2 (базовый уровень).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..manifest import tree_hash
from . import evaluate, worlds

MANIFEST = Path(__file__).resolve().parent / "open_manifest.json"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--work", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--method-dir")
    ap.add_argument("--method-cmd", default="python -m mc_screen.run")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    out = Path(a.work) / "open_worlds"
    if not (out / "inputs").exists():
        worlds.generate(man["seed"], out)
    got = {"inputs": tree_hash(out / "inputs"), "truth": tree_hash(out / "truth")}
    if got != man["tree_sha256"]:
        raise SystemExit(f"миры не совпадают с манифестом: {got}")
    res = evaluate.evaluate(out, a.method_cmd if a.method_dir else None,
                            Path(a.method_dir).resolve() if a.method_dir else None,
                            Path(a.config).resolve() if a.config else None)
    res = {"worlds": {"generator": man["generator"], "seed": man["seed"], "tree_sha256": got}, **res}
    Path(a.report).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("готово:", a.report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
