"""Тесты поставки W5: два прогона семейства в handoffs/w5, демонстрационные протоколы, отчёт first_delivery.json."""
from __future__ import annotations

import json
from fractions import Fraction

import pytest

from mc_contracts import SCHEMA_VERSION
from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate

from mc_blindspot import delivery, demo, protocol, run, verify_protocol
from mc_blindspot.verdict import FAMILY_COUNTED, s2_problems, verdicts

from .helpers import ROOT, family_wrong_probability, load, p_refute, p_support

FIRST, REPEAT = demo.FIRST, demo.REPEAT
GENERATED = [*delivery.HANDOFFS, *delivery.INPUTS, *delivery.PROTOCOL_FILES, *delivery.CHECKS]
SIZES = {FIRST: 300, REPEAT: 1255}
HALF = Fraction(1, 40)                       # alpha / 2 при alpha = 1/20
REGENERATE = "пересоздать: python -m mc_blindspot.demo; python -m mc_blindspot.controls; python -m mc_blindspot.delivery ..."


@pytest.fixture(scope="module")
def rebuilt(tmp_path_factory):
    root = tmp_path_factory.mktemp("w5_demo")
    assert demo.build(root) == 0
    return root


def pre(verdict):
    return {p["name"]: p for p in verdict["error_control"]["preconditions"]}


def test_first_run_is_a_refusal_that_names_a_new_sample_for_the_family_of_two():
    doc = load(f"handoffs/w5/{FIRST}.json")
    assert validate(doc) == [] and (doc["stream"], doc["direction"]) == ("w5", "out")
    (v,) = verdicts(doc)
    records = {r["id"]: r for r in doc["records"]}
    assert (v["id"], v["status"], v["supersedes"]) == ("vrd_detector_fnr", "insufficient_evidence", None)
    assert v["error_control"]["family_size"] == 2 and v["error_control"]["alpha"] == 0.05
    assert (records["obs_audit_frame_n0"]["value"], records["obs_audit_sample_n"]["value"],
            records["obs_audit_positive_k"]["value"]) == (9500, 300, 0)
    # Ожидаемые значения — рациональной арифметикой, не из выхода кода.
    assert records["calc_support_pvalue"]["output"]["value"] == pytest.approx(float(p_support(9500, 300, 0, 25)), rel=1e-12)
    assert p_support(9500, 300, 0, 25) > HALF and p_refute(9500, 300, 0, 25) == 1
    wws = v["what_would_suffice"]
    assert wws["required_n"] == 1255 == records["calc_required_n"]["output"]["value"]
    assert p_support(9500, 1255, 0, 25) <= HALF < p_support(9500, 1254, 0, 25)
    assert "новая выборка по новому протоколу" in wws["description"] and "family_size = 2" in wws["description"]
    assert "Дополнять уже просмотренную выборку нельзя" in wws["description"]
    assert records["msr_audit_new_sample"]["cost"]["amount"] == 1255
    assert pre(v)[FAMILY_COUNTED] == {"name": FAMILY_COUNTED, "status": "declared", "evidence_ref": None}
    assert records["clm_detector_fnr"]["epistemic_status"] == "unverified"


def test_repeat_run_is_supported_at_half_alpha_and_refers_to_the_first_run():
    first, doc = load(f"handoffs/w5/{FIRST}.json"), load(f"handoffs/w5/{REPEAT}.json")
    assert validate(doc) == []
    (v,) = verdicts(doc)
    records = {r["id"]: r for r in doc["records"]}
    assert (v["id"], v["status"], v["supersedes"]) == ("vrd_detector_fnr_r2", "supported_within_limits", "vrd_detector_fnr")
    assert v["error_control"]["family_size"] == 2 and v["error_control"]["prespecified"] is True
    assert (records["obs_audit_sample_n_run2"]["value"], records["obs_audit_positive_k_run2"]["value"]) == (1255, 0)
    support = records["calc_support_pvalue_r2"]["output"]["value"]
    assert support == pytest.approx(float(p_support(9500, 1255, 0, 25)), rel=1e-12) and support <= 0.025
    assert records["calc_refute_pvalue_r2"]["output"]["value"] == 1.0 == float(p_refute(9500, 1255, 0, 25))
    # Связь с первым прогоном — в существующих полях: supersedes и evidence_ref предпосылки семейства.
    assert pre(v)[FAMILY_COUNTED] == {"name": FAMILY_COUNTED, "status": "verified",
                                      "evidence_ref": f"evidence/w5/protocol_check_{FIRST}.json"}
    for record in first["records"]:
        if record["type"] != "claim":
            assert records[record["id"]] == record                # записи первого прогона перенесены без изменений
    assert records["vrd_detector_fnr"]["status"] == "insufficient_evidence"
    assert records["clm_detector_fnr"]["epistemic_status"] == "computed"
    assert records["clm_detector_fnr"]["calculation_id"] == "calc_m_star"
    assert any("изменена потоком W5" in text for text in v["limits"])
    assert any("прогон 2 семейства" in text for text in v["limits"])
    assert f"handoffs/w5/{FIRST}.json" in doc["note"]
    assert v["issued_at"] > records["vrd_detector_fnr"]["issued_at"]


@pytest.mark.parametrize("pid", [FIRST, REPEAT])
def test_protocol_preconditions_are_verified_from_reproduced_checks(pid):
    (v,) = verdicts(load(f"handoffs/w5/{pid}.json"))
    for name in protocol.PRECONDITIONS:
        assert pre(v)[name] == {"name": name, "status": "verified", "evidence_ref": f"evidence/w5/protocol_check_{pid}.json"}
    assert pre(v)["reference_procedure_error_free"]["status"] == "declared"
    assert any("демонстрационный" in text for text in v["limits"])       # синтетический протокол назван в ограничениях
    assert not any("не воспроизводился" in text for text in v["limits"])  # проверка заново получена из файлов протокола
    check = load(f"evidence/w5/protocol_check_{pid}.json")
    assert check["content_hash"] == content_hash(check) and check["all_verified"] is True
    assert check["counts"] == {"N0": 9500, "n": SIZES[pid], "k": 0}
    assert check["design"] == {"n": SIZES[pid], "alpha": 0.05, "family_size": 2}     # семейство объявлено до зерна
    assert check["synthetic"] is True
    folder = ROOT / "evidence" / "w5" / "protocol" / pid
    again = verify_protocol.build_check(folder / "frame.json", folder / "protocol_log.json", folder / "audit_results.json")
    assert again == check
    assert check["content_hash"] in load(f"handoffs/w5/{pid}.json")["note"]


def test_both_runs_use_the_same_population_and_independent_draws():
    first, repeat = (load(f"evidence/w5/protocol_check_{pid}.json") for pid in (FIRST, REPEAT))
    assert first["frame"]["frame_hash"] == repeat["frame"]["frame_hash"]          # один и тот же список записей
    assert first["draw"]["seed_sha256"] != repeat["draw"]["seed_sha256"]          # новое зерно
    logs = [load(f"evidence/w5/protocol/{pid}/protocol_log.json") for pid in (FIRST, REPEAT)]
    assert logs[0]["entries"][-1]["at"] < logs[1]["entries"][0]["at"]             # повторный протокол начат позже
    (first_verdict,) = verdicts(load(f"handoffs/w5/{FIRST}.json"))
    assert first_verdict["issued_at"] < logs[1]["entries"][0]["at"]               # и после отказа первого прогона
    source = load(delivery.INPUTS[0])
    assert validate(source) == [] and source["direction"] == "in"
    original = {r["id"]: r for r in load(demo.RUNS[FIRST]["input"])["records"]}
    for record in source["records"]:
        if record["id"] in original:
            assert record == original[record["id"]]                              # совокупность и утверждение те же


def test_family_of_two_keeps_the_error_probability_within_alpha_by_independent_arithmetic():
    runs = [(SIZES[FIRST], HALF), (SIZES[REPEAT], HALF)]
    worst = max(family_wrong_probability(9500, 25, m, runs) for m in (24, 25, 26, 27))
    assert worst == family_wrong_probability(9500, 25, 26, runs) and worst <= Fraction(1, 20)
    exact = load("evidence/w5/exact_error.json")
    reported = next(f for f in exact["families"] if f["variant"] == "family_of_two")["max_wrong_definite"]
    assert reported["argmax_M"] == 26
    assert reported["probability"]["output"] == pytest.approx(float(worst), rel=1e-11)


def test_demo_reproduces_committed_files_byte_for_byte(rebuilt):
    for rel in GENERATED:
        assert (ROOT / rel).exists(), f"нет файла {rel}; {REGENERATE}"
        assert (rebuilt / rel).read_bytes() == (ROOT / rel).read_bytes(), f"{rel} отличается от порождённого; {REGENERATE}"


def test_demo_commands_are_the_documented_ones(tmp_path):
    """Те же файлы получаются отдельными командами verify_protocol и run, а не только сборщиком демонстрации."""
    for pid in (FIRST, REPEAT):
        verify_args, run_args = demo.commands(pid)
        out_check, out_doc = tmp_path / f"check_{pid}.json", tmp_path / f"{pid}.json"
        assert verify_protocol.main([*demo.resolve(verify_args, ROOT), "--out", str(out_check)]) == 0
        assert out_check.read_bytes() == (ROOT / f"evidence/w5/protocol_check_{pid}.json").read_bytes()
        resolved = demo.resolve(run_args, ROOT)
        resolved[1] = str(out_doc)
        assert run.main(resolved) == 0
        assert out_doc.read_bytes() == (ROOT / f"handoffs/w5/{pid}.json").read_bytes()
    assert "--prior" in demo.commands(REPEAT)[1] and "--prior" not in demo.commands(FIRST)[1]


def test_handoffs_folder_holds_only_contract_files():
    names = sorted(p.name for p in (ROOT / "handoffs" / "w5").iterdir())
    assert names == [".gitkeep", "detector_insufficient.json", "detector_supported.json"]


def test_first_delivery_report_matches_files_on_disk():
    report = load("evidence/w5/first_delivery.json")
    for section in ("artifacts_sha256", "code_sha256"):
        for rel, digest in report[section].items():
            assert delivery.sha256_file(ROOT / rel) == digest, f"{rel}: sha256 в отчёте устарел; {REGENERATE}"
    assert sorted(report["code_sha256"]) == delivery.code_files(ROOT)
    for rel, entry in report["outputs"].items():
        assert delivery.sha256_file(ROOT / rel) == entry["sha256"], f"{rel}: sha256 в отчёте устарел; {REGENERATE}"
        assert entry["validator_issues"] == 0 and entry["family_size"] == 2
        assert entry["level_per_test"]["output"] == 0.025
    first, repeat = (report["outputs"][f"handoffs/w5/{pid}.json"] for pid in (FIRST, REPEAT))
    assert (first["status"], first["required_n"], first["n"]) == ("insufficient_evidence", 1255, 300)
    assert (repeat["status"], repeat["supersedes"], repeat["n"]) == ("supported_within_limits", "vrd_detector_fnr", 1255)
    assert repeat["support_pvalue"]["value"] <= repeat["level_per_test"]["output"] < first["support_pvalue"]["value"]
    assert repeat["preconditions"][FAMILY_COUNTED]["status"] == "verified"
    # Версия валидатора в сравнение не входит: она лежит отдельным полем-справкой, и её смена отчёт не ломает.
    compared = {key: value for key, value in report.items() if key != delivery.RECORDED_WITH}
    fresh = delivery.first_delivery(ROOT, report["verified"][0]["result"], report["verified"][1]["result"],
                                    report["verified"][1]["command"])
    assert fresh == compared, REGENERATE
    assert delivery.RECORDED_WITH not in fresh and "validator" not in fresh["versions"]
    assert set(report[delivery.RECORDED_WITH]) == {"validator", "note"}
    assert report["revision"]["number"] == 4
    results = [v["result"] for v in report["verified"] if isinstance(v["result"], dict)]
    sensitivity = next(r for r in results if "all_scenarios" in r)
    assert len(sensitivity["all_scenarios"]) == sensitivity["scenarios"] == 16
    for row in sensitivity["all_scenarios"]:
        assert row["wrong_share_of_all_upper_bound"]["inputs"] == [row["wrong_definite"], row["realizations"]]
        assert row["wrong_share_of_all_upper_bound"]["output"] > row["wrong_definite"] / row["realizations"]
    families = {f["variant"]: f for f in next(r for r in results if "families" in r)["families"]}
    assert families["family_of_two"]["max_not_above_alpha"] is True
    assert families["first_run_at_full_alpha"]["max_not_above_alpha"] is False
    assert '"usable":' not in json.dumps(report)      # пометок прежнего обхода в отчёте нет
    assert '"usable":' not in (ROOT / "evidence" / "w5" / "negative_controls.json").read_text(encoding="utf-8")
    assert report["not_verified"] and report["independent_pass"].startswith("нет")
    for path in report["open_items"].values():
        assert (ROOT / path).exists(), path


def test_report_does_not_depend_on_the_validator_version(monkeypatch):
    """Смена версии валидатора сама по себе отчёт не меняет: сравниваемая часть её не содержит."""
    report = load("evidence/w5/first_delivery.json")
    args = (ROOT, report["verified"][0]["result"], report["verified"][1]["result"], report["verified"][1]["command"])
    before = delivery.first_delivery(*args)
    monkeypatch.setattr(delivery, "VALIDATOR_VERSION", "9.9.9")
    after = delivery.first_delivery(*args)
    assert after == before and "9.9.9" not in json.dumps(after, ensure_ascii=False)


@pytest.mark.parametrize("pid", [FIRST, REPEAT])
def test_delivered_handoffs_use_the_current_schema_version_and_satisfy_s2(pid):
    """Правило S2 на сданных файлах: независимый пересчёт суммы 1 / family_size и собственная проверка BLINDSPOT."""
    doc = load(f"handoffs/w5/{pid}.json")
    assert doc["schema_version"] == SCHEMA_VERSION and validate(doc) == []
    assert s2_problems(doc["records"]) == []
    by_claim = {}
    for record in doc["records"]:
        if record["type"] == "verdict" and record["error_control"]["method"] == "exact_hypergeometric":
            by_claim.setdefault(record["subject"]["id"], []).append(record["error_control"])
    assert list(by_claim) == ["clm_detector_fnr"]
    controls_of_claim = by_claim["clm_detector_fnr"]
    assert {c["alpha"] for c in controls_of_claim} == {0.05}                       # одинаковый alpha
    assert [c["family_size"] for c in controls_of_claim] == [2] * (1 if pid == FIRST else 2)
    total = sum(Fraction(1, c["family_size"]) for c in controls_of_claim)
    assert total == (Fraction(1, 2) if pid == FIRST else 1) and total <= 1          # сумма не больше 1
    assert Fraction(1, 20) / 2 == Fraction(1, 40)                                   # уровень на прогон 0.025


def test_reports_avoid_forbidden_wording():
    """COMMON.md: результат испытаний — число случаев и граница, а не заявление об отсутствии ошибок."""
    forbidden = ["ошибок " + "нет", "полностью " + "проверено", "точность " + "100"]
    files = [*(ROOT / "evidence" / "w5").rglob("*.json"), *(ROOT / "evidence" / "w5").glob("*.md"),
             *(ROOT / "handoffs" / "w5").glob("*.json"), *(ROOT / "mc_blindspot").glob("*.py"),
             ROOT / "mc_blindspot" / "PROTOCOL.md"]
    assert len(files) > 15
    for path in files:
        text = path.read_text(encoding="utf-8").lower()
        for phrase in forbidden:
            assert phrase not in text, f"{path.name}: запрещённая формулировка «{phrase}»"


def test_delivered_outputs_never_recommend_extending_the_viewed_sample():
    """Находка W7: рекомендация дополнить просмотренную выборку ломает предпосылку fixed_n_no_interim_looks."""
    seen = 0
    for pid in (FIRST, REPEAT):
        for record in load(f"handoffs/w5/{pid}.json")["records"]:
            texts = []
            if record["type"] == "verdict":
                texts += [*record["limits"], *record["assumptions"], record["error_control"]["stopping_rule"]]
                if record["what_would_suffice"]:
                    texts.append(record["what_would_suffice"]["description"])
            if record["type"] == "measurement":
                texts += [record["description"], record["cost"]["basis"]]
                assert record["id"] != "msr_audit_extension" and record["cost"]["amount"] != 733
            for text in texts:
                seen += 1
                assert "733" not in text and "расшир" not in text.lower()
                for sentence in text.split(". "):
                    if "дополн" in sentence.lower():
                        assert "нельзя" in sentence or "Не дополнение" in sentence
    assert seen > 30


def test_generated_json_files_end_with_newline_and_hold_no_machine_paths():
    for rel in [*GENERATED, *delivery.REPORTS, "evidence/w5/first_delivery.json"]:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert text.endswith("\n") and json.loads(text) is not None
        assert str(ROOT) not in text
