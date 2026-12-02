"""Редакция 0.3.0: ручные примеры с ожиданиями (evidence/w7/expectations_0_3_0.json) против mc_verify.

Ожидания и реализация написаны одним исполнителем: тест ловит расхождение кода с ручным выводом, но не доказывает,
что ручной вывод верно прочитал README."""
import hashlib
import json

import pytest

from mc_verify import adversarial030 as A
from mc_verify.canon import canonical
from mc_verify.checker import check_document

from .conftest import ROOT, load


def test_expectations_file_matches_code():
    p = ROOT / "evidence" / "w7" / "expectations_0_3_0.json"
    if not p.exists():
        pytest.skip("ожидания ещё не зафиксированы")
    body = json.loads(p.read_text(encoding="utf-8"))
    assert body["expectations"] == A.EXPECT, "ожидания в коде изменены после фиксации"
    assert body["expectations_sha256"] == "sha256:" + hashlib.sha256(canonical(A.EXPECT)).hexdigest()


@pytest.mark.parametrize("row", A.run(), ids=lambda r: r["case"])
def test_case(row):
    assert row["codes_match_expectation"], row["mc_verify_findings"]
    assert row.get("rule_matches_expectation", True), (row.get("mc_verify_rule"), row.get("mc_verify_list"))


def test_new_fixtures_pass_under_0_3_0_rules():
    for name in ("bundle_valid", "bundle_joint", "bundle_joint_pair", "bundle_joint_resolved", "bundle_proxy", "bundle_noise_limited"):
        p = ROOT / "fixtures" / "valid" / f"{name}.json"
        if not p.exists():
            pytest.skip("фикстуры W0 0.3.0 ещё не скопированы")
        d = json.loads(p.read_text(encoding="utf-8"))
        assert d["schema_version"] == "0.3.0"
        assert check_document(d).findings == [], name


def test_new_fields_rejected_in_0_2_0_document():
    from mc_verify.canon import rehash_records, rechain_journal
    d = load("valid/bundle_valid.json")
    d["schema_version"] = "0.2.0"
    next(r for r in d["records"] if r["type"] == "measurement")["indicator"] = "proxy"
    rehash_records(d)
    rechain_journal(d)
    assert "E_SCHEMA" in {f.code for f in check_document(d).findings}
