"""Сборка финальных наборов оценки 1.0.0 (этап B: только после заморозки ядра и печати протокола).

    python -m mc_devsim.final_set --secret <закрытый каталог>/secret.txt --freeze-commit <хеш коммита заморозки> \\
        --hidden-gen <закрытый каталог>/generator/hidden_gen.py --out <закрытый каталог>/final/sets

Устройство — mc_devsim/DESIGN.md, раздел «Финальная оценка 1.0.0»; объёмы — evidence/w2/final_design.json.
Соль G = sha256(S ‖ H): S — секрет W2 (64 шестнадцатеричных знака, sha256 строки S опубликован до заморозки:
SECRET_SHA256), H — хеш коммита заморозки ядра (шестнадцатеричная строка), ‖ — склейка строк ASCII.
Зерно набора F1 (объявленные семейства и подложенные противоречия, открытый генератор) — sha256("F1:" + G),
набора F2 (скрытые семейства, закрытый генератор) — sha256("F2:" + G), как целые числа. Идентификатор сценария
fin_<24 знака sha256("id:" + G + ":" + набор + ":" + номер)>: по нему нельзя узнать набор, номер или зерно.
Оба набора кладутся в один каталог входов (порядок имён — порядок по идентификатору) и один каталог истины.
Пишет <out>/inputs, <out>/truth, <out>/MANIFEST.json (N, состав, sha256 каталогов, хеши кода). Каталог должен
быть пустым. Ядро не запускается и не импортируется.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

from mc_contracts.validate import validate

from . import generate
from .final_design import F1_CELLS, HIDDEN_FAMILIES
from .manifest import sha256_file, tree_hash

FINAL_DESIGN = "final-1.0.0"
# Объёмы зафиксированы до генерации по evidence/w2/final_design.json (тест сверяет).
N_F1 = 40800
N_F2 = 9700
# sha256 строки секрета S (ASCII), опубликован в evidence/w2/final_design.json до заморозки ядра.
SECRET_SHA256 = "f5469e9141933db097bb5a08900e4a83124aaf27dde827009276184678e615cb"
HEX = re.compile(r"^[0-9a-f]+$")
HERE = Path(__file__).resolve().parent


def derive(secret: str, freeze_commit: str) -> dict:
    if len(secret) != 64 or not HEX.match(secret):
        raise SystemExit("секрет: ожидается 64 строчных шестнадцатеричных знака")
    if len(freeze_commit) not in (40, 64) or not HEX.match(freeze_commit):
        raise SystemExit("хеш коммита заморозки: ожидается 40 или 64 строчных шестнадцатеричных знака")
    g = hashlib.sha256((secret + freeze_commit).encode("ascii")).hexdigest()
    seed = lambda tag: int(hashlib.sha256(f"{tag}:{g}".encode("ascii")).hexdigest(), 16)
    return {"salt": g, "seed_F1": seed("F1"), "seed_F2": seed("F2")}


def opaque_id(salt: str, set_name: str, index: int) -> str:
    return "fin_" + hashlib.sha256(f"id:{salt}:{set_name}:{index}".encode("ascii")).hexdigest()[:24]


def load_hidden(path: Path):
    """Закрытый генератор по пути файла; __pycache__ рядом с ним не пишется (каталог комплекта не меняется)."""
    spec = importlib.util.spec_from_file_location("w2_hidden_gen", path)
    mod = importlib.util.module_from_spec(spec)
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = before
    return mod


def dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def build(secret: str, freeze_commit: str, hidden_gen: Path, out: Path, n1: int = N_F1, n2: int = N_F2,
          secret_sha256: str | None = SECRET_SHA256, families_md: Path | None = None) -> dict:
    if secret_sha256 is not None and hashlib.sha256(secret.encode("ascii")).hexdigest() != secret_sha256:
        raise SystemExit("секрет не совпадает с опубликованным до заморозки sha256")
    ind, td = out / "inputs", out / "truth"
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"каталог {out} не пуст: генерация только в пустой каталог")
    ind.mkdir(parents=True)
    td.mkdir(parents=True)
    d = derive(secret, freeze_commit)
    hidden = load_hidden(hidden_gen)
    if tuple(f for f, _ in hidden.FAMILY_SHARES) != HIDDEN_FAMILIES:
        raise SystemExit("семейства закрытого генератора не совпадают с объявленными в устройстве")
    t0 = time.perf_counter()
    seen, rows = set(), []
    plans = [("F1", d["seed_F1"], generate.assignments(d["seed_F1"], n1, cells=F1_CELLS)),
             ("F2", d["seed_F2"], hidden.plan(d["seed_F2"], n2))]
    for set_name, seed, plan in plans:
        for i, (cell, lvl) in enumerate(plan):
            sid = opaque_id(d["salt"], set_name, i)
            if sid in seen:
                raise SystemExit(f"совпадение идентификаторов: {sid}")
            seen.add(sid)
            if set_name == "F1":
                doc, truth = generate.generate_one(seed, i, cell, lvl, sid=sid)
            else:
                doc, truth = hidden.generate_one(seed, i, cell, lvl, sid=sid)
            issues = validate(doc)
            if issues:
                raise SystemExit(f"{sid}: вход не прошёл валидатор: {[str(x) for x in issues[:3]]}")
            allowed = ("in_family", "contradiction") if set_name == "F1" else ("out_of_model",)
            if truth["stratum"] not in allowed:
                raise SystemExit(f"{sid}: слой {truth['stratum']!r} недопустим в наборе {set_name} (ожидается {allowed})")
            truth.update({"final_design": FINAL_DESIGN, "final_set": set_name, "final_index": i})
            (ind / f"{sid}.json").write_text(dump(doc), encoding="utf-8")
            (td / f"{sid}.json").write_text(dump(truth), encoding="utf-8")
            rows.append((truth["stratum"], truth.get("substratum"), truth["noise_level"], set_name,
                         bool(truth["oracle"]["resolvable"]), bool(truth["oracle"].get("alarm_detectable"))))
    seconds = time.perf_counter() - t0
    count = lambda f: dict(sorted(Counter(f(r) for r in rows).items()))
    code = {p.name: sha256_file(p) for p in sorted(HERE.glob("*.py"))}
    code.update({n: sha256_file(HERE / n) for n in ("DESIGN.md", "implied_table.json", "joint_table.json")})
    man = {
        "design": FINAL_DESIGN,
        "scenarios": len(rows),
        "sets": {"F1": n1, "F2": n2},
        "by_set_stratum": count(lambda r: f"{r[3]}|{r[0]}"),
        "by_substratum": count(lambda r: f"{r[0]}|{r[1]}"),
        "by_stratum_noise": count(lambda r: f"{r[0]}|{r[2]}"),
        "oracle_resolvable_by_stratum_noise": count(lambda r: f"{r[0]}|{r[2]}" if r[4] else "not_resolvable"),
        "alarm_detectable_by_stratum": count(lambda r: r[0] if r[5] else "not_detectable"),
        "inputs_sha256": tree_hash(ind),
        "truth_sha256": tree_hash(td),
        "salt_rule": "G = sha256(S ‖ H) (строки ASCII); зерно F1 = int(sha256('F1:' + G)), F2 = int(sha256('F2:' + G)); "
                     "идентификатор fin_ + sha256('id:' + G + ':' + набор + ':' + номер)[:24]",
        "secret_sha256": hashlib.sha256(secret.encode("ascii")).hexdigest(),
        "freeze_commit": freeze_commit,
        "salt": d["salt"],
        "code_sha256": {"mc_devsim": code, "hidden_gen.py": sha256_file(hidden_gen),
                        **({"hidden_families.md": sha256_file(families_md)} if families_md else {})},
        "generation_seconds": round(seconds, 1),
        "hash_rule": "sha256 каталога: по отсортированным относительным путям «путь \\0 sha256(файла) \\n» (mc_devsim.manifest.tree_hash)",
    }
    (out / "MANIFEST.json").write_text(dump(man), encoding="utf-8")
    return man


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--secret", required=True)
    ap.add_argument("--freeze-commit", required=True)
    ap.add_argument("--hidden-gen", required=True)
    ap.add_argument("--families", help="описание скрытых семейств (для хеша в манифесте)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    secret = Path(a.secret).read_text(encoding="ascii").strip()
    man = build(secret, a.freeze_commit.strip().lower(), Path(a.hidden_gen), Path(a.out),
                families_md=Path(a.families) if a.families else None)
    print(f"сценариев {man['scenarios']} (F1 {man['sets']['F1']}, F2 {man['sets']['F2']}); "
          f"входы {man['inputs_sha256']}; {man['generation_seconds']} с")
    return 0


if __name__ == "__main__":
    sys.exit(main())
