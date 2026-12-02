import json
import subprocess
import sys

import pytest

from .conftest import ROOT

from mc_verify.mutations import generate


def run(*args):
    return subprocess.run([sys.executable, "-m", "mc_verify.check", *args], cwd=str(ROOT), capture_output=True, text=True)


def test_cli_ok_and_violation():
    p = run("fixtures/valid/bundle_valid.json")
    assert p.returncode == 0 and p.stdout.strip() == "OK"
    p = run("fixtures/invalid/E_BUDGET__executed_measurements_exceed_budget.json")
    assert p.returncode == 1 and p.stdout.startswith("E_BUDGET case/budget: ")


def test_cli_json():
    p = run("--json", "fixtures/invalid/E_HASH__source_reference_tampered.json")
    d = json.loads(p.stdout)
    assert p.returncode == 1 and d["codes"] == ["E_HASH"] and d["rules_not_implemented"]


def test_mutation_generator_size_and_hashes():
    items = generate()
    assert len(items) >= 200
    kinds = {i["kind"] for i in items}
    for k in ("calc_value", "outcome_labels", "hypothesis_state", "verdict_status", "stop_condition", "precondition",
              "threshold", "budget", "available_at", "journal_order", "measurement_availability"):
        assert k in kinds
    from mc_verify.checker import check_document
    for it in items[:120]:
        if it["hashes_recomputed"] and it["journal_rechained"]:
            c = {f.code for f in check_document(it["doc"]).findings}
            assert not ({"E_HASH", "E_JOURNAL_CHAIN"} & c), it["change"]


@pytest.mark.parametrize("name,key", [("differential.json", "unexplained_divergences"), ("mutation_differential.json", "unexplained")])
def test_evidence_has_no_unexplained_divergences(name, key):
    p = ROOT / "evidence" / "w7" / name
    if not p.exists():
        pytest.skip("испытание ещё не запускалось")
    d = json.loads(p.read_text(encoding="utf-8"))
    assert not d[key]


def _real_dir_or_skip():
    from mc_verify.real_check import real_dir
    d = real_dir(ROOT)
    if d is None:
        pytest.skip("нет каталога реальных выходов: ни handoffs_real/ (чистая комната W7), ни handoffs/ с файлами *.json")
    return d


def test_real_handoffs_checked_without_internal_errors():
    from mc_verify.checker import check_file
    d = _real_dir_or_skip()
    files = sorted(d.rglob("*.json"))
    assert files
    for p in files:
        codes = {f.code for f in check_file(p).findings}
        assert "E_INTERNAL" not in codes, p


def test_real_remarks_cover_every_real_file():
    """Замечания написаны для снимка handoffs_real/ чистой комнаты; в общем репозитории (handoffs/) состав файлов другой."""
    from mc_verify.real_check import NOT_RECHECKED, REMARKS, REVIEWED_SHA256
    d = ROOT / "handoffs_real"
    if not d.is_dir():
        pytest.skip("замечания W7 относятся к снимку handoffs_real/ чистой комнаты; в этом дереве его нет")
    files = {str(p.relative_to(d)) for p in d.rglob("*.json")}
    assert files == set(REMARKS) | set(NOT_RECHECKED)
    assert set(REVIEWED_SHA256) == set(REMARKS)


def test_cp_mutations_present():
    items = generate()
    cp = [i for i in items if i["kind"] == "clopper_pearson_large_n"]
    assert len(cp) >= 20
