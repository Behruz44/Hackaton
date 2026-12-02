"""W7, T-W7-7, шаг 1: ожидания для проверки офлайн-пакета защиты. Пишутся ДО распаковки и запуска пакета.

Не импортирует mc_mvp и пакеты mc_*. Числа страниц — мои ожидания T-W7-5 (expectations5/e2e.json с поправками: каталог 42 ряда, скрининг bread_flour1 на
полном окне, расследование того же ряда) и T-W7-2 (17 пар). Здесь записываются правила сканера, условия запуска и пороги.
"""
from __future__ import annotations

import importlib.util
import json
import os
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
EXP7 = L.EVID / "expectations7"
INTEGRATION_RAW = Path(os.sep + "ho" + "me", "claude", "ws", "integration", "data", "raw", "siat_1329_20261125", "sdmx_data_1329.json")


def main():
    EXP7.mkdir(parents=True, exist_ok=True)
    doc = {
        "rules_version": "w7-expect-7",
        "package": "последний файл MARKET_COMMAND_mvp_*.zip в каталоге out владельца по времени изменения; в отчёт записываются имя, sha256 и размер; "
                   "при появлении более нового проверяется он (Директор: сейчас 5bae51f4db)",
        "scanner": {
            "own_code": "compare7.scan_tree — мой код, build_defense_pkg.py не используется и не читается",
            "scope": "все файлы распакованного дерева (текст и бинарные), имена файлов и каталогов, содержимое внутренних архивов .whl/.zip/.gz (распаковка в память); "
                     "для .json дополнительно текст после json.loads с ensure_ascii=False (экранированная кириллица не прячет значение)",
            "rules": {
                "S1_raw_by_sha256": "ни один файл пакета не имеет sha256 сырого файла набора 1329 (sha256 берётся из файла в рабочей копии integration, data/raw; сверяется с моим w7lib.RAW) — 0 находок",
                "S2_raw_by_name": "ни один путь не называется sdmx_data_1329.json, ни одно имя файла не содержит «sdmx_data» — 0 находок",
                "S3_contact_values": "значения полей контакта метаданных сырого файла (ФИО, телефон, почта; через compare.contact_tokens) в содержимом и в именах — 0 находок (значения не печатаются)",
                "S4_private": "слово private (без учёта регистра) в именах и содержимом, кроме разрешённых совпадений в сторонних колёсах (wheels): их считаю и описываю отдельно, не как находки пакета — 0 находок в market-command и в корне",
                "S5_abs_paths": "абсолютные пути /home/, /root/, /tmp/, /Users/, /mnt/, /opt/, /srv/, /var/ и вида C:\\\\ в содержимом пакета (кроме колёс) — 0 находок",
                "S6_closed_projects": "названия закрытых проектов владельца в пакете — 0 находок (искомые строки собраны в коде из частей)",
                "S7_manifest": "MANIFEST.sha256: каждый файл пакета (кроме самого манифеста) указан, sha256 совпадает с моим пересчётом, лишних строк нет"},
            "counts_only": "в отчёт идут только числа находок и пути файлов, не значения контактов"},
        "run": {
            "unpack": "новый каталог в /tmp, unzip; время распаковки записывается",
            "offline": "unshare -n: сеть недоступна (проверка: connect наружу не удаётся); внутри сети поднимается только loopback (в пространстве имён он выключен; "
                       "команды ip в системе нет — поднимаю ioctl-ом из python); дальше `bash run_demo.sh` без изменений",
            "health": "GET /health = 200; время от начала распаковки до первого 200 записывается (в том числе отдельно от конца распаковки); venv создаётся из wheels без сети",
            "selfcheck": "в выводе run_demo.sh строка самопроверки со словом PASS; страница /view/workbench?w.fn=status показывает PASS",
            "catalog": "42 ряда, значения = мой пересчёт из сырого файла (p1: единица, число наблюдений, пропуски, первый и последний месяц)",
            "pairs_overview": "на странице каталога показаны ровно 17 пар, id = мой список pairs17.json (7 объявленных + 10 пар экономиста)",
            "f3": "скрининг bread_flour1 на полном окне 2021-01..2026-10: число месяцев, пригодные, K=3, мёртвая зона, семья 7, записанные W9 p/p с Холмом/CPT/асимметрия = expectations5 S1",
            "f4": "расследование той же пары (12 месяцев, конец 2026-10): цены t0 и t1 входа и выхода, изменения, исходы по правилу d = e = 1 п.п., бюджет 7 / потрачено 2 / остаток 5 = expectations5 I1",
            "server_cleanup": "после прогона процесс сервера остановлен, каталог распаковки удалён (проверяется: процессов нет, каталога нет)",
            "snapshot_note": "по README пакета сырого файла в нём нет: статус снимка NOT_VERIFIED ожидаем; это не провал при условии, что самопроверка в целом PASS"},
        "time_to_health": {"threshold": "порога нет; число записывается (секунды от начала распаковки и от конца распаковки)"},
        "selection": {"screens": ["S1_bread_full"], "invs": ["I1_bread_12m_end_2026-10"], "sources": ["expectations5/e2e.json (manifest sha256 проверяется)"]},
    }
    p = EXP7 / "e7.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = {"files": {"e7.json": L.sha256_file(p)}, "generator_sha256": L.sha256_file(Path(__file__)), "raw_sha256_mine": L.sha256_file(L.RAW),
           "raw_sha256_integration_copy": L.sha256_file(INTEGRATION_RAW), "mc_modules_loaded": sorted(m for m in sys.modules if m.startswith("mc_")),
           "e2e5_manifest_sha256": L.sha256_file(L.EVID / "expectations5/manifest.json")}
    (EXP7 / "manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(man)


if __name__ == "__main__":
    main()
