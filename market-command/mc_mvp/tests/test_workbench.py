"""F9 и реестр функций: самопроверка, заглушки модулей «в разработке», безопасный вызов, журнал без личных данных."""
from __future__ import annotations

import hashlib
import json
import sys
import types

import pytest

from mc_mvp import workbench as wb
from mc_mvp.provenance import ROOT


def test_selfcheck_passes_on_this_repository():
    doc = wb.selfcheck()
    assert doc["result"] == "PASS" and doc["failed"] == []
    frozen = json.loads((ROOT / wb.FREEZE).read_text(encoding="utf-8"))
    assert doc["freeze"]["files"] == len(frozen["files"]) and doc["freeze"]["root"] == frozen["root"]
    assert doc["freeze"]["reason"] == "без изменений"
    assert all(d["present"] and d["result"] == "PASS" for d in doc["data"])
    assert doc["versions"]["core_tag"] == "freeze-core-1.0" and doc["versions"]["core"] == "0.4.0"
    assert {m["function"] for m in doc["modules"]} == set(wb.FUNCTIONS)
    json.dumps(doc, ensure_ascii=False, allow_nan=False)


def fake_root(tmp_path, files: dict[str, bytes], manifest: dict[str, str]):
    (tmp_path / "protocol" / "freeze").mkdir(parents=True)
    (tmp_path / wb.FREEZE).write_text(json.dumps({"name": "x", "files": manifest, "root": "r"}), encoding="utf-8")
    for rel, data in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(data)
    return tmp_path


def test_selfcheck_detects_changed_and_missing_frozen_files(tmp_path):
    good = hashlib.sha256(b"a").hexdigest()
    root = fake_root(tmp_path, {"a.txt": b"changed"}, {"a.txt": good, "b.txt": good})
    doc = wb.selfcheck(root)
    assert doc["result"] == "FAIL" and "freeze" in doc["failed"]
    assert doc["freeze"]["changed"] == ["a.txt"] and doc["freeze"]["missing"] == ["b.txt"]
    assert all(d["result"] == "FAIL" for d in doc["data"])       # данных в поддельном корне нет


def test_selfcheck_without_manifest_fails(tmp_path):
    doc = wb.selfcheck(tmp_path)
    assert doc["result"] == "FAIL" and doc["freeze"]["reason"] == "нет манифеста заморозки"


def test_ready_and_stub_modules():
    states = {m["function"]: m["state"] for m in wb.modules()}
    assert states["F4"] == "ready" and states["F1"] == "ready"     # investigate (эта ветка) и каталог (принят)
    r = wb.stub("F3")
    assert r["status"] == "refused" and r["refusal_kind"] == "in_development" and r["stub"] is True
    assert wb.IN_DEVELOPMENT in r["refusal_reason"] and "screening_live.run" in r["refusal_reason"]


@pytest.fixture
def fake_econ(monkeypatch):
    mod = types.ModuleType("mc_mvp.econ")
    monkeypatch.setitem(sys.modules, "mc_mvp.econ", mod)
    return mod


def test_call_turns_module_failures_into_refusals(fake_econ):
    fake_econ.note = lambda pid: 1 / 0
    r = wb.call("F8", "note", "bread_flour1")
    assert r["status"] == "refused" and r["refusal_kind"] == "module_error" and "ZeroDivisionError" in r["refusal_reason"]
    fake_econ.note = lambda pid: "строка"
    assert wb.call("F8", "note", "x")["refusal_kind"] == "module_error"
    fake_econ.note = lambda pid: {"x": float("nan")}
    assert wb.call("F8", "note", "x")["refusal_kind"] == "module_error"
    fake_econ.note = lambda pid: {"status": "ok", "pair": pid}
    assert wb.call("F8", "note", "x") == {"status": "ok", "pair": "x"}
    assert wb.module("F8") is fake_econ


def test_module_without_declared_call_is_not_ready(fake_econ):
    assert wb.module("F8") is None and wb.call("F8", "note", "x")["stub"] is True


def test_journal_writes_only_form_values(tmp_path):
    j = wb.Journal(tmp_path / "j" / "runs.jsonl")
    assert j.tail() == [] and j.count() == 0
    e = j.append("F4", {"pair": "bread_flour1", "have": "volume", "bad": {"x": 1}}, {"status": "ok"},
                 query={"w.pair": "bread_flour1"})
    assert set(e) == set(wb.Journal.FIELDS) and e["params"] == {"have": "volume", "pair": "bread_flour1"}
    assert e["query"] == {"w.pair": "bread_flour1"}
    j.append("F3", {}, {"status": "refused", "refusal_kind": "in_development"})
    with (tmp_path / "j" / "runs.jsonl").open("a", encoding="utf-8") as f:
        f.write("не json\n")
    rows = j.tail()
    assert [r["function"] for r in rows] == ["F4", "F3"] and j.count() == 3
    text = (tmp_path / "j" / "runs.jsonl").read_text(encoding="utf-8")
    for word in ("127.0.0.1", "Mozilla", "User-Agent", "Host"):
        assert word not in text
