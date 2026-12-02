"""Раннер ядра: отдельный процесс на сценарий, сбой и превышение времени — файлы .error.txt, без повторов."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mc_devsim import runner

FAKE_RUN = '''
import json, pathlib, sys, time
src, dst = sys.argv[1], sys.argv[2]
d = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
m = d.get("mode")
if m == "sleep":
    time.sleep(30)
if m == "fail":
    sys.stderr.write("internal_error\\nRuntimeError: имитация\\n")
    sys.exit(1)
if m == "silent":
    sys.exit(0)
if m == "state":
    # попытка передать состояние следующему сценарию через модуль: в отдельном процессе не сработает
    import mc_core
    d["seen_before"] = getattr(mc_core, "COUNTER", 0)
    mc_core.COUNTER = getattr(mc_core, "COUNTER", 0) + 1
    # и через файл в текущем каталоге: у каждого сценария свой временный каталог
    f = pathlib.Path("state.txt")
    d["file_before"] = f.read_text(encoding="utf-8") if f.exists() else None
    f.write_text("был", encoding="utf-8")   # кодировка явно: на Windows LANG=C.UTF-8 из child_env не действует
pathlib.Path(dst).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
'''


@pytest.fixture()
def fake(tmp_path):
    core = tmp_path / "core"
    (core / "mc_core").mkdir(parents=True)
    (core / "mc_core" / "__init__.py").write_text("")
    (core / "mc_core" / "run.py").write_text(FAKE_RUN, encoding="utf-8")
    ind = tmp_path / "in"
    ind.mkdir()
    for name, mode in (("a_ok", "ok"), ("b_fail", "fail"), ("c_sleep", "sleep"), ("d_silent", "silent"),
                       ("e_state", "state"), ("f_state", "state")):
        (ind / f"{name}.json").write_text(json.dumps({"mode": mode}), encoding="utf-8")
    return core, ind, tmp_path


def test_statuses_error_files_and_isolation(fake):
    core, ind, tmp = fake
    out, log = tmp / "out", tmp / "log.json"
    assert runner.main(["--core-dir", str(core), "--inputs", str(ind), "--outputs", str(out), "--log", str(log),
                        "--workers", "2", "--timeout", "2", "--allow-network"]) == 0
    lg = json.loads(log.read_text(encoding="utf-8"))
    st = {r["scenario"]: r["status"] for r in lg["per_scenario"]}
    assert st == {"a_ok": "ok", "b_fail": "error", "c_sleep": "timeout", "d_silent": "error", "e_state": "ok", "f_state": "ok"}
    assert (out / "a_ok.json").is_file() and not (out / "a_ok.error.txt").exists()
    assert "RuntimeError" in (out / "b_fail.error.txt").read_text(encoding="utf-8")
    assert (out / "c_sleep.error.txt").read_text(encoding="utf-8").startswith("timeout")
    assert not (out / "c_sleep.json").exists() and (out / "d_silent.error.txt").exists()
    # отдельный процесс на сценарий: второй сценарий не видит состояния первого
    f_state = json.loads((out / "f_state.json").read_text(encoding="utf-8"))
    assert f_state["seen_before"] == 0 and f_state["file_before"] is None
    assert lg["core"]["code_sha256_before"]["core_dir_tree"] == lg["core"]["code_sha256_after"]["core_dir_tree"]
    assert lg["core"]["code_unchanged"] is True and lg["isolation"]["process_per_scenario"] is True
    assert lg["status_counts"] == {"ok": 3, "error": 2, "timeout": 1}


def test_refuses_non_empty_outputs_and_reruns(fake):
    core, ind, tmp = fake
    out = tmp / "out"
    out.mkdir()
    (out / "old.json").write_text("{}")
    with pytest.raises(SystemExit):
        runner.main(["--core-dir", str(core), "--inputs", str(ind), "--outputs", str(out), "--log", str(tmp / "l.json"),
                     "--allow-network"])


def test_refuses_without_network_isolation(fake):
    core, ind, tmp = fake
    if runner.network_state()["isolated"]:
        pytest.skip("тест запущен в изолированном сетевом пространстве")
    with pytest.raises(SystemExit):
        runner.main(["--core-dir", str(core), "--inputs", str(ind), "--outputs", str(tmp / "o2"), "--log", str(tmp / "l.json")])
