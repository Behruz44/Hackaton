"""W7, T-W7-3: одна команда: expect3.py -> compare3.py -> evidence/w7/mvp/report_3.json и report_3.md.

    python3 trials/w7mvp/run3.py

F4 пока в ветке mvp/product: код берётся слиянием integration + mvp/product (git merge-tree, в рабочую копию ничего не попадает).
Нужен локальный сырой файл. Около 20 секунд. Сервер страницы поднимается на свободном порту и останавливается самим скриптом.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
COMMAND = "python3 trials/w7mvp/run3.py"


def sh(args):
    return subprocess.run(args, cwd=L.REPO, capture_output=True, text=True, check=False)


def main() -> int:
    for step in ("expect3.py", "compare3.py"):
        r = subprocess.run([sys.executable, str(HERE / step)], cwd=L.REPO, capture_output=True, text=True)
        print(r.stdout.rstrip())
        if r.returncode:
            print(r.stderr[-1500:])
            return r.returncode
    res = json.loads((L.EVID / "results3.json").read_text(encoding="utf-8"))
    exp = json.loads((L.EVID / "expectations3/f4.json").read_text(encoding="utf-8"))
    man = json.loads((L.EVID / "expectations3/manifest.json").read_text(encoding="utf-8"))
    B = res["blocks"]
    rec = B["F4"]["recorded"]
    # расстояние до порогов у выбранных окон (по сырому файлу)
    from fractions import Fraction
    near = {}
    for w in exp["windows"]:
        for k in ("price", "input"):
            x = Fraction(w["expected"][k]["pct"]["fraction"])
            for t in (0, 2, -2):
                d = float(abs(x - t))
                key = str(t)
                if key not in near or d < near[key]["distance_pp"]:
                    near[key] = {"distance_pp": d, "pair": w["pair_id"], "window": [w["start"], w["end"]], "series": k}
    # пары только ветки mvp/product (без слияния): число пар реестра — для замечания
    pure_note = None
    pure = sorted(Path("/tmp").glob("w7_product_*"))
    head = sh(["git", "rev-parse", "mvp/product"]).stdout.strip()
    purep = Path("/tmp") / f"w7_product_{head[:10]}"
    if (purep / "mc_mvp/investigate.py").exists():
        q = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, '.'); from mc_mvp import investigate as i; "
                            "r = i.pair_registry(); print(len(r), len([1 for p in r.values() if not p['declared']]))"],
                           cwd=str(purep), capture_output=True, text=True)
        pure_note = q.stdout.strip() or q.stderr[-200:]

    def stat(key):
        b = B[key]
        return {"verdict": b["verdict"], "checks_pass": sum(c["pass"] for c in b["checks"]), "checks_total": len(b["checks"]),
                "checks": b["checks"], "mismatches": b["mismatches"]}
    defects = []
    ent_fail = [m for m in B["F4"]["mismatches"] if m["check"] == "entered"]
    if ent_fail:
        defects.append({
            "id": "W7-D10", "severity": "Low", "function": "F4 investigate.run",
            "title": "Когда введены объём и маржа (достаточный набор), функция отказывает как «не выразимое» и не возвращает введённые числа",
            "example": {"call": "run('bread_flour1','2024-03','2025-03',['volume','margin'], values={'volume':[1200.0,1100.0],'margin':[0.2,0.3]})",
                        "product": "status = refused, refusal_kind = not_expressible, summary = None, plan = None",
                        "my_expectation": "status = ok, изменения объёма -8.3333 и маржи +0.1 с исходами down и up (как у остальных 11 случаев с числами)",
                        "also": "тот же набор плюс издержки (all_three) даёт status ok, verdict non_identifiable"},
            "explanation": "поведение описано в docstring (REAL_NOTE): ядро не выдаёт определённый ответ на несинтетических данных, поэтому отказ с указанием, что ответ определился бы. "
                           "Моё ожидание не допускало такого исхода, поэтому проверка записана как FAIL (не подгонялось). Для пользователя это значит: специалист, "
                           "приславший ровно те данные, что нужны, не видит ни своих чисел, ни изменений, только причину отказа. Решение за Директором: считать задокументированным ограничением ядра 1.0 или возвращать изменения вместе с отказом."})
    if pure_note:
        defects.append({
            "id": "W7-D11", "severity": "Low", "function": "ветка mvp/product (392fd4c) до слияния с integration",
            "title": "На ветке без слияния реестр F4 содержит только объявленные пары; 10 пар экономиста дают отказ «пары нет в каталоге»",
            "example": {"registry_total_and_econ_pairs_on_pure_branch": pure_note,
                        "call": "run('feed_corn','2024-04','2024-07',[]) на чистой ветке: refused, input, 'пары нет в каталоге'"},
            "explanation": "ветка отстаёт от integration на 33 коммита (нет каталога 17 пар). После слияния (моя проверка) все 17 пар работают. Не дефект кода, а условие приёмки: приёмку делать на слиянии."})
    recheck = None
    try:
        sys.path.insert(0, str(L.REPO))
        import importlib
        inv = importlib.import_module("mc_mvp.investigate")
        r = inv.run("bread_flour1", "2024-03", "2025-03", ["volume", "margin"], values={"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]})
        ec = r.get("entered_changes")
        by = {x["data"]: x for x in ec} if isinstance(ec, list) else {}
        recheck = {"status": r["status"], "refusal_kind": r["refusal_kind"], "entered": r.get("entered"), "has_entered_changes": bool(by),
                   "volume": by.get("volume") and [by["volume"]["change"]["value"], by["volume"]["outcome"]],
                   "margin": by.get("margin") and [by["margin"]["change"]["value"], by["margin"]["outcome"]],
                   "my_expected_numbers": {"volume": [-8.333333333333334, ["down"]], "margin": [0.1, ["up"]]},
                   "numbers_match_my_recompute": bool(by) and by["volume"]["change"]["value"] == -8.333333333333334 and by["volume"]["outcome"] == ["down"]
                   and by["margin"]["change"]["value"] == 0.1 and by["margin"]["outcome"] == ["up"],
                   "check_still_fails_my_expectation": r["status"] != "ok",
                   "note": "проверка W7 по моему ожиданию status = ok остаётся FAIL (статус по-прежнему refused/not_expressible, как решено: статус и вердикт из ядра); числа специалиста теперь видны в entered_changes и совпали с моим пересчётом"}
    except Exception as exc:  # noqa: BLE001
        recheck = {"error": f"{type(exc).__name__}: {exc}"}
    report = {
        "d10_recheck_after_T_INV_1": recheck,
        "task": "T-W7-3", "command": COMMAND,
        "independence": {"recompute_code": ["trials/w7mvp/w7lib.py", "trials/w7mvp/expect3.py"], "mc_modules_loaded_by_expect3": man["mc_modules_loaded"],
                         "rule": "пересчёт не импортирует mc_mvp и mc_*; проверяемые функции импортируются в compare3.py в момент вызова; ожидания и sha256 записаны и закоммичены до вызовов (6a20ca0)"},
        "tested_code": res["product"],
        "declared_rule": exp["rule_text"],
        "design": {"windows": exp["n_windows"], "pairs": exp["n_pairs"], "windows_by_length": exp["months_by_length"],
                   "selection": "сетка: 17 пар x длины 3/6/12/24 (у объявленных 2 конца окна, у пар экономиста 1) + окна ближайшие к порогам 0, +2, -2 + по одному окну редких исходов + окно 60 месяцев",
                   "nearest_to_thresholds": near, "entered_cases": len(exp["entered"]), "refusal_cases": len(exp["refusals"]), "page_windows": len(exp["page"])},
        "functions": {"F4": stat("F4"), "page": stat("page")},
        "outcomes_seen_price_and_input": rec["outcomes_seen"], "run_stats": rec["stats"],
        "page_detail": B["page"]["recorded"],
        "refusal_examples": rec["refused_examples"],
        "defects": defects,
        "inputs_sha256": {"raw_sdmx_1329": L.sha256_file(L.RAW), "handoffs/w1/siat_1329_observations.json": L.sha256_file(L.REPO / "handoffs/w1/siat_1329_observations.json"),
                          "mc_model/real_pairs.json": L.sha256_file(L.REPO / "mc_model/real_pairs.json"), "git_head_at_run": sh(["git", "rev-parse", "HEAD"]).stdout.strip()},
        "outputs_sha256": {"expectations3": man["files"], "expectations3_manifest": L.sha256_file(L.EVID / "expectations3/manifest.json"),
                           "results3.json": L.sha256_file(L.EVID / "results3.json")},
        "not_verified": [
            "статистика и логика ядра (какие гипотезы исключены, число 19 живых гипотез, состав наборов плана) не пересчитывались: проверены вход ядра (значения из сырого файла), изменения, исходы по объявленному правилу и арифметика стоимости плана",
            "вердикт и ответ ядра на странице не сверялись с независимой моделью; на несинтетических данных ядро определённого ответа не выдаёт (по документации)",
            "страница проверена на 5 окон + 1 ввод + 1 «одно число из двух» + 1 «число без отметки» на русском языке; узбекский язык, вёрстка, браузерные сценарии (подстановка чисел в поля) не проверялись",
            "числа на странице сверены по разметке (class num, data-src) и тексту таблицы исходов, не снимком экрана",
            "значения наблюдений проверены по сырому файлу; соответствие 'нуль = нет цены' принято по метаданным набора (как в T-W7-1)",
            "ветка mvp/product проверена в слиянии с integration 6810fb5; после других слияний поведение может измениться",
            "журнал запусков (--no-journal) не проверялся"],
        "honest_note": "Результат — число проверенных случаев и граница. PASS означает совпадение с моим пересчётом на перечисленных случаях, а не отсутствие ошибок. "
                       "Окна выбраны по правилу сетки заранее; пары объявлены после первого просмотра рядов (real_pairs.json), поэтому это применение метода, не его проверка."}
    rj = L.EVID / "report_3.json"
    rj.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    write_md(report, rj)
    C = _sib("compare")
    toks = C.contact_tokens(json.loads(L.RAW.read_text(encoding="utf-8")))
    leaks = 0
    for p in list(L.EVID.rglob("*")) + list(HERE.glob("*")):
        if p.is_file() and p.suffix in (".json", ".md", ".py"):
            h = C.scan_text(p.read_text(encoding="utf-8", errors="replace"), toks)
            leaks += h["email"] + h["token"]
    print("контроль выходных файлов на контакты из метаданных: находок", leaks)
    return 0 if leaks == 0 else 2


def write_md(rep, rj):
    F = rep["functions"]
    o = []
    w = o.append
    w("# Отчёт W7 (T-W7-3): F4 расследование и страница рабочего места")
    w("")
    w(f"Команда: `{rep['command']}` (около 20 с). Ожидания и правило исхода записаны и закоммичены до вызовов (6a20ca0); `compare3.py` сверяет их sha256 по манифесту. "
      "Пересчёт (`w7lib.py`, `expect3.py`) не импортирует `mc_mvp` и `mc_*`.")
    w("")
    t = rep["tested_code"]
    w(f"Проверяемый код: {t['root_how']}; `investigate.py` sha256 `{t['investigate_sha256']}`, `workbench.py` `{t['workbench_sha256']}`.")
    w("")
    w("## Объявленное правило исхода (записано до вызова)")
    w("")
    w("```")
    w(rep["declared_rule"])
    w("```")
    w("")
    w("## Итог")
    w("")
    d = rep["design"]
    w("| Часть | Итог | Проверено |")
    w("|---|---|---|")
    w(f"| F4 investigate.run | {F['F4']['verdict']} ({F['F4']['checks_pass']} из {F['F4']['checks_total']} проверок) | {d['windows']} окон по {d['pairs']} парам "
      f"(длины в месяцах: {json.dumps(d['windows_by_length'])}), {d['entered_cases']} случаев с введёнными числами, 5 наборов отметок, {d['refusal_cases']} отказов |")
    w(f"| Страница /view/workbench?w.fn=inv | {F['page']['verdict']} ({F['page']['checks_pass']} из {F['page']['checks_total']}) | {d['page_windows']} окон + ввод + одно число из двух + число без отметки |")
    w("")
    w(f"Отбор окон: {d['selection']}. Ближайшие к порогам окна: " + "; ".join(
        f"порог {k}: {v['pair']} {v['window'][0]}..{v['window'][1]} ({v['series']}), расстояние {v['distance_pp']:.4f} п.п." for k, v in sorted(d["nearest_to_thresholds"].items())) + ".")
    w("")
    w(f"Исходы цены товара и входа в выбранных окнах (сумма по двум рядам): {json.dumps(rep['outcomes_seen_price_and_input'], ensure_ascii=False)}. Статус функции на {rep['run_stats']['ok']} окнах из {d['windows']}: ok.")
    w("")
    for key, title in (("F4", "F4. Проверки"), ("page", "Страница. Проверки")):
        w(f"### {title}")
        w("")
        w("| Проверка | Итог | n |")
        w("|---|---|---|")
        for ch in F[key]["checks"]:
            w(f"| {ch['check']} | {'PASS' if ch['pass'] else 'FAIL'} | {ch['n']} |")
        w("")
    w("### Несовпадения")
    w("")
    ms = F["F4"]["mismatches"] + F["page"]["mismatches"]
    if not ms:
        w("нет")
    for m in ms:
        w(f"- `{json.dumps(m, ensure_ascii=False)[:700]}`")
    w("")
    w("### Отказы (причины как есть)")
    w("")
    for e in rep["refusal_examples"]:
        w(f"- {e['case']}: {e['kind']} — {e['reason']}")
    w("")
    w("## Дефекты")
    w("")
    if not rep["defects"]:
        w("Critical, High, Medium: не найдено.")
    for dd in rep["defects"]:
        w(f"### {dd['id']} ({dd['severity']}): {dd['title']}")
        w("")
        w(f"Функция: {dd['function']}. Пример: `{json.dumps(dd['example'], ensure_ascii=False)}`")
        w(f"Объяснение: {dd['explanation']}")
        w("")
    w("## Что не проверено")
    w("")
    for x in rep["not_verified"]:
        w(f"- {x}")
    w("")
    w("## sha256")
    w("")
    w(f"Вход: сырой файл `{rep['inputs_sha256']['raw_sdmx_1329']}`. Выходы: манифест ожиданий `{rep['outputs_sha256']['expectations3_manifest']}`; "
      f"`results3.json` `{rep['outputs_sha256']['results3.json']}`; `report_3.json` `{L.sha256_file(rj)}`.")
    w("")
    w(rep["honest_note"])
    (L.EVID / "report_3.md").write_text("\n".join(o) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
