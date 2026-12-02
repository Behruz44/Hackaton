"""W7, T-W7-4: одна команда: expect4.py -> compare4.py -> evidence/w7/mvp/report_4.json и report_4.md.

    python3 trials/w7mvp/run4.py

Нужен локальный сырой файл. Около 20 секунд. Функции вызываются по-настоящему (F3, F4, F5, F6, F8), затем case_file.build;
HTML разбирается моим разбором (html.parser), числа и хеши сверяются с результатами функций и с сырым файлом.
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
COMMAND = "python3 trials/w7mvp/run4.py"


def sh(args):
    return subprocess.run(args, cwd=L.REPO, capture_output=True, text=True, check=False)


def main() -> int:
    for step in ("expect4.py", "compare4.py"):
        r = subprocess.run([sys.executable, str(HERE / step)], cwd=L.REPO, capture_output=True, text=True)
        print(r.stdout.rstrip())
        if r.returncode:
            print(r.stderr[-1500:])
            return r.returncode
    res = json.loads((L.EVID / "results4.json").read_text(encoding="utf-8"))
    exp = json.loads((L.EVID / "expectations4/f7.json").read_text(encoding="utf-8"))
    man = json.loads((L.EVID / "expectations4/manifest.json").read_text(encoding="utf-8"))
    b = res["block"]
    rec = b["recorded"]
    d10 = rec["d10"]
    d10_merged = bool(d10["has_numbers"])
    defects = []
    if any(m["check"] == "R11_refusals" for m in b["mismatches"]):
        defects.append({
            "id": "W7-D12", "severity": "Low", "function": "F7 case_file.build",
            "title": "Шаг с функцией неподходящего типа (список, словарь) даёт исключение TypeError, а не отказ",
            "example": {"call": "build([{'fn': ['econ.note'], 'request': {}, 'result': {}}])", "product": "TypeError: unhashable type: 'list'",
                        "expected": "html = '', bundle.status = refused, refusal_reason, step_index = 0 (как для неизвестной строки: unknown_fn, fn_none дают отказ)"},
            "explanation": "в docstring: ошибка пользователя — не исключение. Проверка `fn not in FUNCTIONS` падает на непеределываемых типах. Строка и None обрабатываются верно. Практический вред мал: сессию собирает приложение из имён функций; но это нарушение объявленного контракта."})
    if any(m["check"] == "R7_disk_sha" for m in b["mismatches"]):
        defects.append({
            "id": "W7-D13", "severity": "Low", "function": "F4 investigate.run (провенанс при отказе) и F7 (показ)",
            "title": "В отказах F4 вход «наблюдения» записан с путём, но без sha256; в деле строка входа с пустым хешем",
            "example": {"call": "investigate.run('no_such_pair', '2021-10', '2022-10', [])", "provenance.inputs.observations": "{path: handoffs/w1/siat_1329_observations.json, sha256: None}",
                        "disk_sha256": "75c4561eeee9d11392eb63fb91ebc7b2a094f79c50eeece9dcc9fdd6d1ba7937", "where_in_case": "сессии C_refusals (шаг 2) и D_hostile (шаг 3)"},
            "explanation": "файл при таком отказе не читался, поэтому хеша нет (код: «obs_meta or {path, sha256: None}»). Моё правило R7 требует хеш; запись «не читалось» в деле не отличается от пустой ячейки. Предложение: писать в дело «не читался» либо сам хеш файла."})
    report = {
        "task": "T-W7-4", "command": COMMAND,
        "independence": {"recompute_code": ["trials/w7mvp/w7lib.py", "trials/w7mvp/expect4.py"], "mc_modules_loaded_by_expect4": man["mc_modules_loaded"],
                         "rule": "мой разбор HTML и мои хеши; mc_mvp вызываются только как функции (compare4.py, момент вызова); ожидания и sha256 закоммичены до вызовов (c428c8b)"},
        "tested_code": res["product"], "rules": exp["rules"],
        "design": {"sessions": len(exp["sessions"]), "function_calls": sum(len(s["calls"]) for s in exp["sessions"]), "bad_sessions": len(exp["bad_sessions"]),
                   "hostile_strings": len(exp["hostile"]), "sessions_detail": rec["sessions"]},
        "functions": {"F7": {"verdict": b["verdict"], "checks_pass": sum(c["pass"] for c in b["checks"]), "checks_total": len(b["checks"]), "checks": b["checks"], "mismatches": b["mismatches"]}},
        "hash_kinds_by_function": rec["hash_kinds"],
        "d10_recheck": {"t_inv_1_merged": d10_merged, "observed": d10,
                        "verdict": "T-INV-1 ещё не влит: при not_expressible поле entered содержит только названия данных, чисел нет; перепроверка после слияния" if not d10_merged
                        else "числа введённых данных возвращаются при отказе"},
        "defects": defects,
        "inputs_sha256": {"raw_sdmx_1329": L.sha256_file(L.RAW), "git_head_at_run": sh(["git", "rev-parse", "HEAD"]).stdout.strip()},
        "outputs_sha256": {"expectations4": man["files"], "expectations4_manifest": L.sha256_file(L.EVID / "expectations4/manifest.json"), "results4.json": L.sha256_file(L.EVID / "results4.json")},
        "not_verified": [
            "сам HTML не открывался в браузере и не печатался: вёрстка, печать, читаемость не оценивались; разбор — по дереву тегов (html.parser)",
            "корректность самих результатов функций шагов (F3 статистика, F5 разбор, F6 расчёт) здесь не пересчитывалась: она проверена в T-W7-1..3; в деле проверено, что числа и хеши не искажены",
            "сквозное сравнение с сырым файлом сделано только для изменений цены в шагах F4 (R13); числа F3, F5, F6 сверены с результатом функции, не с сырым файлом",
            "страница рабочего места /view/case (если есть) и выгрузка дела из интерфейса не проверялись; проверена функция build",
            "размер: сессия 100 шагов собирается; сессия из реальных результатов на 100 шагов не строилась; ограничение 20 МБ проверено одной строкой в 25 МБ",
            "экранирование проверено на 14 враждебных строках в 5 местах (запрос, ключ запроса, статус, ограничения, поля результата); не проверялись кодировки вне UTF-8 и очень длинные строки",
            "W7-D10: T-INV-1 не влит, перепроверка отложена"],
        "honest_note": "Результат — число проверенных случаев и граница. PASS означает совпадение с моим пересчётом на перечисленных случаях, а не отсутствие ошибок. "
                       "Один из моих разборов (подвал дела) в первом прогоне был написан неверно: брал не тот абзац; исправлен в compare4.py до разбора результатов, правило R4 не менялось. "
                       "Вторая поправка: строка «a\\x00b» не попадала в сессии (мой пропуск), и управляющий символ в JSON записывается как \\u0000: принята эта запись."}
    rj = L.EVID / "report_4.json"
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
    F = rep["functions"]["F7"]
    o = []
    w = o.append
    w("# Отчёт W7 (T-W7-4): дело специалиста (F7) и сквозной сценарий")
    w("")
    w(f"Команда: `{rep['command']}` (около 20 с). Ожидания (14 правил) записаны и закоммичены до вызовов (c428c8b); `compare4.py` сверяет их sha256 по манифесту. "
      "Мой разбор HTML и мои хеши; `mc_mvp` вызывается только как набор функций.")
    w("")
    t = rep["tested_code"]
    w(f"Проверяемый код: git HEAD `{t['git_head']}`, mc_mvp {t['mc_mvp_version']}, `case_file.py` sha256 `{t['case_file_sha256']}`.")
    w("")
    w("## Итог")
    w("")
    d = rep["design"]
    w(f"F7 `case_file.build`: **{F['verdict']}**, {F['checks_pass']} из {F['checks_total']} проверок. Сессий из настоящих вызовов: {d['sessions']} ({d['function_calls']} вызовов F3, F4, F5, F6, F8), плохих сессий: {d['bad_sessions']}, враждебных строк: {d['hostile_strings']}.")
    w("")
    w("| Сессия | Шагов | Функции | Статусы результатов |")
    w("|---|---|---|---|")
    for sid, s in d["sessions_detail"].items():
        w(f"| {sid} | {s['steps']} | {', '.join(s['functions'])} | {', '.join(str(x)[:24] for x in s['result_statuses'])} |")
    w("")
    w("### Правила (записаны до вызова)")
    w("")
    for k, v in rep["rules"].items():
        w(f"- {k}: {v}")
    w("")
    w("### Проверки")
    w("")
    w("| Проверка | Итог | n |")
    w("|---|---|---|")
    for ch in F["checks"]:
        w(f"| {ch['check']} | {'PASS' if ch['pass'] else 'FAIL'} | {ch['n']} |")
    w("")
    w("### Несовпадения")
    w("")
    if not F["mismatches"]:
        w("нет")
    for m in F["mismatches"]:
        w(f"- `{json.dumps(m, ensure_ascii=False)[:600]}`")
    w("")
    w("### Откуда хеш шага")
    w("")
    for fn, kinds in rep["hash_kinds_by_function"].items():
        w(f"- {fn}: {json.dumps(kinds, ensure_ascii=False)}")
    w("")
    w("Только F4 (вердикт) и F5 check (вердикт) возвращают собственный content_hash; у F3, F6, F8 и разбора F5 хеш шага — sha256 всего результата. Совпадение с функцией проверено в обоих случаях.")
    w("")
    w("## Перепроверка W7-D10")
    w("")
    w(rep["d10_recheck"]["verdict"] + f". Наблюдалось: `{json.dumps(rep['d10_recheck']['observed'], ensure_ascii=False)[:500]}`")
    w("")
    w("## Дефекты")
    w("")
    w("Critical, High, Medium: не найдено.")
    w("")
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
    w(f"Вход: сырой файл `{rep['inputs_sha256']['raw_sdmx_1329']}`. Выходы: манифест ожиданий `{rep['outputs_sha256']['expectations4_manifest']}`; "
      f"`results4.json` `{rep['outputs_sha256']['results4.json']}`; `report_4.json` `{L.sha256_file(rj)}`.")
    w("")
    w(rep["honest_note"])
    (L.EVID / "report_4.md").write_text("\n".join(o) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
