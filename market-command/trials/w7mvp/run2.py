"""W7, T-W7-2: одна команда, которая воспроизводит проверку F3, каталога 17 пар и справок F8 (без страниц источников).

    python3 trials/w7mvp/run2.py

Порядок: expect2.py (ожидания и sha256 до вызовов) -> compare2.py (вызов функций, сверка) -> отчёт
evidence/w7/mvp/report_2.json и report_2.md. Сверка утверждений справок со страницами источников выполнена инструментом
WebFetch во время проверки; результат записан в evidence/w7/mvp/f8_verification.json и сюда подтягивается как есть
(повторить его командой нельзя: страницы читает инструмент, не скрипт).
Нужен сырой файл data/raw/siat_1329_20261125/sdmx_data_1329.json (локально, вне git). Время около 10 секунд.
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
COMMAND = "python3 trials/w7mvp/run2.py"


def sh(args):
    return subprocess.run(args, cwd=L.REPO, capture_output=True, text=True, check=False)


def main() -> int:
    for step in ("expect2.py", "compare2.py"):
        r = subprocess.run([sys.executable, str(HERE / step)], cwd=L.REPO, capture_output=True, text=True)
        print(r.stdout.rstrip())
        if r.returncode:
            print(r.stderr[-1500:])
            return r.returncode
    res = json.loads((L.EVID / "results2.json").read_text(encoding="utf-8"))
    ver = json.loads((L.EVID / "f8_verification.json").read_text(encoding="utf-8"))
    exp = json.loads((L.EVID / "expectations2/manifest.json").read_text(encoding="utf-8"))
    f3e = json.loads((L.EVID / "expectations2/f3.json").read_text(encoding="utf-8"))
    p17 = json.loads((L.EVID / "expectations2/pairs17.json").read_text(encoding="utf-8"))
    f8e = json.loads((L.EVID / "expectations2/f8.json").read_text(encoding="utf-8"))
    B = res["blocks"]

    # ---- числа F3 для отчёта
    runs = f3e["runs"]
    insuff = lambda r: bool(r["stats"]["reasons"])  # noqa: E731
    full = [r for r in runs if r["start"] == "2021-01" and r["end"] == "2026-10"]
    dec_full = [r for r in full if r["kind"] == "declared"]
    econ_full = [r for r in full if r["kind"] == "econ"]
    f3_numbers = {"прогонов": len(runs), "окон": len({(r['start'], r['end']) for r in runs}),
                  "объявленные пары на полном окне: достаточно данных": sum(not insuff(r) for r in dec_full), "из": len(dec_full),
                  "пары экономиста на полном окне: достаточно данных": sum(not insuff(r) for r in econ_full), "из ": len(econ_full),
                  "причины нехватки у пар экономиста": {r["pair_id"]: r["stats"]["reasons"] for r in econ_full if insuff(r)},
                  "семья 7 / 8": [sum(r["family_size"] == 7 for r in runs), sum(r["family_size"] == 8 for r in runs)]}

    # ---- F8: списки расхождений
    claims = {c["id"]: c for c in ver["claims"]}
    not_supported = [c for c in ver["claims"] if c["claim_verdict"] == "NOT_SUPPORTED_BY_LISTED_SOURCES"]
    unverified = [c for c in ver["claims"] if c["claim_verdict"] == "UNVERIFIED"]
    notfound_pairs = [p for p in ver["pairs"] if p["verdict"] == "NOT_FOUND"]
    specific = ["C001", "C015", "C020", "C067", "C106", "C097", "C099", "C101", "C080", "C038", "C071", "C046", "C012"]
    specific_rows = [{"claim": i, "text_ru": claims[i]["text_ru"][:260], "verdicts": [(p["source"], p["verdict"], p["note"]) for p in ver["pairs"] if p["claim"] == i]}
                     for i in specific if i in claims]

    defects = []
    if not_supported:
        defects.append({
            "id": "W7-D6", "severity": "Medium", "function": "F8 справки (econ.note, notes.json)",
            "title": "Утверждения с пометкой «по источнику» (kind = fact), которых нет ни на одной из указанных страниц",
            "count": f"{len(not_supported)} из {ver['n_claims']} утверждений; ещё {len(unverified)} сверить не удалось (страница S09 не отдала текст)",
            "examples": [{"claim": c["id"], "sources": c["sources"], "text_ru": c["text_ru"][:220], "where": c["where"][:3]} for c in not_supported],
            "explanation": "в справке рядом с утверждением стоит метка «по источнику» и номера страниц; по страницам (в пересказе WebFetch) этого утверждения нет. "
                           "Большая часть — рекомендации «какие данные запросить» (таможенные помесячные ряды импорта, договорные цены), записанные как факты "
                           "с источником-страницей, которая о таких данных не говорит, и выводы составителя из долей (раздробленность рынка). Нужно либо сменить kind на "
                           "reasoning, либо дать страницу, где это сказано."})
    partial = [c for c in ver["claims"] if c["claim_verdict"] == "PARTIALLY_SUPPORTED"]
    defects.append({
        "id": "W7-D7", "severity": "Low", "function": "F8 справки",
        "title": "Детали утверждений по источнику расходятся со страницей (дата, число, формулировка)",
        "count": f"{len(partial)} утверждений подтверждены только частично; 17 — подтверждены не всеми указанными источниками",
        "examples": specific_rows,
        "explanation": "примеры: 89% в 2010 г. — доля продаж, а не предложения (S23); «с 2003 г.» — страница называет этап 2003–2007 (S11); «ежегодно ввозится 3 млн цыплят» — слова «ежегодно» нет (S41); "
                       "«кукуруза — основной источник энергии» — страница: «major feed grain» (S20); шрот «для КРС на откорме» — страница: растущий скот (S18); "
                       "квартальный индекс S26 «без разбивки по продуктам» — на странице три группы продукции (WebFetch назвал это противоречием, я оценил как частичное: по отдельным товарам разбивки нет). "
                       "Полный список — evidence/w7/mvp/f8_verification.json."})
    if f3_numbers["пары экономиста на полном окне: достаточно данных"] < f3_numbers["из "]:
        defects.append({
            "id": "W7-D8", "severity": "Low", "function": "F3 + каталог 17 пар",
            "title": "Половина пар экономиста не даёт теста на полном окне (мало месяцев падения цены входа), а F3 считает их в семье из 8, не из 17",
            "count": f"{f3_numbers['из '] - f3_numbers['пары экономиста на полном окне: достаточно данных']} из {f3_numbers['из ']} пар; причины: {f3_numbers['причины нехватки у пар экономиста']}",
            "explanation": "отказ с причиной корректен (мой подсчёт и продукт совпали). Но в pairs.json сказано, что при совместном прогоне семья вырастает до 17 и порог строже; "
                           "run() возвращает p с поправкой по семье из 8 и совместного прогона 17 не предлагает: специалист, перебирающий пары по одной, множественность 17 не получит "
                           "(предупреждение о переборе в limits есть)."})
    defects.append({
        "id": "W7-D9", "severity": "Low", "function": "F8 справки",
        "title": "В каждой полной справке (7 пар, RU и UZ) цитируется определение «монопольно высокой цены» из закона",
        "count": "14 вхождений в 14 справках (7 пар x 2 языка); утверждений о нарушении или сговоре нет",
        "explanation": "это пересказ ст. 11 закона (S32, подтверждено), а не вывод по паре; но у читателя рядом с парой возникает связь «цена — монопольная». "
                       "Стоит добавить рядом оговорку, что пара этого не показывает (она есть в общей оговорке справки)."})

    def stat(key):
        b = B[key]
        return {"verdict": b["verdict"], "checks_pass": sum(c["pass"] for c in b["checks"]), "checks_total": len(b["checks"]), "checks": b["checks"],
                "mismatches_total": len(b["mismatches"])}
    f8_local = stat("F8_local")
    f8_pages = {"verdict": f"{ver['counts_claims'].get('CONFIRMED', 0)} из {ver['n_claims']} утверждений подтверждены всеми источниками; расхождения — списком",
                "counts_source_claim_pairs": ver["counts_pairs"], "counts_claims": ver["counts_claims"], "n_sources": ver["n_sources"],
                "partial_reads": ver["partial_reads"], "method": ver["method"]}
    code_files = sorted((L.REPO / "mc_mvp").glob("*.py")) + [L.REPO / "mc_mvp/econ/notes.json", L.REPO / "mc_mvp/econ/sources.json", L.REPO / "mc_mvp/econ/pairs.json"]
    inputs = {"raw_sdmx_1329": L.sha256_file(L.RAW),
              **{str(p.relative_to(L.REPO)): L.sha256_file(p) for p in (L.REPO / "handoffs/w9/signals_1329.json", L.REPO / "handoffs/w1/screen_input_1329.json",
                                                                    L.REPO / "mc_screen/declared.json", L.REPO / "mc_model/real_pairs.json")},
              "mc_mvp_code_and_econ_data": {str(p.relative_to(L.REPO)): L.sha256_file(p) for p in code_files},
              "git_head_at_run": sh(["git", "rev-parse", "HEAD"]).stdout.strip(),
              "git_last_commit_touching_mc_mvp": sh(["git", "log", "-1", "--format=%H", "--", "mc_mvp"]).stdout.strip()}
    outputs = {"expectations2": exp["files"], "expectations2_manifest": L.sha256_file(L.EVID / "expectations2/manifest.json"),
               "results2.json": L.sha256_file(L.EVID / "results2.json"), "f8_verification.json": L.sha256_file(L.EVID / "f8_verification.json")}
    report = {
        "task": "T-W7-2", "command": COMMAND, "independence": {
            "recompute_code": ["trials/w7mvp/w7lib.py", "trials/w7mvp/expect2.py"], "mc_modules_loaded_by_expect2": exp["mc_modules_loaded"],
            "rule": "пересчёт не импортирует mc_mvp и mc_*; проверяемые функции импортируются в compare2.py в момент вызова; ожидания и sha256 записаны до вызовов (коммит 63b610d)"},
        "inputs_sha256": inputs, "outputs_sha256": outputs,
        "functions": {
            "F3": {"verdict": B["F3"]["verdict"], "numbers": stat("F3"), "summary": f3_numbers},
            "pairs17": {"verdict": B["pairs17"]["verdict"], "numbers": stat("pairs17")},
            "F8_internal": {"verdict": f8_local["verdict"], "numbers": f8_local},
            "F8_vs_sources": f8_pages},
        "f8_claims_not_supported": [{"id": c["id"], "sources": c["sources"], "text_ru": c["text_ru"], "verdicts": c["verdicts"]} for c in not_supported],
        "f8_claims_unverified": [{"id": c["id"], "sources": c["sources"], "text_ru": c["text_ru"]} for c in unverified],
        "f8_not_found_pairs": [{"source": p["source"], "claim": p["claim"], "note": p["note"]} for p in notfound_pairs],
        "defects": defects,
        "corrections_before_first_call": ["expect2.py: целые цены записываются в моём входе без «.0» (как в передаче W1), иначе хеш входа не совпадал с записанным W9; "
                                          "исправлено до первого вызова проверяемых функций, ожидания перезаписаны (коммит 63b610d содержит версию до правки)"],
        "not_verified": [
            "F3: статистику ядра (бутстрап, CPT, p) не пересчитывал — по заданию; проверены вход ядра, семья, нехватка данных, арифметика Холма на выданных p (округление выдачи 1e-10), регрессия 7 пар на 1 окне",
            "F3: калибровка (доли ложных сигналов, мощность) и запуск через сервер; режим tidy_path; время холодного запуска",
            "F3: регрессия по записанным выходам W9 возможна только для полного окна 2021-01..2026-10 и 7 объявленных пар; для 10 пар экономиста записанного выхода нет",
            "F8: страницы читал не я, а WebFetch (пересказ небольшой моделью): каждое «подтверждено» — подтверждение пересказом, не цитатой; S09 не отдал текст; S11, S20, S21, S32, S39 прочитаны частично или кусками",
            "F8: утверждения kind = reasoning, project, gap без источников (23 + 3 + 1) не сверялись; узбекские тексты справок и точность перевода с русского не проверялись",
            "F8: 41 страница открыта 29.11.2026 — страницы могут измениться; даты публикации и названия источников в реестре не сверялись",
            "каталог: английские идентификаторы и узбекские названия рядов (см. T-W7-1)"],
        "honest_note": "Результат — число проверенных случаев и граница. PASS означает совпадение с моим пересчётом на перечисленных случаях, а не отсутствие ошибок. "
                       "Справка экономиста — рассуждение составителя с источниками, не вывод о поведении продавцов."}
    rj = L.EVID / "report_2.json"
    rj.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    write_md(report, rj, ver)
    C = _sib("compare")
    toks = C.contact_tokens(json.loads(L.RAW.read_text(encoding="utf-8")))
    leaks = 0
    for p in list(L.EVID.rglob("*")) + list(HERE.glob("*")):
        if p.is_file() and p.suffix in (".json", ".md", ".py"):
            h = C.scan_text(p.read_text(encoding="utf-8", errors="replace"), toks)
            leaks += h["email"] + h["token"]
    print("контроль выходных файлов на контакты из метаданных: находок", leaks)
    return 0 if leaks == 0 else 2


def write_md(rep, rj, ver):
    F = rep["functions"]
    o = []
    w = o.append
    w("# Отчёт W7 (T-W7-2): F3, каталог 17 пар, справки F8")
    w("")
    w(f"Команда: `{rep['command']}` (около 10 с; нужен локальный сырой файл). Ожидания записаны и закоммичены до вызовов (63b610d); `compare2.py` сверяет их sha256 по манифесту. "
      "Пересчёт (`w7lib.py`, `expect2.py`) не импортирует `mc_mvp` и `mc_*`.")
    w("")
    w("## Итог")
    w("")
    w("| Часть | Итог | Проверено |")
    w("|---|---|---|")
    s = F["F3"]["summary"]
    w(f"| F3 скрининг | {F['F3']['verdict']} | {s['прогонов']} прогонов ({s['окон']} окон; семья 7: {s['семья 7 / 8'][0]}, семья 8: {s['семья 7 / 8'][1]}); 7 пар против записанного W9; 11 отказов |")
    w(f"| Каталог 17 пар | {F['pairs17']['verdict']} | 17 пар: оба ряда, единицы, пометка источника, отклонённые не попали |")
    w(f"| F8 справки, внутренние проверки | {F['F8_internal']['verdict']} | 17 пар x 2 языка = 34 вызова, 41 источник реестра, слова о нарушении |")
    c = ver["counts_claims"]
    w(f"| F8 справки против страниц | расхождения есть: см. дефекты | {ver['n_claims']} утверждений, {ver['n_sources']} источников, {ver['n_pairs_source_claim']} пар «утверждение-источник»: "
      f"подтверждены всеми {c.get('CONFIRMED', 0)}, хотя бы одним {c.get('CONFIRMED_BY_AT_LEAST_ONE_SOURCE', 0)}, частично {c.get('PARTIALLY_SUPPORTED', 0)}, "
      f"нет на страницах {c.get('NOT_SUPPORTED_BY_LISTED_SOURCES', 0)}, не удалось сверить {c.get('UNVERIFIED', 0)} |")
    w("")
    for key, title in (("F3", "F3. Скрининг"), ("pairs17", "Каталог 17 пар"), ("F8_internal", "F8. Внутренние проверки")):
        w(f"### {title}")
        w("")
        w("| Проверка | Итог | n |")
        w("|---|---|---|")
        for ch in F[key]["numbers"]["checks"]:
            w(f"| {ch['check']} | {'PASS' if ch['pass'] else 'FAIL'} | {ch['n']} |")
        w("")
    s = F["F3"]["summary"]
    w("Состав данных для F3: на полном окне у объявленных пар достаточно данных у "
      f"{s['объявленные пары на полном окне: достаточно данных']} из {s['из']} (как в записи W9: остальные — отказ с причиной); у пар экономиста — у "
      f"{s['пары экономиста на полном окне: достаточно данных']} из {s['из ']}. Причины нехватки у пар экономиста: `{json.dumps(s['причины нехватки у пар экономиста'], ensure_ascii=False)}`.")
    w("")
    w("Что именно сверено в F3: sha256 входа, который функция передала ядру (`provenance.params.core_input_sha256`), с sha256 моего входа, построенного из сырого файла "
      "(окно, семья из 7 или 8 пар в объявленном порядке, 0 -> null, целые числа без «.0»). На полном окне он совпал с `input_sha256` записанного W9 и с каноническим sha256 "
      "`handoffs/w1/screen_input_1329.json`; `content_hash` выхода ядра равен записанному W9. Арифметика Холма проверена на p, выданных функцией (округление выдачи 1e-10, допуск 1,5e-9).")
    w("")
    w("## F8: сверка со страницами источников")
    w("")
    w(f"Метод: {ver['method']}")
    w("")
    w("Неполные проверки: " + "; ".join(f"{k}: {v}" for k, v in ver["partial_reads"].items()) + ".")
    w("")
    w("### Утверждения «по источнику», которых нет ни на одной из указанных страниц")
    w("")
    for c in rep["f8_claims_not_supported"]:
        w(f"- {c['id']} ({', '.join(c['sources'])}): {c['text_ru'][:300]}")
    w("")
    w("### Не удалось сверить (страница не отдала текст)")
    w("")
    for c in rep["f8_claims_unverified"]:
        w(f"- {c['id']} ({', '.join(c['sources'])}): {c['text_ru'][:300]}")
    w("")
    w("### Пары «источник-утверждение», где утверждения на странице нет")
    w("")
    for p in rep["f8_not_found_pairs"]:
        w(f"- {p['source']} / {p['claim']}: {p['note']}")
    w("")
    w("Полная таблица (162 пары, примечание к каждой) — `evidence/w7/mvp/f8_verification.json`.")
    w("")
    w("## Дефекты")
    w("")
    for d in rep["defects"]:
        w(f"### {d['id']} ({d['severity']}): {d['title']}")
        w("")
        w(f"Функция: {d['function']}. {d.get('count', '')}")
        for ex in d.get("examples", [])[:14]:
            w(f"- пример: `{json.dumps(ex, ensure_ascii=False)[:420]}`")
        w(f"Объяснение: {d['explanation']}")
        w("")
    w("## Поправка до первого вызова")
    w("")
    for x in rep["corrections_before_first_call"]:
        w(f"- {x}")
    w("")
    w("## Что не проверено")
    w("")
    for x in rep["not_verified"]:
        w(f"- {x}")
    w("")
    w("## sha256")
    w("")
    w(f"Вход: сырой файл `{rep['inputs_sha256']['raw_sdmx_1329']}`; последний коммит, менявший `mc_mvp`: `{rep['inputs_sha256']['git_last_commit_touching_mc_mvp']}`.")
    w(f"Выходы: манифест ожиданий `{rep['outputs_sha256']['expectations2_manifest']}`; `results2.json` `{rep['outputs_sha256']['results2.json']}`; "
      f"`f8_verification.json` `{rep['outputs_sha256']['f8_verification.json']}`; `report_2.json` `{L.sha256_file(rj)}`.")
    w("")
    w(rep["honest_note"])
    (L.EVID / "report_2.md").write_text("\n".join(o) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
