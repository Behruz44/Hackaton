"""Тесты протокола выборки: жребий, журнал событий, проверка трёх предпосылок."""
from __future__ import annotations

import hashlib
import hmac
import json
from copy import deepcopy

import pytest

from mc_contracts.hashing import content_hash, entry_hash

from mc_blindspot import protocol, verify_protocol
from mc_blindspot.protocol import ProtocolFormatError
from mc_blindspot.synthetic import det_hex, honest_protocol, labelled, log_from, make_ids
from mc_blindspot.verify_protocol import check_documents

from .helpers import statuses

PID = "unit_case"
IDS = make_ids(200)
SEED = det_hex("test_protocol", "seed")
N = 40
ORDER = protocol.draw_order(IDS, SEED)
FRAME, DRAW, VOLUME = protocol.PRECONDITIONS


def honest(positives=frozenset(), n=N):
    return honest_protocol(PID, IDS, SEED, n, 0.05, 1, positives)


def steps(records, n=None, ids=IDS, seed=SEED):
    """Шаги честного журнала для предъявленных записей: объём объявлен равным их числу."""
    fh = protocol.frame_hash(ids)
    return [
        ("frame_committed", "frame", {"frame_hash": fh, "frame_size": len(ids)}),
        ("design_fixed", "auditor", {"n": len(records) if n is None else n, "alpha": 0.05, "family_size": 1}),
        ("seed_received", "seed", {"seed": seed, "frame_hash_seen": fh}),
        ("results_viewed", "auditor", {"checked": len(records), "results_hash": protocol.results_hash(records)}),
    ]


def look(records):
    return ("results_viewed", "auditor", {"checked": len(records), "results_hash": protocol.results_hash(records)})


def design(n):
    return ("design_fixed", "auditor", {"n": n, "alpha": 0.05, "family_size": 1})


def check_of(ids, step_list, records):
    return check_documents(protocol.new_frame(PID, ids), log_from(PID, step_list), protocol.new_results(PID, records))


def violated(check):
    return {name for name, status in statuses(check).items() if status == "violated"}


# ---------- жребий ----------

def test_draw_is_ascending_hmac_sha256_of_seed_and_identifier():
    keys = [hmac.new(bytes.fromhex(SEED), rid.encode("utf-8"), hashlib.sha256).digest() for rid in ORDER]
    assert keys == sorted(keys)
    assert sorted(ORDER) == sorted(IDS)
    assert protocol.draw(IDS, SEED, N) == ORDER[:N]
    assert protocol.draw_key(SEED, IDS[0]) == hmac.new(bytes.fromhex(SEED), IDS[0].encode(), hashlib.sha256).digest()


def test_draw_depends_on_seed_and_not_on_order_of_the_list():
    assert protocol.draw_order(list(reversed(IDS)), SEED) == ORDER
    assert protocol.draw_order(IDS, det_hex("test_protocol", "another seed")) != ORDER


def test_frame_hash_commits_to_every_identifier_and_to_order():
    base = protocol.frame_hash(IDS)
    assert protocol.frame_hash(list(IDS)) == base
    assert protocol.frame_hash(IDS[:-1]) != base
    assert protocol.frame_hash([IDS[1], IDS[0], *IDS[2:]]) != base
    assert protocol.frame_hash([*IDS[:-1], IDS[-1] + "x"]) != base


@pytest.mark.parametrize("seed", ["", "zz" * 16, "ab" * 15, "AB" * 16, "abc"])
def test_short_or_malformed_seed_is_rejected(seed):
    with pytest.raises(ProtocolFormatError):
        protocol.draw_order(IDS, seed)


# ---------- честный протокол ----------

def test_honest_protocol_is_verified():
    check = check_documents(*honest())
    assert check["all_verified"] is True
    assert set(statuses(check).values()) == {"verified"}
    assert all(p["reasons"] == [] for p in check["preconditions"])
    assert check["counts"] == {"N0": 200, "n": N, "k": 0}
    assert check["design"] == {"n": N, "alpha": 0.05, "family_size": 1}
    assert check["content_hash"] == content_hash(check)
    assert [p["name"] for p in check["not_covered"]] == ["reference_procedure_error_free"]


def test_positive_results_are_counted_but_do_not_affect_the_protocol():
    check = check_documents(*honest(positives=frozenset(ORDER[:3])))
    assert check["all_verified"] and check["counts"]["k"] == 3


def test_check_is_reproducible():
    assert check_documents(*honest()) == check_documents(*honest())


# ---------- выборка не совпадает с жребием ----------

@pytest.mark.parametrize("position", [0, N // 2, N - 1])
@pytest.mark.parametrize("replacement", [N, N + 7, len(IDS) - 1])
def test_one_replaced_record_is_not_accepted(position, replacement):
    sample = list(ORDER[:N])
    sample[position] = ORDER[replacement]
    records = labelled(sample)
    check = check_of(IDS, steps(records), records)
    assert violated(check) == {DRAW}
    assert not check["all_verified"]


def test_replaced_record_without_touching_the_log_breaks_two_preconditions():
    frame, log, results = honest()
    results["records"][5]["id"] = ORDER[N + 1]
    assert violated(check_documents(frame, log, results)) == {DRAW, VOLUME}


def test_record_outside_the_frame_and_duplicates_are_not_accepted():
    outside = labelled([*ORDER[:N - 1], "rec_99999"])
    assert DRAW in violated(check_of(IDS, steps(outside), outside))
    doubled = labelled([*ORDER[:N - 1], ORDER[0]])
    assert DRAW in violated(check_of(IDS, steps(doubled), doubled))


def test_sample_taken_with_another_seed_or_from_the_tail_is_not_accepted():
    other = labelled(protocol.draw(IDS, det_hex("test_protocol", "another seed"), N))
    assert violated(check_of(IDS, steps(other), other)) == {DRAW}
    tail = labelled(ORDER[-N:])
    assert violated(check_of(IDS, steps(tail), tail)) == {DRAW}


def test_two_seeds_leave_the_draw_undefined():
    records = labelled(ORDER[:N])
    s = steps(records)
    s.insert(3, ("seed_received", "seed", {"seed": det_hex("test_protocol", "second"), "frame_hash_seen": protocol.frame_hash(IDS)}))
    assert DRAW in violated(check_of(IDS, s, records))


# ---------- список изменён после зерна ----------

def test_frame_edited_after_seed_is_detected():
    frame, log, results = honest()
    for edited in (IDS[:-1], [*IDS[:-1], "rec_new"], [IDS[1], IDS[0], *IDS[2:]]):
        check = check_documents(protocol.new_frame(PID, edited), log, results)
        assert {FRAME, DRAW} <= violated(check)


def test_recommit_after_seed_is_detected():
    records = labelled(ORDER[:N])
    edited = IDS[:-1] if ORDER.index(IDS[-1]) >= N else IDS[1:]
    s = steps(records)
    s.insert(3, ("frame_committed", "frame", {"frame_hash": protocol.frame_hash(edited), "frame_size": len(edited)}))
    assert FRAME in violated(check_of(edited, s, records))


def test_commit_logged_after_seed_is_detected():
    records = labelled(ORDER[:N])
    commit, fixed, seed, viewed = steps(records)
    assert violated(check_of(IDS, [fixed, seed, commit, viewed], records)) == {FRAME}


def test_seed_issued_for_another_frame_hash_is_detected():
    records = labelled(ORDER[:N])
    s = steps(records)
    s[2] = ("seed_received", "seed", {"seed": SEED, "frame_hash_seen": protocol.frame_hash(IDS[:-1])})
    assert violated(check_of(IDS, s, records)) == {FRAME}


def test_seed_from_the_party_that_prepared_the_frame_is_not_accepted():
    records = labelled(ORDER[:N])
    s = steps(records)
    s[2] = ("seed_received", "frame", s[2][2])
    assert violated(check_of(IDS, s, records)) == {FRAME}


def test_missing_commit_or_seed_is_a_violation():
    records = labelled(ORDER[:N])
    commit, fixed, seed, viewed = steps(records)
    assert {FRAME, DRAW} <= violated(check_of(IDS, [fixed, seed, viewed], records))
    assert {FRAME, DRAW} <= violated(check_of(IDS, [commit, fixed, viewed], records))


# ---------- объём и просмотры ----------

def test_volume_changed_after_results_is_detected():
    records = labelled(ORDER[:N])
    commit, _, seed, viewed = steps(records)
    half = records[:N // 2]
    grown = [commit, design(N // 2), seed, look(half), design(N), viewed]
    assert violated(check_of(IDS, grown, records)) == {VOLUME}
    big = labelled(ORDER[:N + 10])
    cut = [commit, design(N + 10), seed, look(big), design(N)]
    assert violated(check_of(IDS, cut, records)) == {VOLUME}


def test_volume_fixed_after_seed_or_after_results_is_detected():
    records = labelled(ORDER[:N])
    commit, fixed, seed, viewed = steps(records)
    assert violated(check_of(IDS, [commit, seed, fixed, viewed], records)) == {VOLUME}
    assert violated(check_of(IDS, [commit, seed, viewed, fixed], records)) == {VOLUME}
    assert violated(check_of(IDS, [commit, seed, viewed], records)) == {VOLUME}


def test_interim_and_repeated_looks_are_detected():
    records = labelled(ORDER[:N])
    commit, fixed, seed, viewed = steps(records)
    assert violated(check_of(IDS, [commit, fixed, seed, look(records[:10]), viewed], records)) == {VOLUME}
    assert violated(check_of(IDS, [commit, fixed, seed, viewed, viewed], records)) == {VOLUME}
    assert violated(check_of(IDS, [commit, fixed, seed], records)) == {VOLUME}
    assert violated(check_of(IDS, [commit, fixed, viewed, seed], records)) == {VOLUME}


def test_presented_count_must_equal_fixed_volume():
    short = labelled(ORDER[:N - 1])          # последняя запись жребия не предъявлена
    assert violated(check_of(IDS, steps(short, n=N), short)) == {VOLUME}
    long = labelled(ORDER[:N + 1])
    assert violated(check_of(IDS, steps(long, n=N), long)) == {VOLUME}


def test_result_changed_after_the_look_is_detected():
    frame, log, results = honest(positives=frozenset(ORDER[:2]))
    results["records"][0]["reference_positive"] = False
    check = check_documents(frame, log, results)
    assert violated(check) == {VOLUME}
    assert check["counts"]["k"] == 1


def test_volume_larger_than_frame_is_a_violation():
    records = labelled(ORDER)
    assert VOLUME in violated(check_of(IDS, steps(records, n=len(IDS) + 1), records))


# ---------- целостность журнала ----------

def test_edited_log_entry_breaks_all_three_preconditions():
    frame, log, results = honest()
    log["entries"][1]["data"]["n"] = N + 5
    assert violated(check_documents(frame, log, results)) == {FRAME, DRAW, VOLUME}


@pytest.mark.parametrize("mutate", [
    lambda log: log["entries"].pop(1),
    lambda log: log["entries"].reverse(),
    lambda log: log["entries"][2].__setitem__("at", "2026-11-09T00:00:00Z"),
    lambda log: log["entries"][0].__setitem__("protocol_id", "another_case"),
    lambda log: log["entries"][3].__setitem__("seq", 9),
])
def test_broken_chain_or_numbering_is_detected(mutate):
    frame, log, results = honest()
    mutate(log)
    assert violated(check_documents(frame, log, results)) == {FRAME, DRAW, VOLUME}


def test_fully_rebuilt_log_is_not_detected_by_the_chain():
    """Известная граница: автор журнала может пересобрать его целиком; цепочка хешей этого не видит."""
    frame, log, results = honest()
    for entry in log["entries"]:
        entry["at"] = entry["at"].replace("2026-11-10", "2026-11-11")
    prev = "sha256:" + "0" * 64
    for entry in log["entries"]:
        entry["prev_hash"] = prev
        entry["entry_hash"] = prev = entry_hash(entry)
    assert check_documents(frame, log, results)["all_verified"]


# ---------- формат ----------

def test_malformed_files_are_format_errors():
    frame, log, results = honest()
    cases = []
    bad = deepcopy(frame); bad["ids"].append(bad["ids"][0]); cases.append((bad, log, results))
    bad = deepcopy(frame); bad["kind"] = "list"; cases.append((bad, log, results))
    bad = deepcopy(frame); bad["ids"] = []; cases.append((bad, log, results))
    bad = deepcopy(log); bad["entries"][0]["event"] = "frame_changed"; cases.append((frame, bad, results))
    bad = deepcopy(log); del bad["entries"][0]["actor"]; cases.append((frame, bad, results))
    bad = deepcopy(log); bad["entries"][1]["data"]["n"] = True; cases.append((frame, bad, results))
    bad = deepcopy(log); bad["entries"][1]["data"]["alpha"] = 1.5; cases.append((frame, bad, results))
    bad = deepcopy(log); bad["entries"][2]["data"]["seed"] = "1234"; cases.append((frame, bad, results))
    bad = deepcopy(log); bad["entries"][3]["data"]["extra"] = 1; cases.append((frame, bad, results))
    bad = deepcopy(log); bad["entries"][0]["at"] = "2026-13-40T00:00:00Z"; cases.append((frame, bad, results))
    bad = deepcopy(results); bad["records"][0]["reference_positive"] = "no"; cases.append((frame, log, bad))
    bad = deepcopy(results); bad["protocol_id"] = "another_case"; cases.append((frame, log, bad))
    bad = deepcopy(results); bad["format_version"] = "2"; cases.append((frame, log, bad))
    for docs in cases:
        with pytest.raises(ProtocolFormatError):
            check_documents(*docs)


# ---------- командная строка ----------

def write(tmp_path, docs):
    paths = []
    for name, doc in zip(("frame.json", "log.json", "results.json"), docs):
        path = tmp_path / name
        protocol.write_json(path, doc)
        paths.append(str(path))
    return paths


def test_cli_writes_check_and_returns_zero_for_honest_protocol(tmp_path, capsys):
    frame, log, results = write(tmp_path, honest())
    out = tmp_path / "evidence" / "w5" / f"protocol_check_{PID}.json"
    code = verify_protocol.main(["--frame", frame, "--log", log, "--results", results, "--root", str(tmp_path)])
    assert code == 0
    check = json.loads(out.read_text(encoding="utf-8"))
    assert check["all_verified"] and check["content_hash"] == content_hash(check)
    assert check["inputs"]["frame"] == {"path": "frame.json", "file_sha256": protocol.file_sha256(frame)}
    assert str(tmp_path) not in out.read_text(encoding="utf-8")
    assert "verified" in capsys.readouterr().out
    first = out.read_bytes()
    verify_protocol.main(["--frame", frame, "--log", log, "--results", results, "--root", str(tmp_path)])
    assert out.read_bytes() == first


def test_cli_returns_one_and_names_reasons_for_violated_protocol(tmp_path, capsys):
    docs = honest()
    docs[2]["records"][3]["id"] = ORDER[N + 2]
    frame, log, results = write(tmp_path, docs)
    out = tmp_path / "check.json"
    assert verify_protocol.main(["--frame", frame, "--log", log, "--results", results, "--out", str(out)]) == 1
    check = json.loads(out.read_text(encoding="utf-8"))
    assert statuses(check)[DRAW] == "violated"
    assert all(p["reasons"] for p in check["preconditions"] if p["status"] == "violated")
    assert "violated" in capsys.readouterr().out


def test_cli_returns_two_and_writes_nothing_for_unreadable_input(tmp_path, capsys):
    frame, log, results = write(tmp_path, honest())
    (tmp_path / "log.json").write_text("{не json", encoding="utf-8")
    out = tmp_path / "check.json"
    assert verify_protocol.main(["--frame", frame, "--log", log, "--results", results, "--out", str(out)]) == 2
    assert not out.exists()
    frame, log, results = write(tmp_path, honest())
    assert verify_protocol.main(["--frame", frame, "--log", log, "--results", results, "--id", "another",
                                 "--out", str(out)]) == 2
    assert not out.exists()
    assert "ошибка" in capsys.readouterr().err


def test_protocol_cli_builds_a_log_that_verifies(tmp_path, capsys):
    frame_path, log_path, results_path = (tmp_path / name for name in ("frame.json", "log.json", "results.json"))
    protocol.write_json(frame_path, protocol.new_frame(PID, IDS))
    assert protocol.main(["commit", str(frame_path)]) == 0
    commit = json.loads(capsys.readouterr().out)
    assert commit == {"frame_hash": protocol.frame_hash(IDS), "frame_size": len(IDS),
                      "file_sha256": protocol.file_sha256(frame_path)}

    def append(at, actor, event, data, *extra):
        return protocol.main(["append", str(log_path), "--at", at, "--actor", actor, "--event", event,
                              "--data", json.dumps(data), *extra])

    assert append("2026-11-10T08:00:00Z", "owner", "frame_committed",
                  {"frame_hash": commit["frame_hash"], "frame_size": commit["frame_size"]}) == 2  # нет --protocol-id
    assert append("2026-11-10T08:00:00Z", "owner", "frame_committed",
                  {"frame_hash": commit["frame_hash"], "frame_size": commit["frame_size"]}, "--protocol-id", PID) == 0
    assert append("2026-11-10T09:00:00Z", "auditor", "design_fixed", {"n": N, "alpha": 0.05, "family_size": 1}) == 0
    assert append("2026-11-10T10:00:00Z", "issuer", "seed_received",
                  {"seed": SEED, "frame_hash_seen": commit["frame_hash"]}) == 0
    capsys.readouterr()
    assert protocol.main(["draw", str(frame_path), "--seed", SEED, "--n", str(N)]) == 0
    sample = json.loads(capsys.readouterr().out)
    assert sample == ORDER[:N]
    records = labelled(sample)
    protocol.write_json(results_path, protocol.new_results(PID, records))
    assert append("2026-11-11T10:00:00Z", "auditor", "results_viewed",
                  {"checked": N, "results_hash": protocol.results_hash(records)}) == 0
    assert append("2026-11-11T11:00:00Z", "auditor", "results_viewed", {"checked": N}) == 2  # нет results_hash
    out = tmp_path / "check.json"
    assert verify_protocol.main(["--frame", str(frame_path), "--log", str(log_path), "--results", str(results_path),
                                 "--out", str(out)]) == 0


# ---------- случайные одиночные правки ----------

def test_random_single_edits_of_presented_files_never_pass_verification():
    """Любая одиночная правка списка, результатов или журнала (без пересборки цепочки) не даёт all_verified.

    Правки порождает генератор с фиксированным зерном; свойство обязано выполняться для любой правки
    из перечисленных, поэтому результат не зависит от версии генератора случайных чисел.
    """
    import random
    rng = random.Random(20261119)
    edits = ("result_id", "result_removed", "result_added", "result_flipped", "frame_removed", "frame_added",
             "frame_swapped", "frame_renamed", "log_value", "log_removed", "log_repeated", "log_swapped")
    seen = dict.fromkeys(edits, 0)
    for trial in range(600):
        frame, log, results = deepcopy(honest(positives=frozenset(ORDER[:2]) if trial % 2 else frozenset()))
        records, entries, ids = results["records"], log["entries"], frame["ids"]
        edit = edits[trial % len(edits)]
        if edit == "result_id":
            i = rng.randrange(len(records))
            records[i]["id"] = rng.choice([x for x in IDS if x != records[i]["id"]] + ["rec_outside"])
        elif edit == "result_removed":
            records.pop(rng.randrange(len(records)))
        elif edit == "result_added":
            records.append({"id": rng.choice(IDS + ["rec_outside"]), "reference_positive": rng.random() < 0.5})
        elif edit == "result_flipped":
            i = rng.randrange(len(records))
            records[i]["reference_positive"] = not records[i]["reference_positive"]
        elif edit == "frame_removed":
            ids.pop(rng.randrange(len(ids)))
        elif edit == "frame_added":
            ids.insert(rng.randrange(len(ids)), "rec_added")
        elif edit == "frame_swapped":
            i, j = rng.sample(range(len(ids)), 2)
            ids[i], ids[j] = ids[j], ids[i]
        elif edit == "frame_renamed":
            ids[rng.randrange(len(ids))] += "_renamed"
        elif edit == "log_value":
            entry = rng.choice(entries)
            key = rng.choice(sorted(entry["data"]))
            value = entry["data"][key]
            if isinstance(value, float):
                entry["data"][key] = 0.1
            elif isinstance(value, int):
                entry["data"][key] = value + rng.choice([1, 5])
            elif key == "seed":
                entry["data"][key] = det_hex("test_protocol", "edited seed", trial)
            else:
                entry["data"][key] = "sha256:" + det_hex("test_protocol", "edited hash", trial)
        elif edit == "log_removed":
            entries.pop(rng.randrange(len(entries)))
        elif edit == "log_repeated":
            entries.insert(rng.randrange(len(entries) + 1), deepcopy(rng.choice(entries)))
        else:
            i, j = rng.sample(range(len(entries)), 2)
            entries[i], entries[j] = entries[j], entries[i]
        try:
            check = check_documents(frame, log, results)
        except ProtocolFormatError:
            continue
        seen[edit] += 1
        assert not check["all_verified"], (trial, edit)
    assert all(count > 0 for count in seen.values())
