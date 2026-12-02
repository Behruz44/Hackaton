"""Сборщик финальных наборов: соль из секрета и коммита заморозки, непрозрачные идентификаторы, объёмы устройства.

Закрытый генератор скрытых семейств в репозитории отсутствует; здесь он заменён учебной подделкой с тем же
интерфейсом (FAMILY_SHARES, plan, generate_one) поверх открытого генератора.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from mc_devsim import final_set as fs
from mc_devsim.final_design import F1_CELLS
from mc_devsim.manifest import tree_hash

from .conftest import ROOT

FAKE_HIDDEN = '''
from mc_devsim import generate
from mc_devsim.final_design import HIDDEN_FAMILIES
FAMILY_SHARES = tuple((f, 0.2) for f in HIDDEN_FAMILIES)
def plan(seed, n):
    q = generate.quotas(n, FAMILY_SHARES)
    return [(f, i % 3) for i, f in enumerate(q)]
def generate_one(seed, index, family, noise_level, sid=None):
    doc, t = generate.generate_one(seed, index, "out_of_model:out_of_range", noise_level, sid=sid)
    t["substratum"] = family
    return doc, t
'''
SECRET = "ab" * 32
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("final")
    gen = tmp / "fake_hidden.py"
    gen.write_text(FAKE_HIDDEN, encoding="utf-8")
    man = fs.build(SECRET, COMMIT, gen, tmp / "sets", n1=60, n2=20, secret_sha256=None)
    return tmp, gen, man


def test_counts_ids_and_strata(built):
    tmp, _, man = built
    ids = sorted(p.stem for p in (tmp / "sets" / "inputs").glob("*.json"))
    assert len(ids) == man["scenarios"] == 80 and man["sets"] == {"F1": 60, "F2": 20}
    assert all(i.startswith("fin_") and len(i) == 28 for i in ids)
    text = "".join((tmp / "sets" / "inputs" / f"{i}.json").read_text(encoding="utf-8") for i in ids)
    assert "dev_" not in text and "hid_" not in text            # вход не выдаёт набор, зерно и номер
    truths = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((tmp / "sets" / "truth").glob("*.json"))]
    f1 = [t for t in truths if t["final_set"] == "F1"]
    assert {t["stratum"] for t in f1} <= {"in_family", "contradiction"}   # открытых ячеек out_of_model в F1 нет
    assert {t["stratum"] for t in truths if t["final_set"] == "F2"} == {"out_of_model"}
    assert man["inputs_sha256"] == tree_hash(tmp / "sets" / "inputs")
    assert man["truth_sha256"] == tree_hash(tmp / "sets" / "truth")
    assert man["salt"] == hashlib.sha256((SECRET + COMMIT).encode()).hexdigest()


def test_reproducible_and_bound_to_freeze_commit(built, tmp_path):
    tmp, gen, man = built
    again = fs.build(SECRET, COMMIT, gen, tmp_path / "a", n1=60, n2=20, secret_sha256=None)
    assert (again["inputs_sha256"], again["truth_sha256"]) == (man["inputs_sha256"], man["truth_sha256"])
    other = fs.build(SECRET, COMMIT[::-1], gen, tmp_path / "b", n1=60, n2=20, secret_sha256=None)
    assert other["inputs_sha256"] != man["inputs_sha256"]


def test_secret_precommitment_and_empty_dir(built, tmp_path):
    _, gen, _ = built
    with pytest.raises(SystemExit):
        fs.build(SECRET, COMMIT, gen, tmp_path / "c", n1=10, n2=5)           # чужой секрет: sha256 не совпадает
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "x").write_text("")
    with pytest.raises(SystemExit):
        fs.build(SECRET, COMMIT, gen, tmp_path / "d", n1=10, n2=5, secret_sha256=None)
    with pytest.raises(SystemExit):
        fs.derive("XY" * 32, COMMIT)


def test_volumes_match_design_file():
    d = json.loads((ROOT / "evidence" / "w2" / "final_design.json").read_text(encoding="utf-8"))
    assert d["volumes"]["F1_in_family_set"]["scenarios"] == fs.N_F1 == 40800       # запас по решению W0 (A7)
    v = d["volumes"]["F1_in_family_set"]
    assert v["volume_rule"] == "lower95" and v["in_family"] >= v["n_in_family_needed_for_wrong"]
    assert d["volumes"]["total"] == fs.N_F1 + fs.N_F2
    assert d["volumes"]["F2_hidden_families_set"]["scenarios"] == fs.N_F2
    assert d["precommitment"]["secret_sha256"] == fs.SECRET_SHA256
    assert abs(sum(s for _, s in F1_CELLS) - 1.0) < 1e-12
