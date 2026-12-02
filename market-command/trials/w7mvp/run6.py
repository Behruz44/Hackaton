"""W7, T-W7-6, шаг 3: повторный прогон (детерминизм), приложение A, отчёт report_6.json / report_6.md, сканер утечек контактов."""
from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMMAND = "python3 trials/w7mvp/run6.py"


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
C = _sib("compare6")
X = C.X
EV = L.EVID


def sh(cmd):
    return subprocess.run(cmd, cwd=L.REPO, capture_output=True, text=True)


def cnt(items, key="pass"):
    return {"pass": sum(bool(x[key]) for x in items), "total": len(items)}


def main() -> int:
    sys.path.insert(0, str(L.REPO))
    first_bytes = C.RESULTS6.read_bytes()
    C.main()                                   # второй полный прогон: результат должен совпасть байт в байт
    deterministic = C.RESULTS6.read_bytes() == first_bytes
    first_run_hash = L.sha256_file(EV / "results6_first_run.json")
    res = json.loads(C.RESULTS6.read_text(encoding="utf-8"))
    b = json.loads((EV / "results6b.json").read_text(encoding="utf-8"))
    f6, f5 = res["f6"], res["f5"]
    forged = f6["forged"]
    # post-hoc наблюдение (не ожидание): примечания разбора для текстов A3
    tp = importlib.import_module("mc_mvp.claims_text")
    ex = json.loads((X.EXP6 / "f5.json").read_text(encoding="utf-8"))
    notes = {}
    for t in ex["texts"]:
        if t["id"] in ("T-ru-own-18", "T-ru-own-19", "T-ru-own-21", "T-ru-own-22", "T-ru-own-23", "T-ru-own-24", "T-uz-own-47", "T-uz-own-49"):
            p = tp.parse(t["text"], t["lang"])
            notes[t["id"]] = {"name": t["name"], "product": p["fields"].get("product"), "ready_for_check": p["ready_for_check"], "notes": p["confidence_notes"]}
    failed_f6 = [{"id": x["id"], "failed": [k for k, v in x["checks"].items() if not v], "status": x["got"]["status"] if x["got"] else None,
                  "reason": (x["got"] or {}).get("refusal_reason")} for x in forged if not x["pass"]]
    failed_f5 = [{"id": x["id"], "failed": [k for k, v in x["checks"].items() if not v], "got": x["got"]} for x in f5["texts"] if not x["pass"]]
    by_group = {}
    for x in forged:
        g = by_group.setdefault(x["group"], {"pass": 0, "total": 0})
        g["pass"] += x["pass"]
        g["total"] += 1
    main_forged = [x for x in forged if x["main"]]
    defects = [
        {"id": "W7-D14", "severity": "Medium", "where": "claims_text.parse (F5, текст -> форма)",
         "what": "название товара не из каталога, содержащее слово каталога, молча заменяется товаром каталога, ready_for_check = True",
         "examples": notes, "why_not_critical": "parse — подсказка; check по форме с товаром вне каталога отказывает (проверено); но «Яйца (20 штук)» -> «Яйца (10 штук)» (другая фасовка) идёт без примечания о подмене",
         "detail": "UZ: «nonushta» (завтрак) разобрано как хлеб — префиксное совпадение non*"},
        {"id": "W7-D15", "severity": "Low", "where": "mc_blindspot.protocol (замороженное ядро) через blindspot_live.check",
         "what": "frame.synthetic = \"yes\" (строка, не логическое значение) принято: журнал verified, вердикт supported_within_limits",
         "example": "c01-S, frame.synthetic = \"yes\": status supported_within_limits, три предпосылки verified; PROTOCOL.md показывает только true/false",
         "note": "это замороженное ядро; строка «false» была бы истинной в Python и могла бы пометить журнал как синтетический"},
        {"id": "W7-D16", "severity": "Low", "where": "claims_live.check",
         "what": "название товара из 5000 знаков целиком возвращается в refusal_reason (длина причины 5099)", "example": "B-hostile-57"},
        {"id": "W7-D17", "severity": "Low", "where": "blindspot_live.check, словарь значений формы",
         "what": "поля sample_reused и threshold_changed_after_results принимают только true/false, а frame_committed_before_seed и sample_matches_draw — yes/no/unknown; «yes» даёт отказ «ожидается true или false»",
         "example": "MX-c01-S-reused (72 случая в первом прогоне)", "note": "отказ без вердикта и с понятной причиной; расхождение словаря — неудобство формы"},
        {"id": "W7-N1", "severity": "Info", "where": "blindspot_live.check",
         "what": "неструктурный protocol_journal (нет ключа, не словарь, log строкой) -> status refused с причиной, не insufficient_evidence; вердикта нет",
         "examples": [f["id"] for f in failed_f6 if f["status"] == "refused" and f["id"].startswith("F-")], "by_letter": "по моему ожиданию status = insufficient_evidence: FAIL по букве, по смыслу «не проверен и без вердикта»"},
    ]
    report = {
        "task": "T-W7-6", "command": COMMAND, "version_under_test": "mvp-0.2.0 (integration, merge 3d7cf0c)",
        "independence": {"journal_generator": "trials/w7mvp/expect6.py: журналы по mc_blindspot/PROTOCOL.md (HMAC-SHA256 жребий, цепочка entry_hash), не demo_journal автора",
                         "my_verifier": "expect6.my_verify: правила трёх предпосылок по таблице PROTOCOL.md; на всех подделках совпал с продуктом по набору нарушенных правил там, где я ожидал точный набор",
                         "verdict_recompute": "точная гипергеометрия (Fraction): m* = floor(tau*T1/(1-tau)); supported при P(K<=k | M=m*+1) <= alpha/family; refuted при P(K>=k | M=m*) <= alpha/family",
                         "mc_modules_loaded_by_expect6": json.loads((X.EXP6 / "manifest.json").read_text(encoding="utf-8"))["mc_modules_loaded"],
                         "expectations_commit": "f47e389 (до вызова); приложение A: 84c31a2 (до повторного прогона); результаты первого прогона: results6_first_run.json"},
        "F6": {
            "honest": {**cnt(f6["honest"]), "outcomes": dict(Counter(x["expect_status"] for x in f6["honest"])),
                       "checks": "status = мой вердикт; journal_verified; три предпосылки verified; m* равен; p-значения опоры и опровержения равны моим (отн. 1e-9)"},
            "forged": {**cnt(forged), "by_group": by_group, "main_items_of_director": cnt(main_forged), "failed": failed_f6,
                       "after_addendum_A": {"declared_reused_threshold": cnt(b["A1_declared"])},
                       "definite_verdicts_on_forged": sum(1 for x in forged if x["got"] and x["got"]["status"] in C.DEFINITE),
                       "definite_verdicts_note": "единственная подделка с определённым вердиктом — frame.synthetic = \"yes\" (формат: тип флага), см. W7-D15"},
            "matrix_without_journal": {**cnt(f6["matrix"]), "after_addendum_A": cnt(b["A1_matrix"]),
                                       "supported_or_refuted": sum(1 for x in f6["matrix"] if x["got"] and x["got"]["status"] in C.DEFINITE) + sum(1 for x in b["A1_matrix"] if x["got"]["status"] in C.DEFINITE),
                                       "cases": len(f6["matrix"]), "note": "432 формы без журнала; 72 из них (reused, thr) в первом прогоне получили отказ из-за моего формата полей, повтор с true: 72 из 72"},
        },
        "F5": {
            "catalog_42": {**cnt(f5["catalog_forms"]), "strict_status_checked": sum(x["strict_pass"] for x in f5["catalog_forms"]),
                           "note": "ни один из 42 товаров каталога не получил отказа по полю product; все 42 дали status checked"},
            "outside_catalog_forms": {**cnt(f5["bad_forms"]), "by_group": dict(Counter(x["group"] for x in f5["bad_forms"])),
                                      "after_addendum_A2": b["A2"], "refusal_with_reason": "все refused по полю product, причина «нет в каталоге» либо «выберите товар»",
                                      "similar_hint_contains_origin": {"of": sum(1 for x in f5["bad_forms"] if "similar_contains_origin" in x["soft"]),
                                                                        "yes": sum(1 for x in f5["bad_forms"] if x["soft"].get("similar_contains_origin"))}},
            "texts_parse": {**cnt(f5["texts"]), "failed": failed_f5, "wrong_expectation_of_mine": ["T-ru-hostile-58", "T-ru-hostile-60"],
                            "recognized_catalog_products": {"recognized": sum(1 for x in f5["texts"] if x["soft"].get("recognized")), "of": sum(1 for x in f5["texts"] if "recognized" in x["soft"])},
                            "own_products_filled_and_checked_refused": sum(1 for x in f5["texts"] if x["checks"].get("filled_form_refused")),
                            "post_hoc_notes_for_A3": notes},
        },
        "determinism": {"second_full_run_equals_first_bytes": deterministic},
        "defects": defects,
        "not_verified": [
            "замороженное ядро (mc_blindspot.protocol.verify) не вызывалось напрямую: сравнение шло с моим верификатором по PROTOCOL.md и с гипергеометрией; «тот же вердикт, что ядро» — по моему пересчёту p-значений, не по прямому вызову ядра",
            "журналы только синтетические, список 60..20000 записей, зерно 32 байта; граница 16 байт, зерно >32 байт, MAX_COUNT продукта и пределы времени/памяти на больших списках не проверялись",
            "подделки, при которых автор журнала переписывает всю цепочку и сам подставляет зерно (пересборка журнала автором), протокол не обнаруживает (написано в самом ограничении вердикта): не проверялись как класс",
            "роль стороны определяется строкой actor: варианты «supplier_a» против «Supplier_A» (регистр), пробелы, одинаковые стороны под разными именами не проверялись",
            "данные real: только один случай (определённого вердикта нет); план выборки реальных данных (plan) не проверялся",
            "страница интерфейса с полем протокола не проверялась (только функция); узбекский текст вердикта и вёрстка не проверялись",
            "F5: пары товар/регион и периоды из нескольких месяцев не проверялись; вердикт check для товаров каталога на правильность не сверялся (это T-W7-1/5): проверялось только отсутствие отказа по каталогу",
            "claims_text.parse: распознавание узбекских названий проверено на 20 словах, русских — на 42 названиях каталога; склонения и опечатки не проверялись"],
        "inputs_sha256": {"raw_sdmx_1329": L.sha256_file(L.RAW), "git_head_at_run": sh(["git", "rev-parse", "HEAD"]).stdout.strip()},
        "outputs_sha256": {"expectations6": json.loads((X.EXP6 / "manifest.json").read_text(encoding="utf-8"))["files"],
                           "expectations6_manifest": L.sha256_file(X.EXP6 / "manifest.json"), "addendum_A": L.sha256_file(X.EXP6 / "addendum_A.json"),
                           "results6.json": L.sha256_file(C.RESULTS6), "results6_first_run.json": first_run_hash, "results6b.json": L.sha256_file(EV / "results6b.json")},
        "honest_note": "PASS = совпадение с моим пересчётом на перечисленных случаях, не отсутствие ошибок. Первый прогон: F6 forged 77 из 86, matrix 360 из 432, F5 texts 124 из 134, bad_forms 413 из 414; "
                       "расхождения: 76 случаев — моя ошибка формата булевых полей (A1, повтор 76 из 76), 1 — моя обрезка причины (A2, повтор прошёл), 2 текста — моё неверное ожидание (строка «Рис» с невидимым знаком); "
                       "4 случая F6 (структура журнала) — статус refused вместо insufficient_evidence (FAIL по букве, без вердикта); 1 — тип флага synthetic (W7-D15); 8 текстов — находка W7-D14. Старые результаты сохранены; ожидания задним числом не менялись.",
    }
    rj = EV / "report_6.json"
    rj.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    write_md(report, rj)
    Cm = _sib("compare")
    toks = Cm.contact_tokens(json.loads(L.RAW.read_text(encoding="utf-8")))
    leaks = 0
    for p in list(EV.rglob("*")) + list(HERE.glob("*")):
        if p.is_file() and p.suffix in (".json", ".md", ".py"):
            h = Cm.scan_text(p.read_text(encoding="utf-8", errors="replace"), toks)
            leaks += h["email"] + h["token"]
    print("детерминизм:", deterministic, "| находок контактов в выходных файлах:", leaks)
    return 0 if leaks == 0 and deterministic else 2


def write_md(r, rj):
    o = []
    w = o.append
    F6, F5 = r["F6"], r["F5"]
    w("# Отчёт W7 (T-W7-6): F6 с журналом протокола и F5 с товарами вне каталога")
    w("")
    w(f"Проверяемая версия: {r['version_under_test']}. Команда: `{r['command']}`. Ожидания закоммичены до вызова (f47e389), приложение A до повторного прогона (84c31a2).")
    w("")
    w("## Итог")
    w("")
    h = F6["honest"]
    w(f"- F6, честные журналы (мой генератор по PROTOCOL.md, {h['total']} случаев, исходы {h['outcomes']}): совпало {h['pass']} из {h['total']} — вердикт, статус трёх предпосылок, m* и p-значения равны моему пересчёту.")
    fg = F6["forged"]
    w(f"- F6, подделки и расхождения формы: {fg['pass']} из {fg['total']} (пункты Директора: {fg['main_items_of_director']['pass']} из {fg['main_items_of_director']['total']}); после приложения A ещё {fg['after_addendum_A']['declared_reused_threshold']['pass']} из {fg['after_addendum_A']['declared_reused_threshold']['total']}. "
      f"Определённый вердикт на подделке: {fg['definite_verdicts_on_forged']} (одна — флаг synthetic строкой, W7-D15).")
    m = F6["matrix_without_journal"]
    w(f"- F6, формы без журнала: {m['pass']} из {m['total']} в первом прогоне, {m['after_addendum_A']['pass']} из {m['after_addendum_A']['total']} при повторе моих 72; supported/refuted: {m['supported_or_refuted']}.")
    c = F5["catalog_42"]
    w(f"- F5, товары каталога: отказа по полю product нет ни у одного ({c['pass']} из {c['total']}); status checked у {c['strict_status_checked']}.")
    b = F5["outside_catalog_forms"]
    w(f"- F5, товары вне каталога из формы (свои RU/UZ, враждебные, варианты написания каталожных, не строки): {b['pass']} из {b['total']}; повтор пропущенного случая (A2): {b['after_addendum_A2']['pass']}.")
    t = F5["texts_parse"]
    w(f"- F5, через claims_text.parse: {t['pass']} из {t['total']}; провалы: 2 — мои неверные ожидания, 8 — находка W7-D14.")
    w(f"- Детерминизм: второй полный прогон совпал байт в байт: {r['determinism']['second_full_run_equals_first_bytes']}.")
    w("")
    w("## Подделки по группам")
    w("")
    w("| Группа | Прошло | Всего |")
    w("| --- | --- | --- |")
    for g, v in sorted(fg["by_group"].items()):
        w(f"| {g} | {v['pass']} | {v['total']} |")
    w("")
    w("Провалы по моему ожиданию (оба результата и объяснение):")
    for f in fg["failed"]:
        w(f"- {f['id']}: не прошло {f['failed']}; status продукта {f['status']}; причина: {f['reason']}")
    w("")
    w("## Дефекты")
    w("")
    for d in r["defects"]:
        w(f"- {d['id']} ({d['severity']}), {d['where']}: {d['what']}.")
    w("")
    w("Критичных и серьёзных (Critical/High) нет.")
    w("")
    w("## Не проверено")
    w("")
    for x in r["not_verified"]:
        w(f"- {x}")
    w("")
    w("## Честная оговорка")
    w("")
    w(r["honest_note"])
    w("")
    w(f"sha256 сырого файла: `{r['inputs_sha256']['raw_sdmx_1329']}`; HEAD при прогоне: `{r['inputs_sha256']['git_head_at_run']}`.")
    rj.with_suffix(".md").write_text("\n".join(o) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
