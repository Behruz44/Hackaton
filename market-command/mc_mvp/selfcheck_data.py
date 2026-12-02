"""F9. Самопроверка данных одной командой, без сети.

    python -m mc_mvp.selfcheck_data --as-of 2026-12-02 [-o файл.json]

Для каждого снимка (data/raw/*/manifest.json и data/snapshots/*/raw/manifest.json):
  - sha256 и размер каждого файла манифеста: PASS или FAIL с именем файла;
  - для снимков data/snapshots — sha256 tidy.csv по snapshot.json;
  - сырой файл, которого нет рядом с манифестом в data/raw, — не FAIL: статус NOT_VERIFIED с пометкой
    «вне git, sha256 по манифесту не проверен» (сырые файлы с контактами в git не кладутся);
  - последний месяц данных и возраст относительно переданной даты (дата — параметром, текущее время не берётся);
  - пропуски по рядам плоского файла снимка.
Код возврата 1, если есть хотя бы один FAIL. NOT_VERIFIED и пропуски рядов не FAIL: это сведения.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from mc_data.common import DataError, sha256_file
from mc_data.snapshot import load_manifest
from mc_data.tidy import read_tidy

from . import CORE_TAG, VERSION
from .catalog import _month_range
from .provenance import ROOT

OUTSIDE_GIT = "вне git, sha256 по манифесту не проверен"
FREEZE = "protocol/freeze/core_freeze_1_0.json"


def _freeze_files(base: Path) -> dict | None:
    """Файлы манифеста заморозки (только чтение JSON); None, если манифест не читается."""
    try:
        files = json.loads((base / FREEZE).read_text(encoding="utf-8"))["files"]
        return files if isinstance(files, dict) else None
    except (OSError, ValueError, KeyError):
        return None


def _check_manifest(mpath: Path, base: Path, *, raw_may_be_absent: bool) -> dict:
    out = {"manifest": mpath.relative_to(base).as_posix(), "files": [], "fail": [], "not_verified": []}
    try:
        manifest = load_manifest(mpath)
    except DataError as exc:
        out["fail"].append({"file": mpath.name, "reason": "манифест не читается: " + "; ".join(exc.messages)})
        return out
    out["retrieved_at"] = manifest["retrieved_at"]
    for f in manifest["files"]:
        p = mpath.parent / f["path"]
        if not p.is_file():
            if raw_may_be_absent:
                out["not_verified"].append({"file": f["path"], "note": OUTSIDE_GIT})
            else:
                out["fail"].append({"file": f["path"], "reason": "файл из манифеста отсутствует"})
            continue
        got, size = sha256_file(p), p.stat().st_size
        if got != f["sha256"] or size != f["bytes"]:
            out["fail"].append({"file": f["path"], "reason": "sha256 или размер не совпадают с манифестом",
                                "expected_sha256": f["sha256"], "actual_sha256": got})
        else:
            out["files"].append({"file": f["path"], "sha256": got})
    return out


def _freshness_and_gaps(tidy: Path, as_of: date) -> dict:
    rows = read_tidy(tidy)
    by: dict[tuple, set[str]] = {}
    n: dict[tuple, int] = {}
    for r in rows:
        by.setdefault(r.series, set()).add(r.period_start[:7])
        n[r.series] = n.get(r.series, 0) + 1
    series, last_all = [], ""
    for s in sorted(by):
        months = sorted(by[s])
        miss = [m for m in _month_range(months[0], months[-1]) if m not in by[s]]
        last_all = max(last_all, months[-1])
        series.append({"product": s[0], "region": s[1], "variable": s[2], "n_obs": n[s],
                       "first_month": months[0], "last_month": months[-1], "missing": len(miss), "missing_months": miss})
    behind = lambda m: (as_of.year - int(m[:4])) * 12 + as_of.month - int(m[5:7])  # noqa: E731
    for s in series:
        s["months_behind_as_of"] = behind(s["last_month"])
    return {"tidy": tidy.name, "tidy_sha256": sha256_file(tidy), "rows": len(rows), "series_count": len(series),
            "last_month": last_all, "months_behind_as_of": behind(last_all),
            "series_ended_before_last_month": sum(1 for s in series if s["last_month"] < last_all),
            "series_with_missing": sum(1 for s in series if s["missing"]),
            "missing_months_total": sum(s["missing"] for s in series), "series": series}


def run(as_of: str, root: Path | None = None) -> dict:
    base = Path(root) if root else ROOT
    try:
        asd = date.fromisoformat(as_of)
    except (TypeError, ValueError):
        return {"status": "refused", "refusal_reason": f"--as-of: ожидается дата ГГГГ-ММ-ДД, получено {as_of!r}"}
    snaps = []
    for m in sorted((base / "data/raw").glob("*/manifest.json")):
        s = _check_manifest(m, base, raw_may_be_absent=True)
        tidy = base / "data/tidy" / f"{m.parent.name}.csv"
        s["name"], s["kind"], s["tidy_file"] = m.parent.name, "raw", (tidy.relative_to(base).as_posix() if tidy.is_file() else None)
        s["_tidy"] = tidy if tidy.is_file() else None
        if tidy.is_file():   # плоский файл, из которого считают функции MVP, сверяется с манифестом заморозки
            rel = tidy.relative_to(base).as_posix()
            frozen = _freeze_files(base)
            actual = sha256_file(tidy)
            if frozen is None:
                s["fail"].append({"file": tidy.name, "reason": f"манифест заморозки {FREEZE} не читается"})
            elif rel not in frozen:
                s["fail"].append({"file": tidy.name, "reason": "плоский файл не входит в заморозку"})
            elif actual.removeprefix("sha256:") != frozen[rel]:
                s["fail"].append({"file": tidy.name, "reason": "sha256 плоского файла не совпадает с заморозкой",
                                  "expected_sha256": frozen[rel], "actual_sha256": actual.removeprefix("sha256:")})
        snaps.append(s)
    for m in sorted((base / "data/snapshots").glob("*/raw/manifest.json")):
        s = _check_manifest(m, base, raw_may_be_absent=False)
        d = m.parent.parent
        s["name"], s["kind"] = d.name, "snapshot"
        tidy = d / "tidy.csv"
        s["tidy_file"] = tidy.relative_to(base).as_posix() if tidy.is_file() else None
        s["_tidy"] = tidy if tidy.is_file() else None
        summ = d / "snapshot.json"
        try:
            want = json.loads(summ.read_text(encoding="utf-8"))["tidy"]["sha256"]
            if tidy.is_file() and sha256_file(tidy) != want.removeprefix("sha256:") and sha256_file(tidy) != want:
                s["fail"].append({"file": "tidy.csv", "reason": "sha256 не совпадает со snapshot.json"})
            elif not tidy.is_file():
                s["fail"].append({"file": "tidy.csv", "reason": "файл отсутствует"})
        except (OSError, ValueError, KeyError):
            s["fail"].append({"file": "snapshot.json", "reason": "сводка снимка не читается"})
        snaps.append(s)
    for s in snaps:
        tidy = s.pop("_tidy")
        if tidy is not None and not s["fail"]:
            try:
                s["data"] = _freshness_and_gaps(tidy, asd)
            except DataError as exc:
                s["fail"].append({"file": tidy.name, "reason": "плоский файл не читается: " + "; ".join(exc.messages)})
        s["status"] = "FAIL" if s["fail"] else ("NOT_VERIFIED" if s["not_verified"] else "PASS")
        if s["not_verified"] and not s["fail"] and s["files"]:
            s["status"] = "PASS_PARTIAL"
    early = [s["name"] for s in snaps if s.get("data") and s["data"]["months_behind_as_of"] < 0]
    if early:
        return {"status": "refused", "refusal_reason": f"--as-of {as_of} раньше последнего месяца данных снимка(ов) "
                                                       f"{', '.join(early)}: возраст данных отрицательный"}
    failed = [s["name"] for s in snaps if s["status"] == "FAIL"]
    return {"status": "FAIL" if failed else "ok", "as_of": as_of, "mvp_version": VERSION, "core_tag": CORE_TAG,
            "network": "не используется", "failed_snapshots": failed, "snapshots": snaps,
            "note": "NOT_VERIFIED — сырой файл не лежит в репозитории (в нём метаданные с контактами); PASS_PARTIAL — часть "
                    "файлов манифеста проверена, часть вне git. Отчёт перечисляет формальные находки и не оценивает "
                    "достоверность значений."}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_mvp.selfcheck_data", allow_abbrev=False)
    ap.add_argument("--as-of", required=True, help="дата сравнения ГГГГ-ММ-ДД")
    ap.add_argument("-o", "--out", help="записать JSON в файл")
    a = ap.parse_args(argv)
    rep = run(a.as_of)
    text = json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 2 if rep["status"] == "refused" else (1 if rep["status"] == "FAIL" else 0)


if __name__ == "__main__":
    raise SystemExit(main())
