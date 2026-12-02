"""Доказательства первой поставки согласованы с файлами: хеши, числа отчёта, формулировки."""
from __future__ import annotations

import hashlib
import json
import re

from mc_proof import axes as ax
from mc_proof.tests.helpers import ROOT

W4_EVIDENCE = ROOT / "evidence" / "w4"
DELIVERY = W4_EVIDENCE / "first_delivery.json"
WAVE3 = W4_EVIDENCE / "wave3.json"
# Формулировки, запрещённые tasks/COMMON.md в отчётах и выходах.
FORBIDDEN_WORDING = (re.compile("ошибок нет"), re.compile("полностью проверен"), re.compile(r"точность\s+\d"))


def sha256(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_first_delivery_is_kept_as_history():
    """first_delivery.json описывает поставку волн 1–2; её отчёт о дефектах сохранён копией defects_report_wave2.json."""
    delivery = json.loads(DELIVERY.read_text(encoding="utf-8"))
    assert delivery["artifacts_sha256"]["evidence/w4/defects_report.json"] == sha256(W4_EVIDENCE / "defects_report_wave2.json")
    old = json.loads((W4_EVIDENCE / "defects_report_wave2.json").read_text(encoding="utf-8"))
    for name, entry in old["classes"].items():
        assert delivery["defects"]["classes"][name] == {
            "cases": entry["cases"], "missed_defects": entry["missed_defects"], "upper_bound_95": entry["upper_bound_95"],
            "upper_bound_calculation_id": entry["upper_bound_calculation_id"]}


def test_wave3_delivery_hashes_match_the_files():
    delivery = json.loads(WAVE3.read_text(encoding="utf-8"))
    listed = delivery["sha256"]
    assert {"handoffs/w4/price_rise.json", "handoffs/w4/real_claims_1329.json", "evidence/w4/defects_report.json",
            "evidence/w4/defects_records.json", "evidence/w4/defects_wave3_report.json",
            "evidence/w4/defects_wave3_records.json", "evidence/w4/real_claims.md", "evidence/w4/baseline_before.json",
            "mc_proof/axes.md"} <= set(listed)
    for rel, digest in listed.items():
        assert sha256(ROOT / rel) == digest, rel


def test_wave3_delivery_repeats_the_report_numbers_exactly():
    delivery = json.loads(WAVE3.read_text(encoding="utf-8"))
    main = json.loads((W4_EVIDENCE / "defects_report.json").read_text(encoding="utf-8"))
    wave3 = json.loads((W4_EVIDENCE / "defects_wave3_report.json").read_text(encoding="utf-8"))
    rows = {(r["suite"], r["name"]): r for r in delivery["defects"]["rows"]}
    for name, entry in main["classes"].items():
        assert rows[("main", name)] == {"suite": "main", "name": name, "cases": entry["cases"],
                                        "missed": entry["missed_defects"], "upper_bound_95": entry["upper_bound_95"]}
    for name, entry in wave3["variants"].items():
        assert rows[("wave3", name)] == {"suite": "wave3", "name": name, "cases": entry["cases"],
                                         "missed": entry["missed_defects"], "upper_bound_95": entry["upper_bound_95"]}
    assert len(rows) == len(main["classes"]) + len(wave3["variants"])


def test_mutation_report_matches_the_current_list_of_mutants():
    from mc_proof.tests import mutation_check
    report = json.loads((W4_EVIDENCE / "mutation_check.json").read_text(encoding="utf-8"))
    assert [r["mutation"] for r in report["results"]] == [label for *_rest, label in mutation_check.MUTANTS]
    assert report["mutants"] == len(mutation_check.MUTANTS)


def test_no_forbidden_wording_in_w4_documents():
    files = [*sorted(W4_EVIDENCE.glob("*.md")), *sorted(W4_EVIDENCE.glob("*.json")),
             *sorted((ROOT / "handoffs" / "w4").glob("*.json")), ROOT / "mc_proof" / "axes.md",
             *sorted((ROOT / "protocol" / "change_requests").glob("*_w4.md"))]
    assert len(files) >= 9
    for path in files:
        text = path.read_text(encoding="utf-8").casefold()
        for pattern in FORBIDDEN_WORDING:
            assert not pattern.search(text), (path.name, pattern.pattern)


def test_handoff_contains_no_legal_assessment():
    doc = json.loads((ROOT / "handoffs" / "w4" / "price_rise.json").read_text(encoding="utf-8"))
    verdicts = [r for r in doc["records"] if r["type"] == "verdict"]
    assert verdicts and all(v["not_a_legal_finding"] is True for v in verdicts)
    written = json.dumps(verdicts, ensure_ascii=False).casefold()
    assert not any(marker in written for marker in ax.LEGAL_MARKERS)
