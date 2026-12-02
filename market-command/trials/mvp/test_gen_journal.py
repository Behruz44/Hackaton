"""Тесты сборщика журнала (без вызова продукта): цепочка хешей и жребий пересчитываются независимо."""
from __future__ import annotations

import hashlib
import hmac
import json

from . import gen_journal as gj


def test_chain_and_draw():
    ids = gj.frame_ids(300, "t")
    pos = set(ids[:7])
    j = gj.build("w2_test", ids, pos, 40, 0.05, 1, "cd" * 16)
    prev = "sha256:" + "0" * 64
    for e in j["log"]["entries"]:
        body = {k: v for k, v in e.items() if k != "entry_hash"}
        canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        assert e["prev_hash"] == prev
        assert e["entry_hash"] == "sha256:" + hashlib.sha256(prev.encode() + canon).hexdigest()
        prev = e["entry_hash"]
    key = bytes.fromhex("cd" * 16)
    order = sorted(ids, key=lambda i: (hmac.new(key, i.encode(), hashlib.sha256).digest(), i))
    assert [r["id"] for r in j["results"]["records"]] == order[:40]
    assert j["k"] == sum(1 for i in order[:40] if i in pos)


def test_violations_differ():
    ids = gj.frame_ids(200, "t")
    base = gj.build("p", ids, set(), 20, 0.05, 1, "ab" * 16)
    for v in ("seed_before_frame", "record_replaced", "n_changed_after_results", "two_looks", "chain_broken"):
        assert gj.build("p", ids, set(), 20, 0.05, 1, "ab" * 16, v)["log"] != base["log"] or \
            gj.build("p", ids, set(), 20, 0.05, 1, "ab" * 16, v)["results"] != base["results"]
