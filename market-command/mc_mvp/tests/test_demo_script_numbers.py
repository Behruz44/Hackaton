"""T-DEMO-2: файл чисел сценария совпадает с живым пересчётом, а ссылки [ключ] из SCRIPT_4MIN.md существуют в нём."""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("demo_script_numbers", ROOT / "scripts/demo_script_numbers.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)
RECORDED = json.loads((ROOT / "evidence/mvp/demo/script_numbers.json").read_text(encoding="utf-8"))


def test_recorded_numbers_equal_a_live_recomputation():
    live = mod.build()
    live.pop("git_head"), RECORDED_NO_HEAD.pop("git_head", None)
    assert live == RECORDED_NO_HEAD


RECORDED_NO_HEAD = dict(RECORDED)


def test_every_reference_in_the_script_resolves_and_no_stray_numbers_are_typed():
    text = (ROOT / "demo/SCRIPT_4MIN.md").read_text(encoding="utf-8")
    refs = set(re.findall(r"`\[([a-z0-9_.]+)\]`", text)) | set(re.findall(r"\[([a-z0-9_]+(?:\.[a-z0-9_]+)+)\]", text))
    assert len(refs) >= 20
    for ref in refs:
        node = RECORDED
        for part in ref.split("."):
            assert isinstance(node, dict) and part in node, ref
            node = node[part]
    cells = [ln for ln in text.splitlines() if re.match(r"\| [1-6]\. ", ln)]
    assert len(cells) == 6
    minutes = [re.search(r"(\d):(\d\d)–(\d):(\d\d)", ln) for ln in cells]
    spans = [(int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])) for m in minutes]
    assert spans[0][0] == 0 and spans[-1][1] <= 240
    assert all(a[1] == b[0] and a[0] < a[1] for a, b in zip(spans, spans[1:]))
    for ln in cells:                       # в колонках «Что появится» и «Что говорю» нет цифр-значений, только ссылки
        body = re.sub(r"\[[^\]]+\]", "", ln.split("|", 3)[3])
        body = re.sub(r"`[^`]*`", "", body)
        assert not re.search(r"\d[\d.,]*\s*%|\b\d{2,}\b", body), ln[:60]


def test_honest_caveats_are_present():
    t = (ROOT / "demo/SCRIPT_4MIN.md").read_text(encoding="utf-8")
    for s in ("не доказательство нарушения", "FAIL по двум критериям", "Мощность скрининга низкая"):
        assert s in t
