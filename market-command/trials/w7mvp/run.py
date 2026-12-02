"""W7: одна команда, которая воспроизводит всю независимую проверку функций MVP.

    python3 trials/w7mvp/run.py

Порядок: (1) expect.py в отдельном процессе пишет ожидания и их sha256 — до первого вызова проверяемого кода;
(2) compare.py сверяет sha256 ожиданий, вызывает mc_mvp и сверяет результаты; (3) формируются
evidence/w7/mvp/report_1.json и report_1.md. Сырой файл data/raw/siat_1329_20261125/sdmx_data_1329.json лежит
локально (вне git) и нужен для запуска. Время выполнения около 30 секунд.
Код проверяемых функций не меняется; изменённые копии сырого файла создаются во временном каталоге и удаляются.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
import importlib.util


def _sib(name):
    """Соседний модуль W7 по пути файла (без import-инструкции: каталог trials/w7mvp не пакет)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

L = _sib("w7lib")

COMMAND = "python3 trials/w7mvp/run.py"


def sh(args):
    return subprocess.run(args, cwd=L.REPO, capture_output=True, text=True, check=False)


def fnd(res, key, pred):
    return [m for m in res["blocks"][key]["mismatches"] if pred(m)]


def sha_list(paths):
    return {str(Path(p).relative_to(L.REPO)): L.sha256_file(p) for p in paths}


def main() -> int:
    for step in ("expect.py", "compare.py"):
        r = subprocess.run([sys.executable, str(HERE / step)], cwd=L.REPO, capture_output=True, text=True)
        print(r.stdout.rstrip())
        if r.returncode:
            print(r.stderr[-1500:])
            return r.returncode
    res = json.loads((L.EVID / "results.json").read_text(encoding="utf-8"))
    man = json.loads((L.EXP_DIR / "manifest.json").read_text(encoding="utf-8"))
    B = res["blocks"]

    # ---------- дефекты: появляются только если соответствующее несовпадение есть в результатах ----------
    defects = []
    t04 = fnd(res, "F5_text", lambda m: m.get("category") == "wrong_value")
    if t04:
        defects.append({
            "id": "W7-D1", "severity": "High", "function": "F5 текст (claims_text.parse)",
            "title": "Оборот «не менее чем на N%» разобран как «не более» (точность at_most вместо at_least)",
            "example_input": t04[0]["text"], "expected": {"qualifier": "at_least"},
            "got": {"qualifier": t04[0]["got_fields"].get("qualifier"), "фрагмент в spans": "«менее чем на » без «не»"},
            "impact": t04[0].get("impact"),
            "explanation": "в правилах at_most стоит шаблон «менее\\s+чем» и проверяется раньше at_least «не\\s+менее»; для «не менее чем на» "
                           "срабатывает первый и отсекает «не». Варианты «не менее на», «не менее», «не меньше чем на», «как минимум на», "
                           "«более чем на» разобраны верно; ошибка только на самом частом обороте, который стоит и в подписи поля формы. "
                           "Смягчение: форма показывает фрагмент-источник, специалист подтверждает поля сам; но прямой путь parse -> check "
                           "даёт противоположный вердикт при неверной точности.",
            "variants_checked_by_W7": {"не менее чем на": "at_most (неверно)", "не менее, чем на": "поле пусто (форма подставит «около»)",
                                       "не менее на": "at_least", "не менее": "at_least", "не меньше чем на": "at_least",
                                       "как минимум на": "at_least", "более чем на": "at_least", "менее чем на": "at_most",
                                       "не более чем на": "at_most"}})
    bnd = fnd(res, "F5", lambda m: m.get("group") == "boundary")
    if bnd:
        defects.append({
            "id": "W7-D2", "severity": "Low", "function": "F5 (claims_live.check, ядро mc_proof)",
            "title": "Равенство ровно на границе допуска даёт «опровергнуто» (сравнение в плавающей арифметике)",
            "example_input": bnd[0]["claim"], "expected": bnd[0]["expected"], "got": bnd[0]["got"],
            "count": f"{len(bnd)} из 15 граничных случаев",
            "explanation": "x = 341.1, величина 341, допуск 0.1: в точной десятичной арифметике |x-v| = 0.1 <= 0.1 (поддержано), в плавающей "
                           "|x-v| = 0.10000000000001563 > 0.1. Правило FC-5 в замороженном ядре (mc_proof/axes.py: satisfies) сравнивает "
                           "числами с плавающей точкой без поправки; mc_mvp передаёт значения как есть. Проявляется только когда расхождение "
                           "равно допуску точно (для сумм с одним знаком после запятой и явным допуском 0.1). Исправление — отдельная версия ядра.",
            "all_boundary_mismatches": [{"id": m["id"], "claim": m["claim"], "expected": m["expected"], "got": m["got"]} for m in bnd]})
    uz = fnd(res, "F1", lambda m: m.get("field") == "name_uz")
    if uz:
        defects.append({
            "id": "W7-D3", "severity": "Low", "function": "F1 catalog.list_series",
            "title": "name_uz у части рядов не совпадает с официальным узбекским названием в сыром файле",
            "count": f"{len(uz)} из 42", "examples": [{"ряд": m["series"], "каталог": m["got"], "сырой файл": m["expected"]} for m in uz[:14]],
            "explanation": "в файле Статкомитета у каждой позиции есть узбекское название (поле Klassifikator); каталог подставляет собственный "
                           "перевод (помечен «не вычитано носителем языка»). Числа это не затрагивает; у официальной статистики названия "
                           "лучше брать из источника или показывать оба."})
    t09 = fnd(res, "F5_text", lambda m: m.get("category") == "partial_no_wrong" and m.get("id") == "T09")
    if t09:
        defects.append({
            "id": "W7-D4", "severity": "Low", "function": "F5 текст (claims_text.parse)",
            "title": "«по сравнению с маем 2026 года» (творительный падеж «маем») — период B не разобран, а в пояснении названо «в «мае» не указан год»",
            "example_input": t09[0]["text"], "expected": {"period_b": "2026-05"}, "got": {"period_b": None, "unparsed": t09[0]["got_unparsed"]},
            "explanation": "поле остаётся пустым (неверного значения нет), но пояснение вводит в заблуждение: год в тексте указан."})
    ex = fnd(res, "refresh", lambda m: m.get("scenario") == "extra" and "refusal_reason" in m)
    if ex:
        defects.append({
            "id": "W7-D5", "severity": "Low", "function": "F1-refresh refresh.prepare",
            "title": "Новый ряд с названием вида «Товар (кг)» отклоняется: нужно править код (UNIT_OF_NAME_HINT)",
            "example_input": "синтетический новый ряд «Тестовый товар W7 (кг)» в копии выгрузки", "expected": "снимок с new_series = 1 или отказ с причиной",
            "got": "отказ с причиной (исключения нет): " + ex[0]["refusal_reason"][:160],
            "explanation": "отказ честный и не роняет подготовку; но «обновление без правки кода» не работает для новых скобок в названии. "
                           "Такой же ряд без скобок (сценарий extra2) принят: new_series = 1, счётчики совпали."})
    notes = []
    t05 = fnd(res, "F5_text", lambda m: m.get("category") == "extra_filled")
    if t05:
        notes.append({"id": "W7-N1", "kind": "ошибка ожидания W7, не дефект продукта",
                      "text": f"в {len(t05)} текстах «не изменилась» (RU T05, UZ U04) разбор ставит magnitude = 0 и оставляет неразобранной только единицу; "
                              "я ожидал, что неразобранными останутся и величина, и единица. Правило «не изменилась = величина 0» названо в "
                              "docstring mc_mvp/claims_text.py, который я прочитал до написания ожиданий, но неверно учёл. Файл ожиданий не менялся "
                              "(хеш зафиксирован до прогона), поэтому эти 2 текста остаются в счёте несовпадений; в таблице продукта они верны."})
    notes.append({"id": "W7-N2", "kind": "поправка сканера W7",
                  "text": "в первом прогоне сканер приватности считал личными данными и название организации-составителя («Official statistics "
                          "preparer»): слова из него встречаются в тексте лицензии снимка и дали 50 ложных находок. Сканер исправлен (личные данные: "
                          "ФИО должностного лица, телефон, почта); у продукта дефекта не было, его очищенная копия содержала только объявленные "
                          "поля. Ожидания (хеши) исправление не затронуло."})
    notes.append({"id": "W7-N3", "kind": "порядок работы",
                  "text": "после первого прогона в expectations/refresh.json добавлен сценарий extra2 (новый ряд без скобок), остальные 4 файла "
                          "ожиданий и три прежних сценария не менялись (сравнено побайтно со снимком до правки). Манифест ожиданий пересчитан; "
                          "ожидания, записанные до первого прогона, закоммичены в 3adef69."})

    # ---------- сводка по функциям ----------
    def stat(key):
        b = B[key]
        return {"verdict": b["verdict"], "checks_pass": sum(c["pass"] for c in b["checks"]), "checks_total": len(b["checks"]),
                "checks": b["checks"], "mismatches_total": len(b["mismatches"])}
    f1 = stat("F1")
    f1_num_ok = all(c["pass"] for c in B["F1"]["checks"] if not c["check"].startswith("name_uz"))
    f1["verdict_numbers"] = "PASS" if f1_num_ok else "FAIL"
    f1["verdict_uz_names"] = "PASS" if all(c["pass"] for c in B["F1"]["checks"] if c["check"].startswith("name_uz")) else "FAIL"
    f5 = stat("F5")
    f5["verdict_main"] = "PASS" if all(c["pass"] for c in B["F5"]["checks"] if not c["check"].startswith("граничные")) else "FAIL"
    f5["verdict_boundary"] = "PASS" if all(c["pass"] for c in B["F5"]["checks"] if c["check"].startswith("граничные")) else "FAIL"
    tx = stat("F5_text")
    f6, rf = stat("F6"), stat("refresh")

    code_files = sorted((L.REPO / "mc_mvp").glob("*.py"))
    head = sh(["git", "rev-parse", "HEAD"]).stdout.strip()
    last_mvp = sh(["git", "log", "-1", "--format=%H", "--", "mc_mvp"]).stdout.strip()
    inputs = {"raw_sdmx_1329": L.sha256_file(L.RAW),
              **sha_list([L.REPO / "data/tidy/siat_1329_20261125.csv", L.REPO / "handoffs/w1/siat_1329_observations.json",
                          L.REPO / "mc_model/real_pairs.json", L.REPO / "mc_proof/axes.md"]),
              "mc_mvp_code": sha_list(code_files), "git_head_at_run": head, "git_last_commit_touching_mc_mvp": last_mvp}
    outputs = {"expectations": {k: v for k, v in man["files"].items()}, "expectations_manifest": L.sha256_file(L.EXP_DIR / "manifest.json"),
               "results.json": L.sha256_file(L.EVID / "results.json")}

    report = {
        "task": "T-W7-1", "title": "Независимая проверка влитых функций MVP пересчётом от сырого файла", "command": COMMAND,
        "independence": {"recompute_code": ["trials/w7mvp/w7lib.py", "trials/w7mvp/expect.py"],
                         "rule": "пересчёт не импортирует mc_mvp и mc_*; проверяемые публичные функции импортируются в compare.py в момент вызова",
                         "mc_modules_loaded_by_expect": man["mc_modules_loaded"],
                         "expectations_written_before_calls": "ожидания и sha256 записаны и закоммичены (3adef69) до первого вызова функций"},
        "inputs_sha256": inputs, "outputs_sha256": outputs,
        "functions": {
            "F1": {"verdict": f1["verdict_numbers"] if f1["verdict_uz_names"] == "PASS" else "PASS по числам; FAIL по узбекским названиям (Low)",
                   "numbers": f1, "scope": "список рядов, единицы, периоды, число точек, пропуски, все 2797 значений снимка и передачи W1, пары"},
            "F5": {"verdict": f5["verdict_main"] if f5["verdict_boundary"] == "PASS" else
                   f"{f5['verdict_main']} по основным случаям; граничные случаи: FAIL ({len(bnd)} из 15), Low",
                   "numbers": f5},
            "F5_text": {"verdict": tx["verdict"] + " (несовпадений {} из {}: неверных значений {}, пропусков без неверного значения {}, "
                                   "лишних полей относительно моего ожидания {})".format(
                len(B["F5_text"]["mismatches"]) - len([m for m in B["F5_text"]["mismatches"] if m.get("stage")]), 20,
                len(t04), len(fnd(res, "F5_text", lambda m: m.get("category") == "partial_no_wrong")), len(t05)),
                        "numbers": tx},
            "F6": {"verdict": f6["verdict"], "numbers": f6},
            "F1_refresh": {"verdict": rf["verdict"], "numbers": rf}},
        "defects": defects, "notes": notes,
        "not_verified": [
            "UZ-тексты интерфейса, подсказки и русские формулировки вердиктов: не читались носителем, не проверялись",
            "английские идентификаторы рядов (id) и их соответствие названиям: проверена только уникальность",
            "содержание provenance (хеши входов в результатах функций): проверено только наличие и повторяемость content_hash, не пересчёт",
            "F5: периоды длиннее одного месяца (в ядре правило CM-5 даёт non_identifiable — проверено на 3 случаях), регионы кроме страны, "
            "причинные и правовые формулировки (CI-3, текст формируется из формы)",
            "F5-текст: выборка 20 моих текстов (12 RU, 8 UZ) — это не оценка точности разбора на настоящих текстах и не доля ошибок",
            "F6: предпосылки протокола принимаются из заявления формы (журнала нет): проверено, что любое «нет/не знаю» и нарушение лишает "
            "определённого вердикта; не проверено, что заявление правдиво; данные real продуктом отклоняются (проверено одним случаем)",
            "F6: поле required_n внутри ответа check и unflagged_share_upper не сравнивались; модель — простая случайная выборка без возвращения",
            "обновление данных: настоящий новый файл с siat.stat.uz не получен (сети нет), проверены три синтетические правки копии; "
            "причины пересмотров отчёт не называет и не проверялся",
            "функции F2, F3, F4, F7, F8, F9 и сервер: не входили в задачу",
            "независимая выгрузка сырого файла владельцем для сверки sha256 источника ещё не сделана (по манифесту снимка)"],
        "honest_note": "Результат — число проверенных случаев и граница. «PASS» означает совпадение с моим пересчётом на перечисленных случаях, "
                       "а не отсутствие ошибок."}
    if any(m.get("privacy_hits") for m in B["refresh"]["mismatches"]):
        report["privacy"] = "в снимке найдены следы контактов"
    rj = L.EVID / "report_1.json"
    rj.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    write_md(report, res, rj)
    # контроль: в моих выходных файлах нет контактов из метаданных
    C = _sib("compare")
    doc = json.loads(L.RAW.read_text(encoding="utf-8"))
    toks = C.contact_tokens(doc)
    leaks = 0
    for p in list((L.EVID).rglob("*")) + list(HERE.glob("*")):
        if p.is_file() and p.suffix in (".json", ".md", ".py"):
            h = C.scan_text(p.read_text(encoding="utf-8", errors="replace"), toks)
            leaks += h["email"] + h["token"]
    print("контроль выходных файлов W7 на контакты из метаданных: находок", leaks)
    return 0 if leaks == 0 else 2


def write_md(rep, res, rj):
    F = rep["functions"]
    L_ = []
    w = L_.append
    w("# Отчёт W7 (T-W7-1): независимая проверка функций MVP")
    w("")
    w(f"Команда воспроизведения: `{rep['command']}` (около 30 с, сырой файл должен лежать локально).")
    w("Пересчёт написан отдельно (`trials/w7mvp/w7lib.py`, `expect.py`), не импортирует `mc_mvp` и `mc_*`. Ожидания записаны и закоммичены "
      "до первого вызова проверяемых функций (коммит 3adef69); перед сверкой `compare.py` проверяет их sha256 по манифесту.")
    w("")
    w("## Итог по функциям")
    w("")
    w("| Функция | Итог | Проверено (случаев) |")
    w("|---|---|---|")
    def n_of(key, start):
        return next(c["n"] for c in F[key]["numbers"]["checks"] if c["check"].startswith(start))
    rows = [("F1 каталог", F["F1"], f"{F['F1']['numbers']['checks_total']} проверок; {n_of('F1', 'число рядов')} ряда, "
                                    f"{n_of('F1', 'значения CSV')} значений снимка и передачи W1 (все), пар {n_of('F1', 'pairs(): входы')}"),
            ("F5 проверка утверждения", F["F5"], f"{n_of('F5', 'основные') + n_of('F5', 'граничные')} случаев: {n_of('F5', 'основные')} основных, "
                                                 f"{n_of('F5', 'граничные')} граничных"),
            ("F5 текст RU/UZ -> check", F["F5_text"], f"{n_of('F5_text', 'разбор: все')} текстов (12 RU, 8 UZ); сквозных проверок {n_of('F5_text', 'сквозной')}"),
            ("F6 BLINDSPOT", F["F6"], f"required_n: {n_of('F6', 'required_n')} расчётов; check: {n_of('F6', 'check: статус')} + "
                                      f"{n_of('F6', 'check: при нарушенных')} + {n_of('F6', 'check: ошибка формы')} заявлений; "
                                      f"{n_of('F6', 'число конфигураций')} конфигураций"),
            ("Обновление данных", F["F1_refresh"], f"{F['F1_refresh']['numbers']['checks_total']} проверок: 3 сценария правок + новый ряд, 3 отказа")]
    for n, f, c in rows:
        w(f"| {n} | {f['verdict']} | {c} |")
    w("")
    for key, title in (("F1", "F1. Каталог"), ("F5", "F5. Проверка утверждения"), ("F5_text", "F5. Текст -> форма -> проверка"),
                       ("F6", "F6. Заявление о детекторе"), ("F1_refresh", "Обновление данных")):
        f = F[key]["numbers"]
        w(f"### {title}")
        w("")
        w("| Проверка | Итог | n |")
        w("|---|---|---|")
        for c in f["checks"]:
            w(f"| {c['check']} | {'PASS' if c['pass'] else 'FAIL'} | {c['n']} |")
        w("")
        extra = [c for c in f["checks"] if c.get("detail") and not c["pass"]]
        for c in extra[:3]:
            w(f"Подробности «{c['check'][:60]}»: `{json.dumps(c['detail'], ensure_ascii=False)[:700]}`")
            w("")
    w("## Дефекты")
    w("")
    if not rep["defects"]:
        w("Не найдено на проверенных случаях.")
    for d in rep["defects"]:
        w(f"### {d['id']} ({d['severity']}): {d['title']}")
        w("")
        w(f"Функция: {d['function']}.")
        for k in ("count",):
            if d.get(k):
                w(f"Сколько: {d[k]}.")
        if d.get("example_input"):
            w(f"Пример входа: `{json.dumps(d['example_input'], ensure_ascii=False)}`")
        if d.get("expected") is not None:
            w(f"Ожидалось: `{json.dumps(d['expected'], ensure_ascii=False)}`; получено: `{json.dumps(d.get('got'), ensure_ascii=False)}`")
        if d.get("impact"):
            w(f"Влияние на вердикт при прямом пути parse -> check: `{json.dumps(d['impact'], ensure_ascii=False)}`")
        if d.get("examples"):
            w("Примеры (каталог / сырой файл): " + "; ".join(f"{e['ряд']}: {e['каталог']} / {e['сырой файл']}" for e in d["examples"][:6]) + " и др.")
        w(f"Объяснение: {d['explanation']}")
        w("")
    w("## Замечания о ходе проверки")
    w("")
    for n in rep["notes"]:
        w(f"- {n['id']} ({n['kind']}): {n['text']}")
    w("")
    w("## Что не проверено")
    w("")
    for x in rep["not_verified"]:
        w(f"- {x}")
    w("")
    w("## sha256")
    w("")
    w(f"Входы: сырой файл `{rep['inputs_sha256']['raw_sdmx_1329']}`; код mc_mvp — по файлам в `report_1.json`; последний коммит, менявший `mc_mvp`: "
      f"`{rep['inputs_sha256']['git_last_commit_touching_mc_mvp']}`.")
    w(f"Выходы: ожидания — манифест `{rep['outputs_sha256']['expectations_manifest']}`; результаты прогона `results.json` "
      f"`{rep['outputs_sha256']['results.json']}`; `report_1.json` `{L.sha256_file(rj)}`.")
    w("")
    w("Результат — число проверенных случаев и граница. PASS означает совпадение с моим пересчётом на перечисленных случаях, а не отсутствие ошибок.")
    (L.EVID / "report_1.md").write_text("\n".join(L_) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
