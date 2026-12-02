"""Совместная таблица W2: заголовок файла, проверка надёжности на случайных мирах, загрузка чужого формата."""
from __future__ import annotations

import json

from mc_devsim import joint, joint_check


def test_table_file_matches_model_and_rule():
    doc = json.loads(joint.TABLE_FILE.read_text(encoding="utf-8"))
    assert doc["header"] == joint.header()
    assert set(doc["table"]) == set(joint.table())


def test_no_violation_on_fresh_worlds():
    r = joint_check.check(joint.table(), 3000, seed=99)
    assert r["worlds"] == 3000 and r["violations"] == 0


def test_check_catches_a_planted_gap():
    t = dict(joint.table())
    t["hyp_conduct_up"] = frozenset()          # подложенный пропуск: все миры этой гипотезы — нарушения
    r = joint_check.check(t, 2000, seed=5)
    assert r["violations"] == r["by_hypothesis"]["hyp_conduct_up"]["worlds"] > 0
    assert r["examples"] and r["examples"][0]["hypothesis"] == "hyp_conduct_up"


def test_loader_reads_hypothesis_records_and_compare(tmp_path):
    t = joint.table()
    recs = [{"type": "hypothesis", "id": h,
             "joint_implications": {"variables": ["sales_volume", "retail_price", "margin_share", "upstream_cost"],
                                    "allowed": [[x[2], x[0], x[3], x[1]] for x in sorted(t[h])]}} for h in t]
    p = tmp_path / "w3.json"
    p.write_text(json.dumps({"records": recs}), encoding="utf-8")
    loaded = joint_check.load_table(p)
    assert loaded == t
    assert joint_check.compare(t, loaded)["identical"]
