"""T-DEMO-1: режим демонстрации для жюри — шесть шагов на тех же вычислениях, что рабочее место.

Проверяется: каждый шаг отвечает 200, каждое число страницы — с источником в ответе функции (та же сверка, что
mc_demo.check), без сценариев и внешних ресурсов; числа шагов равны ответам функций mc_mvp на этот запрос; ссылки
«Далее» несут контекст до шага 6, где дело содержит шаги демонстрации с теми же хешами; подмена значения в снимке
во временной копии репозитория меняет числа демонстрации (записанных заранее ответов нет)."""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from mc_contracts.hashing import content_hash
from mc_demo import check
from mc_demo.serve import respond
from mc_demo.views import ROOT, State
from mc_demo.workbench import compute, parse_form
from mc_mvp import claims_live, claims_text, investigate, screening_live

PRODUCT = "Хлеб пшеничный из муки 1-го сорта"


@pytest.fixture(scope="module")
def jstate(tmp_path_factory):
    return State(journal_path=tmp_path_factory.mktemp("journal") / "runs.jsonl")


@pytest.fixture(scope="module")
def jsources(jstate):
    return check.Sources(jstate)


def wq(href: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(html.unescape(href)).query).items() if k.startswith("w.")}


def get(state, q: dict) -> str:
    target = "/view/workbench?" + urlencode(q)
    code, _, body, _ = respond(state, target)
    assert code == 200, (q, body[:300])
    return body


def traced(state, sources, q: dict, body: str) -> int:
    r = check.check_fragment(body, check.bundles_for(state, "workbench", q), check.sources_for(state, "workbench", q,
                                                                                               sources))
    assert r["problems"] == [], (q, r["problems"][:5])
    assert check.external_addresses(body) == [] and "<script" not in body
    return r["numbers"]


def test_six_steps_follow_next_links_with_context_and_traced_numbers(jstate, jsources):
    q = {"w.fn": "demo"}
    seen, hashes = [], {}
    for step in range(1, 7):
        body = get(jstate, q)
        assert f'data-step="{step}"' in body
        assert traced(jstate, jsources, q, body) > 0
        seen.append(q)
        for h in re.findall(r'data-step-hash="([^"]+)"', body):
            hashes.setdefault(step, []).append(html.unescape(h))
        nxt = re.findall(r'data-go="demo-next" href="([^"]+)"', body)
        if step < 6:
            q = wq(nxt[0])
            assert q["w.step"] == str(step + 1) and q["w.pair"] == "bread_flour1" and q["w.end"] == "2026-10"
        else:
            assert nxt == []
            assert 'href="/case.html"' in body and 'href="/case.json"' in body
    assert "w.volume0" in seen[3] and "w.c.text" in seen[4]          # ввод специалиста — в адресе, не в коде
    # дело шага 6 — шаги F3, F4, F4 с данными и F5 этой демонстрации, с теми же хешами, что на их страницах
    bundle = json.loads(respond(jstate, "/case.json")[2])
    assert bundle["status"] == "ok"
    fns = [s["fn"] for s in bundle["steps"]]
    assert fns[-4:] == ["screening_live.run", "investigate.run", "investigate.run", "claims_live.check"]
    shown = hashes[3] + hashes[4] + hashes[5]
    assert all(h in [s["hash"] for s in bundle["steps"]] for h in shown)
    journal = [json.loads(x) for x in jstate.journal.path.read_text(encoding="utf-8").splitlines()]
    assert {"F1", "F3", "F4", "F5", "F7"} <= {x["function"] for x in journal}   # каждый вызов шага — в журнале
    # второй прогон демонстрации не удваивает дело: в нём шаги последнего прогона, прошлые убраны
    for step in range(2, 7):
        get(jstate, {**seen[step - 1]} if step <= 5 else {**seen[4], "w.step": "6"})
    again = json.loads(respond(jstate, "/case.json")[2])
    assert again["step_count"] == bundle["step_count"] == 4


def test_numbers_are_the_functions_answers_on_this_request(jstate):
    def docs(step: int, extra: dict | None = None) -> dict:
        return compute(jstate, parse_form({"w.fn": "demo", "w.step": str(step), **(extra or {})}))["docs"]
    d2 = docs(2)
    f3 = screening_live.run("flour_first", "bread_first", "2021-01", "2026-10")
    assert (d2["wbscr"]["p_value"], d2["wbscr"]["p_adjusted"]) == (f3["p_value"], f3["p_adjusted"])
    assert d2["wbscr"]["statistics"]["asymmetry"] == f3["statistics"]["asymmetry"]
    assert d2["wbdemo"]["f3_same_input"] is True                           # график = вход расчёта F3
    prices = d2["wbdemo"]["prices"]
    assert prices["output_name"] == PRODUCT and len(prices["months"]) == len(prices["output_price"]) == 70
    d3 = docs(3)
    f4 = investigate.run("bread_flour1", "2025-10", "2026-10", [])
    assert d3["wbinv"]["summary"]["alive_hypotheses"] == f4["summary"]["alive_hypotheses"]
    assert d3["wbinv"]["plan"]["sets"][0]["cost_to_obtain"] == f4["plan"]["sets"][0]["cost_to_obtain"]
    d4 = docs(4, {"w.volume": "1", "w.volume0": "1200", "w.volume1": "1100"})
    f4d = investigate.run("bread_flour1", "2025-10", "2026-10", ["volume"], values={"volume": [1200.0, 1100.0]})
    assert d4["wbinv"]["entered_changes"] == f4d["entered_changes"]
    assert d4["wbinv"]["observed_changes"] == f4d["observed_changes"]
    text = "Хлеб пшеничный из муки 1-го сорта подорожал более чем на 1% в октябре 2026 года к октябрю 2025 года."
    d5 = docs(5, {"w.c.text": text})
    parsed = claims_text.parse(text, "ru")
    assert d5["wbclm"]["recomputed"]["value"] == claims_live.check(parsed["fields"])["recomputed"]["value"]


@pytest.mark.parametrize("q", [
    {"w.fn": "demo", "w.step": "0"}, {"w.fn": "demo", "w.step": "7"}, {"w.fn": "demo", "w.step": "x"},
    {"w.fn": "inv", "w.step": "2"}, {"w.fn": "demo", "w.step": "2", "w.extra": "1"},
    {"w.fn": "demo", "w.step": "4", "w.volume0": "1e5"},
])
def test_demo_parameters_are_whitelisted(state, q):
    target = "/view/workbench?" + "&".join(f"{k}={v}" for k, v in q.items())
    assert respond(state, target)[0] == 400


def test_without_journal_step6_says_why(state, sources):
    q = {"w.fn": "demo", "w.step": "6"}
    body = get(state, q)
    assert "Журнал запусков выключен" in body
    traced(state, sources, q, body)


SCRIPT = r"""
import json, sys
from mc_demo.views import State
from mc_demo.workbench import compute, parse_form
st = State()
out = {}
for step in (1, 2, 3):
    d = compute(st, parse_form({"w.fn": "demo", "w.step": str(step)}))["docs"]
    if step == 1:
        out["last_price"] = d["wbdemo"]["prices"]["output_price"][-1]
    if step == 2:
        out["p"] = d["wbscr"]["p_value"]; out["asym"] = d["wbscr"]["statistics"]["asymmetry"]
    if step == 3:
        r = d["wbinv"]
        out["f4"] = [r.get("status"), (r.get("summary") or {}).get("changes"), r.get("refusal_reason")]
print(json.dumps(out, ensure_ascii=False, sort_keys=True))
"""


def _run(root: Path) -> dict:
    # PYTHONIOENCODING: JSON с кириллицей идёт в канал; без него Windows кодирует stdout в cp1252 и процесс падает.
    # Режим UTF-8 (PYTHONUTF8) не включается: чтение и запись файлов продукта по-прежнему проверяются без него.
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=root, capture_output=True, text=True, encoding="utf-8",
                       timeout=600, env={"PYTHONPATH": str(root), "PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin",
                                         "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_changing_the_snapshot_in_a_temporary_copy_changes_the_demo_numbers(tmp_path):
    """Доказательство живого расчёта: во временной копии цена хлеба за последний месяц снимка заменена (плоский файл
    и передача наблюдений, хеши пересчитаны той же функцией) — числа шагов 1–3 другие; исходный репозиторий не тронут."""
    copy = tmp_path / "repo"
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "node_modules"))
    old, new = "6403.2", "7403.2"
    tidy = copy / "data/tidy/siat_1329_20261125.csv"
    lines = tidy.read_text(encoding="utf-8").split("\n")
    hit = [i for i, x in enumerate(lines) if x.startswith(PRODUCT + ",") and ",2026-10-01," in x]
    assert len(hit) == 1 and f",{old}," in lines[hit[0]]
    lines[hit[0]] = lines[hit[0]].replace(f",{old},", f",{new},")
    tidy.write_text("\n".join(lines), encoding="utf-8")
    build = copy / "evidence/w1/build_siat_1329.json"
    doc = json.loads(build.read_text(encoding="utf-8"))
    import hashlib
    doc["outputs"]["tidy"]["sha256"] = "sha256:" + hashlib.sha256(tidy.read_bytes()).hexdigest()
    build.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    obs_path = copy / "handoffs/w1/siat_1329_observations.json"
    obs = json.loads(obs_path.read_text(encoding="utf-8"))
    changed = 0
    for r in obs["records"]:
        if r.get("type") == "observation" and r["entity"]["product"] == PRODUCT \
                and r["observed_period"]["start"] == "2026-10-01":
            r["value"] = float(new)
            r.pop("content_hash", None)
            r["content_hash"] = content_hash(r)
            changed += 1
    assert changed == 1
    obs_path.write_text(json.dumps(obs, ensure_ascii=False), encoding="utf-8")

    original, modified = _run(ROOT), _run(copy)
    assert original["last_price"] == float(old) and modified["last_price"] == float(new)
    assert modified["asym"] != original["asym"]                     # другой вход — другая асимметрия F3
    assert modified["f4"] != original["f4"]                          # F4 считает по изменённой передаче наблюдений


def test_step6_case_holds_only_this_demo_even_after_manual_marks(tmp_path):
    """M-1: шаг, отмеченный «в деле» вручную до демонстрации, не попадает в «дело из шагов этой демонстрации»;
    снятие отметки записано в журнал как F7 drop."""
    state = State(journal_path=tmp_path / "runs.jsonl")
    body = get(state, {"w.fn": "inv", "w.pair": "bread_flour1", "w.len": "12", "w.end": "2026-10"})
    add = re.findall(r'data-go="case-add" href="([^"]+)"', body)[0]
    manual = int(wq(add)["w.add"])
    get(state, wq(add))                                   # отметка вручную, до демонстрации
    assert json.loads(respond(state, "/case.json")[2])["step_count"] == 1
    q = {"w.fn": "demo"}
    for step in range(1, 7):
        body = get(state, q)
        if step < 6:
            q = wq(re.findall(r'data-go="demo-next" href="([^"]+)"', body)[0])
    bundle = json.loads(respond(state, "/case.json")[2])
    assert bundle["step_count"] == 4
    assert [s["fn"] for s in bundle["steps"]] == ["screening_live.run", "investigate.run", "investigate.run",
                                                  "claims_live.check"]
    journal = [json.loads(x) for x in state.journal.path.read_text(encoding="utf-8").splitlines()]
    assert any(x["function"] == "F7" and (x.get("params") or {}).get("drop") == manual for x in journal)
