"""T-UI-5: условие (4) F9-1 протокола W2 (trials/mvp/PROTOCOL.md §5.1, набор I): «журнал запусков получил запись о
старте и о каждом выполненном вызове функции». Сервер запускается той же командой, что в протоколе
(python -m mc_demo.serve --port …), журнал — во временном каталоге; страницы — те же, что открывает набор I."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener

import pytest

from mc_demo.i18n import tr
from mc_demo.views import ROOT
from mc_demo.workbench import FNS, FUNCTION
from mc_mvp import journal as mvp_journal

# функции, страница которых вызывает функцию модуля (F9 «Состояние» показывает самопроверку, сделанную при старте;
# дело F7 — отдельный тест: сборка журналируется, когда в деле есть шаги)
CALLS = [fn for fn in FNS if fn not in ("status", "case", "demo")]
# демонстрация (T-DEMO-1) — функция DEMO: в журнал идёт её запись (код кнопки, шаг) и вызовы других функций под их кодами


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    journal = tmp_path_factory.mktemp("journal") / "runs.jsonl"
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-m", "mc_demo.serve", "--port", str(port), "--quiet",
                             "--journal", str(journal)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    opener = build_opener(ProxyHandler({}))
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while True:
        try:
            with opener.open(base + "/health", timeout=5) as r:
                if r.status == 200:
                    break
        except OSError:
            if proc.poll() is not None or time.monotonic() > deadline:
                raise AssertionError(proc.stderr.read().decode("utf-8", "replace")[-2000:])
            time.sleep(0.3)
    yield opener, base, journal, proc
    proc.send_signal(signal.SIGTERM)
    proc.wait(timeout=10)


def lines(journal) -> list[dict]:
    return [json.loads(x) for x in journal.read_text(encoding="utf-8").splitlines()]


def test_start_record_with_versions_and_selfcheck(served):
    opener, base, journal, _ = served
    first = lines(journal)[0]
    assert first["function"] == "F9" and first["params"]["event"] == "server_start"
    assert first["status"] == first["params"]["selfcheck"] in ("PASS", "FAIL")
    for k in ("version_mvp", "version_core_tag", "modules_ready", "modules_total", "data_pass", "data_total", "freeze"):
        assert k in first["params"], k
    # тот же итог самопроверки — на странице состояния
    with opener.open(base + "/view/workbench?lang=ru&w.fn=status", timeout=60) as r:
        page = r.read().decode("utf-8")
    assert tr("ru")("wb_self_" + first["status"].lower()) in page
    assert set(first) == {"at", "function", "params", "query", "status", "refusal_kind", "result_sha256", "mvp_version"}


def test_every_executed_function_call_is_journaled(served):
    opener, base, journal, _ = served
    before = len(lines(journal))
    for fn in CALLS:
        with opener.open(f"{base}/view/workbench?lang=ru&w.fn={fn}", timeout=120) as r:
            assert r.status == 200
    new = lines(journal)[before:]
    got = [(x["function"], x["query"].get("w.fn")) for x in new]
    assert got == [(FUNCTION[fn], fn) for fn in CALLS]           # по одной записи на каждый вызов, в том же порядке
    assert ("F1", "catalog") in got
    for x in new:
        assert len(x["result_sha256"]) == 64 and x["mvp_version"].startswith("mvp-")


def test_replay_tool_still_answers_without_exception(served):
    """replay mc_mvp.journal не ломается: читает свой формат записей; строку журнала рабочего места он, как и до этой
    правки, отклоняет с причиной и номером строки (без исключения)."""
    _, _, journal, _ = served
    r = mvp_journal.read_journal(journal)
    assert r["status"] == "refused" and r["line"] == 1 and "нет полей" in r["refusal_reason"]
    assert mvp_journal.main(["replay", str(journal)]) == 2


def test_demo_step_journals_itself_and_the_calls_it_makes(served):
    opener, base, journal, _ = served
    before = len(lines(journal))
    with opener.open(f"{base}/view/workbench?lang=ru&w.fn=demo&w.step=2", timeout=120) as r:
        assert r.status == 200
    new = lines(journal)[before:]
    assert [(x["function"], x["query"].get("w.fn")) for x in new] == [("DEMO", "demo"), ("F1", "catalog"), ("F3", "screen")]
    assert new[0]["params"]["step"] == 2 and new[0]["query"]["w.step"] == "2"
    assert FUNCTION["demo"] == "DEMO"
