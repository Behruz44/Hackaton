"""Эталонные векторы и выходные файлы потока в handoffs/w3."""
from __future__ import annotations

import pytest

from mc_contracts.validate import validate
from mc_core.engine import run_case, verdict_of
from mc_core.files import dump
from mc_model import declared
from mc_model.scenario import example

from .helpers import ROOT, STREAMS, VECTORS, load, records, vector

EXPECTED = load(STREAMS / "expected.json")
HANDOFFS = ROOT / "handoffs" / "w3"
REAL_INPUTS = ROOT / "evidence" / "w3" / "inputs"


@pytest.mark.parametrize("name", VECTORS)
def test_reference_vector_status_and_stop_condition(name):
    want = EXPECTED[f"w3.in.{name}.json"]
    out = run_case(vector(name))
    assert [str(i) for i in validate(out)] == []
    v = verdict_of(out)
    assert v["subject"] == {"type": "question", "id": want["question"]}
    assert (v["status"], out["stop_condition"]) == (want["status"], want["stop_condition"])


@pytest.mark.parametrize("name", VECTORS)
def test_reference_vector_agrees_with_reference_output_in_substance(name):
    """Не только статус: те же состояния гипотез, то же выполненное измерение, тот же исход и те же названные измерения."""
    ref = load(STREAMS / EXPECTED[f"w3.in.{name}.json"]["reference_output"])
    out = run_case(vector(name))
    # исключённость совпадает; для неисключённой гипотезы контракт допускает и open, и consistent (Q13).
    # После одного лишь заместителя ядро оставляет open: заместитель свидетельством не является (P1)
    gone = lambda doc: {h["id"]: h["state"] == "eliminated" for h in records(doc, "hypothesis").values()}
    assert gone(out) == gone(ref)
    for mid, m in records(ref, "measurement").items():
        mine = records(out, "measurement")[mid]
        assert mine["status"] == m["status"]
        assert (mine["outcome"] and set(mine["outcome"]["labels"])) == (m["outcome"] and set(m["outcome"]["labels"]))
        assert mine["result_observation_ids"] == m["result_observation_ids"]
    mine, theirs = verdict_of(out), verdict_of(ref)
    assert mine["id"] == theirs["id"]
    # список сравнивается как множество: контракт требует равенства M* как множества, порядок не задан
    assert sorted(mine["measurements_that_would_identify"]) == sorted(theirs["measurements_that_would_identify"])
    assert sorted((mine["what_would_suffice"] or {}).get("measurement_ids") or []) == \
           sorted((theirs["what_would_suffice"] or {}).get("measurement_ids") or [])
    assert mine["data_basis"] == theirs["data_basis"]
    for h in records(ref, "hypothesis").values():
        if h["eliminated_by"]:
            got = records(out, "hypothesis")[h["id"]]["eliminated_by"]
            assert (got["observation_ids"], got["implication_index"]) == \
                   (h["eliminated_by"]["observation_ids"], h["eliminated_by"]["implication_index"])


def test_handoff_files_are_current_engine_outputs():
    """Файлы в handoffs/w3 побайтно совпадают с тем, что ядро выдаёт сейчас, и проходят валидатор."""
    if not HANDOFFS.is_dir():
        pytest.skip("каталог handoffs/w3 не входит в поставку ядра")
    sources = {f"{name}.json": vector(name) for name in VECTORS}
    sources["example_model.json"] = example()
    if REAL_INPUTS.is_dir():                                          # реальные входы: выход носит имя входа
        sources.update({path.name: load(path) for path in sorted(REAL_INPUTS.glob("*.json"))})
    # в обе стороны: у каждого известного входа есть выход, у каждого выхода — известный вход
    assert sorted(sources) == sorted(path.name for path in HANDOFFS.glob("*.json")), \
        "состав handoffs/w3 не совпадает с известными входами (эталонные векторы, пример модели, evidence/w3/inputs)"
    for file_name, doc in sources.items():
        path = HANDOFFS / file_name
        assert path.exists(), f"нет выходного файла {file_name}"
        assert path.read_text(encoding="utf-8") == dump(run_case(doc)), f"{file_name} устарел"
        assert validate(load(path)) == []


def test_example_scenario_resolves_to_true_answer():
    out = run_case(example())
    v = verdict_of(out)
    assert (v["id"], v["status"], v["answer"], out["stop_condition"]) == \
           ("vrd_conduct", "resolved_within_limits", "conduct_changed", "protocol_complete")
    assert sorted(records(out, "hypothesis")) == sorted(declared.HYPOTHESES)      # все объявленные, включая нулевую
    assert records(out, "hypothesis")["hyp_none"]["state"] == "eliminated"        # цена выросла: мир без изменений исключён
