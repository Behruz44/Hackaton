"""W7, T-W7-8: отчёт report_8.json/.md из results8b.json (повторный прогон compare8b.py после приложений B и C) и results8_first_run.json."""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from collections import Counter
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
EV = L.EVID
rj = lambda n: json.loads((EV / n).read_text(encoding="utf-8"))  # noqa: E731


def grp(res):
    g = {}
    for c in res["checks"]:
        a = g.setdefault(c["group"], [0, 0])
        a[0] += c["pass"]
        a[1] += 1
    return {k: {"pass": v[0], "total": v[1]} for k, v in sorted(g.items())}


def main():
    r, first, before_c = rj("results8b.json"), rj("results8_first_run.json"), rj("results8b_before_C.json")
    man = rj("expectations8/manifest.json")
    texts, special = r["texts"], r["special"]
    by_lang = Counter((x["lang"], x["pass"]) for x in texts)
    failed = [{"check": c["check"], "group": c["group"], "detail": c.get("detail")} for c in r["checks"] if not c["pass"]]
    report = {
        "task": "T-W7-8", "command": "python3 trials/w7mvp/compare8b.py; python3 trials/w7mvp/run8.py", "integration": "42780f8 (T-UI-2, T-UI-3), merge 792233f в mvp/w7",
        "expectations": {"commit_before_code": "8a4dc84", "addenda": ["A (привязка параметров) 0e79893", "B (мои ошибки разбора после первого прогона) 400b771", "C (ещё две) d390941"], "sha256": man["files"]},
        "chain": {"checks": grp(r), "failed": failed, "empty_case": r["case_empty"],
                  "summary": "цепочка F3 bread_flour1 -> F4 той же пары с volume/margin -> F5 -> дело -> выгрузка проходит; 3 шага с теми же числами, что мой пересчёт; расхождения только по F4 (ниже)"},
        "texts": {"ru_uz_own_texts": {"pass": sum(x["pass"] for x in texts), "total": len(texts), "by_language": {f"{k[0]}:{k[1]}": v for k, v in by_lang.items()},
                                      "checked": "поля формы (товар, периоды, направление, величина, единица, точность), пересчёт на странице = мой процент, вердикт = мой"},
                  "special": {"pass": sum(x["pass"] for x in special), "total": len(special), "failed": [{"id": x["id"], "http": x["http"]} for x in special if not x["pass"]]}},
        "first_run": {"checks": grp(first), "texts": f"{sum(x['pass'] for x in first['texts'])}/{len(first['texts'])}", "special": f"{sum(x['pass'] for x in first['special'])}/{len(first['special'])}",
                      "cause": "расхождения первого прогона, кроме F4 и len-5000, — ошибки моего разбора (B, C); результаты сохранены: results8_first_run.json, results8b_before_C.json"},
        "defects": [
            {"id": "W7-D22", "severity": "Medium", "where": "F4 с введёнными числами (ядро отказывает: данные не синтетические)",
             "what": "на странице F4 и в деле нет цены товара (t0, t1, изменение розничной цены): показаны цены входа и введённые числа специалиста; специалист не видит, как изменилась цена самого товара за окно",
             "example": "w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2026-10&w.volume=1&w.volume0=1200&w.volume1=1100&w.margin=1&w.margin0=0.2&w.margin1=0.3; мои ожидания: цена товара 6282.9 -> 6403.2 (+1.9147 %)",
             "note": "числа специалиста и их изменения (объём -8,33 %, маржа 0,1; исходы down и up) показаны верно и в деле"},
            {"id": "W7-D23", "severity": "Low", "where": "страница F4 и дело", "what": "хеш результата F4, по которому дело называет шаг, на странице F4 не показан (на странице один хеш — хеш входа ядра); для F3 и F5 хеши шагов на страницах есть"},
            {"id": "W7-D24", "severity": "Info", "where": "w.c.text длиннее 500", "what": "501 знак -> 400; 5000 знаков -> 414 от самого сервера (URI слишком длинный), без эха; по букве моего ожидания (400) FAIL"}],
        "checks_detail": r["checks"],
        "not_verified": [
            "карточка «Добавить в дело» проверена как ссылка (адрес и действие); нажатие в браузере и вёрстка не проверялись",
            "в деле только 3 шага цепочки (+ отдельная проверка повторного добавления, снятия и враждебного шага); большие дела и шаги F6 в дело не проверялись",
            "тексты: 60 своих формулировок RU/UZ на 8 товаров, период октябрь к сентябрю 2026; другие периоды, диапазоны месяцев, склонения, опечатки не проверялись",
            "узбекская страница интерфейса (lang=uz) не проверялась; w.c.tl=uz проверен как язык текста",
            "журнал сервера проверен как источник шагов (шаг вне журнала отвергается), но подмена файла журнала снаружи не проверялась"],
        "inputs_sha256": {"raw_sdmx_1329": L.sha256_file(L.RAW), "git_head_at_run": subprocess.run(["git", "rev-parse", "HEAD"], cwd=L.REPO, capture_output=True, text=True).stdout.strip(),
                          "results8b.json": L.sha256_file(EV / "results8b.json")},
        "honest_note": "PASS = совпадение с моим пересчётом на перечисленных случаях. Первый прогон сохранён. Ожидания не менялись; 7 ошибок моего разбора страниц исправлены приложениями до повторных прогонов; "
                       "три FAIL остаются (F4 цена товара, F4 хеш на странице, 414 вместо 400)."}
    (EV / "report_8.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    g = report["chain"]["checks"]
    o = ["# Отчёт W7 (T-W7-8): дело F7 и ввод утверждения текстом через интерфейс", "",
         f"Интеграция: {report['integration']}. Ожидания закоммичены до кода (8a4dc84).", "", "## Итог", "",
         "- Цепочка F3 bread_flour1 -> F4 той же пары (volume 1200 -> 1100, margin 0,2 -> 0,3) -> F5 -> дело -> /case.json и /case.html: три шага в порядке F3, F4, F5; числа F3 (p, p с Холмом, CPT, асимметрия, месяцы), F4 (изменения введённых данных, исходы) и F5 (0,15485, вердикт) равны моему пересчёту; хеши шагов F3 и F5 показаны на их страницах.",
         "- Выгрузка: повторный запрос даёт те же байты, в HTML нет script/img/form/внешних адресов, ссылки только якорные, строка о неправовой квалификации сверху и снизу, sha256 входов = sha256 файлов, сырого файла нет.",
         f"- Белый список и журнал: {g['E6']['pass']} из {g['E6']['total']} (чужие параметры, шаг вне журнала, повтор, снятие шага, скрипт в номере) — отказ без эха.",
         f"- Ссылки: {g['E7']['pass']} из {g['E7']['total']} («Добавить в дело» на F3/F4/F5/F6, каталог -> обзор, F4 -> проверить утверждение с товаром и месяцами окна).",
         f"- Текст утверждения: {report['texts']['ru_uz_own_texts']['pass']} из {report['texts']['ru_uz_own_texts']['total']} своих текстов RU/UZ: поля, пересчёт и вердикт равны моим; особых случаев {report['texts']['special']['pass']} из {report['texts']['special']['total']} (враждебный текст экранирован, 501 знак -> 400).",
         "", "## Не прошло", ""]
    for d in report["defects"]:
        o.append(f"- {d['id']} ({d['severity']}): {d['what']}.")
    o += ["", "## Не проверено", ""] + [f"- {x}" for x in report["not_verified"]] + ["", report["honest_note"], ""]
    (EV / "report_8.md").write_text("\n".join(o) + "\n", encoding="utf-8")
    print(json.dumps(g, ensure_ascii=False))


if __name__ == "__main__":
    main()
