"""W7, T-W7-7: итоговый отчёт report_7.json/.md из результатов run7.py (report_7.json дополняется выводами)."""
from __future__ import annotations

import importlib.util
import json
import re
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


def main():
    rj = EV / "report_7.json"
    r = json.loads(rj.read_text(encoding="utf-8"))
    first = json.loads((EV / "report_7_first_run.json").read_text(encoding="utf-8"))
    sc, run = r["scan"], r["run"]
    ch = run["checks"]
    cnt = lambda b: {"pass": sum(x["pass"] for x in b["checks"]), "total": len(b["checks"])}  # noqa: E731
    abs_prefix = Counter((re.search(r"<(tmp|srv|home|root|Users|mnt|opt|var)>/", x["ctx"]) or [None, "binary_or_regex"])[1] for x in sc["findings"]["S5_abs_paths"])
    r["summary"] = {
        "package": r["package"],
        "scanner_counts_vs_expected_zero": sc["counts"],
        "S1_S2_S6_S7": "сырой файл (по sha256 и по имени), закрытые проекты, расхождения с MANIFEST.sha256: 0 находок",
        "S3_contact": {"count": sc["counts"]["S3_contact_values"], "files": [x["file"] for x in sc["findings"]["S3_contact_values"]], "kinds": sc["findings"]["S3_contact_values"][0]["token_kinds"],
                       "note": "значение не печатается; вхождение — 12 цифр телефона из метаданных сырого файла, собранные из двух строковых литералов; строка 28 файла, форма '+### ##' + ' ###-##-##' (цифры скрыты)"},
        "S4_private": {"count": sc["counts"]["S4_private"], "kinds": "слово в справках, тестах и коде механизма запечатывания (--private-out, *.private.json, private-каталог в правилах); файлов с именем private нет, закрытых наборов нет"},
        "S5_abs_paths": {"count": sc["counts"]["S5_abs_paths"], "by_prefix": dict(abs_prefix), "note": "/home, /root, /Users в пакете нет; /tmp и /srv — рабочие каталоги сборки в записанных командах и журналах доказательств; одна находка — регулярное выражение сканера изоляции, одна — случайные байты png"},
        "offline_start": {"network_blocked": run["offline"], "unshare_returncode": run["unshare_returncode"], "health": run["health"], "unzip_seconds": run["unzip_seconds"],
                          "run_demo_stdout_selfcheck": run["stdout_selfcheck_lines"], "stdout_has_PASS": run["stdout_has_pass"],
                          "loopback_note": "в новом сетевом пространстве loopback выключен, команды ip нет: loopback поднят ioctl-ом из python, затем bash run_demo.sh без изменений"},
        "pages": {"catalog_42": cnt(ch["catalog"]), "pairs_overview_17": ch["pairs_overview"]["pass"], "status_page": ch["status_page"]["pass"], "F3_bread_flour1": cnt(ch["f3"]), "F4_bread_flour1": cnt(ch["f4"])},
        "time_to_health_seconds": {"this_run_from_unpack_start": run["health"]["seconds_from_unpack_start"], "first_run": first["run"]["health"]["seconds_from_unpack_start"],
                                   "note": "venv создаётся из wheels без сети; значения двух прогонов близки, порога не задавалось"},
        "cleanup": r["cleanup"],
    }
    r["defects"] = [
        {"id": "W7-D18", "severity": "High", "where": "пакет, market-command/tests/test_public_export.py, строка 28",
         "what": "в пакете есть телефон должностного лица из метаданных сырого файла: собран из двух литералов ('+### ##' + ' ###-##-##'), что скрывает его от поиска одной строкой; мой сканер находит его по цифрам с разделителями",
         "why_high": "правило проекта: контакты источника в публичном пакете недопустимы; значение в отчёт не вынесено", "same_file_in_repo": "тест лежит и в репозитории (коммит W0 сборки публичной версии): проверить историю и публичные выгрузки"},
        {"id": "W7-D19", "severity": "High", "where": "пакет в целом", "what": "пакет собран из mvp-0.1.0 (самопроверка пакета: mc_mvp mvp-0.1.0; в mc_mvp/blindspot_live.py пакета нет protocol_journal): "
         "исправления F6 и F5 из mvp-0.2.0 (проверка журнала протокола, отказ для товара вне каталога) в пакете отсутствуют", "note": "проверялось по версии и по наличию кода; поведение F6/F5 в самом пакете я не прогонял"},
        {"id": "W7-D20", "severity": "Low", "where": "пакет, evidence/", "what": "51 файл с абсолютными путями сборки (/tmp 47, /srv 2): команды и журналы доказательств; личных каталогов нет"},
        {"id": "W7-D21", "severity": "Info", "where": "пакет", "what": "слово private в 16 файлах (справки, тесты, код запечатывания): закрытого содержимого нет; по букве моего правила S4 (0 находок) — FAIL, по смыслу — нет"},
    ]
    r["first_run"] = {"file": "report_7_first_run.json", "scan_counts_same": first["scan"]["counts"], "failed": ["обзор 17 пар (мой разбор: разрыв <wbr> в id)", "страница самопроверки (пишет «пройдена», не PASS)", "S7 (мой разбор префикса ./ в манифесте: 4376 ложных находок)"],
                      "cause": "все три — мои ошибки разбора, приложение A записано и закоммичено (1766b69) до повторного прогона; ожидания не менялись"}
    r["not_verified"] = [
        "поведение функций пакета F5, F6, F8 (только F1 каталог, F3 и F4 по bread_flour1 и самопроверка); другие пары и окна не проверялись",
        "Windows (run_demo.bat) и macOS: не проверялись; Python 3.12 не проверялся (был 3.13)",
        "сырой файл набора 1329 в пакете отсутствует по замыслу: статус снимка NOT_VERIFIED по README; сверка снимка с сырым файлом внутри пакета невозможна",
        "сканер проверял имена, содержимое (вместе с внутренними архивами колёс), json после разбора, utf-16/cp1251 для буквенных значений; другие кодировки и сжатие внутри картинок не проверялись",
        "git-история публичного репозитория на предмет контакта (W7-D18) не просматривалась",
        "пакет проверен один (5bae51f4db): более новых zip в каталоге out на момент прогона не было"]
    rj.write_text(json.dumps(r, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    s = r["summary"]
    o = ["# Отчёт W7 (T-W7-7): независимая проверка офлайн-пакета защиты", "",
         f"Пакет: `{s['package']['name']}`, sha256 `{s['package']['sha256']}`, {s['package']['bytes']} байт. Команда: `{r['command']}`. Ожидания закоммичены до распаковки; приложение A — до повторного прогона.", "",
         "## Итог", "",
         f"- Запуск без сети: loopback поднят, внешний connect не проходит ({run['offline']}); /health 200 через {s['time_to_health_seconds']['this_run_from_unpack_start']} с от начала распаковки (первый прогон {s['time_to_health_seconds']['first_run']} с; распаковка {run['unzip_seconds']} с).",
         f"- Самопроверка: PASS в выводе run_demo.sh; страница «Состояние» — «Самопроверка пройдена», корень заморозки совпал с моим (82738d81...).",
         f"- Каталог: {s['pages']['catalog_42']['pass']} из {s['pages']['catalog_42']['total']} проверок (42 ряда). Обзор пар: 17 из 17, id равны моему списку. F3 bread_flour1: {s['pages']['F3_bread_flour1']['pass']} из {s['pages']['F3_bread_flour1']['total']}. F4 той же пары: {s['pages']['F4_bread_flour1']['pass']} из {s['pages']['F4_bread_flour1']['total']}. Числа равны моему пересчёту из сырого файла.",
         f"- Сканер ({sc['files']} файлов): сырой файл по sha256 0, по имени 0, закрытые проекты 0, манифест 0 расхождений; контакт {sc['counts']['S3_contact_values']} (W7-D18, High); private {sc['counts']['S4_private']} (слово в коде и справках); абсолютные пути {sc['counts']['S5_abs_paths']} (в основном /tmp).",
         f"- Версия в пакете: mvp-0.1.0, исправлений F6/F5 из mvp-0.2.0 в нём нет (W7-D19, High).",
         "- Уборка: сервер остановлен, каталоги распаковки удалены, процессов нет.", "",
         "## Дефекты", ""]
    for d in r["defects"]:
        o.append(f"- {d['id']} ({d['severity']}), {d['where']}: {d['what']}.")
    o += ["", "## Не проверено", ""] + [f"- {x}" for x in r["not_verified"]] + ["", f"Ошибки моего разбора в первом прогоне: {', '.join(r['first_run']['failed'])}. Старый результат сохранён.", ""]
    (EV / "report_7.md").write_text("\n".join(o) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
