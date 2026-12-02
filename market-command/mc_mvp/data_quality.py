"""F1. Качество данных снимка: пропуски, дубли, смена единиц, свежесть, неположительные значения.

Основа — замороженный отчёт mc_data.quality.analyse (пропуски, нерегулярность, дубли, смена единиц); здесь он
дополняется месячной картой пропусков и свежестью относительно времени получения снимка. Отчёт ничего не
исправляет и не оценивает достоверность значений: выбросы не проверяются, пока правило не объявлено.

    report() -> dict
"""
from __future__ import annotations

from datetime import date

from mc_data.quality import analyse
from mc_data.tidy import read_tidy

from . import CORE_TAG, VERSION
from .catalog import SNAPSHOT_CSV, _build
from .provenance import ROOT, provenance


def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def report() -> dict:
    rows = read_tidy(ROOT / SNAPSHOT_CSV)
    base = analyse(rows)
    cat = _build()
    retrieved = cat[0]["retrieved_at"]
    retrieved_month = retrieved[:7]
    non_month = sorted({r.period for r in rows
                        if not (r.period_start[8:] == "01" and r.period_start[:7] == r.period_end[:7]
                                and _is_month_end(r.period_end))})
    nonpos = sorted({(r.product, r.period_start) for r in rows if r.value <= 0})
    per_series = []
    for s in cat:
        lag = _months_between(s["periods"][1], retrieved_month)
        per_series.append({
            "id": s["id"], "name_ru": s["name_ru"], "name_uz": s["name_uz"], "n_obs": s["n_obs"],
            "periods": s["periods"], "missing": s["missing"], "missing_periods": s["missing_periods"],
            "months_behind_retrieval": lag, "complete": s["missing"] == 0,
        })
    gaps_by_series = [{"product": g["product"], "missing_from": g["missing_from"], "missing_to": g["missing_to"],
                       "missing_days": g["missing_days"]} for g in base["gaps"]]
    last_months = sorted({s["periods"][1] for s in cat})
    return {
        "mvp_version": VERSION, "core_tag": CORE_TAG,
        "counts": {
            "series": len(cat), "rows": len(rows),
            "series_with_missing": sum(1 for s in cat if s["missing"]),
            "missing_months_total": sum(s["missing"] for s in cat),
            "frozen_report_gaps": len(base["gaps"]), "irregular": len(base["irregular"]),
            "duplicates": len(base["duplicates"]), "unit_changes": len(base["unit_changes"]),
            "non_calendar_month_periods": len(non_month), "non_positive_values": len(nonpos),
        },
        "series": per_series,
        "frozen_report_gaps": gaps_by_series,
        "non_calendar_month_periods": [{"start": a, "end": b} for a, b in non_month],
        "non_positive_values": [{"product": p, "period_start": d} for p, d in nonpos],
        "freshness": {"retrieved_at": retrieved, "last_months_present": last_months,
                      "note": "свежесть — отставание последнего месяца ряда от месяца получения снимка; "
                              "новее снимка данных здесь нет"},
        "outliers": {"status": "not_checked", "reason": "правило выбросов не объявлено; проверка не выполнялась"},
        "boundary": "Отчёт перечисляет формальные находки по снимку (пропуски, дубли, единицы, свежесть). "
                    "Он не оценивает достоверность значений и не доказывает отсутствие ошибок в источнике.",
        "provenance": provenance({"snapshot": SNAPSHOT_CSV}),
    }


def _is_month_end(d: str) -> bool:
    from datetime import timedelta
    return (date.fromisoformat(d) + timedelta(days=1)).day == 1


if __name__ == "__main__":
    import json
    print(json.dumps(report()["counts"], ensure_ascii=False, indent=2))
