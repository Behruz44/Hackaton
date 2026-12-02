"""Statement parsing evaluation (mc_ai.evaluate): offline scoring reproduces the committed result; the records are
real CLI answers from the logged run on the unchanged set. No network."""

from __future__ import annotations

import json

import pytest

from mc_ai import evaluate as ev
from mc_ai import extractor as ext
from mc_ai.extractor import sha256_text


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*_a, **_k):
        msg = "a process was started: the evaluation scores recorded answers offline"
        raise AssertionError(msg)
    monkeypatch.setattr(ext.subprocess, "run", forbidden)


def _log() -> dict[str, dict[str, str]]:
    calls = {}
    for line in (ev.RECORDS / "RUN_LOG.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("call "):
            kv = dict(part.split("=", 1) for part in line.split()[1:] if "=" in part)
            calls[kv["id"]] = kv
    return calls


def test_set_is_unchanged_since_the_run_and_every_statement_was_recorded():
    head = (ev.RECORDS / "RUN_LOG.txt").read_text(encoding="utf-8").splitlines()
    assert head[0].endswith(f"set_sha256={sha256_text(ev.SET_PATH.read_text(encoding='utf-8'))}")
    assert head[-1].endswith("failed=0")
    calls = _log()
    assert sorted(calls) == sorted(c["id"] for c in ev.load_set()["cases"])
    for case in ev.load_set()["cases"]:
        kv = calls[case["id"]]
        rec = json.loads((ev.ROOT / kv["record"]).read_text(encoding="utf-8"))
        env = json.loads(rec["cli_stdout"])
        assert rec["input_sha256"] == kv["input_sha256"] == sha256_text(case["text"])
        assert kv["answer_sha256"] == sha256_text(rec["model_result_text"])
        assert kv["session_id"] == rec["cli_session_id"] == env["session_id"]
        assert kv["cli_stdout_sha256"] == rec["cli_stdout_sha256"] == sha256_text(rec["cli_stdout"])
        assert env["is_error"] is False
        assert env["usage"]


def test_offline_score_reproduces_the_committed_result():
    committed = json.loads((ev.ROOT / "docs" / "ai" / "eval_v1.json").read_text(encoding="utf-8"))
    assert ev.score() == committed


def test_pairing_and_counting():
    fields = ["product", "magnitude"]
    expected = [{"product": "Рис", "magnitude": 2.5}, {"product": "Молоко", "magnitude": 1.2}]
    predicted = [{"product": "Молоко", "magnitude": 1.2}, {"product": None, "magnitude": 9.0}]
    pairs = ev._pair(expected, predicted, fields)
    assert pairs[0] == (expected[0], None)
    assert pairs[1] == (expected[1], predicted[0])
    assert pairs[2] == (None, predicted[1])
    tally = {k: ev.Counter() for k in fields}
    ev._count(pairs, fields, tally)
    assert ev._rates(tally["magnitude"]) == {"tp": 1, "fp": 1, "fn": 1, "precision": 0.5, "recall": 0.5}
    assert ev._rates(tally["product"]) == {"tp": 1, "fp": 0, "fn": 1, "precision": 1.0, "recall": 0.5}
