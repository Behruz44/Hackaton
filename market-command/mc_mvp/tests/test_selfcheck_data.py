"""T-DATA-5: самопроверка данных на копиях во временном каталоге."""
import json
import shutil

from mc_mvp import selfcheck_data
from mc_mvp.provenance import ROOT
from mc_mvp.tests.test_refresh import ITEMS, _run


def _tree(tmp_path):
    """Временный корень: копия data/raw (манифест без сырого файла) + data/tidy + синтетический снимок."""
    for rel in ("data/raw/siat_1329_20261125/manifest.json", "data/tidy/siat_1329_20261125.csv",
                "protocol/freeze/core_freeze_1_0.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    r, _ = _run(tmp_path, ITEMS, out_root=tmp_path / "data" / "snapshots")
    assert r["status"] == "ok", r
    return tmp_path


def _by_name(rep):
    return {s["name"]: s for s in rep["snapshots"]}


def test_clean_tree_passes_and_raw_outside_git_is_not_fail(tmp_path):
    rep = selfcheck_data.run("2026-12-02", _tree(tmp_path))
    assert rep["status"] == "ok" and rep["failed_snapshots"] == []
    s = _by_name(rep)
    raw = s["siat_1329_20261125"]
    assert raw["status"] == "NOT_VERIFIED" and raw["fail"] == []
    assert raw["not_verified"][0]["file"] == "sdmx_data_1329.json" and "вне git" in raw["not_verified"][0]["note"]
    assert s["2026-12-15"]["status"] == "PASS" and len(s["2026-12-15"]["files"]) == 1


def test_freshness_age_and_gaps(tmp_path):
    rep = selfcheck_data.run("2026-12-02", _tree(tmp_path))
    d = _by_name(rep)["siat_1329_20261125"]["data"]
    assert d["last_month"] == "2026-10" and d["months_behind_as_of"] == 2 and d["series_count"] == 42
    assert d["missing_months_total"] == 7 and d["series_with_missing"] == 2
    arb = next(x for x in d["series"] if x["product"] == "Арбуз")
    assert arb["missing_months"] == ["2025-03", "2025-04", "2026-02", "2026-03", "2026-04"]
    assert selfcheck_data.run("2027-01-02", tmp_path)["snapshots"][0]["data"]["months_behind_as_of"] == 3


def test_replaced_byte_fails_with_file_name(tmp_path):
    root = _tree(tmp_path)
    f = root / "data/snapshots/2026-12-15/raw/sdmx_data_1329.json"
    b = bytearray(f.read_bytes())
    b[-3] ^= 1
    f.write_bytes(bytes(b))
    rep = selfcheck_data.run("2026-12-02", root)
    s = _by_name(rep)["2026-12-15"]
    assert rep["status"] == "FAIL" and rep["failed_snapshots"] == ["2026-12-15"] and s["status"] == "FAIL"
    assert s["fail"][0]["file"] == "sdmx_data_1329.json"


def test_replaced_tidy_and_missing_snapshot_file_fail(tmp_path):
    root = _tree(tmp_path)
    t = root / "data/snapshots/2026-12-15/tidy.csv"
    t.write_bytes(t.read_bytes() + b" ")
    assert any(x["file"] == "tidy.csv" for x in _by_name(selfcheck_data.run("2026-12-02", root))["2026-12-15"]["fail"])
    (root / "data/snapshots/2026-12-15/raw/sdmx_data_1329.json").unlink()
    fails = _by_name(selfcheck_data.run("2026-12-02", root))["2026-12-15"]["fail"]
    assert any(x["file"] == "sdmx_data_1329.json" and "отсутствует" in x["reason"] for x in fails)


def test_real_repo_runs_and_bad_date_refused(capsys):
    assert selfcheck_data.main(["--as-of", "2026-12-02"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ok"
    assert selfcheck_data.run("вчера")["status"] == "refused"
    assert selfcheck_data.main(["--as-of", "32.13.2026"]) == 2


def test_replaced_byte_in_frozen_tidy_fails(tmp_path):
    root = _tree(tmp_path)
    f = root / "data/tidy/siat_1329_20261125.csv"
    b = bytearray(f.read_bytes())
    b[-5] = ord("7") if b[-5] != ord("7") else ord("8")
    f.write_bytes(bytes(b))
    rep = selfcheck_data.run("2026-12-02", root)
    s = _by_name(rep)["siat_1329_20261125"]
    assert rep["status"] == "FAIL" and s["status"] == "FAIL"
    x = s["fail"][0]
    assert x["file"] == "siat_1329_20261125.csv" and x["expected_sha256"] != x["actual_sha256"]


def test_tidy_not_in_freeze_fails(tmp_path):
    root = _tree(tmp_path)
    fr = root / "protocol/freeze/core_freeze_1_0.json"
    doc = json.loads(fr.read_text(encoding="utf-8"))
    del doc["files"]["data/tidy/siat_1329_20261125.csv"]
    fr.write_text(json.dumps(doc), encoding="utf-8")
    s = _by_name(selfcheck_data.run("2026-12-02", root))["siat_1329_20261125"]
    assert s["status"] == "FAIL" and "не входит в заморозку" in s["fail"][0]["reason"]


def test_as_of_before_last_month_refused(tmp_path):
    r = selfcheck_data.run("2026-09-01", _tree(tmp_path))
    assert r["status"] == "refused" and "отрицательный" in r["refusal_reason"]
