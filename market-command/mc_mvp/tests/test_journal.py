"""F9: журнал запусков. Запись, воспроизведение на 5 функциях, отказы, повреждённые строки, ПДн и пути."""
from __future__ import annotations

import json
import subprocess
import sys
from mc_mvp import VERSION

import pytest

from mc_mvp import blindspot_live, catalog, claims_live, journal, refresh, screening_live
from mc_mvp.provenance import ROOT

AT = "2026-12-01T10:00:00Z"
BREAD = "Хлеб пшеничный из муки 1-го сорта"
IDS = {s["name_ru"]: s["id"] for s in catalog.list_series()}
PAIR = catalog.pairs()[0]
BS = {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "sample_size": 1255,
      "observed_misses": 0, "alpha": 0.05, "family_size": 2, "prior_runs": 1, "data_kind": "synthetic",
      "product": "товар", "region": "регион", "period_start": "2026-10-01", "period_end": "2026-10-31",
      "population": "записи за октябрь", "stated_by": "поставщик", "checked_at": "2026-11-29T09:00:00Z",
      "frame_committed_before_seed": "yes", "sample_matches_draw": "yes", "stated_at": "2026-11-12T08:00:00Z"}
CLAIM = {"product": BREAD, "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 0.15,
         "unit": "percent", "tolerance": 0.01}
META = [{"name_en": "Periodicity", "name_ru": "Периодичность", "value_en": "monthly", "value_ru": "месяц"}]
CASES = {
    "catalog.catalog": {},
    "claims_live.check": {"claim": CLAIM},
    "blindspot_live.check": {"claim": BS},                       
    "screening_live.run": {"input_id": PAIR["input_id"], "output_id": PAIR["output_id"],
                           "start": "2021-06", "end": "2026-10"},
    "refresh.sanitize": {"doc": [{"metadata": META, "data": []}]},
}


def call(fn, request):
    return journal.REGISTRY[fn][0](request)


@pytest.mark.parametrize("fn", sorted(CASES))
def test_record_and_replay_same_hash(fn, tmp_path):
    request = CASES[fn]
    result = call(fn, request)
    rec = journal.record(fn, request, result, tmp_path, AT)
    assert rec["status"] == "ok" and rec["line"] == 1
    data = journal.read_journal(tmp_path / rec["file"])
    assert data["status"] == "ok" and len(data["entries"]) == 1
    entry = data["entries"][0]
    assert entry["fn"] == fn and entry["at"] == AT
    assert (entry["mvp_version"], entry["core_tag"]) == (VERSION, "freeze-core-1.0")
    r = journal.replay(entry)
    assert r["status"] == "match", r
    assert r["got"] == r["expected"] and r["versions_match"] is True and r["inputs_changed"] == []
    kind = "content_hash" if isinstance(result, dict) and "content_hash" in result else "sha256_canonical"
    assert entry["output_hash"]["kind"] == kind
    # результат целиком в журнал не попадает
    assert len(json.dumps(entry)) < len(json.dumps(result, default=repr)) or fn == "refresh.sanitize"


def test_input_hashes_from_provenance(tmp_path):
    result = call("blindspot_live.check", CASES["blindspot_live.check"])
    rec = journal.record("blindspot_live.check", CASES["blindspot_live.check"], result, tmp_path, AT)
    ins = rec["entry"]["input_sha256"]
    assert ins and all(len(v["sha256"]) == 64 for v in ins.values())
    assert ins == {k: {"path": v["path"], "sha256": v["sha256"]} for k, v in result["provenance"]["inputs"].items()}


def test_replay_detects_mismatch_and_changed_input(tmp_path):
    fn, req = "blindspot_live.check", CASES["blindspot_live.check"]
    entry = journal.record(fn, req, call(fn, req), tmp_path, AT)["entry"]
    bad = json.loads(json.dumps(entry))
    bad["output_hash"]["value"] = "0" * 64
    r = journal.replay(bad)
    assert r["status"] == "mismatch" and r["got"] != r["expected"]
    bad = json.loads(json.dumps(entry))
    first = next(iter(bad["input_sha256"]))
    bad["input_sha256"][first]["sha256"] = "f" * 64
    assert first in journal.replay(bad)["inputs_changed"]
    old = {**entry, "mvp_version": "mvp-0.0.1"}
    assert journal.replay(old)["versions_match"] is False


def test_blindspot_without_checked_at_not_journaled(tmp_path):
    req = {"claim": {k: v for k, v in BS.items() if k != "checked_at"}}
    r = journal.record("blindspot_live.check", req, call("blindspot_live.check", req), tmp_path, AT)
    assert r["status"] == "refused" and "checked_at" in r["refusal_reason"]


def test_replay_refusals():
    assert journal.replay("x")["status"] == "refused"
    assert journal.replay({})["status"] == "refused"
    assert journal.replay({"v": 1})["status"] == "refused"


def test_replay_unknown_function_and_error(tmp_path):
    fn, req = "catalog.catalog", {}
    entry = journal.record(fn, req, call(fn, req), tmp_path, AT)["entry"]
    assert journal.replay({**entry, "fn": "os.system"})["status"] == "refused"
    broken = {**entry, "fn": "claims_live.check", "request": {}, "request_sha256": journal.sha256_obj({})}
    assert journal.replay(broken)["status"] == "error"


# ---------- повреждённые строки ----------

def test_corrupt_line_reports_number(tmp_path):
    fn, req = "catalog.catalog", {}
    res = call(fn, req)
    for _ in range(3):
        rec = journal.record(fn, req, res, tmp_path, AT)
    path = tmp_path / rec["file"]
    lines = path.read_text(encoding="utf-8").split("\n")
    for number, mutate in ((2, lambda s: s[:40]), (3, lambda s: ""), (1, lambda s: s.replace('"fn"', '"fx"')),
                           (2, lambda s: s.replace('"request":{}', '"request":{"a":1}'))):
        broken = list(lines)
        broken[number - 1] = mutate(broken[number - 1])
        path.write_text("\n".join(broken), encoding="utf-8")
        r = journal.read_journal(path)
        assert r["status"] == "refused" and r["line"] == number and f"строка {number}" in r["refusal_reason"]
    assert journal.read_journal(tmp_path / "нет.jsonl")["status"] == "refused"
    path.write_bytes(b"\xff\xfe\n")
    assert journal.read_journal(path)["status"] == "refused"


def test_append_keeps_line_numbers(tmp_path):
    res = call("catalog.catalog", {})
    lines = [journal.record("catalog.catalog", {}, res, tmp_path, AT)["line"] for _ in range(3)]
    assert lines == [1, 2, 3]
    other = journal.record("catalog.catalog", {}, res, tmp_path, "2026-12-02T00:00:00Z")
    assert other["file"] != "journal-2026-12-01.jsonl" and other["line"] == 1


# ---------- запреты: ПДн, абсолютные пути, каталог в репозитории ----------

@pytest.mark.parametrize("request_", [
    {"claim": {**CLAIM, "product": "ivan@example.test"}},
    {"claim": {**CLAIM, "product": "+998 71 000 00 00"}},
    {"claim": {**CLAIM, "product": "тел 998-71-000-00-00"}},
    {"claim": {**CLAIM, "product": "/" + "home" + "/user/data.json"}},
    {"claim": {**CLAIM, "product": "C:" + "\\" + "Users\\x\\a.csv"}},
    {"claim": {**CLAIM, "product": "файл=/" + "etc/passwd"}},
])
def test_pii_and_absolute_paths_refused(request_, tmp_path):
    r = journal.record("claims_live.check", request_, {"status": "refused"}, tmp_path, AT)
    assert r["status"] == "refused" and "запрещённый" in r["refusal_reason"]
    assert not list(tmp_path.glob("*"))


def test_dates_numbers_and_relative_paths_allowed(tmp_path):
    req = {"claim": {**BS, "period_start": "2026-10-01", "product": "data/tidy/x.csv"}}
    assert journal.record("blindspot_live.check", req, call("blindspot_live.check", req), tmp_path, AT)["status"] == "ok"


def test_refresh_contact_in_request_not_journaled(tmp_path):
    meta = META + [{"name_en": "Contact person", "value_en": "Ivan Testov, ivan.testov@example.test"}]
    req = {"doc": [{"metadata": meta, "data": []}]}
    assert journal.record("refresh.sanitize", req, call("refresh.sanitize", req), tmp_path, AT)["status"] == "refused"


def test_entries_have_no_absolute_paths_or_pii(tmp_path):
    for fn, req in CASES.items():
        rec = journal.record(fn, req, call(fn, req), tmp_path, AT)
        assert rec["status"] == "ok"
    text = "".join(p.read_text(encoding="utf-8") for p in tmp_path.glob("*.jsonl"))
    assert str(ROOT) not in text and str(tmp_path) not in text and "@" not in text


def test_bad_arguments_refused(tmp_path):
    res = {"status": "ok"}
    assert journal.record("nope", {}, res, tmp_path, AT)["status"] == "refused"
    assert journal.record("catalog.catalog", [], res, tmp_path, AT)["status"] == "refused"
    assert journal.record("catalog.catalog", {}, res, tmp_path, "вчера")["status"] == "refused"
    assert journal.record("catalog.catalog", {}, res, "", AT)["status"] == "refused"
    assert journal.record("catalog.catalog", {}, res, ROOT / "evidence" / "j", AT)["status"] == "refused"
    assert not (ROOT / "evidence" / "j").exists()
    assert journal.record("catalog.catalog", {"x": {1, 2}}, res, tmp_path, AT)["status"] == "refused"


def test_command_line_replay(tmp_path):
    fn, req = "blindspot_live.check", CASES["blindspot_live.check"]
    rec = journal.record(fn, req, call(fn, req), tmp_path, AT)
    ok = subprocess.run([sys.executable, "-m", "mc_mvp.journal", "replay", str(tmp_path / rec["file"])],
                        cwd=ROOT, capture_output=True, text=True)
    assert ok.returncode == 0 and "строка 1 blindspot_live.check: match" in ok.stdout
    (tmp_path / rec["file"]).write_text("{", encoding="utf-8")
    bad = subprocess.run([sys.executable, "-m", "mc_mvp.journal", "replay", str(tmp_path / rec["file"])],
                         cwd=ROOT, capture_output=True, text=True)
    assert bad.returncode == 2 and "строка 1" in bad.stderr and "Traceback" not in bad.stderr
