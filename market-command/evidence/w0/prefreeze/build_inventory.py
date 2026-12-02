"""W0, предзаморозочный аудит: инвентарь версий, параметров, наборов, порогов, печатей и независимых проверок.

    cd <корень репозитория>
    python evidence/w0/prefreeze/build_inventory.py --out evidence/w0/prefreeze/inventory.json \
        [--r3 evidence/w0/prefreeze/r3_cost.json]

Скрипт только читает репозиторий (git — только на чтение: rev-parse, ls-files, log) и запускает
`python scripts/seal.py verify <имя>` для открытых фиксаций. Код продукта не импортируется, кроме
mc_devsim.manifest.tree_hash (правило хеша каталога, как у оценщика и сборки).
Каждое значение версии и параметра сопровождается путём и номером строки, где оно записано.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from mc_devsim.manifest import tree_hash  # noqa: E402

HEX64 = re.compile(r"^(sha256:)?[0-9a-f]{64}$")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout.strip()


def where(rel: str, pattern: str) -> dict:
    """Первая строка файла, содержащая pattern (регулярное выражение): путь, номер строки, текст строки."""
    text = (ROOT / rel).read_text(encoding="utf-8").splitlines()
    rx = re.compile(pattern)
    for i, line in enumerate(text, 1):
        if rx.search(line):
            return {"file": rel, "line": i, "text": line.strip()[:200]}
    raise SystemExit(f"{rel}: не найдено {pattern!r}")


def versions() -> list[dict]:
    rows = [
        ("схема контрактов", "0.3.0", "mc_contracts/__init__.py", r"^SCHEMA_VERSION"),
        ("схема контрактов: $id и const в схеме", "0.3.0", "mc_contracts/contracts.schema.json", r'"\$id"'),
        ("валидатор контрактов", "0.3.2", "mc_contracts/__init__.py", r"^VALIDATOR_VERSION"),
        ("реестр расчётов", "0.2.0", "mc_contracts/calc.py", r'^VERSION = '),
        ("объявленная модель", "0.3.0", "mc_model/__init__.py", r"^MODEL_VERSION"),
        ("объявленная модель (declared.py)", "0.3.0", "mc_model/declared.py", r'^VERSION = '),
        ("соответствие реальных пар", None, "mc_model/real_pairs.json", r'"version"'),
        ("ядро различения", "0.4.0", "mc_core/__init__.py", r"^CORE_VERSION"),
        ("правило выбора ядра", "mc_core.select_v2", "mc_core/engine.py", r'"mc_core\.select_v2'),
        ("оценщик mc_devsim (устройство набора)", "devsim-0.4.0", "mc_devsim/generate.py", r"^DESIGN_VERSION"),
        ("оценщик mc_devsim (запись в отчёте)", "devsim-0.4.0", "mc_devsim/evaluate.py", r'"design_version": "devsim'),
        ("открытые миры скрининга (W2)", "w2-screen-open-0.1.0", "mc_devsim/screening/worlds.py", r'^VERSION = '),
        ("скрининг: процедура", "pts_adl_asymmetry", "mc_screen/__init__.py", r"^PROCEDURE_NAME"),
        ("скрининг: версия процедуры", "0.1.1", "mc_screen/__init__.py", r"^PROCEDURE_VERSION"),
        ("скрининг: объявленная конфигурация", "w9-declared-1", "mc_screen/declared.json", r'"config_version"'),
        ("PROOF ENGINE", "0.2.0", "mc_proof/__init__.py", r'^VERSION = '),
        ("BLINDSPOT", "0.2.1", "mc_blindspot/__init__.py", r'^VERSION = '),
        ("BLINDSPOT: формат протокола", "1", "mc_blindspot/protocol.py", r"^FORMAT_VERSION"),
        ("BLINDSPOT: отрицательные контроли", "mc_blindspot.controls/2", "mc_blindspot/controls.py", r"^MASTER"),
        ("отчёт mc_report", "0.1.0", "mc_report/__init__.py", r"^REPORT_VERSION"),
        ("демо mc_demo", "0.2.0", "mc_demo/__init__.py", r"^DEMO_VERSION"),
        ("конвейер данных mc_data", "0.1.0", "mc_data/__init__.py", r"^PIPELINE_VERSION"),
        ("независимая проверка mc_verify (W7)", "0.1.0", "mc_verify/__init__.py", r"^__version__"),
        ("реестр расчётов W7 (mc_verify/calc.py)", "0.2.0", "mc_verify/calc.py", r"^REGISTRY_VERSION"),
    ]
    out = []
    for comp, val, rel, pat in rows:
        w = where(rel, pat)
        if val is None:
            val = json.loads((ROOT / rel).read_text(encoding="utf-8"))["version"]
        if val not in w["text"]:
            raise SystemExit(f"{rel}:{w['line']}: ожидалось {val!r}, строка {w['text']!r}")
        out.append({"component": comp, "version": val, **w, "file_sha256": sha(ROOT / rel)})
    out.append({"component": "совместная таблица ядра", "version": "sha256 файла", "file": "mc_core/joint_table.json",
                "line": None, "text": None, "file_sha256": sha(ROOT / "mc_core/joint_table.json")})
    out.append({"component": "совместная таблица оценщика W2", "version": "sha256 файла", "file": "mc_devsim/joint_table.json",
                "line": None, "text": None, "file_sha256": sha(ROOT / "mc_devsim/joint_table.json")})
    return out


def parameters() -> dict:
    scr = json.loads((ROOT / "mc_screen/declared.json").read_text(encoding="utf-8"))
    declared = []
    for m in ("msr_retail_price", "msr_upstream_cost", "msr_sales_volume", "msr_margin_share"):
        declared.append(where("mc_model/declared.py", rf'"id": "{m}"'))
    return {
        "screening_pts_adl_asymmetry": {
            "source": "mc_screen/declared.json (описание полей — mc_screen/SPEC.md, раздел 4)",
            "values": scr,
            "lines": {k: where("mc_screen/declared.json", rf'"{k}"') for k in ("lag_k", "bootstrap", "family", "min_data", "dead_zone", "baselines")},
            "note": "лаги 0..3, блочный бутстреп 999 повторов, блок 4, зерно 20261126, Холм на уровне семейства 0,05, "
                    "минимум 36 месяцев и по 12 месяцев роста и снижения входа",
        },
        "blindspot": {
            "values": {"ALPHA": 0.05, "CONFIDENCE_ALPHA": 0.05, "FAMILY": 2, "DEMO": {"N0": 9500, "T1": 100, "tau": 0.2, "alpha": 0.05},
                       "DEMO_RUNS": [300, 1255], "CASES_PER_KIND": 60, "REALIZATIONS": 500, "OTHER_ALPHA": 0.1},
            "lines": {k: where("mc_blindspot/controls.py", rf"^{k}\s*=") for k in
                      ("CONFIDENCE_ALPHA", "CASES_PER_KIND", "REALIZATIONS", "ALPHA", "FAMILY", "DEMO", "DEMO_RUNS", "OTHER_ALPHA")},
            "handoff_verdicts": "handoffs/w5/detector_supported.json, detector_insufficient.json: exact_hypergeometric, alpha 0.05, family_size 2",
            "note": "уровень на прогон alpha / family_size = 0,025; правило S1 — mc_contracts/README.md",
        },
        "core": {
            "measurements_costs_and_dead_zones": {"lines": declared,
                                                  "values": {"msr_retail_price": {"cost": 0, "dead_zone": 1.0},
                                                             "msr_upstream_cost": {"cost": 2, "dead_zone": 1.0},
                                                             "msr_sales_volume": {"cost": 5, "dead_zone": 1.0},
                                                             "msr_margin_share": {"cost": 8, "dead_zone": 0.005}}},
            "budget": "задаётся в case.budget каждого сценария; в открытых наборах — mc_devsim/generate.py BUDGETS",
            "max_checks": {"default": None, **where("mc_core/files.py", r'"--max-checks"'),
                           "meaning": "число проверочных измерений перед определённым ответом; по умолчанию без ограничения"},
            "MAX_OPEN": {"value": 10, **where("mc_core/rules.py", r"^MAX_OPEN")},
            "TWINS_MAX_OPEN": {"value": 6, **where("mc_core/engine.py", r"^TWINS_MAX_OPEN")},
            "LISTED_HYPOTHESES": {"value": 6, **where("mc_core/engine.py", r"^LISTED_HYPOTHESES")},
        },
        "devsim_open_design": {
            "lines": {k: where("mc_devsim/generate.py", rf"^{k}\s*=") for k in
                      ("STRATA", "NOISE_LEVELS", "AVAILABILITY_P", "MISSING_P", "BUDGETS", "HALFWIDTHS", "CONTRADICTION_BUDGETS")},
            "values": {"noise_levels": {"0": 0.40, "1": 0.30, "2": 0.30},
                       "availability": {"available_public": 0.60, "requires_request": 0.15, "requires_audit": 0.10, "unavailable": 0.15},
                       "missing_p": 0.10, "budgets": [2, 5, 7, 8, 10, 15, None],
                       "strata": {"in_family:with_down": 0.30, "in_family:up_only": 0.20, "in_family:none": 0.10,
                                  "in_family:real_profile": 0.10, "out_of_model:out_of_range": 0.075,
                                  "out_of_model:params_out_of_range": 0.075, "contradiction:planted": 0.15}},
            "oracle": {"GRID_PARAM": where("mc_devsim/oracle.py", r"^GRID_PARAM"), "GRID_SHOCK": where("mc_devsim/oracle.py", r"^GRID_SHOCK"),
                       "joint_GRID": where("mc_devsim/joint.py", r"^GRID"), "joint_RANDOM_PER_HYP": where("mc_devsim/joint.py", r"^RANDOM_PER_HYP"),
                       "joint_RANDOM_SEED": where("mc_devsim/joint.py", r"^RANDOM_SEED")},
            "evaluator_alpha": where("mc_devsim/evaluate.py", r"^ALPHA"),
        },
        "proof_engine": {
            "planted_defects": {"SEED": where("mc_proof/defects.py", r"^SEED"), "CASES_PER_CLASS": where("mc_proof/defects.py", r"^CASES_PER_CLASS"),
                                "wave3_CASES_PER_VARIANT": where("mc_proof/defects_wave3.py", r"^CASES_PER_VARIANT")},
            "note": "числовых порогов в движке нет: статусы выводятся пересчётом функциями реестра и правилами C1/Q4 контракта; "
                    "допуск сравнения — formal.tolerance утверждения (абсолютный, Q10)",
        },
    }


def datasets(r3: dict | None) -> dict:
    man = json.loads((ROOT / "data/raw/siat_1329_20261125/manifest.json").read_text(encoding="utf-8"))
    files = ["data/raw/siat_1329_20261125/manifest.json", "data/raw/siat_1329_20261125.LICENSE.txt",
             "data/tidy/siat_1329_20261125.csv", "mc_data/declared/siat_1308.json", "mc_data/declared/siat_1327.json",
             "mc_data/declared/siat_1329.json", "handoffs/w1/siat_1329_observations.json", "handoffs/w1/siat_1329_index.json",
             "handoffs/w1/screen_input_1329.json", "evidence/w1/index_1329.csv", "handoffs/w9/signals_1329.json",
             "mc_model/real_pairs.json", "evidence/integration/real_windows.json"]
    pairs = json.loads((ROOT / "mc_model/real_pairs.json").read_text(encoding="utf-8"))
    devman = json.loads((ROOT / "data/devset/MANIFEST.json").read_text(encoding="utf-8"))
    o = json.loads((ROOT / "evidence/w2/open_core_0_4_0.json").read_text(encoding="utf-8"))
    ol = json.loads((ROOT / "evidence/w2/open_large_core_0_4_0.json").read_text(encoding="utf-8"))
    scr = json.loads((ROOT / "mc_devsim/screening/open_manifest.json").read_text(encoding="utf-8"))
    sopen = json.loads((ROOT / "evidence/w2/screening_open.json").read_text(encoding="utf-8"))
    open_sets = []
    for run in o["runs"]:
        open_sets.append({"set": run["set"], "seed": devman["seed"] if run["set"] == "devset" else o["large_seed"],
                          "scenarios": run["report"]["overall"]["scenarios"], "inputs_sha256": run["inputs_sha256"],
                          "truth_sha256": run["truth_sha256"], "core_outputs_sha256": run["core_outputs_sha256"],
                          "core_head_at_record": run["core"]["core_head"], "recorded_in": "evidence/w2/open_core_0_4_0.json"})
    devset_now = {"inputs_sha256": tree_hash(ROOT / "data/devset/inputs"), "truth_sha256": tree_hash(ROOT / "data/devset/truth")}
    return {
        "siat_snapshot": {"dataset": "siat.stat.uz, набор 1329", "url": man["source"]["url"], "retrieved_at": man["retrieved_at"],
                          "raw_files": man["files"], "raw_in_repo": False,
                          "raw_note": "сырой файл в репозиторий не кладётся (.gitignore, персональные данные в метаданных); "
                                      "повторная выгрузка 26.11 дала тот же sha256 по записи W0 (evidence/w1/redownload_20261126.json), "
                                      "в рабочую среду вторая копия не передавалась"},
        "files_sha256": {f: sha(ROOT / f) for f in files},
        "real_pairs": {"file": "mc_model/real_pairs.json", "version": pairs.get("version"), "pairs": len(pairs.get("pairs", [])),
                       "sha256": sha(ROOT / "mc_model/real_pairs.json")},
        "open_evaluator_sets": open_sets,
        "devset_tree_hash_now": devset_now,
        "devset_matches_recorded": devset_now == {"inputs_sha256": open_sets[0]["inputs_sha256"], "truth_sha256": open_sets[0]["truth_sha256"]},
        "open_large_rerun_on_head": (r3 or {}).get("hash_check_against_recorded", "не запускалось"),
        "open_large_recorded_in": "evidence/w2/open_large_core_0_4_0.json (получен из open_core_0_4_0.json без изменения чисел)",
        "open_large_recorded_run": ol["run"],
        "screening_open_worlds": {"generator": scr["generator"], "seed": scr["seed"], "pairs_per_family": scr["pairs_per_family"],
                                  "families": len(scr["families"]), "files": len(scr["files"]), "tree_sha256": scr["tree_sha256"],
                                  "manifest": "mc_devsim/screening/open_manifest.json",
                                  "worlds_in_repo": False, "method_version_in_report": sopen["method_version"],
                                  "report": "evidence/w2/screening_open.json"},
        "older_open_runs_not_current": [
            {"file": "evidence/w2/dev_evaluation.json", "design_version": "devsim-0.3.0", "inputs_sha256": "941cd4bb…", "note": "учебный набор прежнего устройства"},
            {"file": "evidence/w2/dev_large_evaluation.json", "design_version": "devsim-0.3.0", "note": "большой набор прежнего устройства, ядро до 0.4.0"},
            {"file": "evidence/w2/pilot_out_of_family.json", "note": "пилот закрытого комплекта hidden-0.3.0 (замещён), ядро 56f83af; только агрегаты"},
        ],
    }


def thresholds() -> dict:
    d = json.loads((ROOT / "protocol/passfail_draft.json").read_text(encoding="utf-8"))
    crit = []
    for c in d["criteria"]:
        crit.append({"id": c["id"], "metric": c["metric"],
                     "threshold": c.get("threshold_upper_bound", c.get("threshold")),
                     "threshold_kind": "верхняя 95% граница Клоппера–Пирсона" if "threshold_upper_bound" in c else "правило",
                     "design": c.get("design"), "measured_by": c["measured_by"], **where("protocol/passfail_draft.json", rf'"id": "{c["id"]}"')})
    return {"file": "protocol/passfail_draft.json", "status": d["status"], "sha256": sha(ROOT / "protocol/passfail_draft.json"),
            "sealed": (ROOT / "protocol/freeze/passfail.json").exists(), "approved_copy_exists": (ROOT / "protocol/passfail.json").exists(),
            "confidence_level": d["confidence_level"], "decision_rule": d["decision_rule"], "if_fail": d["if_fail"],
            "criteria": crit, "open_owner_decisions_in_file": d["decisions_for_owner"],
            "measured_before_freeze_as_of": d["measured_before_freeze"]["as_of"],
            "measured_before_freeze_note": "раздел записан на модели 0.3.0, валидаторе 0.2.5, devsim-0.3.0 (до ядра 0.4.0 и совместных исходов): "
                                           "числа в нём не равны текущим открытым (например, core_cost: «456 из 3000» против 538 из 3000 на HEAD)"}


def seals() -> list[dict]:
    out = []
    for p in sorted((ROOT / "protocol/freeze").glob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        rec = {"name": doc["name"], "file": p.relative_to(ROOT).as_posix(), "sealed": doc.get("sealed"),
               "last_commit": git("log", "-1", "--format=%h %ad %s", "--date=iso", "--", p.relative_to(ROOT).as_posix())[:160]}
        if doc.get("sealed"):
            rec.update(kind="закрытая фиксация (обязательство sha256(соль + корень))", commitment=doc["commitment"],
                       file_count=doc["file_count"],
                       verify="неприменим: seal.py verify для закрытой фиксации завершается с кодом 1 и сообщением "
                              "«закрытая фиксация проверяется командой reveal»; reveal требует закрытый файл W2, не выполнялся")
            r = subprocess.run([sys.executable, "scripts/seal.py", "verify", doc["name"]], cwd=ROOT, capture_output=True, text=True)
            rec["verify_exit_code"], rec["verify_output"] = r.returncode, (r.stdout + r.stderr).strip()[-300:]
        else:
            r = subprocess.run([sys.executable, "scripts/seal.py", "verify", doc["name"]], cwd=ROOT, capture_output=True, text=True)
            rec.update(kind="открытая фиксация (sealed=false: список файлов и sha256 открыт)", files=doc["files"], root=doc["root"],
                       verify_exit_code=r.returncode, verify_output=(r.stdout + r.stderr).strip()[-300:])
        out.append(rec)
    for name, why in (("core_freeze", "tasks/W2.md, порядок финального прогона, шаг 2: commit core_freeze mc_core/"),
                      ("passfail", "protocol/passfail_draft.json: после утверждения — commit passfail protocol/passfail.json"),
                      ("final_scenarios", "tasks/W2.md, шаг 4: commit-sealed final_scenarios")):
        if not (ROOT / "protocol/freeze" / f"{name}.json").exists():
            out.append({"name": name, "file": None, "sealed": None, "kind": "отсутствует", "required_by": why})
    return out


# Пути в чистой комнате W7 -> пути в репозитории (по записям самих файлов W7)
W7_PREFIXES = (("handoffs_real/", "handoffs/"), ("eval_open/model/", "mc_model/"), ("pkg/", ""))


def _hash_records(obj, path=""):
    """Пары (путь к файлу или имя поля, sha256) из файла W7: словари «путь → хеш» и поля *sha256*."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and HEX64.match(v) and ("/" in k or re.search(r"\.(json|md|py|csv|txt)$", k)):
                yield ("file", k, v.removeprefix("sha256:"), path)
            elif isinstance(v, str) and HEX64.match(v) and "sha256" in k.lower():
                yield ("field", k, v.removeprefix("sha256:"), path)
            else:
                yield from _hash_records(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _hash_records(v, f"{path}[{i}]")


# Что файл W7 сам говорит о версии входов (для файлов без хешей входов — единственное основание)
W7_NOTES = {
    "attainability_semantics": "правило 0.2.5 на учебном наборе eval_open (devsim-0.3.0); ядро 0.4.0 и правила 0.3.0 не проверялись этим файлом",
    "blindspot_recalc": "контрольные числа BLINDSPOT по фикстурам 19.11 (N0 9500, T1 100, tau 0,2); числа от версии кода не зависят",
    "blindspot_family_recalc": "семейство из двух прогонов (n 300 и 1255, уровень 1/40) по передачам W5 от 20.11",
    "differential": "поле iteration: «валидатор 0.2.3»; wave3.json: 103 фикстуры 0.3.0 против чёрного ящика 0.3.0, расхождений 0",
    "mutation_differential": "мутации fixtures/valid 0.3.0 против чёрного ящика 0.3.0 (2464 мутации по wave3.json)",
    "screening_method_review": "разбор метода по интерфейсу до SPEC W9; сигналы W9 не пересчитывались",
    "semantic_check_real": "итерация 6: реальные вердикты W3 модели 0.3.0 до ядра 0.4.0; валидатор 0.2.4 как чёрный ящик",
    "eval_recalc": "пересчёт оценки учебного набора devsim-0.3.0 (до ядра 0.4.0 и devsim-0.4.0)",
    "real_verdicts_check": "реальные окна и передачи W3 до ядра 0.4.0 (наблюдения f94aa052…, real_pairs 0.1.x)",
    "real_index_recalc": "пересчёт индекса по передачам W1 третьей итерации",
    "screening_recalc": "пересчёт сигналов W9 0.1.1 по SPEC и входу набора 1329",
    "expectations_0_3_0": "27 ручных ожиданий по README 0.3.0 (до уточнений 0.3.1 и 0.3.2)",
    "wave3": "сводка волны 3: чёрный ящик валидатора 0.3.0",
}


def w7_checks() -> dict:
    tracked = git("ls-files").splitlines()
    by_name: dict[str, list[str]] = {}
    for rel in tracked:
        p = ROOT / rel
        if p.is_file():
            by_name.setdefault(Path(rel).name, []).append(rel)
    all_hashes = {}

    def file_hash(rel):
        if rel not in all_hashes:
            all_hashes[rel] = sha(ROOT / rel)
        return all_hashes[rel]

    known_fields = {"readme_sha256": "mc_contracts/README.md", "README_sha256": "mc_contracts/README.md",
                    "schema_sha256": "mc_contracts/contracts.schema.json",
                    "observations_sha256": "handoffs/w1/siat_1329_observations.json"}
    open_runs = json.loads((ROOT / "evidence/w2/open_core_0_4_0.json").read_text(encoding="utf-8"))["runs"]
    dev_out = next(r["core_outputs_sha256"] for r in open_runs if r["set"] == "devset")
    dirs = {"data/devset/inputs": tree_hash(ROOT / "data/devset/inputs"), "data/devset/truth": tree_hash(ROOT / "data/devset/truth"),
            # выходы ядра 0.4.0 на учебном наборе: в репозитории не лежат, их хеш записан оценщиком и воспроизведён на HEAD
            "data/devset/outputs": dev_out}
    report = []
    for p in sorted((ROOT / "evidence/w7").glob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        rel_w7 = p.relative_to(ROOT).as_posix()
        recs = list(_hash_records(doc))
        res = {"same": 0, "differs": 0, "not_in_repo": 0, "own_outputs_or_code": 0}
        differs, missing = [], []
        for kind, key, h, at in recs:
            if at.startswith((".outputs_sha256", ".output_files_sha256", ".code_sha256", ".code_files_sha256")):
                res["own_outputs_or_code"] += 1           # собственные выходы и код W7 — не входы проверки
                continue
            if kind == "field":
                if key in ("sha256_dir_inputs", "sha256_dir_truth", "sha256_dir_outputs"):
                    target = "data/devset/" + key.split("_")[-1]
                    if target in dirs and dirs[target] == h:
                        res["same"] += 1
                    else:
                        res["differs"] += 1
                        differs.append({"field": at + "." + key, "recorded": h[:16], "now": dirs.get(target, "нет")[:16],
                                        "compared_with": f"tree_hash({target})"})
                    continue
                target = known_fields.get(key)
                if target is None:
                    res["unmapped_fields"] = res.get("unmapped_fields", 0) + 1   # поле без известного файла-источника
                    continue
                now = file_hash(target)
                if now == h:
                    res["same"] += 1
                else:
                    res["differs"] += 1
                    differs.append({"field": at + "." + key, "recorded": h[:16], "now": now[:16], "compared_with": target})
                continue
            cand = key
            for a, b in W7_PREFIXES:
                if cand.startswith(a):
                    cand = b + cand[len(a):]
            if cand in tracked:
                cands = [cand]
            else:
                cands = by_name.get(Path(key).name, [])
            if not cands:
                res["not_in_repo"] += 1
                missing.append(key)
                continue
            if any(file_hash(c) == h for c in cands):
                res["same"] += 1
            else:
                res["differs"] += 1
                differs.append({"file": key, "recorded": h[:16], "candidates_now": {c: file_hash(c)[:16] for c in cands[:3]}})
        state = ("входов с хешами нет" if not (res["same"] + res["differs"] + res["not_in_repo"])
                 else "актуальна по записанным хешам" if res["differs"] == 0 and res["not_in_repo"] == 0
                 else "устарела: часть входов на HEAD другая" if res["differs"]
                 else "входы вне репозитория: сверить нельзя")
        report.append({"file": rel_w7, "what_it_says_it_checked": W7_NOTES.get(p.stem), "last_commit": git("log", "-1", "--format=%h %ad", "--date=short", "--", rel_w7),
                       "counts": res, "state": state, "differs": differs[:12], "differs_total": len(differs),
                       "not_in_repo_examples": missing[:6], "not_in_repo_total": len(missing)})
    return {"method": ("Из каждого файла evidence/w7/*.json собраны пары «путь → sha256» и поля *sha256*. Путь чистой "
                       "комнаты W7 переводится в путь репозитория (handoffs_real/ → handoffs/, eval_open/model/ → mc_model/, "
                       "pkg/ → корень), иначе ищется файл с тем же именем среди отслеживаемых git. «Совпадает» — sha256 "
                       "файла на HEAD равен записанному. Собственные выходы и код W7 не считаются входами. Из полей "
                       "*sha256* сравниваются только поля с известным файлом-источником (readme_sha256, schema_sha256, "
                       "observations_sha256, sha256_dir_inputs|truth|outputs — с tree_hash учебного набора и записанным "
                       "хешем выходов ядра 0.4.0 на нём); остальные считаются в unmapped_fields. Нет хеша входа — "
                       "актуальность по хешу установить нельзя; тогда приводится то, что файл сам говорит о версии входов "
                       "(what_it_says_it_checked)."),
            "files": report}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--r3")
    a = ap.parse_args(argv)
    r3 = json.loads(Path(a.r3).read_text(encoding="utf-8")) if a.r3 else None
    inv = {
        "tool": "evidence/w0/prefreeze/build_inventory.py",
        "head": git("rev-parse", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "head_commit": git("log", "-1", "--format=%h %ad %s", "--date=iso")[:200],
        "status": "инвентарь как есть перед заморозкой; ничего не заморожено этим файлом",
        "versions": versions(), "parameters": parameters(), "datasets": datasets(r3),
        "thresholds": thresholds(), "seals": seals(), "independent_checks_w7": w7_checks(),
    }
    Path(a.out).write_text(json.dumps(inv, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for s in inv["seals"]:
        print("печать", s["name"], s.get("kind"), s.get("verify_exit_code"))
    for f in inv["independent_checks_w7"]["files"]:
        print(f["file"], f["state"], f["counts"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
