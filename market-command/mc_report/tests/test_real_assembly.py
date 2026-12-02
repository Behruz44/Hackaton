"""Сквозной пакет из реальных передач потоков и запись о его сборке (evidence/w6/real_assembly.json)."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from collections import Counter

import pytest

from mc_contracts.validate import validate
from mc_report import deliver
from mc_report.trace_check import check_dir

from .helpers import ROOT, SPLIT, STREAMS, load, record, reseal

def _current_inputs() -> bool:
    """Реальные передачи лежат и записаны в текущей версии контрактов (иначе сборка отказывает, и это не дефект сборщика)."""
    from mc_contracts import SCHEMA_VERSION
    if not all((ROOT / rel).is_file() for rel in deliver.REAL_INPUTS):
        return False
    return all(json.loads((ROOT / rel).read_text(encoding="utf-8")).get("schema_version") == SCHEMA_VERSION
               for rel in deliver.REAL_INPUTS)


HAVE_REAL = _current_inputs()
needs_real = pytest.mark.skipif(not HAVE_REAL, reason="реальных передач в версии контрактов 0.3.0 в evidence/w6/real_inputs/ нет")


@needs_real
def test_real_bundle_passes_validator_and_is_reproduced_by_command_line(tmp_path):
    committed = ROOT / deliver.REAL_BUNDLE
    bundle = json.loads(committed.read_text(encoding="utf-8"))
    assert [str(i) for i in validate(bundle)] == []
    out = tmp_path / "bundle_real.json"
    run = subprocess.run([sys.executable, "-m", "mc_report.assemble", *deliver.REAL_INPUTS, "-o", str(out)],
                         cwd=ROOT, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert out.read_bytes() == committed.read_bytes()
    stop = [j for j in bundle["journal"] if j["action"] == "stopped"]
    assert len(stop) == 1 and stop[0]["stop_condition"] == "data_unavailable"
    assert "передача потока W3" in stop[0]["reason"]  # условие остановки взято из передачи, не из параметра


@needs_real
def test_real_report_passes_trace_check():
    result = check_dir(ROOT / deliver.REAL_REPORT, ROOT / deliver.REAL_BUNDLE)
    assert result["problems"] == [] and result["ok"]
    assert result["numbers"] == result["numbers_with_source"] > 0 and result["numbers_without_source"] == 0
    assert result["value_mismatches"] == 0 and result["trace_json"]["consistent"]
    assert result["html"]["consistent_with_markdown"]


@needs_real
def test_real_assembly_record_matches_files():
    doc = json.loads((ROOT / deliver.REAL_RESULT).read_text(encoding="utf-8"))
    assert doc["assembled"] is True and doc["conflicts"] == []
    assert [x["file"] for x in doc["inputs"]] == list(deliver.REAL_INPUTS)
    for x in doc["inputs"]:
        assert x["sha256"] == hashlib.sha256((ROOT / x["file"]).read_bytes()).hexdigest()
        assert x["validator_issues"] == []
    bundle = json.loads((ROOT / deliver.REAL_BUNDLE).read_text(encoding="utf-8"))
    assert doc["bundle"]["sha256"] == hashlib.sha256((ROOT / deliver.REAL_BUNDLE).read_bytes()).hexdigest()
    assert doc["bundle"]["records"] == len(bundle["records"]) == sum(doc["bundle"]["records_by_type"].values())
    assert doc["bundle"]["records_by_type"] == dict(sorted(Counter(r["type"] for r in bundle["records"]).items()))
    assert doc["bundle"]["journal_entries"] == len(bundle["journal"])
    assert doc["validator"]["issues"] == [] and doc["trace_check"]["result"] == "PASS"
    assert doc["trace_check"]["numbers_without_source"] == 0 and doc["trace_check"]["value_mismatches"] == 0
    # записи, пришедшие из нескольких потоков, слиты: в пакете записей меньше, чем в передачах вместе
    merged = len(doc["records_in_several_inputs"])
    assert all(x["identical"] for x in doc["records_in_several_inputs"])
    assert doc["bundle"]["records"] == sum(x["records"] for x in doc["inputs"]) - merged
    assert doc["not_verified"]


def _fake_inputs(tmp_path, monkeypatch, mutate=None):
    """Каталог с тремя передачами из фикстур вместо реальных: проверяет саму запись о сборке."""
    names = []
    for name in SPLIT:
        doc = load(f"streams/{name}")
        if mutate:
            mutate(name, doc)
        rel = f"inputs/{name}"
        (tmp_path / "inputs").mkdir(exist_ok=True)
        (tmp_path / rel).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        names.append(rel)
    monkeypatch.setattr(deliver, "ROOT", tmp_path)
    monkeypatch.setattr(deliver, "REAL_INPUTS", tuple(names))
    return names


def test_assembly_record_for_compatible_inputs(tmp_path, monkeypatch):
    _fake_inputs(tmp_path, monkeypatch)
    files = deliver.produce_real()
    assert set(files) == {deliver.REAL_BUNDLE, deliver.REAL_RESULT, *(f"{deliver.REAL_REPORT}/{n}" for n in
                                                                    ("report.md", "report.html", "trace.json"))}
    doc = json.loads(files[deliver.REAL_RESULT])
    assert doc["assembled"] and doc["validator"]["issues"] == [] and doc["trace_check"]["result"] == "PASS"
    shared = {x["id"] for x in doc["records_in_several_inputs"]}
    assert shared == {"obs_price_a_sep", "obs_price_a_oct", "calc_price_change_a", "ev_prices_a"}
    assert doc["compatibility"]["price_index_in_bundle"] is False


def test_assembly_record_names_conflicting_records_and_fields(tmp_path, monkeypatch):
    def mutate(name, doc):
        if name == "w4.out.json":
            changed = record(doc, "obs_price_a_oct")
            changed["source"]["license"] = "другая лицензия"
            reseal(changed)

    _fake_inputs(tmp_path, monkeypatch, mutate)
    files = deliver.produce_real()
    assert set(files) == {deliver.REAL_RESULT}  # пакет и отчёт не создаются
    doc = json.loads(files[deliver.REAL_RESULT])
    assert doc["assembled"] is False
    assert doc["conflicts"] == [{"id": "obs_price_a_oct", "inputs": ["inputs/w3.out.base.json", "inputs/w4.out.json"],
                                 "identical": False, "differing_fields": ["content_hash", "source"]}]
    assert any("конфликт записей с одним id obs_price_a_oct" in line for line in doc["reason"])


def test_without_real_inputs_nothing_is_produced(tmp_path, monkeypatch):
    monkeypatch.setattr(deliver, "ROOT", tmp_path)
    assert deliver.produce_real() == {}
    shutil.copy(STREAMS / "w4.out.json", tmp_path / "w4.out.json")
    monkeypatch.setattr(deliver, "REAL_INPUTS", ("w4.out.json", "missing.json"))
    assert deliver.produce_real() == {}
