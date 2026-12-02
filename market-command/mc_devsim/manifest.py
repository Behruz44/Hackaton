"""Манифест набора и сводка оракула.

    python -m mc_devsim.manifest --set <каталог набора>                       # пересчитать <набор>/MANIFEST.json
    python -m mc_devsim.manifest --set <каталог набора> --oracle-summary <файл>  # доли разрешимых по слоям

sha256 каталога считается как в scripts/ci.py: по отсортированным путям строки «путь\\0sha256(файла)\\n».
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from mc_contracts import calc

ALPHA = 0.05


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def tree_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(q for q in folder.rglob("*") if q.is_file()):
        h.update(p.relative_to(folder).as_posix().encode() + b"\0" + sha256_file(p).encode() + b"\n")
    return h.hexdigest()


def truths(folder: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((folder / "truth").glob("*.json"))]


def manifest(folder: Path, seed: int | None = None) -> dict:
    ts = truths(folder)
    seeds = sorted({t["generator_seed"] for t in ts})
    count = lambda f: dict(sorted(Counter(f(t) for t in ts).items(), key=lambda kv: str(kv[0])))
    avail = Counter((m, a) for t in ts for m, a in t["availability"].items())
    src = Path(__file__).resolve().parent
    return {
        "design_version": sorted({t["design_version"] for t in ts}),
        "seed": seed if seed is not None else (seeds[0] if len(seeds) == 1 else seeds),
        "scenarios": len(ts),
        "by_stratum": count(lambda t: t["stratum"]),
        "by_substratum": count(lambda t: f"{t['stratum']}|{t.get('substratum')}"),
        "by_noise_level": count(lambda t: str(t["noise_level"])),
        "by_stratum_noise": count(lambda t: f"{t['stratum']}|{t['noise_level']}"),
        "by_family": count(lambda t: t["family"]),
        "by_hypothesis": count(lambda t: t["hypothesis"] or "none"),
        "by_true_answer": count(lambda t: t["true_answer"]),
        "by_budget": count(lambda t: "none" if t["budget"] is None else str(t["budget"])),
        "availability": {f"{m}|{a}": n for (m, a), n in sorted(avail.items())},
        "missing_measurements": sum(len(t["missing"]) for t in ts),
        "planted_contradiction_fallbacks": sum(1 for t in ts if (t["planted_contradiction"] or {}).get("fallback")),
        "sha256": {"inputs": tree_hash(folder / "inputs"), "truth": tree_hash(folder / "truth")},
        "generator_sha256": {p.name: sha256_file(p) for p in sorted(src.glob("*.py"))} | {"DESIGN.md": sha256_file(src / "DESIGN.md")},
        "hash_rule": "sha256 по отсортированным относительным путям: путь \\0 sha256(файла) \\n (как scripts/ci.py)",
    }


def frac(x: int, n: int) -> dict:
    if n == 0:
        return {"numerator": x, "denominator": 0, "value": None, "upper_95": None}
    return {"numerator": x, "denominator": n, "value": calc.compute("ratio", calc.VERSION, [x, n], {}),
            "upper_95": calc.compute("clopper_pearson_upper", calc.VERSION, [x, n], {"alpha": ALPHA})}


def oracle_summary(folder: Path) -> dict:
    ts = truths(folder)
    groups: dict[str, list] = {"overall": ts}
    for t in ts:
        groups.setdefault(f"stratum={t['stratum']}", []).append(t)
        groups.setdefault(f"noise={t['noise_level']}", []).append(t)
        if t.get("substratum"):
            groups.setdefault(f"stratum={t['stratum']}|sub={t['substratum']}", []).append(t)
            if t["noise_level"] == 0:
                groups.setdefault(f"stratum={t['stratum']}|sub={t['substratum']}|noise=0", []).append(t)
        groups.setdefault(f"stratum={t['stratum']}|noise={t['noise_level']}", []).append(t)
    out = {}
    for k in sorted(groups, key=lambda s: (s != "overall", s)):
        g = groups[k]
        out[k] = {
            "scenarios": len(g),
            "resolvable": frac(sum(1 for t in g if t["oracle"]["resolvable"]), len(g)),
            "resolvable_ignoring_budget": frac(sum(1 for t in g if t["oracle"]["resolvable_ignoring_budget"]
                                                   and not t["oracle"]["misleading"]), len(g)),
            "attainable_full_information": frac(sum(1 for t in g if t["oracle"].get("attainable_full_information")), len(g)),
            "unattainable_full_information": frac(sum(1 for t in g if t["oracle"].get("attainable_full_information") is False), len(g)),
            "alarm_detectable": frac(sum(1 for t in g if t["oracle"]["alarm_detectable"]), len(g)),
            "misleading_single_answer": frac(sum(1 for t in g if t["oracle"]["misleading"]), len(g)),
        }
    return {
        "set_sha256": {"inputs": tree_hash(folder / "inputs"), "truth": tree_hash(folder / "truth")},
        "note": ("Оракул определён по данным без шума (для contradiction — с подменой). Доля — число сценариев "
                 "набора и верхняя граница clopper_pearson_upper (alpha 0.05) как оценка доли для генератора."),
        "groups": out,
        "indistinguishable_hypothesis_groups_marginal": __import__("mc_devsim.oracle", fromlist=["x"]).indistinguishable_groups(),
        "joint_summary": __import__("mc_devsim.joint", fromlist=["x"]).summary(),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", required=True)
    ap.add_argument("--oracle-summary")
    a = ap.parse_args(argv)
    folder = Path(a.set)
    if a.oracle_summary:
        Path(a.oracle_summary).write_text(json.dumps(oracle_summary(folder), ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")
    else:
        (folder / "MANIFEST.json").write_text(json.dumps(manifest(folder), ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
