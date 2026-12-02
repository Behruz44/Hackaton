"""Прогон ядра по всем реальным окнам «товар — прямой вход» с проверкой каждого выхода двумя проверяющими.

    python scripts/real_windows.py --observations handoffs/w1/siat_1329_observations.json \
        --created-at 2026-11-25T19:00:00Z --out evidence/integration/real_windows.json [--keep-dir каталог]

Что это и чем не является. Окна строит mc_model.real_case по заранее записанному соответствию
(mc_model/real_pairs.json). Соответствие, пороги и модель записаны после первого просмотра этих же рядов,
поэтому результат — применение метода к реальным ценам, а не проверка метода. Вердикты — выводы в рамках
объявленной модели и допущений (издержки заданы показателем-заместителем, шум объявлен допущением); причин
изменения цен и поведения продавцов они не устанавливают.

Код возврата 0, если каждый выход ядра прошёл валидатор W0 и независимую реализацию W7; 2 — если в дереве
нет нужных модулей или данных (молчаливого успеха нет).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
NEEDED = ("mc_contracts", "mc_model", "mc_core", "mc_verify")


def run(args: list[str]) -> tuple[int, str]:
    r = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--observations", required=True)
    ap.add_argument("--created-at", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep-dir", help="сохранить входы и выходы ядра в этот каталог")
    a = ap.parse_args()
    missing = [m for m in NEEDED if importlib.util.find_spec(m) is None]
    obs_path = (ROOT / a.observations) if not Path(a.observations).is_absolute() else Path(a.observations)
    if missing or not obs_path.exists():
        print(f"прогон не выполнен: нет модулей {missing} или файла наблюдений {a.observations}")
        return 2

    import mc_contracts
    from mc_model import declared, real_case

    config = real_case.load_pairs()
    index = real_case.index_observations(json.loads(obs_path.read_text(encoding="utf-8")))
    rows, ok = [], True
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(a.keep_dir) if a.keep_dir else Path(tmp)
        (work / "in").mkdir(parents=True, exist_ok=True)
        (work / "out").mkdir(parents=True, exist_ok=True)
        for pair, t1, doc in real_case.all_windows(index, config, a.created_at):
            name = doc["case"]["id"][len("case_"):]
            fin, fout = work / "in" / f"{name}.json", work / "out" / f"{name}.json"
            fin.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            rc_core, out_core = run(["-m", "mc_core.run", str(fin), str(fout)])
            row = {"pair": pair["id"], "t1": t1, "case": name, "core_ok": rc_core == 0}
            if rc_core != 0:
                row["core_error"] = out_core.splitlines()[-3:]
                ok = False
                rows.append(row)
                continue
            out = json.loads(fout.read_text(encoding="utf-8"))
            verdict = next(r for r in out["records"] if r["type"] == "verdict" and r["subject"]["type"] == "question")
            outcome = {m["id"]: sorted((m.get("outcome") or {}).get("labels") or [])
                       for m in out["records"] if m["type"] == "measurement" and m["status"] == "executed"}
            change = {c["id"]: c["output"]["value"] for c in out["records"]
                      if c["type"] == "calculation" and c["function"]["name"] == "pct_change"}
            rc_v, _ = run(["-m", "mc_contracts.validate", str(fout)])
            rc_i, _ = run(["-m", "mc_verify.check", str(fout)])
            ok = ok and rc_v == 0 and rc_i == 0
            row.update({
                "status": verdict["status"], "answer": verdict.get("answer"), "stop_condition": out.get("stop_condition"),
                "price_outcome": outcome.get("msr_retail_price"), "cost_outcome": outcome.get("msr_upstream_cost"),
                "price_change_pct": change.get("calc_retail_price_change"),
                "cost_change_pct": change.get("calc_upstream_cost_change"),
                "would_identify": verdict.get("measurements_that_would_identify") or [],
                "alive": sorted(h["id"] for h in out["records"] if h["type"] == "hypothesis" and h["state"] != "eliminated"),
                "validator_w0": rc_v == 0, "independent_w7": rc_i == 0, "output_sha256": sha(fout),
            })
            rows.append(row)

    done = [r for r in rows if r.get("status")]
    by_status = collections.Counter((r["status"], r["stop_condition"], r["answer"]) for r in done)
    by_pair: dict = {}
    for r in done:
        by_pair.setdefault(r["pair"], collections.Counter())[f"{r['status']}/{r['stop_condition']}"
                                                              + (f":{r['answer']}" if r["answer"] else "")] += 1
    by_signs = collections.Counter(("+".join(r["price_outcome"] or ["—"]), "+".join(r["cost_outcome"] or ["—"]),
                                    r["status"], r["stop_condition"]) for r in done)
    report = {
        "what": "ядро на всех полных годовых окнах пар «товар — прямой вход» из реальных наблюдений W1",
        "reading": "применение метода, не его проверка: соответствие пар, пороги и модель записаны после первого "
                   "просмотра этих рядов; вердикты — в рамках объявленной модели и допущений, причин изменения цен "
                   "и поведения продавцов не устанавливают",
        "observations_file": a.observations, "observations_sha256": sha(obs_path),
        "pairs_version": config["version"], "model_version": declared.VERSION,
        "validator_version": mc_contracts.VALIDATOR_VERSION, "created_at": a.created_at,
        "windows": len(rows), "core_failures": sum(1 for r in rows if not r["core_ok"]),
        "both_checkers_ok": sum(1 for r in done if r["validator_w0"] and r["independent_w7"]),
        "by_status": [{"status": s, "stop_condition": c, "answer": ans, "windows": n}
                      for (s, c, ans), n in sorted(by_status.items(), key=lambda kv: -kv[1])],
        "by_pair": {p: dict(c) for p, c in by_pair.items()},
        "by_outcomes": [{"price": p, "cost": c, "status": s, "stop_condition": st, "windows": n}
                        for (p, c, s, st), n in sorted(by_signs.items(), key=lambda kv: -kv[1])],
        "result": "PASS" if ok else "FAIL", "rows": rows,
    }
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for item in report["by_status"]:
        print(f"{item['windows']:4d}  {item['status']} / {item['stop_condition']}" + (f" : {item['answer']}" if item["answer"] else ""))
    print(("PASS" if ok else "FAIL") + f"  окон {len(rows)}, оба проверяющих OK в {report['both_checkers_ok']}; отчёт: {a.out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
