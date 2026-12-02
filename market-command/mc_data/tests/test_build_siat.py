"""Тесты сборки набора одной командой на синтетическом файле в формате источника.

ВНИМАНИЕ. Входы синтетические (mc_data/tests/synthetic_siat.py), с теми же ловушками, что в реальном наборе:
кириллическая «М» в ключах периодов, нули как пропуски, разные единицы. Это проверка конвейера, а не данные о ценах.
"""
from __future__ import annotations

import hashlib
import json
import re

import pytest

from mc_contracts.validate import validate
from mc_data import build_siat, siat_datasets
from mc_data.tests import synthetic_siat as syn


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_one_command_builds_every_output_from_the_snapshot(tmp_path):
    root, params = syn.build_root(tmp_path)
    paths = build_siat.build(params, root=root, out_root=root)
    assert set(paths) == {"manifest", "tidy", "journal", "observations", "audit_json", "audit_md", "index", "index_csv",
                          "index_report", "screen_input", "screen_input_report", "build_manifest"}
    observations, index_doc = load(paths["observations"]), load(paths["index"])
    assert validate(observations) == [] and validate(index_doc) == []
    assert len(observations["records"]) == syn.ROWS == 27 and {r["synthetic"] for r in observations["records"]} == {True}
    journal = load(paths["journal"])
    # ловушки формата прошли через сборку: буква в ключах, нули, единицы
    assert journal["counts"]["cyrillic_period_keys"] == 2 and journal["counts"]["missing"] == syn.ZEROS == 9
    assert {p["unit"] for p in journal["products"]} == {"сум/кг", "сум/л", "сум/10 шт"}
    assert load(paths["audit_json"])["mode"] == "full" and load(paths["audit_json"])["counts"]["jumps"] == 12
    values = {(r["basket"], r["month"]): float(r["value"]) for r in __import__("csv").DictReader(
        paths["index_csv"].open(encoding="utf-8", newline=""))}
    for basket, by_month in syn.EXPECTED_INDEX.items():
        for month, expected in by_month.items():
            assert values[(basket, month)] == pytest.approx(expected, rel=1e-12)
    screen = load(paths["screen_input"])
    assert screen["pairs"][0]["input_price"] == syn.EXPECTED_SERIES["Товар Б"] and screen["synthetic"] is True

    manifest = load(paths["build_manifest"])
    assert manifest["parameters"] == params and manifest["dataset"] == "synth"
    assert manifest["raw"]["matches_known_snapshot"] is None and manifest["raw"]["in_repository"] is False
    assert manifest["index_label"] == load(paths["index_report"])["label"] and "3 товара в базовой корзине" in manifest["index_label"]
    assert manifest["viewed_before_declaration"] is True
    assert [s["step"] for s in manifest["steps"]] == ["снимок", "адаптер", "проверка адаптера", "конвертер", "аудит",
                                                       "индекс", "вход скрининга"]
    for name, entry in manifest["outputs"].items():
        data = (root / entry["path"]).read_bytes()
        assert (entry["bytes"], entry["sha256"]) == (len(data), "sha256:" + hashlib.sha256(data).hexdigest()), name
    # сырой файл не изменён, повторная сборка в другой каталог даёт те же байты
    again = build_siat.build(params, root=root, out_root=tmp_path / "again")
    assert all(again[name].read_bytes() == paths[name].read_bytes() for name in paths)


def test_unviewed_dataset_gets_only_format_and_completeness(tmp_path):
    """Набор, оставленный непросмотренным: индекс и динамика цен не считаются, вход скрининга готовится."""
    root, params = syn.build_root(tmp_path)
    params.update(price_analysis=False, viewed_before_declaration=False)
    paths = build_siat.build(params, root=root, out_root=root)
    assert not {"index", "index_csv", "index_report"} & set(paths)
    assert not (root / "synthetic_out" / "siat_synth_index.json").exists()
    audit = load(paths["audit_json"])
    assert audit["mode"] == "completeness_only" and audit["thresholds"]["applied"] is False
    assert audit["counts"]["jumps"] is None and audit["jumps"]["status"] == "not_computed"
    assert audit["suspicious"]["status"] == "not_computed"
    # полнота посчитана: 27 точек из 36, 9 отсутствуют
    assert (audit["counts"]["points"], audit["counts"]["absent_cells"], audit["counts"]["series_with_absent"]) == (27, 9, 4)
    # в отчётах аудита нет ни одного значения цены и ни одного процентного изменения
    for name in ("audit_json", "audit_md"):
        text = paths[name].read_text(encoding="utf-8")
        assert not re.search(r'"pct_change": -?[0-9]', text) and "previous_value" not in text, name
        assert '"value"' not in text and "12.5" not in text, name
    assert "Не считалась" in paths["audit_md"].read_text(encoding="utf-8")
    manifest = load(paths["build_manifest"])
    assert manifest["index_label"] is None and manifest["viewed_before_declaration"] is False
    assert [(s["step"], s["status"]) for s in manifest["steps"]][5] == ("индекс", "skipped")
    assert load(paths["screen_input"])["source"]["viewed_before_declaration"] is False


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """Временный «репозиторий» и запись набора 9327, оставленного непросмотренным (как 1327)."""
    root, params = syn.build_root(tmp_path, dataset="9327")
    raw = root / params["snapshot_dir"] / params["raw_file"]
    incoming = tmp_path / "incoming" / "download.json"
    incoming.parent.mkdir()
    incoming.write_bytes(raw.read_bytes())
    raw.unlink()                                             # сырой файл ещё не в каталоге снимка
    (root / "mc_data" / "declared").mkdir(parents=True)
    (root / "mc_data" / "declared" / "siat_9327.json").write_text(json.dumps(syn.DECLARED, ensure_ascii=False), encoding="utf-8")
    (root / "mc_model").mkdir()
    (root / "mc_model" / "real_pairs.json").write_text(json.dumps(syn.PAIRS, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(build_siat, "ROOT", root)
    monkeypatch.setitem(siat_datasets.DATASETS, "9327", {
        "source_name": "synthetic_siat_check", "title": "синтетика", "declared": "mc_data/declared/siat_9327.json",
        "known_snapshots": [{"sha256": "sha256:" + hashlib.sha256(incoming.read_bytes()).hexdigest(), "bytes": incoming.stat().st_size}],
        "viewed_before_declaration": False, "price_analysis": "after_freeze", "default_snapshot": None})
    return root, incoming


def cli(*args) -> int:
    return syn.cli(build_siat.main, *args)


def test_command_line_for_a_new_dataset(repo, capsys):
    root, incoming = repo
    snapshot = ["--raw", incoming, "--url", "https://example.invalid/sdmx_data_9327.json",
                "--license-file", root / "terms.txt", "--retrieved-at", "2026-11-26T10:00:00Z"]
    assert cli("--dataset", "9327") == 2                                   # снимок не записан: нужны параметры
    assert cli("--dataset", "9327", "--raw", incoming) == 2                # не все параметры снимка
    assert cli("--dataset", "nope") == 2
    assert cli("--dataset", "9327", *snapshot[:-1], "вчера") == 2          # время получения — только явное UTC
    assert capsys.readouterr().err.count("D_USAGE") == 4

    assert cli("--dataset", "9327", *snapshot) == 0
    out = capsys.readouterr().out
    assert "индекс: пропущен" in out and "просмотрено до объявления: нет" in out
    placed = root / "data/raw/siat_9327_20261126/sdmx_data_9327.json"
    assert placed.read_bytes() == incoming.read_bytes()                    # копия байт в байт в каталоге снимка
    manifest = load(root / "evidence/w1/build_siat_9327.json")
    assert manifest["raw"]["matches_known_snapshot"] is True and manifest["parameters"]["price_analysis"] is False
    assert not (root / "handoffs/w1/siat_9327_index.json").exists()
    assert (root / "handoffs/w1/screen_input_9327.json").exists()

    assert cli("--dataset", "9327", "--check") == 0                        # параметры берутся из манифеста сборки
    assert "все 9 файлов совпали с повторной сборкой" in capsys.readouterr().out
    tidy = root / "data/tidy/siat_9327_20261126.csv"
    tidy.write_text(tidy.read_text(encoding="utf-8").replace(",64.0,", ",65.0,", 1), encoding="utf-8")
    assert cli("--dataset", "9327", "--check") == 1                        # правка выходного файла обнаруживается
    assert "ОТЛИЧАЕТСЯ  data/tidy/siat_9327_20261126.csv" in capsys.readouterr().out

    # после заморозки процедуры: явный флаг добавляет индекс и полный аудит
    assert cli("--dataset", "9327", "--price-analysis") == 0
    assert (root / "handoffs/w1/siat_9327_index.json").exists()
    assert load(root / "evidence/w1/data_audit_9327.json")["mode"] == "full"
    assert load(root / "evidence/w1/build_siat_9327.json")["parameters"]["price_analysis"] is True
    assert cli("--dataset", "9327", "--check") == 0
    assert "все 12 файлов совпали" in capsys.readouterr().out


def test_other_file_under_a_known_dataset_is_refused_until_declared_new(repo, capsys):
    root, incoming = repo
    incoming.write_bytes(incoming.read_bytes().replace(b'"2022-M02":200.0', b'"2022-M02":201.0', 1))
    args = ["--dataset", "9327", "--raw", incoming, "--url", "https://example.invalid/sdmx_data_9327.json",
            "--license-file", root / "terms.txt", "--retrieved-at", "2026-11-27T10:00:00Z"]
    assert cli(*args) == 2
    err = capsys.readouterr().err
    assert "D_BUILD" in err and "не совпадает с известными снимками" in err and "verify_raw" in err
    assert not (root / "evidence/w1/build_siat_9327.json").exists()
    assert cli(*args, "--new-snapshot") == 0
    assert load(root / "evidence/w1/build_siat_9327.json")["raw"]["matches_known_snapshot"] is False
    # другой файл под той же датой получения не затирает уже положенный
    incoming.write_bytes(incoming.read_bytes().replace(b'"2022-M02":201.0', b'"2022-M02":202.0', 1))
    assert cli(*args, "--new-snapshot") == 2 and "уже существует с другим содержимым" in capsys.readouterr().err


def test_declared_configurations_for_1327_and_1308_are_valid_and_untouched_by_data():
    """Объявления сделаны до получения файлов: проверяется только их форма и то, что они повторяют объявление 1329."""
    from pathlib import Path

    from mc_data.index import load_declared
    root = Path(build_siat.__file__).resolve().parent.parent
    base, _ = load_declared(root / "mc_data/declared/siat_1329.json")
    for dataset, variable in (("1327", "retail_price_markets"), ("1308", "retail_price_markets_and_stores")):
        entry = siat_datasets.DATASETS[dataset]
        declared, _ = load_declared(root / entry["declared"])
        assert declared["variable"] == variable and declared["absent_code"] == "drop"
        assert declared["baskets"] == base["baskets"] and declared["audit"] == base["audit"]
        assert {k: declared["index"][k] for k in ("function", "base_value", "window_start", "window_end", "base_period")} == {
            k: base["index"][k] for k in ("function", "base_value", "window_start", "window_end", "base_period")}
        assert set(declared["expected_products"]) == {c for b in base["baskets"] for c in b["codes"]}
        assert entry["price_analysis"] == "after_freeze" and entry["default_snapshot"] is None
        assert len(entry["known_snapshots"]) == 1 and entry["known_snapshots"][0]["sha256"].startswith("sha256:")
    assert siat_datasets.DATASETS["1327"]["viewed_before_declaration"] is False
    assert siat_datasets.DATASETS["1308"]["viewed_before_declaration"] is None
    assert siat_datasets.DATASETS["1329"]["viewed_before_declaration"] is True
