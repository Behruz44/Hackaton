"""F1: отчёт о качестве сверяется с независимым пересчётом по CSV."""
import csv
from collections import Counter, defaultdict

from mc_mvp import catalog, data_quality
from mc_mvp.provenance import ROOT


def test_counts_match_csv():
    with (ROOT / "data/tidy/siat_1329_20261125.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    r = data_quality.report()
    assert r["counts"]["rows"] == len(rows) == sum(s["n_obs"] for s in r["series"])
    assert r["counts"]["series"] == 42
    dup = [k for k, v in Counter((x["product"], x["period_start"]) for x in rows).items() if v > 1]
    assert r["counts"]["duplicates"] == len(dup) == 0
    assert r["counts"]["non_positive_values"] == sum(1 for x in rows if float(x["value"]) <= 0)
    units = defaultdict(set)
    for x in rows:
        units[x["product"]].add(x["unit"])
    assert r["counts"]["unit_changes"] == sum(1 for u in units.values() if len(u) > 1)


def test_missing_totals_agree_with_catalog_and_frozen_report():
    r = data_quality.report()
    cat = {s["id"]: s for s in catalog.list_series()}
    assert r["counts"]["missing_months_total"] == sum(s["missing"] for s in cat.values()) == 7
    assert {s["id"] for s in r["series"] if not s["complete"]} == {"watermelon", "melon"}
    # замороженный отчёт видит те же пропуски: 4 разрыва у двух рядов
    assert r["counts"]["frozen_report_gaps"] == 4


def test_freshness_and_honest_limits():
    r = data_quality.report()
    by = {s["id"]: s for s in r["series"]}
    assert by["wheat"]["months_behind_retrieval"] == 1  # последний месяц 2026-10, снимок получен в 2026-11
    assert r["outliers"]["status"] == "not_checked"
    assert "не доказывает" in r["boundary"]
    assert len(r["provenance"]["inputs"]["snapshot"]["sha256"]) == 64
