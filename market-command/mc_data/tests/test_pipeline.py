"""Тесты конвейера W1: снимок, плоский формат, конвертер, сравнение снимков, отчёт о качестве.

ВНИМАНИЕ. Все входы создаются внутри тестов во временном каталоге и являются синтетикой для проверки
конвейера. Это не образец формата источника (он неизвестен) и не данные о ценах. Адаптера источника
здесь нет: «исходный файл» в тестах — текстовый файл с придуманными строками, а указатель вида
`line:N` — условность самих тестов.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pytest

from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate
from mc_data import convert, diff, quality, snapshot
from mc_data.common import run
from mc_data.tidy import COLUMNS

ROOT = Path(__file__).resolve().parent.parent.parent
NOTE = "Синтетика для проверки конвейера W1. Не образец формата источника и не данные о ценах."
PRODUCT = "товар X (синтетика)"
UNIT = "UZS/кг"
SOURCE_FILE = "synthetic_source.txt"
T1 = "2026-11-12T09:00:00Z"
T2 = "2026-11-19T09:00:00Z"
WEEK0 = date(2026, 9, 7)


# ---------- построение синтетических входов ----------

def week(i: int) -> tuple[str, str]:
    start = WEEK0 + timedelta(days=7 * i)
    return start.isoformat(), (start + timedelta(days=6)).isoformat()


def row(region: str, i: int, value: str, *, unit: str = UNIT, variable: str = "retail_price",
        published: str | None = "auto") -> dict:
    start, end = week(i)
    if published == "auto":   # дата публикации без времени: через два дня после конца недели
        published = (date.fromisoformat(end) + timedelta(days=2)).isoformat()
    return {"product": PRODUCT, "region": region, "period_start": start, "period_end": end,
            "variable": variable, "value": value, "unit": unit, "published_at": published or ""}


def base_rows() -> list[dict]:
    """Два региона, четыре недели подряд, без пропусков, дублей и смены единиц."""
    return [row(region, i, str(20000 + 100 * i + bump))
            for region, bump in (("region_a", 0), ("region_b", 50)) for i in range(4)]


@dataclass
class Snap:
    directory: Path
    manifest: Path
    tidy: Path
    rows: list[dict]


def make_snapshot(tmp_path: Path, name: str, rows: list[dict], retrieved_at: str, *, synthetic: bool = True) -> Snap:
    """Каталог с синтетическим «исходным файлом», манифест и плоский файл, ссылающийся на строки этого файла."""
    directory = tmp_path / name
    directory.mkdir()
    lines = [NOTE]
    for n, r in enumerate(rows, start=2):
        r.setdefault("source_file", SOURCE_FILE)
        r.setdefault("source_locator", f"line:{n}")
        lines.append(f"synthetic value {r['value']} {r['unit']}")
    (directory / SOURCE_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")
    terms = tmp_path / f"{name}_terms.txt"
    terms.write_text(NOTE + "\nУсловий использования нет: источник выдуман.\n", encoding="utf-8")
    args = [directory, "--source-name", "synthetic_pipeline_check", "--url", "https://example.invalid/synthetic",
            "--license-file", terms, "--retrieved-at", retrieved_at]
    assert cli(snapshot.main, *args, *(["--synthetic"] if synthetic else [])) == 0
    tidy = tmp_path / f"{name}.tidy.csv"
    write_tidy(tidy, rows)
    return Snap(directory, directory / "manifest.json", tidy, rows)


def write_tidy(path: Path, rows: list[dict]) -> None:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=list(COLUMNS), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    path.write_bytes(buf.getvalue().encode("utf-8"))


def cli(main, *args) -> int:
    return run(main, [str(a) for a in args])


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def stdout_json(capsys, main, *args) -> dict:
    """Отчёт команды из стандартного вывода; вывод предыдущих шагов теста отбрасывается."""
    capsys.readouterr()
    assert cli(main, *args) == 0
    return json.loads(capsys.readouterr().out)


def sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def converted(tmp_path: Path, snap: Snap, *rule_args, name: str = "observations.json", synthetic: bool = True) -> dict:
    out = tmp_path / name
    args = [snap.tidy, "--manifest", snap.manifest, *rule_args, "-o", out]
    assert cli(convert.main, *args, *(["--synthetic"] if synthetic else [])) == 0
    return load(out)


def revision_args(first: Snap, first_observations: Path, second: Snap, out: Path) -> list:
    """Параметры diff для записи ревизий: передача и манифест первого снимка, манифест второго, выход."""
    return ["--first-observations", first_observations, "--first-manifest", first.manifest,
            "--manifest", second.manifest, "--records-out", out, "--synthetic"]


@pytest.fixture
def snap(tmp_path) -> Snap:
    return make_snapshot(tmp_path, "snapshot_1", base_rows(), T1)


# ---------- снимок ----------

def test_snapshot_records_hashes_terms_and_given_time(tmp_path, snap):
    m = load(snap.manifest)
    source = snap.directory / SOURCE_FILE
    assert m["files"] == [{"path": SOURCE_FILE, "bytes": source.stat().st_size, "sha256": sha(source)}]
    assert m["retrieved_at"] == T1                       # время взято из параметра
    assert m["source"] == {"name": "synthetic_pipeline_check", "url": "https://example.invalid/synthetic"}
    terms = tmp_path / "snapshot_1_terms.txt"
    assert m["license"] == {"file": terms.name, "sha256": sha(terms), "text": terms.read_text(encoding="utf-8")}
    assert m["synthetic"] is True
    assert str(tmp_path) not in snap.manifest.read_text(encoding="utf-8")   # абсолютных путей в манифесте нет


def test_snapshot_does_not_change_source_files(tmp_path):
    directory = tmp_path / "raw"
    (directory / "sub").mkdir(parents=True)
    (directory / "a.txt").write_bytes(b"synthetic a\n")
    (directory / "sub" / "b.bin").write_bytes(bytes(range(256)))
    terms = tmp_path / "terms.txt"
    terms.write_text(NOTE, encoding="utf-8")
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in directory.rglob("*") if p.is_file()}
    out = tmp_path / "manifest_outside.json"
    assert cli(snapshot.main, directory, "--source-name", "s", "--url", "https://example.invalid/", "--license-file",
               terms, "--retrieved-at", T1, "--synthetic", "-o", out) == 0
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in directory.rglob("*") if p.is_file()} == before
    assert [f["path"] for f in load(out)["files"]] == ["a.txt", "sub/b.bin"]


def test_snapshot_rerun_is_identical_and_never_overwrites_a_different_manifest(tmp_path, snap, capsys):
    first = snap.manifest.read_bytes()
    terms = tmp_path / "snapshot_1_terms.txt"
    args = [snap.directory, "--source-name", "synthetic_pipeline_check", "--url", "https://example.invalid/synthetic",
            "--license-file", terms, "--synthetic", "--retrieved-at"]
    assert cli(snapshot.main, *args, T1) == 0
    assert snap.manifest.read_bytes() == first            # свой манифест в список исходных файлов не попал
    assert cli(snapshot.main, *args, T2) == 2             # другое время -> другой манифест -> отказ
    (snap.directory / SOURCE_FILE).write_text("подмена\n", encoding="utf-8")
    assert cli(snapshot.main, *args, T1) == 2             # подмену нельзя скрыть повторным снимком
    assert snap.manifest.read_bytes() == first
    assert "D_MANIFEST" in capsys.readouterr().err


@pytest.mark.parametrize("retrieved_at", ["2026-11-12", "2026-11-12T09:00:00", "2026-02-30T09:00:00Z", "now"])
def test_snapshot_requires_explicit_utc_time(tmp_path, retrieved_at, capsys):
    directory = tmp_path / "raw"
    directory.mkdir()
    (directory / "a.txt").write_text("synthetic\n", encoding="utf-8")
    terms = tmp_path / "terms.txt"
    terms.write_text(NOTE, encoding="utf-8")
    assert cli(snapshot.main, directory, "--source-name", "s", "--url", "https://example.invalid/", "--license-file",
               terms, "--retrieved-at", retrieved_at) == 2
    assert "D_USAGE" in capsys.readouterr().err
    assert not (directory / "manifest.json").exists()


def test_snapshot_rejects_symlink_empty_directory_and_empty_terms(tmp_path, capsys):
    terms = tmp_path / "terms.txt"
    terms.write_text(NOTE, encoding="utf-8")
    empty_terms = tmp_path / "empty.txt"
    empty_terms.write_text("  \n", encoding="utf-8")
    common = ["--source-name", "s", "--url", "https://example.invalid/", "--retrieved-at", T1]

    empty = tmp_path / "empty"
    empty.mkdir()
    assert cli(snapshot.main, empty, *common, "--license-file", terms) == 2

    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "a.txt").write_text("synthetic\n", encoding="utf-8")
    assert cli(snapshot.main, linked, *common, "--license-file", empty_terms) == 2
    (linked / "link.txt").symlink_to(terms)
    assert cli(snapshot.main, linked, *common, "--license-file", terms) == 2
    assert capsys.readouterr().err.count("D_SNAPSHOT") == 3
    assert not (linked / "manifest.json").exists()


def test_snapshot_refuses_file_name_that_is_not_utf8(tmp_path, capsys):
    directory = tmp_path / "raw"
    directory.mkdir()
    (directory / "a.txt").write_text("synthetic\n", encoding="utf-8")
    try:
        with open(bytes(directory) + b"/bad\xff.txt", "wb") as f:
            f.write(b"synthetic\n")
    except OSError:
        pytest.skip("файловая система не допускает имя файла не в UTF-8")
    terms = tmp_path / "terms.txt"
    terms.write_text(NOTE, encoding="utf-8")
    assert cli(snapshot.main, directory, "--source-name", "s", "--url", "https://example.invalid/", "--license-file",
               terms, "--retrieved-at", T1, "--synthetic") == 2
    assert "D_SNAPSHOT" in capsys.readouterr().err and not (directory / "manifest.json").exists()


@pytest.mark.parametrize("path", ["../snapshot_1_terms.txt", "/etc/hostname", "sub/../synthetic_source.txt"])
def test_manifest_path_leaving_the_snapshot_directory_is_refused(tmp_path, snap, capsys, path):
    doc = load(snap.manifest)
    doc["files"][0]["path"] = path
    edited = tmp_path / "edited_manifest.json"
    edited.write_text(json.dumps(doc), encoding="utf-8")
    out = tmp_path / "observations.json"
    assert cli(convert.main, snap.tidy, "--manifest", edited, "--snapshot-dir", snap.directory, "--availability",
               "retrieved_at", "--synthetic", "-o", out) == 2
    assert "D_MANIFEST" in capsys.readouterr().err and not out.exists()


# ---------- конвертер ----------

def test_one_observation_per_row_in_row_order(tmp_path, snap):
    doc = converted(tmp_path, snap, "--availability", "retrieved_at")
    assert (doc["schema_version"], doc["stream"], doc["direction"]) == ("0.3.0", "w1", "out")
    records = doc["records"]
    assert len(records) == len(snap.rows) == 8
    assert len({r["id"] for r in records}) == len(records)
    for rec, src in zip(records, snap.rows):
        assert rec["type"] == "observation"
        assert rec["entity"] == {"product": src["product"], "region": src["region"]}
        assert rec["observed_period"] == {"start": src["period_start"], "end": src["period_end"]}
        assert (rec["variable"], rec["value"], rec["unit"]) == (src["variable"], int(src["value"]), src["unit"])
        assert (rec["revision"], rec["supersedes"], rec["category"], rec["uncertainty"]) == (0, None, None, None)
        assert rec["content_hash"] == content_hash(rec)


def test_rerun_is_byte_identical(tmp_path, snap):
    converted(tmp_path, snap, "--availability", "published_at", name="first.json")
    converted(tmp_path, snap, "--availability", "published_at", name="second.json")
    assert (tmp_path / "first.json").read_bytes() == (tmp_path / "second.json").read_bytes()


def test_raw_ref_is_found_in_snapshot_and_hash_matches(tmp_path, snap):
    doc = converted(tmp_path, snap, "--availability", "retrieved_at")
    manifest = load(snap.manifest)
    in_manifest = {f["path"]: f["sha256"] for f in manifest["files"]}
    for rec, src in zip(doc["records"], snap.rows):
        file, _, locator = rec["raw_ref"]["locator"].partition("#")
        assert rec["raw_ref"]["sha256"] == in_manifest[file] == sha(snap.directory / file)
        # условность тестов: указатель line:N — номер строки синтетического исходного файла
        line = (snap.directory / file).read_text(encoding="utf-8").splitlines()[int(locator.removeprefix("line:")) - 1]
        assert line == f"synthetic value {src['value']} {src['unit']}"
        assert rec["source"] == {"name": manifest["source"]["name"], "ref": manifest["source"]["url"],
                                 "license": f"{manifest['license']['file']} {manifest['license']['sha256']}"}
        assert rec["retrieved_at"] == manifest["retrieved_at"]


@pytest.mark.parametrize("rule_args", [
    ["--availability", "published_at"],
    ["--availability", "declared_lag", "--declared-lag-days", "3"],
    ["--availability", "retrieved_at"],
])
def test_each_availability_basis_passes_the_validator(tmp_path, snap, rule_args):
    doc = converted(tmp_path, snap, *rule_args)
    assert [str(i) for i in validate(doc)] == []
    basis = rule_args[1]
    for rec, src in zip(doc["records"], snap.rows):
        assert rec["availability_basis"] == basis
        assert rec["published_at"] == src["published_at"] + "T23:59:59Z"   # дата из строки сохранена при любом основании
        if basis == "published_at":
            assert rec["available_at"] == rec["published_at"] and rec["declared_lag_days"] is None
        elif basis == "declared_lag":
            due = date.fromisoformat(src["period_end"]) + timedelta(days=3)
            assert rec["available_at"] == due.isoformat() + "T23:59:59Z" and rec["declared_lag_days"] == 3
        else:
            assert rec["available_at"] == rec["retrieved_at"] == T1 and rec["declared_lag_days"] is None


def test_published_at_is_refused_when_a_row_has_no_publication_date(tmp_path, capsys):
    rows = base_rows()
    rows[2]["published_at"] = ""
    snap = make_snapshot(tmp_path, "snapshot_1", rows, T1)
    out = tmp_path / "observations.json"
    assert cli(convert.main, snap.tidy, "--manifest", snap.manifest, "--availability", "published_at",
               "--synthetic", "-o", out) == 2
    err = capsys.readouterr().err
    assert "D_AVAIL" in err and "строка 4" in err      # строка 1 — заголовок
    assert not out.exists()
    # основание retrieved_at применимо всегда; отсутствующая дата публикации остаётся null
    doc = converted(tmp_path, snap, "--availability", "retrieved_at")
    assert doc["records"][2]["published_at"] is None and validate(doc) == []


def test_declared_lag_only_with_explicit_parameter(tmp_path, snap, capsys):
    out = tmp_path / "observations.json"
    base = [snap.tidy, "--manifest", snap.manifest, "--synthetic", "-o", out]
    assert cli(convert.main, *base, "--availability", "declared_lag") == 2
    assert cli(convert.main, *base, "--availability", "retrieved_at", "--declared-lag-days", "3") == 2
    assert cli(convert.main, *base, "--availability", "declared_lag", "--declared-lag-days", "-1") == 2
    assert capsys.readouterr().err.count("D_USAGE") == 3
    # лаг, по которому значение «доступно» позже, чем снимок его уже содержал, противоречит снимку
    assert cli(convert.main, *base, "--availability", "declared_lag", "--declared-lag-days", "400") == 2
    # дата публикации строки позже срока по объявленному лагу: лаг опровергнут самой строкой
    assert cli(convert.main, *base, "--availability", "declared_lag", "--declared-lag-days", "1") == 2
    assert "D_AVAIL" in capsys.readouterr().err
    assert not out.exists()


def test_period_not_finished_at_retrieval_is_refused(tmp_path, capsys):
    rows = [row("region_a", 9, "20000", published=None), row("region_a", 10, "20100", published=None)]
    assert rows[1]["period_end"] == "2026-11-22"         # снимок получен 2026-11-12, период ещё не закончился
    snap = make_snapshot(tmp_path, "snapshot_1", rows, T1)
    out = tmp_path / "observations.json"
    assert cli(convert.main, snap.tidy, "--manifest", snap.manifest, "--availability", "retrieved_at",
               "--synthetic", "-o", out) == 2
    assert "D_AVAIL" in capsys.readouterr().err and not out.exists()


def test_date_only_moment_is_an_upper_bound_capped_by_retrieval(tmp_path):
    rows = [
        row("region_a", 0, "20000", published="2026-09-15"),                # только дата -> конец суток UTC
        row("region_a", 1, "20100", published="2026-09-22T06:30:00Z"),      # полная метка -> как есть
        row("region_a", 8, "20200", published="2026-11-12"),                # опубликовано в день получения снимка
    ]
    snap = make_snapshot(tmp_path, "snapshot_1", rows, T1)
    doc = converted(tmp_path, snap, "--availability", "published_at")
    assert [r["published_at"] for r in doc["records"]] == ["2026-09-15T23:59:59Z", "2026-09-22T06:30:00Z", T1]
    assert validate(doc) == []
    lag = converted(tmp_path, snap, "--availability", "declared_lag", "--declared-lag-days", "4", name="lag.json")
    assert rows[2]["period_end"] == "2026-11-08"          # срок по лагу 2026-11-12 совпал с днём получения
    assert lag["records"][2]["available_at"] == T1 and validate(lag) == []


def test_publication_after_retrieval_is_refused(tmp_path, capsys):
    snap = make_snapshot(tmp_path, "snapshot_1", [row("region_a", 0, "20000", published="2026-11-13")], T1)
    out = tmp_path / "observations.json"
    for rule in ("published_at", "retrieved_at"):
        assert cli(convert.main, snap.tidy, "--manifest", snap.manifest, "--availability", rule,
                   "--synthetic", "-o", out) == 2
    assert capsys.readouterr().err.count("D_AVAIL") == 2 and not out.exists()


def test_synthetic_is_marked_only_by_explicit_flag(tmp_path, capsys):
    # Снимок без пометки: конвертер не угадывает происхождение данных. Выход остаётся во временном каталоге теста.
    plain = make_snapshot(tmp_path, "unmarked", base_rows(), T1, synthetic=False)
    unflagged = converted(tmp_path, plain, "--availability", "retrieved_at", name="unflagged.json", synthetic=False)
    assert {(r["synthetic"], r["method"]) for r in unflagged["records"]} == {(False, "published_statistic")}
    flagged = converted(tmp_path, plain, "--availability", "retrieved_at", name="flagged.json")
    assert {(r["synthetic"], r["method"]) for r in flagged["records"]} == {(True, "synthetic_generator")}

    # Снимок, помеченный синтетическим, без флага не конвертируется: синтетика не выдаётся за реальные данные.
    marked = make_snapshot(tmp_path, "marked", base_rows(), T1)
    out = tmp_path / "must_not_exist.json"
    assert cli(convert.main, marked.tidy, "--manifest", marked.manifest, "--availability", "retrieved_at", "-o", out) == 2
    # Синтетика в каталог передач не записывается даже с флагом.
    handoffs = tmp_path / "handoffs" / "w1"
    handoffs.mkdir(parents=True)
    assert cli(convert.main, marked.tidy, "--manifest", marked.manifest, "--availability", "retrieved_at",
               "--synthetic", "-o", handoffs / "observations.json") == 2
    assert capsys.readouterr().err.count("D_SYNTHETIC") == 2
    assert not out.exists() and list(handoffs.iterdir()) == []


def test_source_file_replaced_after_snapshot_is_detected(tmp_path, snap, capsys):
    out = tmp_path / "observations.json"
    args = [snap.tidy, "--manifest", snap.manifest, "--availability", "retrieved_at", "--synthetic", "-o", out]
    source = snap.directory / SOURCE_FILE
    original = source.read_bytes()

    source.write_bytes(original.replace(b"20000", b"20001"))       # тот же размер, другое содержимое
    assert cli(convert.main, *args) == 2
    err = capsys.readouterr().err
    assert "D_TAMPER" in err and SOURCE_FILE in err and not out.exists()

    source.unlink()                                                # файл исчез
    assert cli(convert.main, *args) == 2
    assert "D_TAMPER" in capsys.readouterr().err and not out.exists()

    source.write_bytes(original)                                   # возвращён исходный файл — конвертация проходит
    assert cli(convert.main, *args) == 0


def test_manifest_kept_outside_the_snapshot_directory(tmp_path, snap, capsys):
    outside = tmp_path / "manifests"
    outside.mkdir()
    manifest = outside / "snapshot_1.json"
    assert cli(snapshot.main, snap.directory, "--source-name", "synthetic_pipeline_check", "--url",
               "https://example.invalid/synthetic", "--license-file", tmp_path / "snapshot_1_terms.txt",
               "--retrieved-at", T1, "--synthetic", "-o", manifest) == 0
    out = tmp_path / "observations.json"
    args = [snap.tidy, "--manifest", manifest, "--availability", "retrieved_at", "--synthetic", "-o", out]
    assert cli(convert.main, *args) == 2                 # рядом с манифестом файлов снимка нет
    assert "D_TAMPER" in capsys.readouterr().err and not out.exists()
    assert cli(convert.main, *args, "--snapshot-dir", snap.directory) == 0
    # тот же манифест в каталоге снимка даёт побайтно тот же выход: пути в выход не попадают
    converted(tmp_path, snap, "--availability", "retrieved_at", name="default_place.json")
    assert out.read_bytes() == (tmp_path / "default_place.json").read_bytes()


def test_row_pointing_outside_the_manifest_is_refused(tmp_path, capsys):
    rows = base_rows()
    rows[0]["source_file"] = "not_in_snapshot.txt"
    snap = make_snapshot(tmp_path, "snapshot_1", rows, T1)
    out = tmp_path / "observations.json"
    assert cli(convert.main, snap.tidy, "--manifest", snap.manifest, "--availability", "retrieved_at",
               "--synthetic", "-o", out) == 2
    assert "D_RAW_REF" in capsys.readouterr().err and not out.exists()


def test_duplicate_points_stop_the_converter(tmp_path, capsys):
    rows = base_rows() + [row("region_a", 1, "29999")]
    snap = make_snapshot(tmp_path, "snapshot_1", rows, T1)
    out = tmp_path / "observations.json"
    assert cli(convert.main, snap.tidy, "--manifest", snap.manifest, "--availability", "retrieved_at",
               "--synthetic", "-o", out) == 2
    err = capsys.readouterr().err
    assert "D_DUPLICATE" in err and "строки 3, 10" in err and not out.exists()


@pytest.mark.parametrize("field,value", [
    ("value", "20 000"), ("value", "20000,5"), ("value", "2e4"), ("value", "nan"), ("value", ""),
    ("value", "0.1234567890123456789"),
    ("period_start", "2026-9-7"), ("period_end", "2026-02-30"), ("period_end", "2026-09-01"),
    ("period_start", "0206-09-14"), ("period_end", "9999-12-31"), ("published_at", "2206-09-22"),
    ("region", " region_a"), ("product", ""), ("unit", "UZS\tкг"), ("variable", "café"),
    ("source_file", "../outside.txt"), ("source_file", "/abs/file.txt"), ("published_at", "15.09.2026"),
])
def test_flat_file_reader_refuses_ambiguous_cells(tmp_path, snap, capsys, field, value):
    rows = base_rows()
    for n, r in enumerate(rows, start=2):
        r.update(source_file=SOURCE_FILE, source_locator=f"line:{n}")
    rows[1][field] = value
    write_tidy(snap.tidy, rows)
    out = tmp_path / "observations.json"
    assert cli(convert.main, snap.tidy, "--manifest", snap.manifest, "--availability", "retrieved_at",
               "--synthetic", "-o", out) == 2
    err = capsys.readouterr().err
    assert "D_TIDY" in err and "строка 3" in err and field.split("_")[0] in err and not out.exists()


@pytest.mark.parametrize("content", [
    b"",
    b"\xef\xbb\xbf" + ",".join(COLUMNS).encode() + b"\n",
    ",".join(COLUMNS).encode() + b"\n",
    ",".join(COLUMNS[:-1]).encode() + b"\n",
    ",".join(COLUMNS).encode() + b",extra\n",
    ",".join(COLUMNS).encode() + b"\n\xff\xfe\n",
    ",".join(COLUMNS).encode() + b"\na,b,c\n",
])
def test_flat_file_reader_refuses_malformed_files(tmp_path, snap, capsys, content):
    snap.tidy.write_bytes(content)
    assert cli(quality.main, snap.tidy) == 2
    assert "D_TIDY" in capsys.readouterr().err


# ---------- сравнение двух снимков ----------

def second_snapshot(tmp_path: Path) -> Snap:
    """Второй снимок: одно значение изменено, одна точка исчезла, одна новая неделя добавлена."""
    rows = base_rows()
    rows[1]["value"] = "20999"                       # region_a, неделя 1: было 20100
    del rows[7]                                      # region_b, неделя 3 исчезла
    rows.append(row("region_a", 4, "20400"))         # новая неделя
    return make_snapshot(tmp_path, "snapshot_2", rows, T2)


def test_changed_value_in_second_snapshot_becomes_a_revision(tmp_path, snap):
    second = second_snapshot(tmp_path)
    # передача первого снимка: основание published_at, чтобы было видно, что у ревизии основание своё
    first_doc = converted(tmp_path, snap, "--availability", "published_at", name="first_observations.json")
    first_path = tmp_path / "first_observations.json"
    report_path, revisions_path = tmp_path / "diff.json", tmp_path / "revisions.json"
    assert cli(diff.main, snap.tidy, second.tidy, "-o", report_path,
               *revision_args(snap, first_path, second, revisions_path)) == 0
    report = load(report_path)
    assert report["counts"] == {"unchanged": 6, "changed": 1, "added": 1, "removed": 1, "published_at_changed": 0}

    old = first_doc["records"][1]
    change = report["changed"][0]
    assert (change["region"], change["period_start"], change["what_changed"]) == ("region_a", "2026-09-14", ["value"])
    assert change["previous"] == {"observation_id": old["id"], "revision": 0, "value": 20100, "unit": UNIT,
                                  "published_at": "2026-09-22", "source_file": SOURCE_FILE,
                                  "source_locator": "line:3", "line": 3}
    assert (change["current"]["revision"], change["current"]["supersedes"], change["current"]["value"]) == (1, old["id"], 20999)
    assert [(e["region"], e["period_start"]) for e in report["added"]] == [("region_a", "2026-10-05")]
    assert [(e["region"], e["period_start"]) for e in report["removed"]] == [("region_b", "2026-09-28")]

    # передача ревизий самодостаточна по ссылкам (Q8): замещаемое наблюдение идёт в ней же, перед ревизией
    revisions = load(revisions_path)
    assert [str(i) for i in validate(revisions)] == []
    superseded, rev = revisions["records"]
    assert superseded == old                                  # копия из передачи первого снимка, без изменений
    assert superseded["availability_basis"] == "published_at" and superseded["retrieved_at"] == T1
    assert (rev["id"], rev["revision"], rev["supersedes"], rev["value"]) == (change["current"]["observation_id"], 1, old["id"], 20999)
    # ревизия доступна с момента получения второго снимка и ссылается на его исходный файл
    assert (rev["availability_basis"], rev["available_at"], rev["retrieved_at"]) == ("retrieved_at", T2, T2)
    assert rev["raw_ref"]["sha256"] == sha(second.directory / SOURCE_FILE) != old["raw_ref"]["sha256"]
    info = report["revision_records"]
    assert (info["sha256"], info["records"], info["revisions"], info["superseded_included"]) == (sha(revisions_path), 2, 1, 1)
    assert (info["first_observations"], info["first_observations_sha256"]) == (first_path.name, sha(first_path))
    # без замещаемого наблюдения та же ревизия валидатор не проходит: ссылка ведёт за пределы передачи
    assert {i.code for i in validate({**revisions, "records": [rev]})} == {"E_REF"}

    # слияние с передачей первого снимка: общая запись совпадает полностью, поэтому берётся один раз
    known = {r["id"]: r for r in first_doc["records"]}
    assert all(known[r["id"]] == r for r in revisions["records"] if r["id"] in known)
    combined = {**first_doc, "records": first_doc["records"] + [r for r in revisions["records"] if r["id"] not in known]}
    assert validate(combined) == []
    swapped = json.loads(json.dumps(combined))
    swapped["records"][-1]["revision"] = 0
    swapped["records"][-1]["content_hash"] = content_hash(swapped["records"][-1])
    assert {i.code for i in validate(swapped)} == {"E_AVAIL"}


def test_revision_handoff_needs_the_first_handoff_that_matches_the_first_flat_file(tmp_path, snap, capsys):
    second = second_snapshot(tmp_path)
    out = tmp_path / "revisions.json"
    good = tmp_path / "first_observations.json"
    converted(tmp_path, snap, "--availability", "retrieved_at", name=good.name)

    def refused(first_observations: Path, code: str, *fragments: str) -> None:
        capsys.readouterr()
        assert cli(diff.main, snap.tidy, second.tidy, *revision_args(snap, first_observations, second, out)) == 2
        err = capsys.readouterr().err
        assert code in err and all(f in err for f in fragments), err
        assert not out.exists()

    # передача получена из другого плоского файла: одно значение иное, исходный файл другой
    rows = base_rows()
    rows[5]["value"] = "20777"
    other = make_snapshot(tmp_path, "other_first", rows, T1)
    converted(tmp_path, other, "--availability", "retrieved_at", name="other.json")
    refused(tmp_path / "other.json", "D_BASE", "строка 7", "значение", "хеш исходного файла")

    # передача того же содержания, но снимок получен в другое время
    later = make_snapshot(tmp_path, "later_first", base_rows(), "2026-11-13T09:00:00Z")
    converted(tmp_path, later, "--availability", "retrieved_at", name="later.json")
    refused(tmp_path / "later.json", "D_BASE", "время получения")

    # в передаче нет наблюдения для строки первого плоского файла
    doc = load(good)
    partial = tmp_path / "partial.json"
    partial.write_text(json.dumps({**doc, "records": doc["records"][:-1]}, ensure_ascii=False), encoding="utf-8")
    refused(partial, "D_BASE", "строка 9", "нет наблюдения")

    # передача, не проходящая валидатор: значение исправлено без пересчёта хеша записи
    edited = json.loads(json.dumps(doc))
    edited["records"][1]["value"] = 1
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps(edited, ensure_ascii=False), encoding="utf-8")
    refused(broken, "D_CONTRACT", "E_HASH")

    # не JSON
    (tmp_path / "text.json").write_text("не передача", encoding="utf-8")
    refused(tmp_path / "text.json", "D_BASE")

    # без передачи первого снимка записи ревизий не создаются
    assert cli(diff.main, snap.tidy, second.tidy, "--first-manifest", snap.manifest, "--manifest", second.manifest,
               "--records-out", out, "--synthetic") == 2
    assert "D_USAGE" in capsys.readouterr().err and not out.exists()

    # исходная передача по-прежнему подходит
    assert cli(diff.main, snap.tidy, second.tidy, *revision_args(snap, good, second, out)) == 0


def test_point_already_revised_in_the_first_handoff_is_not_revised_again(tmp_path, snap, capsys):
    second = second_snapshot(tmp_path)
    first_path = tmp_path / "first_observations.json"
    first_doc = converted(tmp_path, snap, "--availability", "retrieved_at", name=first_path.name)
    revisions_path = tmp_path / "revisions.json"
    assert cli(diff.main, snap.tidy, second.tidy, *revision_args(snap, first_path, second, revisions_path)) == 0
    # «действующие наблюдения» после первого сравнения: передача первого снимка и ревизия
    revision = load(revisions_path)["records"][1]
    live = tmp_path / "live.json"
    live.write_text(json.dumps({**first_doc, "records": first_doc["records"] + [revision]}, ensure_ascii=False),
                    encoding="utf-8")
    assert validate(load(live)) == []
    out = tmp_path / "second_round.json"
    assert cli(diff.main, snap.tidy, second.tidy, *revision_args(snap, live, second, out)) == 2
    err = capsys.readouterr().err
    assert "D_BASE" in err and "уже замещено" in err and "строка 3" in err and not out.exists()


def test_diff_report_without_manifest_and_equal_numbers_written_differently(tmp_path, snap, capsys):
    rows = base_rows()
    rows[0]["value"] = "20000.0"                     # то же число в другой записи — не ревизия
    rows[5]["unit"] = "UZS/л"                        # смена единицы — ревизия
    rows[6]["published_at"] = "2026-10-01"           # сменилась только дата публикации
    second = make_snapshot(tmp_path, "snapshot_2", rows, T2)
    report = stdout_json(capsys, diff.main, snap.tidy, second.tidy)
    assert report["counts"] == {"unchanged": 7, "changed": 1, "added": 0, "removed": 0, "published_at_changed": 1}
    assert report["changed"][0]["what_changed"] == ["unit"] and report["revision_records"] is None
    assert report["first"]["sha256"] == sha(snap.tidy) and report["second"]["sha256"] == sha(second.tidy)
    assert stdout_json(capsys, diff.main, snap.tidy, snap.tidy)["counts"]["changed"] == 0
    assert cli(diff.main, snap.tidy, second.tidy, "--records-out", tmp_path / "r.json") == 2   # нужны передача и манифесты
    assert "D_USAGE" in capsys.readouterr().err and not (tmp_path / "r.json").exists()


def test_diff_detects_tampered_second_snapshot_and_duplicates(tmp_path, snap, capsys):
    second = second_snapshot(tmp_path)
    converted(tmp_path, snap, "--availability", "retrieved_at", name="first_observations.json")
    (second.directory / SOURCE_FILE).write_text("подмена\n", encoding="utf-8")
    out = tmp_path / "revisions.json"
    args = revision_args(snap, tmp_path / "first_observations.json", second, out)
    assert cli(diff.main, snap.tidy, second.tidy, *args) == 2
    assert "D_TAMPER" in capsys.readouterr().err and not out.exists()
    write_tidy(second.tidy, second.rows + [second.rows[0]])
    assert cli(diff.main, snap.tidy, second.tidy) == 2
    assert "D_DUPLICATE" in capsys.readouterr().err


def test_revisions_are_built_only_from_the_earlier_snapshot_to_the_later(tmp_path, snap, capsys):
    second = second_snapshot(tmp_path)
    out = tmp_path / "revisions.json"
    first_obs, second_obs = tmp_path / "first_observations.json", tmp_path / "second_observations.json"
    converted(tmp_path, snap, "--availability", "retrieved_at", name=first_obs.name)
    converted(tmp_path, second, "--availability", "retrieved_at", name=second_obs.name)
    capsys.readouterr()
    # файлы, передачи и манифесты перепутаны местами: «второй» снимок получен раньше «первого»
    assert cli(diff.main, second.tidy, snap.tidy, *revision_args(second, second_obs, snap, out)) == 2
    err = capsys.readouterr().err
    assert "D_USAGE" in err and T1 in err and T2 in err and not out.exists()
    # манифест без --synthetic для помеченного снимка: синтетика не становится ревизией реальных данных
    assert cli(diff.main, snap.tidy, second.tidy, *revision_args(snap, first_obs, second, out)[:-1]) == 2
    assert "D_SYNTHETIC" in capsys.readouterr().err and not out.exists()
    # снимки с разной пометкой синтетики в одну цепочку ревизий не соединяются
    unmarked = make_snapshot(tmp_path, "unmarked_first", base_rows(), "2026-11-05T09:00:00Z", synthetic=False)
    unmarked_obs = tmp_path / "unmarked_observations.json"
    converted(tmp_path, unmarked, "--availability", "retrieved_at", name=unmarked_obs.name, synthetic=False)
    assert cli(diff.main, unmarked.tidy, second.tidy, *revision_args(unmarked, unmarked_obs, second, out)) == 2
    assert "D_SYNTHETIC" in capsys.readouterr().err and not out.exists()


# ---------- отчёт о качестве ----------

def planted_rows() -> list[dict]:
    rows = base_rows()
    del rows[2]                                              # region_a: пропущена неделя 2
    rows.append(row("region_a", 1, "20150"))                 # region_a: дубль недели 1 с другим значением
    rows.append(row("region_b", 0, "20050"))                 # region_b: точный дубль недели 0
    rows[-3]["unit"] = "UZS/л"                               # region_b: смена единицы на неделе 3
    rows.append(row("region_c", 0, "20000"))
    rows.append(row("region_c", 1, "95000"))                 # region_c: скачок, который ловит только объявленное правило
    return rows


def test_quality_report_finds_planted_gap_duplicate_and_unit_change(tmp_path, capsys):
    snap = make_snapshot(tmp_path, "snapshot_1", planted_rows(), T1)
    before = snap.tidy.read_bytes()
    q = stdout_json(capsys, quality.main, snap.tidy)
    assert snap.tidy.read_bytes() == before and q["input_modified"] is False
    assert q["input"] == {"file": snap.tidy.name, "sha256": sha(snap.tidy), "rows": 11}
    assert q["rules"]["gap"]["name"] == "contiguous"

    assert q["gaps"] == [{
        "product": PRODUCT, "region": "region_a", "variable": "retail_price",
        "after_period": {"start": "2026-09-14", "end": "2026-09-20"},
        "before_period": {"start": "2026-09-28", "end": "2026-10-04"},
        "missing_from": "2026-09-21", "missing_to": "2026-09-27", "missing_days": 7, "missing_periods": 1,
    }]
    dup = {(d["region"], d["period"]["start"]): d for d in q["duplicates"]}
    assert set(dup) == {("region_a", "2026-09-14"), ("region_b", "2026-09-07")}
    assert dup[("region_a", "2026-09-14")]["kind"] == "conflicting"
    assert [r["value"] for r in dup[("region_a", "2026-09-14")]["rows"]] == [20100, 20150]
    assert [r["line"] for r in dup[("region_a", "2026-09-14")]["rows"]] == [3, 9]
    assert dup[("region_b", "2026-09-07")]["kind"] == "identical"
    assert q["unit_changes"] == [{
        "product": PRODUCT, "region": "region_b", "variable": "retail_price", "units": [UNIT, "UZS/л"],
        "changes": [{"period": {"start": "2026-09-28", "end": "2026-10-04"}, "line": 8, "from": UNIT, "to": "UZS/л"}],
    }]
    # неделя 2 есть у region_b, но не у region_a; у region_c нет недель 2 и 3
    absent = {a["region"]: [p["start"] for p in a["absent_periods"]] for a in q["absent_elsewhere"]}
    assert absent == {"region_a": ["2026-09-21"], "region_c": ["2026-09-21", "2026-09-28"]}
    assert q["counts"] == {"rows": 11, "series": 3, "gaps": 1, "irregular": 0, "series_with_absent_periods": 2,
                           "duplicates": 2, "unit_changes": 1, "outliers": None}
    # правило выбросов не объявлено — проверка не выполнялась, и это записано, а не выдано за «выбросов нет»
    assert q["outliers"]["status"] == "not_checked" and q["rules"]["outlier"] is None


def test_outliers_only_by_declared_rule(tmp_path, capsys):
    snap = make_snapshot(tmp_path, "snapshot_1", planted_rows(), T1)
    assert cli(quality.main, snap.tidy, "--outlier-rule", "step_ratio:2", "-o", tmp_path / "q.json") == 0
    q = load(tmp_path / "q.json")
    assert q["rules"]["outlier"]["k"] == "2" and q["outliers"]["status"] == "checked"
    assert [(f["region"], f["direction"], f["previous_value"], f["value"], f["line"]) for f in q["outliers"]["findings"]] == [
        ("region_c", "rise", 20000, 95000, 12)]
    reasons = sorted((n["region"], n["reason"]) for n in q["outliers"]["not_applicable"])
    assert reasons == [("region_a", "duplicate_period"), ("region_a", "duplicate_period"),
                       ("region_b", "duplicate_period"), ("region_b", "unit_change")]
    assert q["counts"]["outliers"] == 1
    for bad in ("step_ratio:1", "step_ratio:0.5", "zscore:3", "step_ratio:"):
        assert cli(quality.main, snap.tidy, "--outlier-rule", bad) == 2
    assert capsys.readouterr().err.count("D_USAGE") == 4


def test_gap_rule_for_point_dated_series_and_irregular_steps(tmp_path, capsys):
    def point(day: str, value: str) -> dict:
        return {"product": PRODUCT, "region": "region_a", "period_start": day, "period_end": day,
                "variable": "cost_index", "value": value, "unit": "USD/т", "published_at": ""}
    rows = [point("2026-09-07", "500"), point("2026-09-14", "505"), point("2026-09-28", "510"),
            point("2026-09-30", "511"), point("2026-10-09", "512")]
    snap = make_snapshot(tmp_path, "snapshot_1", rows, T1)
    q = stdout_json(capsys, quality.main, snap.tidy, "--step-days", "7")
    assert q["rules"]["gap"] == {"name": "step_days", "step_days": 7, "definition": quality.GAP_RULES["step_days"]}
    assert [(g["missing_from"], g["missing_to"], g["missing_periods"]) for g in q["gaps"]] == [
        ("2026-09-21", "2026-09-27", 1),        # пропущена одна неделя
        ("2026-10-07", "2026-10-08", None),     # шаг не кратен неделе: число пропущенных периодов неизвестно
    ]
    assert [(i["kind"], i["period"]["start"]) for i in q["irregular"]] == [("short_step", "2026-09-30")]
    # без объявленного шага ряд с датой-точкой считается по правилу contiguous и это видно в отчёте
    assert stdout_json(capsys, quality.main, snap.tidy)["counts"]["gaps"] == 4
    assert cli(quality.main, snap.tidy, "--step-days", "0") == 2


def test_overlapping_periods_are_reported(tmp_path, capsys):
    rows = base_rows()[:3]
    rows[1]["period_start"] = "2026-09-10"           # перекрывается с неделей 0
    snap = make_snapshot(tmp_path, "snapshot_1", rows, T1)
    q = stdout_json(capsys, quality.main, snap.tidy)
    assert [(i["kind"], i["period"]["start"]) for i in q["irregular"]] == [("overlap", "2026-09-10")]
    assert q["gaps"] == []


# ---------- свойства всего пакета ----------

def test_pipeline_modules_do_not_read_the_clock_or_the_network():
    forbidden = (".now(", ".today(", "utcnow", "time.time", "urllib", "http.client", "socket", "requests")
    modules = [p for p in sorted((ROOT / "mc_data").rglob("*.py")) if "tests" not in p.relative_to(ROOT).parts]
    assert len(modules) >= 15                            # корень пакета и адаптеры; тесты не входят
    for path in modules:
        text = path.read_text(encoding="utf-8")
        assert [f for f in forbidden if f in text] == [], path.name


def test_command_line_end_to_end(tmp_path):
    """Те же шаги через `python -m`: снимок, конвертация, валидатор контрактов, сравнение, качество."""
    def sh(*args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", *map(str, args)], cwd=ROOT, capture_output=True, text=True)

    first = make_snapshot(tmp_path, "snapshot_1", base_rows(), T1)
    second = second_snapshot(tmp_path)
    again = tmp_path / "manifest_again.json"
    p = sh("mc_data.snapshot", first.directory, "--source-name", "synthetic_pipeline_check", "--url",
           "https://example.invalid/synthetic", "--license-file", tmp_path / "snapshot_1_terms.txt",
           "--retrieved-at", T1, "--synthetic", "-o", again)
    assert p.returncode == 0, p.stderr
    assert again.read_bytes() == first.manifest.read_bytes()

    outs = []
    for name in ("run_1.json", "run_2.json"):
        out = tmp_path / name
        p = sh("mc_data.convert", first.tidy, "--manifest", first.manifest, "--availability", "declared_lag",
               "--declared-lag-days", "3", "--synthetic", "-o", out)
        assert p.returncode == 0, p.stderr
        outs.append(out.read_bytes())
    assert outs[0] == outs[1]
    p = sh("mc_contracts.validate", tmp_path / "run_1.json")
    assert (p.returncode, p.stdout.strip()) == (0, "OK")

    p = sh("mc_data.diff", first.tidy, second.tidy, "--first-observations", tmp_path / "run_1.json",
           "--first-manifest", first.manifest, "--manifest", second.manifest, "--records-out",
           tmp_path / "revisions.json", "--synthetic")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["counts"]["changed"] == 1
    assert [r["revision"] for r in load(tmp_path / "revisions.json")["records"]] == [0, 1]
    p = sh("mc_contracts.validate", tmp_path / "revisions.json")
    assert (p.returncode, p.stdout.strip()) == (0, "OK")

    p = sh("mc_data.quality", second.tidy, "--outlier-rule", "step_ratio:1.5")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["outliers"]["status"] == "checked"

    (first.directory / SOURCE_FILE).write_text("подмена\n", encoding="utf-8")
    p = sh("mc_data.convert", first.tidy, "--manifest", first.manifest, "--availability", "retrieved_at",
           "--synthetic", "-o", tmp_path / "after_tamper.json")
    assert p.returncode == 2 and "D_TAMPER" in p.stderr and not (tmp_path / "after_tamper.json").exists()
