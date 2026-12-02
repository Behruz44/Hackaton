"""Statement parsing evaluation (mc_ai.evaluate): the records of every run are real CLI answers from its logged run
on the unchanged set; offline scoring reproduces the committed result of every run that is not frozen. No network."""

from __future__ import annotations

import json

import pytest

from mc_ai import evaluate as ev
from mc_ai import extractor as ext
from mc_ai.extractor import sha256_text

RECORDED_RUNS = [name for name, run in sorted(ev.RUNS.items()) if (run.records / "RUN_LOG.txt").exists()]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*_a, **_k):
        msg = "a process was started: the evaluation scores recorded answers offline"
        raise AssertionError(msg)
    monkeypatch.setattr(ext.subprocess, "run", forbidden)


def _log(run: ev.Run) -> tuple[list[str], dict[str, dict[str, str]]]:
    lines = (run.records / "RUN_LOG.txt").read_text(encoding="utf-8").splitlines()
    calls = {}
    for line in lines:
        if line.startswith("call "):
            kv = dict(part.split("=", 1) for part in line.split()[1:] if "=" in part)
            calls[kv["id"]] = kv
    return lines, calls


def test_the_first_run_and_both_later_runs_are_recorded():
    assert {"run1", "run2", "run3"} <= set(RECORDED_RUNS)


@pytest.mark.parametrize("name", RECORDED_RUNS)
def test_set_unchanged_since_the_run_and_every_statement_recorded(name):
    run = ev.RUNS[name]
    lines, calls = _log(run)
    assert f"set_sha256={sha256_text(run.set_path.read_text(encoding='utf-8'))}" in lines[0].split()
    assert lines[-1].endswith("failed=0")
    assert sorted(calls) == sorted(c["id"] for c in ev.load_set(run)["cases"])
    for case in ev.load_set(run)["cases"]:
        kv = calls[case["id"]]
        rec = json.loads((ev.ROOT / kv["record"]).read_text(encoding="utf-8"))
        env = json.loads(rec["cli_stdout"])
        assert rec["input_sha256"] == kv["input_sha256"] == sha256_text(case["text"])
        assert kv["answer_sha256"] == sha256_text(rec["model_result_text"])
        assert kv["session_id"] == rec["cli_session_id"] == env["session_id"]
        assert kv["cli_stdout_sha256"] == rec["cli_stdout_sha256"] == sha256_text(rec["cli_stdout"])
        assert env["is_error"] is False
        assert env["usage"]


@pytest.mark.parametrize("name", [n for n in RECORDED_RUNS if not ev.RUNS[n].frozen])
def test_offline_score_reproduces_the_committed_result(name):
    run = ev.RUNS[name]
    committed = json.loads(run.out.read_text(encoding="utf-8"))
    assert ev.score(run) == committed
    assert committed["parsers"]["ai"]["sources"] == {"ai_recorded": len(ev.load_set(run)["cases"])}


def test_frozen_run_is_neither_rescored_nor_rerecorded():
    run = ev.RUNS["run1"]
    with pytest.raises(SystemExit, match="frozen"):
        ev.score(run)
    with pytest.raises(SystemExit, match="already recorded"):
        ev.record(run)
    assert json.loads(run.out.read_text(encoding="utf-8"))["parsers"]["ai"]["sources"] == {"ai_recorded": 24}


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
