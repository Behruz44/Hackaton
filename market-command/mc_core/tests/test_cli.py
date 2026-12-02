"""Командный интерфейс: один сценарий, пакет, сбой на сценарии, побайтная воспроизводимость между процессами."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from mc_contracts.validate import validate
from mc_core import batch, run
from mc_core.engine import run_case
from mc_core.files import dump
from mc_model.scenario import example

from .helpers import ROOT, STREAMS, VECTORS, load, vector
from .inputs import make_inputs


def cli(module: str, *args: str, hash_seed: str = "0") -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONHASHSEED=hash_seed, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-m", module, *args], cwd=ROOT, env=env, capture_output=True, text=True)


def write(path, doc) -> None:
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def test_run_writes_valid_output_identical_across_processes(tmp_path):
    src = STREAMS / "w3.in.base.json"
    outs = []
    for seed in ("1", "2"):
        dst = tmp_path / f"out_{seed}.json"
        done = cli("mc_core.run", str(src), str(dst), hash_seed=seed)
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip() == "non_identifiable data_unavailable"
        outs.append(dst.read_bytes())
    assert outs[0] == outs[1]                                    # два процесса, разные зёрна хеширования
    assert outs[0].decode("utf-8") == dump(run_case(vector("base")))
    assert validate(load(tmp_path / "out_1.json")) == []
    assert not list(tmp_path.glob("*.tmp"))


def test_run_fails_without_writing_output(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{не json", encoding="utf-8")
    out = tmp_path / "out.json"
    out.write_text("устаревший результат", encoding="utf-8")
    assert run.main([str(bad), str(out)]) == 1
    assert not out.exists()                                      # устаревший выход не остаётся после сбоя
    assert capsys.readouterr().err.startswith("input_error\n")
    assert run.main([str(tmp_path / "absent.json"), str(out)]) == 1
    doc = vector("base")
    doc["records"] = [r for r in doc["records"] if r["id"] != "obs_cost_a_oct"]
    write(bad, doc)
    assert run.main([str(bad), str(out)]) == 1
    err = capsys.readouterr().err
    assert "input_error" in err and "ожидаются два наблюдения" in err and not out.exists()


def test_run_accepts_max_checks(tmp_path, capsys):
    src = tmp_path / "in.json"
    write(src, example())
    assert run.main([str(src), str(tmp_path / "a.json"), "--max-checks", "0"]) == 0
    assert capsys.readouterr().out.strip() == "resolved_within_limits protocol_complete conduct_changed"


def test_batch_continues_after_failures_and_is_reproducible(tmp_path, capsys):
    src, dst = tmp_path / "in", tmp_path / "out"
    src.mkdir()
    for name in VECTORS:
        write(src / f"{name}.json", vector(name))
    for name, doc, _ in make_inputs(5):
        write(src / f"{name}.json", doc)
    (src / "broken.json").write_text("[1, 2", encoding="utf-8")
    nan = vector("base")
    nan["records"][0]["value"] = float("nan")
    (src / "nan.json").write_text(json.dumps(nan), encoding="utf-8")
    missing = vector("base")
    missing["records"] = [r for r in missing["records"] if not r["id"].startswith("obs_cost")]
    write(src / "missing.json", missing)
    (src / "notes.txt").write_text("не сценарий", encoding="utf-8")
    dst.mkdir()
    (dst / "broken.json").write_text("устаревший результат", encoding="utf-8")     # остался от прошлого запуска
    (dst / "base.error.txt").write_text("устаревшая ошибка", encoding="utf-8")

    assert batch.main([str(src), str(dst)]) == 0
    line = f"сценариев {len(VECTORS) + 8}, выходов {len(VECTORS) + 5}, сбоев 3"
    assert capsys.readouterr().out.strip() == line
    names = sorted(p.name for p in dst.iterdir())
    assert names == sorted([f"{n}.json" for n in VECTORS] + [f"s{i:04d}.json" for i in range(5)]
                           + ["broken.error.txt", "missing.error.txt", "nan.error.txt"])
    for p in dst.glob("*.json"):
        assert validate(load(p)) == []
    assert (dst / "broken.error.txt").read_text(encoding="utf-8").startswith("input_error\nInputError: вход не является JSON")
    assert "нет наблюдений переменной wholesale_cost" in (dst / "missing.error.txt").read_text(encoding="utf-8")
    assert "недопустимое число" in (dst / "nan.error.txt").read_text(encoding="utf-8")

    again = tmp_path / "again"
    done = cli("mc_core.batch", str(src), str(again), hash_seed="7")
    assert done.returncode == 0 and done.stdout.strip() == line
    assert {p.name: p.read_bytes() for p in dst.iterdir()} == {p.name: p.read_bytes() for p in again.iterdir()}


def test_batch_rejects_bad_directories(tmp_path, capsys):
    assert batch.main([str(tmp_path / "absent"), str(tmp_path / "out")]) == 2
    assert batch.main([str(tmp_path), str(tmp_path)]) == 2
    capsys.readouterr()


def test_wrong_arguments_give_code_2_and_never_touch_the_input(tmp_path, capsys):
    src = tmp_path / "in.json"
    src.write_text("{не json", encoding="utf-8")
    for argv, main in (([str(src), str(src)], run.main),                       # выход совпадает со входом
                       ([str(src), str(tmp_path / "o.json"), "--max-checks", "-1"], run.main),
                       ([str(tmp_path), str(tmp_path / "o"), "--max-checks", "-1"], batch.main)):
        with pytest.raises(SystemExit) as exit_info:
            main(argv)
        assert exit_info.value.code == 2
    assert src.read_text(encoding="utf-8") == "{не json"                      # вход не удалён и не переписан
    capsys.readouterr()
