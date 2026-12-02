"""W7, T-W7-5, добавка: новая проверка F3 под объявленным правилом семьи (FAMILY_DEFINITION в mc_mvp/screening_live.py, T-SCREEN-3).
Записывается ДО вызова. Не импортирует mc_mvp и mc_*. Файл: expectations5/f3_new.json (+ запись в манифест).

Правило, как я его прочитал в FAMILY_DEFINITION (текст кода, не результат функции):
 (1) пара из 7 объявленных (mc_model/real_pairs.json) — семья из этих 7 в объявленном порядке;
 (2) пара экономиста (mc_mvp/econ/pairs.json) — отдельная семья из пар экономиста в порядке файла (минус совпадающие по составу с объявленными);
 (3) пара другого происхождения — восьмая к семье (1) (здесь не проверяется: нет такой пары без tidy_path);
 пары с недостатком данных занимают место в семье; p пары от состава семьи не зависит (SPEC 8.2); p с поправкой — Холм внутри семьи;
 run_all: 17 строк; p строки = p run() по одной; p_holm = Холм внутри семьи; p_holm_table = Холм по всем 17 (m = 17, пары без p занимают место);
 статус строки refused, если по моему подсчёту данных не хватает, иначе signal/no_signal по p_holm <= 0.05.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
X = _sib("expect5")
X2 = _sib("expect2")
WINDOWS = [("2021-01", "2026-10"), ("2022-01", "2026-10"), ("2023-01", "2025-12")]


def build():
    meta, data, order = L.load_raw()
    cfg = X2.rj(X2.CONFIG)
    dec = X2.rj(X2.DECLARED)["pairs"]
    econ_all = X2.rj(X2.ECON_PAIRS)["pairs"]
    known = {(p["input"], p["product"]) for p in dec}
    econ = [p for p in econ_all if (p["input"], p["product"]) not in known]
    raw_sha = L.sha256_file(L.RAW)
    K, z, md = cfg["lag_k"], cfg["dead_zone"], cfg["min_data"]
    runs = []
    for (s, e) in WINDOWS:
        for fid, fam in (("w9_declared", dec), ("econ_declared", econ)):
            doc = X2.build_doc(fam, data, s, e, raw_sha)
            members = {p["pair_id"]: X2.my_stats(p, K, z, md) for p in doc["pairs"]}
            for p in fam:
                runs.append({"pair_id": p["id"], "family": fid, "family_ids": [q["id"] for q in fam], "family_size": len(fam), "start": s, "end": e,
                             "input_sha256": "sha256:" + L.sha256_bytes(X2.canonical(doc)), "stats": members[p["id"]], "member_stats": members})
    return {"rule_text": __doc__.strip(), "windows": WINDOWS, "config": {"lag_k": K, "dead_zone": z, "min_data": md, "alpha": cfg["family"]["alpha"]},
            "runs": runs, "n_runs": len(runs), "declared_ids": [p["id"] for p in dec], "econ_ids": [p["id"] for p in econ], "table_size": len(dec) + len(econ)}


def main():
    doc = build()
    p = X.EXP5 / "f3_new.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = json.loads((X.EXP5 / "manifest.json").read_text(encoding="utf-8"))
    man["files"]["f3_new.json"] = L.sha256_file(p)
    (X.EXP5 / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("прогонов:", doc["n_runs"], "семьи:", len(doc["declared_ids"]), len(doc["econ_ids"]), "mc_*:", sorted(m for m in sys.modules if m.startswith("mc_")), L.sha256_file(p))


if __name__ == "__main__":
    main()
