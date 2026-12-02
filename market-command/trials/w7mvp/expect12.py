"""W7, T-W7-12: ожидания для режима демонстрации (w.fn=demo, шаги 1-6) из прямых вызовов mc_mvp (importlib в момент вызова).
Записываются и коммитятся до первого запроса к странице. Вход специалиста: объём 1200 -> 1100, маржа 0,2 -> 0,3."""
from __future__ import annotations

import hashlib
import importlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
EXP12 = REPO / "evidence" / "w7" / "mvp" / "expectations12"
PAIR = "bread_flour1"
VALUES = {"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]}
PREP = ["январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре", "ноябре", "декабре"]
DAT = ["январю", "февралю", "марту", "апрелю", "маю", "июню", "июлю", "августу", "сентябрю", "октябрю", "ноябрю", "декабрю"]


def mods():
    sys.path.insert(0, str(REPO))
    g = lambda n: importlib.import_module("mc_mvp." + n)  # noqa: E731
    return g("screening_live"), g("investigate"), g("claims_text"), g("claims_live")


def build():
    sl, inv, ct, cl = mods()
    win = sl.RECORDED_WINDOW
    f3 = sl.run("flour_first", "bread_first", *win)
    row = [r for r in sl.run_all(*win)["rows"] if r["pair_id"] == PAIR][0]
    end = inv.windows(PAIR, 12)[-1]
    start = inv.real_case._shift(end, 12)
    f4 = inv.run(PAIR, start, end, [])
    f4e = inv.run(PAIR, start, end, ["volume", "margin"], values=VALUES)
    ch = f4["summary"]["changes"]
    price = ch["msr_retail_price"]["value"]
    pct = math.floor(price)
    text = f"Хлеб пшеничный подорожал более чем на {pct}% в {PREP[int(end[5:]) - 1]} {end[:4]} года к {DAT[int(start[5:]) - 1]} {start[:4]} года."
    ps = ct.parse(text, "ru")
    f5 = cl.check(ps["fields"])
    obs = {o["data"]: o for o in f4e["observed_changes"]}
    return {
        "step_context": {"pair": PAIR, "len": 12, "start": start, "end": end, "screen_window": list(win), "values": VALUES, "text": text},
        "f3": {"status": f3["status"], "p_value": f3["p_value"], "p_adjusted_family": f3["p_adjusted"], "family_size": f3["holm"]["family_size"],
               "p_holm_table_17": row["p_holm_table"], "table_pairs": len(sl.run_all(*win)["rows"]), "asymmetry": f3["statistics"]["asymmetry"],
               "n_months_used": f3["statistics"]["n_months_used"], "data_sha256": f3["data_source"]["sha256"]},
        "f4_no_data": {"status": f4["status"], "verdict": f4["verdict"]["status"], "retail_price_change_pct": price,
                       "input_price_change_pct": ch["msr_upstream_cost"]["value"], "alive": f4["summary"]["alive_hypotheses"],
                       "core_output_sha256": f4["core_output_sha256"]},
        "f4_with_data": {"status": f4e["status"], "refusal_kind": f4e["refusal_kind"], "verdict": f4e["verdict"],
                         "price_before_after": [obs["price"]["start_value"], obs["price"]["end_value"], obs["price"]["change"]["value"]],
                         "input_before_after": [obs["input_price"]["start_value"], obs["input_price"]["end_value"], obs["input_price"]["change"]["value"]],
                         "entered_changes": [{"data": e["data"], "change": e["change"]["value"]} for e in f4e["entered_changes"]],
                         "core_input_sha256": f4e["core_input_sha256"]},
        "f5": {"text": text, "parsed_fields": ps["fields"], "ready": ps["ready_for_check"], "status": f5["status"], "verdict": f5["verdict"]["status"],
               "recomputed": f5["recomputed"]["value"], "threshold_pct": pct, "verdict_content_hash": f5["verdict"].get("content_hash")},
        "case_rules": {"after_demo_run": "в деле 4 шага демонстрации (шаги 2-5: F3? / F4 / F4 с данными / F5) без накопления при повторном прогоне; ручная отметка специалиста остаётся",
                       "repeat_run_same_count": True, "manual_mark_kept": True},
    }


def main():
    EXP12.mkdir(parents=True, exist_ok=True)
    e = build()
    txt = json.dumps(e, sort_keys=True, ensure_ascii=False, indent=1, allow_nan=False) + "\n"
    (EXP12 / "e12.json").write_text(txt, encoding="utf-8")
    (EXP12 / "manifest.json").write_text(json.dumps({"files": {"e12.json": hashlib.sha256(txt.encode()).hexdigest()}}, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: e[k] for k in ("f3", "f4_no_data", "f5")}, ensure_ascii=False)[:1200])


if __name__ == "__main__":
    main()
