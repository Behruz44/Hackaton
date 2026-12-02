"""Проверка самих тестов mc_data: каждая подложенная в код ошибка должна ронять хотя бы один тест.

    python -m mc_data.tests.mutation_check [--out <отчёт.json>]

Работает на временной копии пакетов mc_contracts и mc_data; файлы репозитория не изменяются.
Каждая мутация — одна текстовая замена в одном модуле. Если исходный фрагмент в модуле не найден ровно
один раз, мутация устарела и запуск завершается ошибкой: молча пропущенных мутаций нет.
Код возврата 0 — все мутации обнаружены тестами, 1 — есть необнаруженные.

Это не pytest-тест (имя файла не начинается с test_): запуск занимает десятки секунд и в сборку не входит.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

# (что сломано, модуль, исходный фрагмент, замена)
MUTATIONS = [
    ("сверка снимка с манифестом отключена", "snapshot.py",
     "    problems = verify(manifest, directory)\n    if problems:", "    problems = []\n    if problems:"),
    ("существующий манифест перезаписывается", "snapshot.py",
     '        if read_bytes(out, "D_MANIFEST") != data:', "        if False:"),
    ("время получения берётся не из параметра", "snapshot.py",
     '        "retrieved_at": retrieved_at,', '        "retrieved_at": "2026-01-01T00:00:00Z",'),
    ("символическая ссылка в снимке допускается", "snapshot.py",
     "            if p.is_symlink():\n                problems.append", "            if False:\n                problems.append"),
    ("путь манифеста может выходить из каталога снимка", "snapshot.py",
     "for path in paths if (why := relative_path_problem(path))]", "for path in paths if (why := None)]"),
    ("дата без времени превращается в начало суток", "convert.py",
     "    return min(day + END_OF_DAY, retrieved_at)", "    return day + 'T00:00:00Z'"),
    ("верхняя граница не ограничена временем получения", "convert.py",
     "    return min(day + END_OF_DAY, retrieved_at)", "    return day + END_OF_DAY"),
    ("published_at молча заменяется на retrieved_at", "convert.py",
     '            problems.append("у строки нет даты публикации: основание published_at неприменимо")',
     "            available = retrieved_at"),
    ("declared_lag принимается без объявленного лага", "convert.py",
     '    if rule == "declared_lag" and lag_days is None:', "    if False:"),
    ("лаг не сверяется с датой публикации строки", "convert.py",
     "        elif published is not None and published[:10] > due:", "        elif False:"),
    ("доступность раньше конца периода не проверяется", "convert.py",
     "    if available is not None and available[:10] < row.period_end:", "    if False:"),
    ("флаг --synthetic игнорируется", "convert.py",
     '        "synthetic": synthetic,\n    }', '        "synthetic": False,\n    }'),
    ("помеченный синтетикой снимок конвертируется без флага", "convert.py",
     '    if ctx.manifest["synthetic"] and not synthetic:', "    if False:"),
    ("синтетика записывается в handoffs", "convert.py",
     '    if synthetic and "handoffs" in out.resolve().parts:', "    if False:"),
    ("последняя строка теряется", "convert.py",
     "    for row in rows:\n        fields, why", "    for row in rows[:-1]:\n        fields, why"),
    ("raw_ref.sha256 берётся не от исходного файла", "convert.py",
     '"raw_ref": {"sha256": ctx.hashes[row.source_file],', '"raw_ref": {"sha256": ctx.manifest_sha256,'),
    ("строка со ссылкой вне манифеста принимается", "convert.py",
     "    missing = sorted({r.source_file for r in rows} - set(ctx.hashes))", "    missing = []"),
    ("дубли не останавливают конвертер", "tidy.py",
     "    dup = duplicate_keys(rows)\n    if dup:", "    dup = duplicate_keys(rows)\n    if False:"),
    ("число читается нестрого", "tidy.py",
     "    if not VALUE_RE.match(text):", "    if False:"),
    ("изменённое значение не считается изменением", "diff.py",
     '(("value", prev.decimal != cur.decimal), ("unit", prev.unit != cur.unit))',
     '(("value", False), ("unit", prev.unit != cur.unit))'),
    ("ревизия не ссылается на замещаемую запись", "diff.py",
     '"current": {**_side(cur, 1), "supersedes": observation_id(cur.key, 0)},',
     '"current": {**_side(cur, 1), "supersedes": None},'),
    ("ревизия получает основание published_at", "diff.py",
     'p2.name, rule="retrieved_at",', 'p2.name, rule="published_at",'),
    ("порядок снимков не проверяется", "diff.py",
     "        if not first_retrieved < ctx.retrieved_at:", "        if False:"),
    ("синтетический и несинтетический снимки соединяются в ревизии", "diff.py",
     '        if first_manifest["synthetic"] != ctx.manifest["synthetic"]:', "        if False:"),
    ("замещаемое наблюдение не включается в передачу ревизий", "diff.py",
     'for rec in (base[revision["supersedes"]], revision)]', "for rec in (revision,)]"),
    ("передача первого снимка не сверяется с плоским файлом и манифестом", "diff.py",
     "        if differs:\n            problems.append", "        if False:\n            problems.append"),
    ("отсутствие наблюдения в передаче первого снимка не замечается", "diff.py",
     "        if rec is None:\n            problems.append", "        if rec is None:\n            continue\n            problems.append"),
    ("уже замещённое наблюдение пересматривается повторно", "diff.py",
     "        if oid in superseded:", "        if False:"),
    ("передача первого снимка не проверяется валидатором", "diff.py",
     "    issues = validate(doc)\n    if issues:\n        raise DataError(\"D_CONTRACT\", limited([f\"{path.name}",
     "    issues = []\n    if issues:\n        raise DataError(\"D_CONTRACT\", limited([f\"{path.name}"),
    ("исчезнувшая точка ряда не перечисляется", "diff.py",
     "        if prev.key not in second:", "        if False:"),
    ("пропуски периодов не ищутся", "quality.py",
     "            if gap:\n                gaps.append({**base, **gap})", "            if False:\n                gaps.append({**base, **gap})"),
    ("дубли не ищутся", "quality.py",
     "            if len(group) > 1:", "            if False:"),
    ("смена единиц не ищется", "quality.py",
     "        if len(units) > 1:", "        if False:"),
    ("выбросы ищутся без объявленного правила", "quality.py",
     "    k = Decimal(outlier_k) if outlier_k is not None else None",
     "    k = Decimal(outlier_k) if outlier_k is not None else Decimal(2)"),
    ("периоды, отсутствующие у ряда, но имеющиеся у других регионов, не ищутся", "quality.py",
     "            if lacking:", "            if False:"),
    # ---- третья итерация: адаптер источника, индекс, аудит ----
    ("ноль становится строкой с ценой", "adapters/siat_sdmx.py",
     "            if value == 0:", "            if False:"),
    ("кириллическая буква в ключе периода не записывается находкой", "adapters/siat_sdmx.py",
     "            if letter == CYRILLIC_EM:", "            if False:"),
    ("два ключа одного периода принимаются", "adapters/siat_sdmx.py",
     "            if period in seen_periods:", "            if False:"),
    ("дубль товара принимается", "adapters/siat_sdmx.py",
     "            if p[field] in seen:", "            if False:"),
    ("единица из названия товара не читается", "adapters/siat_sdmx.py",
     "    if not any(hints.values()):", "    if True:"),
    ("отрицательное значение принимается как цена", "adapters/siat_sdmx.py",
     "            if not is_number(value) or value < 0:", "            if not is_number(value):"),
    ("сведения о должностном лице копируются в журнал", "adapters/siat_sdmx.py",
     '            skipped.append(entry["name_en"])\n            continue',
     '            skipped.append(entry["name_en"])\n            key = entry["name_en"]'),
    ("повтор ключа внутри объекта JSON принимается", "adapters/base.py",
     "            if key in seen:", "            if False:"),
    ("ноль без записанного решения становится значением в заготовке адаптера", "adapters/_template.py",
     "                if ZERO_MEANS is None:", "                if False:"),
    ("проверка адаптера не замечает потерянную строку", "adapters/check.py",
     '    same("строк в журнале (counts.rows) и в плоском файле", counts["rows"], len(rows))\n', ""),
    ("проверка адаптера не замечает значение не больше нуля", "adapters/check.py",
     "        if r.decimal <= 0:", "        if False:"),
    ("замещённое наблюдение идёт в расчёт индекса", "index.py",
     'series = [o for o in observations if o["id"] not in superseded', "series = [o for o in observations if True"),
    ("значение не больше нуля принимается индексом", "index.py",
     '            bad = [o for o in points if o["value"] is None or o["value"] <= 0]', "            bad = []"),
    ("смена единицы внутри окна не останавливает индекс", "index.py",
     "            if len(units) > 1:", "            if False:"),
    ("база индекса берётся как первый месяц окна, а не объявленная", "index.py",
     'by_point[(item["product"], month)], by_point[(item["product"], base)]',
     'by_point[(item["product"], month)], by_point[(item["product"], window[0])]'),
    ("два действующих наблюдения на точку принимаются индексом", "index.py",
     "        if key in by_point:", "        if False:"),
    ("передача индекса без замещённых наблюдений", "index.py",
     "    while pending:", "    while False:"),
    ("синтетика вперемешку с несинтетикой принимается индексом", "index.py",
     "    if len(flags) > 1:", "    if False:"),
    ("ровно пороговое изменение считается грубым скачком", "audit.py",
     "gross = y > x * k_gross or y * k_gross < x", "gross = y >= x * k_gross or y * k_gross <= x"),
    ("пара через пропуск считается скачком соседних периодов", "audit.py",
     "(jumps if i1 == i0 + 1 else across_gaps).append(entry)", "jumps.append(entry)"),
    ("расхождение журнала адаптера и плоского файла не останавливает аудит", "audit.py",
     '        if not consistency["match"]:', "        if False:"),
    ("повторы значения не ищутся", "audit.py",
     "                if j - run_start >= repeat_run:", "                if False:"),
    ("возврат после скачка не ищется", "audit.py",
     "            if s0 and s1 and s0[0] and s1[0] and s0[0] != s1[0]:", "            if False:"),
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_data.tests.mutation_check", allow_abbrev=False)
    ap.add_argument("--out", help="файл отчёта JSON")
    a = ap.parse_args(argv)

    work = Path(tempfile.mkdtemp(prefix="mc_data_mutation_"))
    results = []
    try:
        for package in ("mc_contracts", "mc_data"):
            shutil.copytree(ROOT / package, work / package, ignore=shutil.ignore_patterns("__pycache__"))
        cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "mc_data"]
        baseline = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
        if baseline.returncode != 0:
            print("тесты не проходят на неизменённой копии: мутационная проверка не имеет смысла", file=sys.stderr)
            return 2
        for what, module, old, new in MUTATIONS:
            target = work / "mc_data" / module
            original = (ROOT / "mc_data" / module).read_text(encoding="utf-8")
            if original.count(old) != 1:
                print(f"мутация устарела ({module}): {what}", file=sys.stderr)
                return 2
            target.write_text(original.replace(old, new), encoding="utf-8")
            proc = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
            failed = [line.split("::")[-1].split(" ")[0] for line in proc.stdout.splitlines() if line.startswith("FAILED")]
            results.append({"mutation": what, "module": module, "detected": proc.returncode != 0,
                            "first_failing_test": failed[0] if failed else None})
            target.write_text(original, encoding="utf-8")
            print(("обнаружена  " if proc.returncode != 0 else "НЕ ОБНАРУЖЕНА  ") + f"{module}: {what}")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    missed = [r for r in results if not r["detected"]]
    summary = {"tool": "mc_data.tests.mutation_check", "mutations": len(results),
               "detected": len(results) - len(missed), "not_detected": len(missed), "results": results}
    print(f"мутаций {summary['mutations']}, обнаружено {summary['detected']}, не обнаружено {summary['not_detected']}")
    if a.out:
        Path(a.out).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 1 if missed else 0


if __name__ == "__main__":
    raise SystemExit(main())
