"""W7-D13: происхождение входа «наблюдения» в F4: sha256, если файл читался; иначе явное «не читался»."""
from __future__ import annotations

from mc_mvp import investigate as inv
from mc_mvp.provenance import ROOT, sha256_file


def obs(r):
    return r["provenance"]["inputs"]["observations"]


def test_refusal_before_reading_says_not_read_explicitly():
    for args in (("no_such_pair", "2021-10", "2022-10", []), ("bread_flour1", "2022-10", "2021-10", []),
                 ("bread_flour1", "2021-10", "2022-10", ["bogus"]), ("bread_flour1", "2021-1", "2022-10", [])):
        r = inv.run(*args)
        o = obs(r)
        assert r["status"] == "refused" and o["path"] == inv.OBSERVATIONS
        assert o["sha256"] is None and o["read"] is False and o["note"].startswith("не читался"), args


def test_file_that_was_read_carries_its_sha256_in_ok_and_in_late_refusals():
    want = sha256_file(ROOT / inv.OBSERVATIONS)
    ok = inv.run("bread_flour1", "2021-10", "2022-10", [])
    assert ok["status"] == "ok" and obs(ok)["sha256"] == want and "read" not in obs(ok)
    late = inv.run("bread_flour1", "2024-03", "2025-03", ["volume", "margin"], values={"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]})
    assert late["status"] == "refused" and obs(late)["sha256"] == want


def test_unparsable_passed_file_is_not_labelled_as_not_read(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{не json", encoding="utf-8")
    r = inv.run("bread_flour1", "2021-10", "2022-10", [], observations=str(bad))
    assert r["status"] == "refused" and r["refusal_kind"] == "observations"
    assert obs(r)["sha256"] is None and "не разобрана" in obs(r)["note"] and "не читался" not in obs(r)["note"]
