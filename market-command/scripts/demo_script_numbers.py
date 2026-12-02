"""Числа сценария защиты на 4 минуты (demo/SCRIPT_4MIN.md): живые вызовы функций mc_mvp на снимке данных.

Запуск из корня репозитория:  python3 scripts/demo_script_numbers.py [--check]
Пишет evidence/mvp/demo/script_numbers.json. Ни одно число сценария не вписано руками: окна выбираются правилом
из кода (см. CHOICE), числа утверждения строятся из пересчитанного значения, числа специалиста для F4 — единственные
входные данные сценария (SPECIALIST_VALUES), они помечены как введённые. Закрытая оценка ядра и мощность F3 читаются из
записанных файлов (evidence/w2/final_decision_1_0.json, evidence/mvp/screening/power_by_length.json).
--check: пересчитать и сравнить с записанным файлом (код 1 при расхождении). Сеть не используется."""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mc_mvp import (CORE_TAG, VERSION, case_file, claims_live, claims_text, investigate,  # noqa: E402
                    screening_live)
from mc_mvp.provenance import sha256_file, sha256_obj  # noqa: E402

OUT = ROOT / "evidence/mvp/demo/script_numbers.json"
PAIR = "bread_flour1"
SCREEN_IDS = ("flour_first", "bread_first")                   # ряды каталога для пары «мука 1-го сорта -> хлеб»
SCREEN_WINDOWS = [("2021-01", "2026-10"), ("2022-01", "2026-10"), ("2021-01", "2026-06")]   # первое с сигналом
INV_LEN = 12
SPECIALIST_VALUES = {"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]}     # вводит специалист: начало и конец окна
CHOICE = ("F3: первое окно из SCREEN_WINDOWS со статусом signal. F4: последнее полное 12-месячное окно пары, на нём "
          "ядро отвечает insufficient_evidence с планом (не отказ входа). F5: текст строится из пересчитанного "
          "изменения цены за то же окно: «более чем на <целая часть>%», поэтому вердикт определённый. F4 с числами "
          "специалиста: те же окно и пара, добавлены SPECIALIST_VALUES.")


def _head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


_PREP = ["январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре", "ноябре",
         "декабре"]
_DAT = ["январю", "февралю", "марту", "апрелю", "маю", "июню", "июлю", "августу", "сентябрю", "октябрю", "ноябрю",
        "декабрю"]


def _in(ym: str) -> str:        # «в октябре 2026 года»
    return f"{_PREP[int(ym[5:]) - 1]} {ym[:4]} года"


def _to(ym: str) -> str:        # «к октябрю 2025 года»
    return f"{_DAT[int(ym[5:]) - 1]} {ym[:4]} года"


def build() -> dict:
    steps = []
    # 1. F3: ценовой сигнал
    f3 = None
    for s, e in SCREEN_WINDOWS:
        r = screening_live.run(*SCREEN_IDS, s, e)
        if r["status"] == "signal":
            f3, f3_req = r, {"input_id": SCREEN_IDS[0], "output_id": SCREEN_IDS[1], "start": s, "end": e}
            break
    if f3 is None:
        raise SystemExit("нет окна с сигналом F3 среди SCREEN_WINDOWS")
    st = f3["statistics"]
    # 2. F4: расследование на последнем полном окне
    end = investigate.windows(PAIR, INV_LEN)[-1]
    start = investigate.real_case._shift(end, INV_LEN)
    f4 = investigate.run(PAIR, start, end, [])
    if f4["status"] != "ok":
        raise SystemExit(f"F4 на окне {start}…{end}: {f4['status']}")
    ch = f4["summary"]["changes"]
    price, cost = ch["msr_retail_price"], ch["msr_upstream_cost"]
    # 3. F4 с числами специалиста
    f4e = investigate.run(PAIR, start, end, ["volume", "margin"], values=SPECIALIST_VALUES)
    obs = {o["data"]: o for o in f4e["observed_changes"]}
    # 4. F5: утверждение текстом
    pct = math.floor(price["value"])
    text = f"Хлеб пшеничный подорожал более чем на {pct}% в {_in(end)} к {_to(start)}."
    parsed = claims_text.parse(text, "ru")
    if not parsed["ready_for_check"]:
        raise SystemExit(f"текст утверждения не разобран: {parsed['unparsed']}")
    f5 = claims_live.check(parsed["fields"])
    if f5["status"] != "checked" or f5["verdict"]["status"] != "supported_within_limits":
        raise SystemExit(f"F5: ожидался определённый вердикт, получено {f5['status']}")
    # 5. дело
    session = [
        {"fn": "screening_live.run", "request": f3_req, "result": f3},
        {"fn": "investigate.run", "request": {"pair_id": PAIR, "start": start, "end": end, "available": []}, "result": f4},
        {"fn": "investigate.run", "request": {"pair_id": PAIR, "start": start, "end": end, "available": ["volume", "margin"]},
         "result": f4e},
        {"fn": "claims_text.parse", "request": {"text": text, "lang": "ru"}, "result": parsed},
        {"fn": "claims_live.check", "request": parsed["fields"], "result": f5},
    ]
    html, bundle = case_file.build(session)
    if bundle["status"] != "ok":
        raise SystemExit(f"дело не собрано: {bundle['refusal_reason']}")
    # закрытая оценка и мощность — из записанных файлов
    fd = json.loads((ROOT / "evidence/w2/final_decision_1_0.json").read_text(encoding="utf-8"))
    crit = {c["id"]: c for c in fd["criteria"]}
    miss, cost_c = crit["core_out_of_family_missed_alarm"], crit["core_cost"]
    pw = json.loads((ROOT / "evidence/mvp/screening/power_by_length.json").read_text(encoding="utf-8"))
    mv = miss["values"][0]

    return {
        "schema": "mc_mvp.demo_script_numbers/0.1", "mvp_version": VERSION, "core_tag": CORE_TAG, "choice_rule": CHOICE,
        "git_head": _head(),
        "snapshot": {"tidy_file": f3["data_source"]["file"], "tidy_sha256": f3["data_source"]["sha256"],
                     "observations_file": f4["provenance"]["inputs"]["observations"]["path"],
                     "observations_sha256": f4["provenance"]["inputs"]["observations"]["sha256"]},
        "step1_signal": {"request": f3_req, "status": f3["status"], "p_adjusted": f3["p_adjusted"], "p_value": f3["p_value"],
                         "asymmetry": st["asymmetry"], "n_months_used": st["n_months_used"], "lag_k": st["lag_k"],
                         "family_size": f3["holm"]["family_size"],
                         "viewed_before_declaration": f3["data_source"]["viewed_before_declaration"],
                         "not_evidence_note": f3["notice"]},
        "step2_investigation": {"request": {"pair_id": PAIR, "start": start, "end": end}, "status": f4["verdict"]["status"],
                                "stop_condition": f4["summary"]["stop_condition"],
                                "retail_price_change_pct": price["value"], "retail_price_labels": price["labels"],
                                "input_price_change_pct": cost["value"], "input_price_labels": cost["labels"],
                                "input_is_proxy": cost["proxy"], "alive_hypotheses": f4["summary"]["alive_hypotheses"],
                                "determinate_possible_on_this_data": f4["plan"]["determinate_possible_on_this_data"],
                                "core_output_sha256": f4["core_output_sha256"]},
        "step3_specialist_data": {"entered": SPECIALIST_VALUES, "status": f4e["status"], "refusal_kind": f4e["refusal_kind"],
                                  "observed_price": {k: obs["price"][k] for k in ("start_value", "end_value", "unit")}
                                  | {"change_pct": obs["price"]["change"]["value"], "outcome": obs["price"]["outcome"]},
                                  "observed_input_price": {k: obs["input_price"][k] for k in ("start_value", "end_value", "unit")}
                                  | {"change_pct": obs["input_price"]["change"]["value"],
                                     "outcome": obs["input_price"]["outcome"]},
                                  "entered_changes": [{"data": e["data"], "change": e["change"]["value"], "unit": e["change"]["unit"]}
                                                      for e in f4e["entered_changes"]],
                                  "verdict": f4e["verdict"], "core_input_sha256": f4e["core_input_sha256"]},
        "step4_claim": {"text": text, "fields": parsed["fields"], "status": f5["status"],
                        "verdict": f5["verdict"]["status"], "recomputed_pct": f5["recomputed"]["value"],
                        "claimed_threshold_pct": pct},
        "step5_case": {"steps": bundle["step_count"], "session_sha256": bundle["session_sha256"],
                       "bundle_sha256": bundle["bundle_sha256"], "html_bytes": len(html.encode("utf-8")),
                       "html_sha256": sha256_obj(html)},
        "limits": {
            "closed_evaluation_1_0": {"file": "evidence/w2/final_decision_1_0.json", "overall": fd["overall_evaluator_criteria"],
                                      "failed": fd["failed"], "missed_alarm_upper_95": mv["value"],
                                      "missed_alarm_count": mv["numerator"], "missed_alarm_determinate": mv["denominator"],
                                      "missed_alarm_threshold": miss["threshold"],
                                      "cost_difference_mean": cost_c["value"], "cost_threshold": cost_c["threshold"],
                                      "scenario_count": fd["report"]["scenario_count"]},
            "f3_power": {"file": "evidence/mvp/screening/power_by_length.json", "target_power": pw["target_power"],
                         "points_without_lowered_noise_below_target": pw["rows_target_not_reached"],
                         "points_total": len(pw["rows"]), "worlds_not_excluded": pw["rows_not_excluded"],
                         "reason": pw["conclusion"]},
        },
    }


def main() -> int:
    doc = build()
    text = json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if "--check" in sys.argv:
        old = json.loads(OUT.read_text(encoding="utf-8"))
        old.pop("git_head"), doc.pop("git_head")
        if old != doc:
            print("script_numbers.json расходится с живым пересчётом")
            return 1
        print("script_numbers.json совпадает с живым пересчётом")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"записано {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
