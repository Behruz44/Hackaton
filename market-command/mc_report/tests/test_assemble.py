"""Тесты сборщика пакета: слияние передач, журнал, воспроизводимость."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from copy import deepcopy

import pytest

from mc_contracts.validate import codes, validate
from mc_report.assemble import AssemblyError, assemble, assemble_docs, build_journal, dumps

from .helpers import (ROOT, SPLIT, STOPS, STREAMS, VALID, as_handoff, load, non_identifiable_handoff, record,
                      reseal, stop_of, valid)

W6_IN = str(STREAMS / "w6.in.json")
SPLIT_PATHS = [str(STREAMS / name) for name in SPLIT]


def messages(doc) -> list[str]:
    return [str(i) for i in validate(doc)]


def cli(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "mc_report.assemble", *args], cwd=ROOT, capture_output=True, text=True)


@pytest.fixture(scope="module")
def fixture_bundle() -> dict:
    return assemble([W6_IN], "data_unavailable")[0]


# ---------- сборка проходит валидатор ----------

def test_assembly_from_w6_in_passes_validator(fixture_bundle):
    assert messages(fixture_bundle) == []
    assert stop_of(fixture_bundle) == "data_unavailable"
    assert {r["id"] for r in fixture_bundle["records"]} == {r["id"] for r in load("streams/w6.in.json")["records"]}


def test_assembly_from_separate_handoffs_passes_validator():
    bundle, notes = assemble(SPLIT_PATHS)
    assert messages(bundle) == []
    assert stop_of(bundle) == "data_unavailable"  # условие взято из передачи W3, параметр не задан
    assert notes == []
    ids = [r["id"] for r in bundle["records"]]
    union = {r["id"] for name in SPLIT for r in load(f"streams/{name}")["records"]}
    assert len(ids) == len(set(ids)) and set(ids) == union  # одинаковые записи слиты, ничего не потеряно


@pytest.mark.parametrize("name", VALID)
def test_records_of_every_valid_bundle_reassemble(name):
    original = valid(name)
    bundle = assemble_docs([("x", as_handoff(original))], stop_of(original))
    assert messages(bundle) == []
    assert bundle["case"] == original["case"]
    assert sorted(r["id"] for r in bundle["records"]) == sorted(r["id"] for r in original["records"])


def test_rule_r7_handoff_assembles():
    bundle = assemble_docs([("x", non_identifiable_handoff())], "non_identifiable")
    assert messages(bundle) == []


def test_investigation_in_progress_has_no_stopped_entry():
    bundle, notes = assemble([str(STREAMS / "w3.in.base.json")])
    assert messages(bundle) == []
    assert all(j["action"] != "stopped" for j in bundle["journal"])
    assert any("stopped не создана" in n for n in notes)


# ---------- воспроизводимость ----------

def test_reassembly_is_byte_identical(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    for out in (a, b):
        run = cli(W6_IN, "-o", str(out), "--stop-condition", "data_unavailable")
        assert run.returncode == 0, run.stderr
    assert a.read_bytes() == b.read_bytes()
    assert a.read_bytes() == dumps(assemble([W6_IN], "data_unavailable")[0]).encode("utf-8")


def test_result_does_not_depend_on_argument_order_or_file_names(tmp_path):
    forward = dumps(assemble(SPLIT_PATHS)[0])
    assert dumps(assemble(SPLIT_PATHS[::-1])[0]) == forward
    for i, name in enumerate(SPLIT):
        shutil.copy(STREAMS / name, tmp_path / f"{9 - i}_renamed.json")
    assert dumps(assemble([str(tmp_path)])[0]) == forward  # каталог, другие имена, другой порядок


def test_committed_handoff_is_reproduced_by_assembly():
    committed = ROOT / "handoffs" / "w6" / "bundle.json"
    assert committed.read_bytes() == dumps(assemble([W6_IN], "data_unavailable")[0]).encode("utf-8")
    assert messages(json.loads(committed.read_text(encoding="utf-8"))) == []


def test_journal_times_come_from_records_only(fixture_bundle):
    known = {fixture_bundle["case"]["created_at"]}
    for r in fixture_bundle["records"]:
        known |= {r.get(k) for k in ("retrieved_at", "stated_at", "issued_at", "as_of")}
    assert {j["at"] for j in fixture_bundle["journal"]} <= known


# ---------- журнал ----------

def test_journal_structure(fixture_bundle):
    journal = fixture_bundle["journal"]
    assert [j["seq"] for j in journal] == list(range(1, len(journal) + 1))
    assert [j["at"] for j in journal] == sorted(j["at"] for j in journal)
    assert journal[-1]["action"] == "stopped" and journal[-1]["refs"] == ["q_cost_only"]
    assert [j["action"] for j in journal].count("stopped") == 1
    place = {(j["action"], ref): j["seq"] for j in journal for ref in j["refs"]}
    assert place["measurement_selected", "msr_wholesale_cost"] < place["measurement_executed", "msr_wholesale_cost"]
    assert place["hypothesis_added", "hyp_cost"] < place["measurement_selected", "msr_wholesale_cost"]
    assert place["measurement_executed", "msr_wholesale_cost"] < place["hypothesis_eliminated", "hyp_conduct"]
    assert place["hypothesis_eliminated", "hyp_conduct"] < place["verdict_issued", "vrd_cost_only"]


def test_revision_is_journaled_after_the_revised_verdict():
    original = valid("bundle_with_revision")
    journal = assemble_docs([("x", as_handoff(original))], "protocol_complete")["journal"]
    place = {(j["action"], ref): j["seq"] for j in journal for ref in j["refs"]}
    assert place["verdict_issued", "vrd_cost_only"] < place["verdict_revised", "vrd_cost_only_v2"]
    assert place["measurement_selected", "msr_firm_margin"] < place["measurement_executed", "msr_firm_margin"]
    revised = next(j for j in journal if j["action"] == "verdict_revised")
    assert "obs_margin_a_sep" in revised["reason"] and "obs_margin_a_oct" in revised["reason"]


EDITS = {
    "reason": lambda j: j.update(reason=j["reason"] + " (исправлено задним числом)"),
    "at": lambda j: j.update(at=j["at"][:-3] + "01Z"),
    "refs": lambda j: j.update(refs=j["refs"] + j["refs"][:1]),
    "actor": lambda j: j["actor"].update(name=j["actor"]["name"] + "_x"),
    "stop_condition": lambda j: j.update(stop_condition="model_rejected" if j["stop_condition"] != "model_rejected" else "noise_limited"),
    "prev_hash": lambda j: j.update(prev_hash="sha256:" + "f" * 64),
    "entry_hash": lambda j: j.update(entry_hash="sha256:" + "e" * 64),
}


@pytest.mark.parametrize("field", sorted(EDITS))
def test_editing_any_journal_entry_gives_journal_chain_error(fixture_bundle, field):
    for i in range(len(fixture_bundle["journal"])):
        tampered = deepcopy(fixture_bundle)
        EDITS[field](tampered["journal"][i])
        assert "E_JOURNAL_CHAIN" in codes(tampered), f"запись {i + 1}, поле {field}"


def test_removing_or_swapping_journal_entries_gives_journal_error(fixture_bundle):
    for i in range(len(fixture_bundle["journal"]) - 1):
        removed = deepcopy(fixture_bundle)
        del removed["journal"][i]
        assert "E_JOURNAL_CHAIN" in codes(removed)
        swapped = deepcopy(fixture_bundle)
        swapped["journal"][i], swapped["journal"][i + 1] = swapped["journal"][i + 1], swapped["journal"][i]
        assert "E_JOURNAL_CHAIN" in codes(swapped)


# ---------- отказы сборщика ----------

def test_different_records_with_one_id_are_a_conflict():
    base, other = load("streams/w3.out.base.json"), load("streams/w4.out.json")
    changed = record(other, "obs_price_a_oct")
    changed["source"]["license"] = "другая лицензия"  # передача остаётся корректной сама по себе
    reseal(changed)
    assert validate(other) == []
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("w3.json", base), ("w4.json", other)])
    text = str(exc.value)
    assert "конфликт записей с одним id obs_price_a_oct" in text
    assert "w3.json" in text and "w4.json" in text and "source" in text


def test_conflict_from_command_line_writes_no_file(tmp_path):
    other = load("streams/w4.out.json")
    record(other, "calc_price_change_a")["as_of"] = "2026-11-12T10:10:00Z"
    reseal(record(other, "calc_price_change_a"))
    changed = tmp_path / "w4.changed.json"
    changed.write_text(json.dumps(other, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "bundle.json"
    run = cli(str(STREAMS / "w3.out.base.json"), str(changed), "-o", str(out))
    assert run.returncode == 1
    assert "конфликт записей с одним id calc_price_change_a" in run.stderr and "СБОРКА ОТКЛОНЕНА" in run.stderr
    assert not out.exists()


def test_tampered_record_is_rejected_before_merge():
    other = load("streams/w4.out.json")
    record(other, "obs_price_a_oct")["value"] = 26000  # без пересчёта content_hash
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("w3.json", load("streams/w3.out.base.json")), ("w4.json", other)])
    assert "E_HASH" in str(exc.value)


def test_missing_case_is_an_error():
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("w4.json", load("streams/w4.out.json"))], "data_unavailable")
    assert "case" in str(exc.value)


def test_different_cases_are_a_conflict():
    a, b = load("streams/w3.out.base.json"), load("streams/w3.out.base.json")
    b["case"]["title"] += " (другая редакция)"
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("a.json", a), ("b.json", b)])
    assert "разные case" in str(exc.value) and "title" in str(exc.value)


def test_stop_condition_from_handoff_and_parameter_must_agree():
    base = load("streams/w3.out.base.json")
    others = [(name, load(f"streams/{name}")) for name in SPLIT[1:]]
    assert stop_of(assemble_docs([("w3.json", base), *others], "data_unavailable")) == "data_unavailable"
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("w3.json", base), *others], "budget_exhausted")
    assert "заявлено по-разному" in str(exc.value)


@pytest.mark.parametrize("wrong", [s for s in STOPS if s != "data_unavailable"])
def test_stop_condition_that_does_not_follow_from_records_is_rejected(wrong):
    with pytest.raises(AssemblyError) as exc:
        assemble([W6_IN], wrong)
    assert "E_STOP" in str(exc.value)


def test_revision_issued_before_the_revised_verdict_is_rejected():
    doc = as_handoff(valid("bundle_with_revision"))
    old, new = record(doc, "vrd_cost_only"), record(doc, "vrd_cost_only_v2")
    old["issued_at"] = "2026-11-15T00:00:00Z"
    reseal(old)
    assert new["issued_at"] < old["issued_at"]
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("x", doc)], "protocol_complete")
    assert "C1" in str(exc.value)


def test_verdict_issued_before_its_observation_was_retrieved_is_rejected():
    doc = load("streams/w6.in.json")
    late = record(doc, "obs_price_a_oct")
    late["retrieved_at"] = "2026-11-12T11:30:00Z"  # вердикт vrd_price_rise выдан в 11:00
    reseal(late)
    assert validate(doc) == []  # валидатор контрактов этого не запрещает
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("x", doc)], "data_unavailable")
    assert "C2" in str(exc.value) and "vrd_price_rise" in str(exc.value)


def test_question_verdict_before_case_creation_is_rejected():
    doc = as_handoff(valid("bundle_valid"))
    doc["case"]["created_at"] = "2026-11-12T15:00:00Z"
    with pytest.raises(AssemblyError) as exc:
        build_journal(doc["case"], doc["records"], "data_unavailable")
    assert "C3" in str(exc.value)


def test_directory_mode_skips_previous_bundle_and_foreign_json(tmp_path, fixture_bundle):
    for name in SPLIT:
        shutil.copy(STREAMS / name, tmp_path / name)
    shutil.copy(STREAMS / "expected.json", tmp_path / "expected.json")
    out = tmp_path / "w6" / "bundle.json"
    out.parent.mkdir()
    out.write_text(dumps(fixture_bundle), encoding="utf-8")       # результат прошлой сборки лежит в том же каталоге
    (tmp_path / "w6" / "old.json").write_text(dumps(fixture_bundle), encoding="utf-8")
    bundle, notes = assemble([str(tmp_path)], output=str(out))
    assert messages(bundle) == []
    assert len(notes) == 3 and sum("не передача потока" in n for n in notes) == 2


def test_explicit_non_handoff_file_is_an_error(tmp_path):
    with pytest.raises(AssemblyError) as exc:
        assemble([str(STREAMS / "expected.json")])
    assert "не передача потока" in str(exc.value)
    with pytest.raises(AssemblyError):
        assemble([str(tmp_path / "missing.json")])


def test_results_retrieved_before_case_creation_do_not_precede_the_question():
    """Данные получены раньше создания case: выбор и выполнение измерения ставятся не раньше открытия вопроса."""
    doc = as_handoff(valid("bundle_valid"))
    doc["case"]["created_at"] = "2026-11-12T12:30:00Z"   # издержки получены в 12:00, вердикт по вопросу — в 14:00
    bundle = assemble_docs([("x", doc)], "data_unavailable")
    assert messages(bundle) == []
    place = {(j["action"], ref): j for j in bundle["journal"] for ref in j["refs"]}
    opened, added = place["question_opened", "q_cost_only"], place["observation_added", "obs_cost_a_oct"]
    selected, executed = (place[a, "msr_wholesale_cost"] for a in ("measurement_selected", "measurement_executed"))
    assert added["seq"] < opened["seq"] < place["hypothesis_added", "hyp_cost"]["seq"] < selected["seq"] < executed["seq"]
    assert selected["at"] == executed["at"] == "2026-11-12T12:30:00Z"
    assert "раньше создания case" in selected["reason"] and "раньше создания case" in executed["reason"]


def test_unreadable_number_in_handoff_is_reported_not_crashed():
    doc = load("streams/w6.in.json")
    record(doc, "obs_price_a_oct")["value"] = float("nan")
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("x", doc)], "data_unavailable")
    assert "x:" in str(exc.value)


def test_revision_without_new_observations_cannot_be_assembled():
    """Действие error_corrected сборщик не пишет: пересмотр без новых наблюдений отклоняется (E_REVISION)."""
    doc = as_handoff(load("invalid/E_REVISION__verdict_revised_without_new_evidence.json"))
    assert validate(doc) == []  # сама передача корректна; нарушение видно только вместе с журналом
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("x", doc)], "data_unavailable")
    assert "E_REVISION" in str(exc.value)


def test_supersession_cycle_is_rejected():
    doc = as_handoff(valid("bundle_valid"))
    first = record(doc, "vrd_price_rise")
    second = deepcopy(first)
    second.update(id="vrd_price_rise_b", supersedes="vrd_price_rise")
    first["supersedes"] = "vrd_price_rise_b"
    reseal(first)
    doc["records"].append(reseal(second))
    assert validate(doc) == []  # валидатор контрактов цикл в передаче не замечает
    with pytest.raises(AssemblyError) as exc:
        assemble_docs([("x", doc)], "data_unavailable")
    assert "C1" in str(exc.value) and "цикл" in str(exc.value)
