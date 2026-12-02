"""F1/F9. Обновление данных без правки кода: новый файл набора siat -> проверенный новый снимок и отчёт об изменениях.

    prepare(raw_path, retrieved_at=..., ...) -> dict

Что делает:
  1. читает исходный файл набора (формат выгрузки siat, как у набора 1329);
  2. убирает из метаданных всё, кроме объявленного перечня полей (имя, телефон и почта должностных лиц в снимок
     не попадают; поле «подготовил» тоже не копируется), и сохраняет в снимок только очищенную копию;
     sha256 исходного файла записывается в сводку снимка, сам он в репозиторий не кладётся;
  3. строит манифест снимка и плоский файл замороженными mc_data (snapshot, adapters.siat_sdmx, tidy);
  4. сравнивает с прежним плоским файлом замороженным mc_data.diff.compare и пишет changes.json:
     новые месяцы, пересмотры прошлых значений (каждый — явной записью «было -> стало»), исчезнувшие ряды и точки.

Новый снимок — отдельный каталог data/snapshots/<дата>/; прежние снимки и замороженный data/ не изменяются
(sha256 прежнего плоского файла проверяется до и после). Существующий каталог снимка не перезаписывается.
Время получения — параметром; текущее время не используется. Ошибка входа — отказ с причиной, не исключение.

Граница: отчёт сообщает, что значения в двух файлах различаются; почему источник их изменил, он не говорит.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path

from mc_data.adapters.base import load_json_strict, write_tidy
from mc_data.adapters.siat_sdmx import METADATA_TO_JOURNAL
from mc_data.common import DataError, dump_json, is_ts, read_bytes, sha256_bytes, sha256_file
from mc_data.diff import compare
from mc_data.siat_datasets import SOURCE_URL_PATTERN
from mc_data.snapshot import build_manifest, load_manifest, verify
from mc_data.tidy import read_tidy

from . import CORE_TAG, VERSION
from .provenance import ROOT

PREVIOUS_CSV = "data/tidy/siat_1329_20261125.csv"
PREVIOUS_MANIFEST = "data/raw/siat_1329_20261125/manifest.json"
OUT_ROOT = "data/snapshots"
# Поля метаданных, которые остаются в очищенной копии. «Official statistics preparer» намеренно не входит.
KEEP_METADATA = frozenset(k for k in METADATA_TO_JOURNAL if k != "Official statistics preparer")
CONTACT_LIKE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|\+?\d[\d\s()-]{7,}\d")   # почта или >= 9 цифр подряд
# Даты и время (ISO ГГГГ-ММ-ДД с необязательным временем, ДД.ММ.ГГГГ) контактом не считаются.
DATE_LIKE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?|\d{2}\.\d{2}\.\d{4}")
_PROTECTED = ("data/raw", "data/tidy", "data/devset")


# Указания единицы в скобках названия, которые выводятся однозначно (одна единица сум/…): пополняют подсказки
# замороженного адаптера на время вызова, сам адаптер не изменяется.
DERIVED_UNIT_HINTS = {
    "кг": "сум/кг", "1 кг": "сум/кг", "kg": "сум/кг", "1 kg": "сум/кг",
    "л": "сум/л", "1 л": "сум/л", "l": "сум/л", "1 l": "сум/л",
}
ALLOWED_UNITS = frozenset({"сум/кг", "сум/л", "сум/10 шт"})
_UNKNOWN_BRACKET = "скобки в названии с неизвестным содержимым"


def _adapt_with_hints(raw: bytes, unit_hints: dict | None, not_unit, **kw):
    """adapt() с дополнительными подсказками единицы на время вызова; прежние значения возвращаются в finally."""
    from mc_data.adapters import siat_sdmx as m
    hints = {**DERIVED_UNIT_HINTS, **(unit_hints or {})}
    bad = sorted(f"{k!r}: {v!r}" for k, v in hints.items() if v not in ALLOWED_UNITS)
    if bad:
        raise DataError("D_USAGE", f"unit_hints: допустимые единицы {sorted(ALLOWED_UNITS)}; не годятся: {bad}")
    old_hints, old_not = dict(m.UNIT_OF_NAME_HINT), m.NOT_A_UNIT
    try:
        for k, v in hints.items():
            m.UNIT_OF_NAME_HINT.setdefault(k, v)
        m.NOT_A_UNIT = frozenset(old_not) | frozenset(not_unit or ())
        return m.adapt(raw, **kw)
    except DataError as exc:
        if any(_UNKNOWN_BRACKET in x for x in exc.messages):
            raise DataError("D_ADAPTER", [*exc.messages,
                "Без правки кода: если текст в скобках — единица, передайте prepare(..., unit_hints={'<текст в скобках>': "
                "'сум/кг' | 'сум/л' | 'сум/10 шт'}); если это уточнение названия, а не единица, передайте "
                "prepare(..., not_unit=['<текст в скобках>'])"]) from exc
        raise
    finally:
        m.UNIT_OF_NAME_HINT.clear()
        m.UNIT_OF_NAME_HINT.update(old_hints)
        m.NOT_A_UNIT = old_not


def _refuse(reason: str) -> dict:
    return {"status": "refused", "refusal_reason": reason}


def sanitize(doc: list) -> tuple[list, dict]:
    """Копия документа выгрузки с метаданными только из перечня; находки — числом, без самих значений."""
    meta = doc[0]["metadata"]
    kept, dropped, contact_like = [], 0, 0
    for entry in meta:
        if entry.get("name_en") in KEEP_METADATA:
            if any(isinstance(v, str) and CONTACT_LIKE.search(DATE_LIKE.sub(" ", v)) for v in entry.values()):
                dropped += 1
                contact_like += 1
                continue
            kept.append(entry)
        else:
            dropped += 1
    return [{"metadata": kept, "data": doc[0]["data"]}], {
        "metadata_entries_in_file": len(meta), "metadata_entries_kept": len(kept),
        "metadata_entries_dropped": dropped, "kept_entries_dropped_as_contact_like": contact_like}


def _months(rows) -> dict[tuple, set[str]]:
    out: dict[tuple, set[str]] = {}
    for r in rows:
        out.setdefault(r.series, set()).add(r.period_start[:7])
    return out


def changes_report(prev_rows, new_rows) -> dict:
    cmp = compare(prev_rows, new_rows)
    pm, nm = _months(prev_rows), _months(new_rows)
    new_series = sorted(s[0] for s in nm if s not in pm)
    gone_series = sorted(s[0] for s in pm if s not in nm)
    new_months = []
    for s in sorted(nm):
        if s in pm:
            added = sorted(nm[s] - pm[s])
            if added:
                new_months.append({"product": s[0], "region": s[1], "variable": s[2], "months": added})
    revisions = []
    for c in cmp["changed"]:
        old, new = Decimal(str(c["previous"]["value"])), Decimal(str(c["current"]["value"]))
        pct = None if old == 0 else str(((new - old) / old * 100).quantize(Decimal("0.01")))
        revisions.append({"product": c["product"], "region": c["region"], "variable": c["variable"],
                          "period_start": c["period_start"], "what_changed": c["what_changed"],
                          "previous_value": c["previous"]["value"], "previous_unit": c["previous"]["unit"],
                          "new_value": c["current"]["value"], "new_unit": c["current"]["unit"], "change_percent": pct})
    removed_points = [{"product": r["product"], "region": r["region"], "variable": r["variable"],
                       "period_start": r["period_start"], "value": r["value"]}
                      for r in cmp["removed"] if (r["product"], r["region"], r["variable"]) in nm]
    return {
        "counts": {"unchanged": cmp["counts"]["unchanged"], "revised_past_values": len(revisions),
                   "new_points": len(cmp["added"]), "series_with_new_months": len(new_months),
                   "new_series": len(new_series), "disappeared_series": len(gone_series),
                   "disappeared_points_in_existing_series": len(removed_points)},
        "new_months": new_months, "new_series": new_series,
        "revised_past_values": revisions,
        "disappeared_series": gone_series, "disappeared_points_in_existing_series": removed_points,
        "boundary": "Отчёт показывает, что значения в двух файлах различаются. Причину пересмотра источник в файле "
                    "не называет; исправленное значение считается доступным не раньше получения нового снимка.",
    }


def prepare(raw_path, *, retrieved_at: str, dataset: str = "1329", region: str = "Республика Узбекистан",
            variable: str = "retail_price_stores", previous_csv: str = PREVIOUS_CSV,
            previous_manifest: str = PREVIOUS_MANIFEST, license_text: str | None = None,
            unit_hints: dict | None = None, not_unit=None,
            out_root: str | Path = OUT_ROOT) -> dict:
    """Файл набора -> data/snapshots/<дата>/ (raw/, tidy.csv, adapter_journal.json, changes.json, snapshot.json)."""
    if not isinstance(retrieved_at, str) or not is_ts(retrieved_at):
        return _refuse("retrieved_at: ожидается время UTC вида 2026-12-01T10:00:00Z")
    if not isinstance(dataset, str) or not re.fullmatch(r"[0-9]{1,6}", dataset):
        return _refuse("dataset: ожидается номер набора цифрами")
    raw_path = Path(raw_path)
    root = Path(out_root) if Path(out_root).is_absolute() else ROOT / out_root
    for p in _PROTECTED:
        if (ROOT / p).resolve() in (root.resolve(), *root.resolve().parents):
            return _refuse(f"каталог вывода {out_root} внутри замороженного {p}")
    date = retrieved_at[:10]
    final = root / date
    if final.exists():
        return _refuse(f"снимок {date} уже существует: существующие снимки не перезаписываются")
    try:
        raw = read_bytes(raw_path, "D_ADAPTER")
        orig_sha = sha256_bytes(raw)
        doc = load_json_strict(raw, raw_path.name)
        if not (isinstance(doc, list) and len(doc) == 1 and isinstance(doc[0], dict)
                and set(doc[0]) == {"metadata", "data"} and isinstance(doc[0]["metadata"], list)
                and all(isinstance(e, dict) for e in doc[0]["metadata"])):
            return _refuse("ожидается массив из одного объекта с ключами metadata и data")
        clean, san = sanitize(doc)
        # Decimal сохраняется записью числа: сериализуем вручную через замену маркеров
        clean_bytes = _dump_preserving_numbers(clean)
        prev_csv = ROOT / previous_csv
        prev_before = sha256_file(prev_csv)
        prev_rows = read_tidy(prev_csv)
        if license_text is None:
            license_text = load_manifest(ROOT / previous_manifest)["license"]["text"]
        source_file = f"sdmx_data_{dataset}.json"
        rows, journal = _adapt_with_hints(clean_bytes, unit_hints, not_unit, file_name=source_file, source_file=source_file, region=region,
                              variable=variable, name_lang="ru")
        root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=f".{date}.", dir=root))
        try:
            (tmp / "raw").mkdir()
            (tmp / "raw" / source_file).write_bytes(clean_bytes)
            with tempfile.TemporaryDirectory() as lic_dir:
                lic = Path(lic_dir) / f"{dataset}_{date}.LICENSE.txt"
                lic.write_text(license_text, encoding="utf-8")
                manifest = build_manifest(tmp / "raw", source_name=f"siat.stat.uz, набор {dataset}",
                                          url=SOURCE_URL_PATTERN.format(dataset=dataset), license_file=lic,
                                          retrieved_at=retrieved_at)
            (tmp / "raw" / "manifest.json").write_bytes(dump_json(manifest))
            problems = verify(load_manifest(tmp / "raw" / "manifest.json"), tmp / "raw")
            if problems:
                return _refuse("манифест нового снимка не сошёлся с файлами: " + "; ".join(problems))
            tidy_sha, new_rows = write_tidy(tmp / "tidy.csv", rows)
            journal["output"] = {"file": "tidy.csv", "sha256": tidy_sha, "rows": len(new_rows)}
            (tmp / "adapter_journal.json").write_bytes(dump_json(journal))
            report = changes_report(prev_rows, new_rows)
            report.update({"previous_snapshot": {"tidy": previous_csv, "sha256": prev_before},
                           "new_snapshot": f"{date}", "retrieved_at": retrieved_at})
            (tmp / "changes.json").write_bytes(dump_json(report))
            summary = {"mvp_version": VERSION, "core_tag": CORE_TAG, "dataset": dataset, "retrieved_at": retrieved_at,
                       "original_file": {"name": raw_path.name, "sha256": orig_sha, "bytes": len(raw),
                                         "note": "исходный файл в снимок не кладётся: он содержит метаданные с контактными "
                                                 "данными; в снимке очищенная копия"},
                       "sanitized_file": {"path": f"raw/{source_file}", "sha256": sha256_bytes(clean_bytes)},
                       "sanitize": san, "tidy": {"path": "tidy.csv", "sha256": tidy_sha, "rows": len(new_rows)},
                       "counts": report["counts"]}
            (tmp / "snapshot.json").write_bytes(dump_json(summary))
            if sha256_file(prev_csv) != prev_before:
                return _refuse("прежний плоский файл изменился во время подготовки: снимок не создан")
            tmp.rename(final)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
    except DataError as exc:
        return _refuse("; ".join(exc.messages))
    return {"status": "ok", "snapshot_dir": str(final), "summary": summary, "changes": report}


def _dump_preserving_numbers(obj) -> bytes:
    """JSON с теми же числами, что в файле (Decimal печатается как записан, без округления)."""
    def enc(o, ind=0):
        if isinstance(o, Decimal):
            return format(o, "f")
        if isinstance(o, bool) or o is None or isinstance(o, (int, str)):
            return json.dumps(o, ensure_ascii=False)
        if isinstance(o, list):
            return "[" + ",".join(enc(x) for x in o) + "]"
        if isinstance(o, dict):
            return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + enc(v) for k, v in o.items()) + "}"
        raise TypeError(type(o))
    return (enc(obj) + "\n").encode("utf-8")
