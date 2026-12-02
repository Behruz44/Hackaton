"""Командные интерфейсы: python -m mc_proof.run и python -m mc_proof.defects_run."""
from __future__ import annotations

import json
import subprocess
import sys

from mc_contracts.validate import validate
from mc_proof import defects_run, run
from mc_proof.tests.helpers import CLAIM, OCT, ROOT, SEP, W4_IN, variant, w4_in


def cli(*args):
    return subprocess.run([sys.executable, "-m", "mc_proof.run", *args], cwd=ROOT, capture_output=True, text=True)


def scoped_input(tmp_path, doc=None):
    """Вход с областью утверждения во временном файле (фикстура W4 с областью из её текста)."""
    source = tmp_path / "w4.in.scoped.json"
    source.write_text(json.dumps(w4_in() if doc is None else doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return source


def test_module_run_writes_a_valid_handoff_and_repeats_byte_for_byte(tmp_path):
    source = scoped_input(tmp_path)
    first, second = tmp_path / "a.json", tmp_path / "nested" / "b.json"
    proc = cli(str(source), str(first))
    assert proc.returncode == 0, proc.stderr
    assert "clm_price_rise: supported_within_limits" in proc.stdout
    assert cli(str(source), str(second)).returncode == 0
    assert first.read_bytes() == second.read_bytes() == (ROOT / "handoffs" / "w4" / "price_rise.json").read_bytes()
    assert validate(json.loads(first.read_text(encoding="utf-8"))) == []


def test_as_of_option(tmp_path):
    source, target = scoped_input(tmp_path), tmp_path / "out.json"
    assert run.main([str(source), str(target), "--as-of", "2026-11-12T10:00:00Z"]) == 0
    verdict = next(r for r in json.loads(target.read_text(encoding="utf-8"))["records"] if r["type"] == "verdict")
    assert verdict["issued_at"] == "2026-11-12T10:00:00Z"
    assert run.main([str(source), str(tmp_path / "early.json"), "--as-of", "2026-11-01T00:00:00Z"]) == 2
    assert not (tmp_path / "early.json").exists()


def test_trusted_observations_option(tmp_path, capsys):
    def real(recs, doc):
        for oid in (SEP, OCT):
            recs[oid].update(synthetic=False, method="published_statistic")
    doc = variant(real)
    source, target = scoped_input(tmp_path, doc), tmp_path / "out.json"
    trusted = tmp_path / "w1.observations.json"
    trusted.write_text(json.dumps({**doc, "records": [r for r in doc["records"] if r["type"] == "observation"]}, ensure_ascii=False),
                       encoding="utf-8")
    assert run.main([str(source), str(target)]) == 0                             # без доверенной передачи — отказ
    assert "clm_price_rise: non_identifiable" in capsys.readouterr().out
    assert run.main([str(source), str(target), "--trusted-observations", str(trusted)]) == 0
    assert "clm_price_rise: supported_within_limits" in capsys.readouterr().out
    verdict = next(r for r in json.loads(target.read_text(encoding="utf-8"))["records"] if r["type"] == "verdict")
    assert verdict["data_basis"] == "real" and "w1.observations.json" in verdict["axes"]["source_authenticity"]["note"]
    assert str(tmp_path) not in json.dumps(verdict, ensure_ascii=False)          # каталог файла в вердикт не попадает
    assert run.main([str(source), str(target), "--trusted-observations", str(tmp_path / "missing.json")]) == 2


def test_unusable_input_gives_code_2_and_no_file(tmp_path, capsys):
    target = tmp_path / "out.json"
    broken = tmp_path / "broken.json"
    broken.write_text("{не json", encoding="utf-8")
    nan = tmp_path / "nan.json"
    nan.write_text(W4_IN.read_text(encoding="utf-8").replace('"value": 20000', '"value": NaN', 1), encoding="utf-8")
    tampered = tmp_path / "tampered.json"
    tampered.write_text(W4_IN.read_text(encoding="utf-8").replace('"value": 20000', '"value": 20001', 1), encoding="utf-8")
    for source in (broken, nan, tampered, tmp_path / "missing.json"):
        assert run.main([str(source), str(target)]) == 2
        assert not target.exists()
    errors = capsys.readouterr().err
    assert "E_HASH" in errors                                                    # подправленное значение
    assert "E_SCHEMA" in errors and "NaN" in errors                              # нечисло отклоняет валидатор 0.2.3


def test_nothing_to_verify_gives_code_2_and_no_file(tmp_path, capsys):
    def system(recs, doc):
        recs[CLAIM]["stated_by"] = {"kind": "system", "name": "market_command"}
    source, target = tmp_path / "in.json", tmp_path / "out.json"
    source.write_text(json.dumps(variant(system), ensure_ascii=False), encoding="utf-8")
    assert run.main([str(source), str(target)]) == 2
    assert not target.exists()
    captured = capsys.readouterr()
    assert "пропущено" in captured.out and "нет утверждений, подлежащих проверке" in captured.err


def test_defects_run_cli_on_a_small_suite(tmp_path, capsys):
    """Проверяется работа команды; полный набор и побайтное совпадение отчёта — в test_defects.py."""
    report_path, records_path, cases_dir = tmp_path / "report.json", tmp_path / "records.json", tmp_path / "cases"
    args = ["--out", str(report_path), "--records", str(records_path), "--per-class", "8", "--dump-cases", str(cases_dir)]
    assert defects_run.main(args) == 0
    first = report_path.read_bytes(), records_path.read_bytes()
    assert defects_run.main(args) == 0
    assert first == (report_path.read_bytes(), records_path.read_bytes())
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["generator"]["cases_per_class"] == 8 and len(report["classes"]) == 7
    assert all(entry["cases"] == 8 for entry in report["classes"].values()) and report["clean"]["cases"] == 8
    assert validate(json.loads(records_path.read_text(encoding="utf-8"))) == []
    dumped = sorted(cases_dir.glob("*.in.json"))
    assert len(dumped) == 64 and validate(json.loads(dumped[0].read_text(encoding="utf-8"))) == []
    assert "wrong_region: случаев 8" in capsys.readouterr().out
