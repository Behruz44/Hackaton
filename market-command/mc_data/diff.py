"""Сравнение двух снимков по их плоским файлам.

    python -m mc_data.diff <плоский файл 1> <плоский файл 2> [-o <отчёт.json>]
        [--first-observations <передача первого снимка> --first-manifest <манифест первого снимка>
         --manifest <манифест второго снимка> --records-out <ревизии.json>
         [--snapshot-dir <каталог>] [--method <метод>] [--synthetic]]

Точка ряда — товар, регион, переменная, период. Значение или единица, изменившиеся между снимками,
оформляются ревизией: revision = 1, supersedes = идентификатор наблюдения ревизии 0 из первого снимка.
Отчёт перечисляет каждую ревизию, каждую добавленную и каждую исчезнувшую точку; сам ничего не исправляет.

С --first-observations, --first-manifest, --manifest и --records-out ревизии записываются записями
observation (передача W1, направление out). Передача самодостаточна по ссылкам (правило Q8 валидатора 0.2.1):
вместе с каждой ревизией в неё входит замещаемое наблюдение. Оно не строится заново, а копируется без изменений
из передачи первого снимка (--first-observations, выход convert для первого плоского файла), поэтому запись
с одним идентификатором в обеих передачах одна и та же. Перед этим передача первого снимка проверяется
валидатором и сверяется построчно с первым плоским файлом и первым манифестом; расхождение — отказ D_BASE.

Манифесты нужны оба: второй снимок обязан быть получен позже первого, иначе перепутанный порядок файлов дал бы
ревизии в обратную сторону. Файлы второго снимка сверяются с его манифестом.
Основание доступности ревизии — всегда retrieved_at второго снимка: исправленное значение появилось
между снимками, и ни дата первой публикации, ни объявленный лаг не доказывают, что оно было доступно раньше.

Ограничение: сравниваются ровно два снимка, каждая строка первого файла считается ревизией 0.
Для третьего снимка нужна история ревизий; она не реализована (evidence/w1/deferred.md, DEF-1). В режиме
записей ревизий такая попытка даёт отказ: наблюдение, уже замещённое в передаче первого снимка, не пересматривается.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from mc_contracts.validate import validate

from .common import DataError, dump_json, emit, read_bytes, run, sha256_bytes, write_output
from .convert import (REAL_METHODS, Context, build_records, handoff, observation_id, refuse_synthetic_handoff,
                      resolve_marking)
from .snapshot import load_manifest
from .tidy import Row, key_dict, limited, read_tidy, require_unique_keys

REVISION_RULE = ("каждая строка первого файла считается ревизией 0; изменённое значение или единица "
                 "второго файла — ревизия 1, замещающая ревизию 0 той же точки ряда")
REVISION_AVAILABILITY = ("retrieved_at второго снимка: исправленное значение появилось между снимками, "
                         "более ранняя доступность не доказана")


def _side(row: Row, revision: int) -> dict:
    return {
        "observation_id": observation_id(row.key, revision), "revision": revision,
        "value": row.value, "unit": row.unit, "published_at": row.published_at,
        "source_file": row.source_file, "source_locator": row.source_locator, "line": row.line,
    }


def compare(rows1: list[Row], rows2: list[Row]) -> dict:
    """Сопоставляет строки двух плоских файлов по точке ряда. Ключи в каждом файле должны быть уникальны."""
    first = {r.key: r for r in rows1}
    second = {r.key: r for r in rows2}
    changed, added, removed, published_changed = [], [], [], []
    unchanged = 0
    for cur in rows2:
        prev = first.get(cur.key)
        if prev is None:
            added.append({**key_dict(cur.key), **_side(cur, 0)})
            continue
        what = [name for name, differs in (("value", prev.decimal != cur.decimal), ("unit", prev.unit != cur.unit))
                if differs]
        if what:
            changed.append({
                **key_dict(cur.key), "what_changed": what,
                "previous": _side(prev, 0),
                "current": {**_side(cur, 1), "supersedes": observation_id(cur.key, 0)},
            })
            continue
        unchanged += 1
        if prev.published_at != cur.published_at:
            published_changed.append({**key_dict(cur.key), "previous_published_at": prev.published_at,
                                      "current_published_at": cur.published_at,
                                      "previous_line": prev.line, "current_line": cur.line})
    for prev in rows1:
        if prev.key not in second:
            removed.append({**key_dict(prev.key), **_side(prev, 0)})
    return {
        "counts": {"unchanged": unchanged, "changed": len(changed), "added": len(added), "removed": len(removed),
                   "published_at_changed": len(published_changed)},
        "changed": changed, "added": added, "removed": removed, "published_at_changed": published_changed,
    }


def load_first_observations(path: Path) -> tuple[dict[str, dict], set[str], str]:
    """Передача первого снимка: наблюдения по идентификатору, идентификаторы уже замещённых, sha256 файла."""
    raw = read_bytes(path, "D_BASE")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise DataError("D_BASE", f"{path.name}: не разбирается как JSON ({exc})") from exc
    issues = validate(doc)
    if issues:
        raise DataError("D_CONTRACT", limited([f"{path.name}: {i}" for i in issues]))
    observations = {r["id"]: r for r in doc["records"] if r["type"] == "observation"}
    superseded = {r["supersedes"] for r in observations.values() if r["supersedes"] is not None}
    return observations, superseded, sha256_bytes(raw)


def check_base(rows1: list[Row], observations: dict[str, dict], superseded: set[str], first_manifest: dict,
               tidy_name: str, base_name: str, synthetic: bool) -> None:
    """Передача первого снимка обязана быть конвертацией первого плоского файла по первому манифесту.

    Проверяется каждая строка, а не только изменившиеся: иначе «без изменений» в отчёте относилось бы
    к плоскому файлу, которому переданные дальше наблюдения не соответствуют.
    """
    hashes = {f["path"]: f["sha256"] for f in first_manifest["files"]}
    problems = []
    for row in rows1:
        oid = observation_id(row.key, 0)
        rec = observations.get(oid)
        where = f"{tidy_name}: строка {row.line}"
        if rec is None:
            problems.append(f"{where}: в {base_name} нет наблюдения {oid} этой точки ряда")
            continue
        if oid in superseded:
            problems.append(f"{where}: наблюдение {oid} в {base_name} уже замещено ревизией; "
                            "цепочка из трёх и более снимков не поддержана (deferred.md, DEF-1)")
            continue
        point = (rec["variable"], rec["entity"]["product"], rec["entity"]["region"],
                 rec["observed_period"]["start"], rec["observed_period"]["end"])
        differs = [name for name, same in (
            ("точка ряда", point == (row.variable, row.product, row.region, row.period_start, row.period_end)),
            ("значение", rec["value"] == row.value),
            ("единица", rec["unit"] == row.unit),
            ("номер ревизии", rec["revision"] == 0 and rec["supersedes"] is None),
            ("время получения", rec["retrieved_at"] == first_manifest["retrieved_at"]),
            ("хеш исходного файла", rec["raw_ref"]["sha256"] == hashes.get(row.source_file)),
            ("пометка синтетики", rec["synthetic"] is synthetic),
        ) if not same]
        if differs:
            problems.append(f"{where}: наблюдение {oid} в {base_name} расходится с плоским файлом "
                            f"или манифестом первого снимка: {', '.join(differs)}")
    if problems:
        raise DataError("D_BASE", limited(problems))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_data.diff", allow_abbrev=False,
                                 description="Сравнение двух снимков: изменённые значения оформляются ревизиями.")
    ap.add_argument("first", help="плоский файл первого снимка")
    ap.add_argument("second", help="плоский файл второго снимка")
    ap.add_argument("-o", "--out", help="файл отчёта JSON (по умолчанию стандартный вывод)")
    ap.add_argument("--first-observations", help="передача первого снимка (выход convert для первого плоского "
                                                 "файла): из неё берутся замещаемые наблюдения")
    ap.add_argument("--first-manifest", help="манифест первого снимка: нужен для записей ревизий")
    ap.add_argument("--manifest", help="манифест второго снимка: нужен для записей ревизий")
    ap.add_argument("--records-out", help="файл передачи с записями ревизий")
    ap.add_argument("--snapshot-dir", help="каталог второго снимка (по умолчанию каталог манифеста)")
    ap.add_argument("--method", choices=REAL_METHODS, help="метод получения (по умолчанию published_statistic)")
    ap.add_argument("--synthetic", action="store_true", help="входные данные — синтетика; пометить synthetic=true")
    a = ap.parse_args(argv)

    needed = (a.first_observations, a.first_manifest, a.manifest, a.records_out)
    emit_records = any(v is not None for v in needed)
    if emit_records and any(v is None for v in needed):
        raise DataError("D_USAGE", "--first-observations, --first-manifest, --manifest и --records-out "
                                   "задаются только вместе")
    if not emit_records and (a.snapshot_dir or a.method or a.synthetic):
        raise DataError("D_USAGE", "--snapshot-dir, --method и --synthetic имеют смысл только с записями ревизий "
                                   "(--first-observations, --first-manifest, --manifest, --records-out)")
    if emit_records:
        refuse_synthetic_handoff(Path(a.records_out), a.synthetic)

    p1, p2 = Path(a.first), Path(a.second)
    rows1, rows2 = read_tidy(p1), read_tidy(p2)
    require_unique_keys(rows1, p1.name)
    require_unique_keys(rows2, p2.name)
    report = {
        "tool": "mc_data.diff",
        "first": {"file": p1.name, "sha256": sha256_bytes(read_bytes(p1, "D_TIDY")), "rows": len(rows1)},
        "second": {"file": p2.name, "sha256": sha256_bytes(read_bytes(p2, "D_TIDY")), "rows": len(rows2)},
        "revision_rule": REVISION_RULE,
        **compare(rows1, rows2),
        "revision_records": None,
    }

    if emit_records:
        ctx = Context(Path(a.manifest), Path(a.snapshot_dir) if a.snapshot_dir else None)
        first_manifest = load_manifest(Path(a.first_manifest))
        first_retrieved = first_manifest["retrieved_at"]
        if first_manifest["synthetic"] != ctx.manifest["synthetic"]:
            raise DataError("D_SYNTHETIC", "один снимок помечен синтетическим, другой нет: "
                                           "ревизии между синтетикой и данными источника не строятся")
        if not first_retrieved < ctx.retrieved_at:
            raise DataError("D_USAGE", f"второй снимок получен {ctx.retrieved_at}, первый — {first_retrieved}: "
                                       "ревизии строятся только от более раннего снимка к более позднему")
        method = resolve_marking(ctx, a.synthetic, a.method)
        base_path = Path(a.first_observations)
        base, superseded, base_sha256 = load_first_observations(base_path)
        check_base(rows1, base, superseded, first_manifest, p1.name, base_path.name, a.synthetic)
        revised = {tuple(c[k] for k in ("product", "region", "variable", "period_start", "period_end")):
                   (c["current"]["revision"], c["current"]["supersedes"]) for c in report["changed"]}
        revisions = build_records([r for r in rows2 if r.key in revised], ctx, p2.name, rule="retrieved_at",
                                  lag_days=None, method=method, synthetic=a.synthetic, revisions=revised)
        # Q8: передача самодостаточна — перед каждой ревизией идёт замещаемое наблюдение, скопированное без изменений
        records = [rec for revision in revisions for rec in (base[revision["supersedes"]], revision)]
        note = (f"mc_data.diff: ревизий {len(revisions)}; замещаемых наблюдений из передачи первого снимка "
                f"{len(revisions)}; первый плоский файл {report['first']['sha256']}; "
                f"второй плоский файл {report['second']['sha256']}; передача первого снимка {base_sha256}; "
                f"манифест второго снимка {ctx.manifest_sha256}")
        data = dump_json(handoff(records, note))
        records_path = Path(a.records_out)
        write_output(records_path, data)
        report["revision_records"] = {
            "file": records_path.name, "sha256": sha256_bytes(data), "records": len(records),
            "revisions": len(revisions), "superseded_included": len(revisions),
            "first_observations": base_path.name, "first_observations_sha256": base_sha256,
            "manifest": ctx.manifest_name, "manifest_sha256": ctx.manifest_sha256,
            "first_retrieved_at": first_retrieved, "second_retrieved_at": ctx.retrieved_at,
            "availability_basis": "retrieved_at", "availability_reason": REVISION_AVAILABILITY,
        }

    emit(dump_json(report), a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
