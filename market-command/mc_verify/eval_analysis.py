"""Сводка и разбор пересчёта оценки W2 (вызывается из mc_verify.eval_recalc)."""
from collections import Counter

INDEPENDENCE = {
    "received_ready": [
        "truth/*.json — истина и поля оракула, записанные генератором и оракулом W2 (используются: true_answer, stratum, substratum, "
        "noise_level, family, params_t0, shocks, planted_contradiction, oracle.resolvable для классов, как требует DESIGN.md)",
        "model/declared.py 0.3.0 и model/README.md — объявленная модель W0 (27 гипотез, шоки обоих знаков): формулы переписаны в "
        "mc_verify.eval_recalc из текста, сверка с declared.py — тестом, если файл доступен",
        "DESIGN.md — определения классов, слоёв и оракула",
        "core_outputs/*.json — сырые выходы ядра (W3), полученные оценщиком; ядро W7 не запускала",
        "inputs/*.json — входы сценариев от генератора W2",
    ],
    "recomputed_here": [
        "проверка каждого выхода ядра mc_verify (и валидатором-чёрным ящиком, если не --no-blackbox)",
        "класс исхода по таблице DESIGN.md по собственному коду (случаи case_mismatch / no_verdict / core_failure тоже)",
        "доли и верхние границы Клоппера–Пирсона (mc_verify.calc) по всем группам отчёта",
        "множества допустимых исходов восьми гипотез — своя сетка 6 точек по параметрам и шокам, оба семейства",
        "истинные изменения без шума — из params_t0 и shocks по формулам модели; сверка с true_change истины",
        "поля оракула (resolvable, answer_if_resolvable, alarm_detectable, consistent_all_public, single_answer_candidates, "
        "misleading, min_cost_to_resolve, resolvable_ignoring_budget, subsets_checked) — перебором подмножеств открытых измерений",
        "следствия гипотез в каждом выходе ядра против собственной сетки",
    ],
    "not_checked": [
        "генерация сценариев: распределение по слоям, параметры t0, шоки и шум взяты из истины, а не разыграны заново по зерну",
        "внесённый шум и noise_applied: значения t1 во входах с шумом не пересчитывались из истины",
        "правильность подмены противоречия (критерии 1–2 DESIGN.md): взята из истины как данность",
        "достаточность сетки 6 точек: оракул по определению — сетка; исходы между узлами сетки не исследовались",
        "поле resolving_subset_min_cost: в DESIGN.md не определено",
        "базовая стратегия «самое дешёвое первым» и средние стоимости",
        "строгий вариант отчёта (report_strict) отдельно: невалидных выходов нет, он совпадает с основным",
    ],
}


def _rel(p):
    """Путь относительно корня рабочего каталога; абсолютные пути в доказательства не пишутся."""
    from pathlib import Path
    from .eval_recalc import ROOT
    p = Path(p).resolve()
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return p.name


def analyse(res, data, outputs, report, sha_dir):
    rows = res["rows"]
    cnt = Counter(r["class"] for r in rows)
    bb_rows = [r for r in rows if r["validator_codes"] is not None]
    mine_viol = [r["scenario_id"] for r in rows if r["mc_verify_codes"]]
    bb_viol = [r["scenario_id"] for r in bb_rows if r["validator_codes"]]
    code_mismatch = [{"scenario_id": r["scenario_id"], "mc_verify": r["mc_verify_codes"], "validator": r["validator_codes"]}
                     for r in bb_rows if r["mc_verify_codes"] != r["validator_codes"]]
    oracle_cls = [r for r in rows if r["class"] != r["class_with_mc_verify_oracle"]]
    alarm_flag = [r["scenario_id"] for r in rows if r["alarm_expected"] != r["alarm_expected_truth"]]
    od = res["oracle_differences"]
    field_counts = Counter(k for x in od for k in x["differences"])
    analysis = []
    for x in od:
        d = x["differences"]
        if set(d) == {"resolvable_ignoring_budget"}:
            analysis.append({
                "scenario_id": x["scenario_id"], "class": "двусмысленность DESIGN.md (поле не определено)",
                "detail": d,
                "explanation": "DESIGN.md п. 5 называет resolvable_ignoring_budget без определения. mc_verify требует, как в п. 4 для resolvable, "
                               "чтобы единственный ответ совпадал с истинным; истина ставит true при misleading = true (ответ модели неверен). "
                               "На классы не влияет: классы используют только resolvable."})
        else:
            analysis.append({"scenario_id": x["scenario_id"], "class": "не разобрано", "detail": d})
    summary = {
        "scenarios": len(rows),
        "a_outputs_checked_mc_verify": len([r for r in rows if r["mc_verify_codes"] is not None]),
        "a_outputs_with_violations_mc_verify": len(mine_viol),
        "a_outputs_checked_blackbox": len(bb_rows),
        "a_outputs_with_violations_blackbox": len(bb_viol),
        "a_code_set_mismatches": len(code_mismatch),
        "b_classes_matched": len(rows) - len(res["class_differences"]),
        "b_classes_differ": len(res["class_differences"]),
        "b_class_counts": {k: cnt[k] for k in sorted(cnt)},
        "b_alarm_expected_flag_differs": len(alarm_flag),
        "c_metric_values_compared_groups": len(res["metrics"]),
        "c_metric_differences": len(res["metric_differences"]),
        "d_oracle_full": {"scenarios": len(rows), "matched_all_fields": len(rows) - len(od), "differ": len(od), "by_field": dict(field_counts),
                          "classes_change_with_mc_verify_oracle": len(oracle_cls)},
        "d_oracle_sample": {k: res["oracle_sample"][k] for k in ("seed", "size", "matched")} | {"differ": len(res["oracle_sample"]["differences"])},
        "d_true_change_differences": len(res["change_differences"]),
        "d_core_implications_vs_mc_verify_grid_differences": len(res["implication_differences"]),
        "f_answer_direction_overall": {k: (v if not isinstance(v, dict) else f"{v['numerator']}/{v['denominator']}")
                                       for k, v in res["answer_direction"]["overall"].items()},
        "f_answer_direction_differences": len(res["answer_direction_differences"]),
        "g_outcome_vectors": {k: res["outcome_vectors"][k] for k in ("vectors", "by_result", "hypotheses_never_resolved_count")},
        "d_attainable_full_information_differ": sum(1 for x in od if "attainable_full_information" in x["differences"]),
        "e_none_substratum_determinate_conduct_changed": res["none_substratum"]["determinate_conduct_changed"],
        "e_none_substratum_determinate": res["none_substratum"]["determinate"],
    }
    return {
        "what": "Независимый пересчёт открытой оценки W2 на учебном наборе devsim-0.2.0",
        "command": "python -m mc_verify.eval_recalc",
        "inputs": {"data": _rel(data), "outputs": _rel(outputs), "report": _rel(report),
                   "sha256_dir_inputs": sha_dir(data / "inputs"), "sha256_dir_truth": sha_dir(data / "truth"),
                   "sha256_dir_outputs": sha_dir(outputs),
                   "hash_rule": "путь\\0sha256(файла)\\n по отсортированным относительным путям"},
        "independence": INDEPENDENCE,
        "summary": summary,
        "caveat": "Совпадение с оценщиком показывает согласие двух реализаций одного DESIGN.md на этих данных, а не правильность "
                  "DESIGN.md или оракула. Проверка оракула по сетке воспроизводит определение оракула, а не непрерывную модель. "
                  "Выборочная проверка (40 сценариев, зерно записано) — по требованию задания; дополнительно оракул пересчитан на всех 600.",
        "a_code_mismatches": code_mismatch,
        "b_class_differences": res["class_differences"],
        "b_alarm_flag_differences": alarm_flag,
        "c_metric_differences": res["metric_differences"],
        "c_metrics_mc_verify": res["metrics"],
        "d_oracle_differences_analysis": analysis,
        "d_oracle_field_semantics_notes": {
            "count": len(res["oracle_field_semantics_notes"]),
            "explanation": "declared_model_answer: истина заполняет поле единственным ответом модели и тогда, когда вопрос разрешим "
                           "(ответ верен); по DESIGN.md п. 4 поле сопровождает misleading = true. Совпадение засчитано, если ни одна "
                           "сторона не ставит misleading. Двусмысленность DESIGN.md, на классы не влияет.",
            "examples": res["oracle_field_semantics_notes"][:5],
        },
        "d_oracle_sample": res["oracle_sample"],
        "d_hypothesis_outcome_sets_mc_verify_grid": res["hypothesis_outcome_sets"],
        "d_change_differences": res["change_differences"],
        "d_implication_differences": res["implication_differences"][:50],
        "e_none_substratum": res["none_substratum"],
        "f_answer_direction": res["answer_direction"],
        "f_answer_direction_differences": res["answer_direction_differences"],
        "g_outcome_vectors": res["outcome_vectors"],
        "a_code_mismatch_analysis": {
            "class": "неоднозначность README (Q37): сколько измерений называть при R6",
            "readme_quote": "R6 | Ответ достижим; информативные измерения есть только с доступностью requires_request, requires_audit, unavailable | non_identifiable, названы эти измерения",
            "reading_mc_verify": "названы все информативные измерения с такой доступностью (равенство множеств)",
            "reading_validator": "достаточно непустого подмножества («должен называть измерения из [...]»); пустой список отклоняется",
            "core_behaviour": "ядро называет подмножество; на dev_20261125_00010 — только объём, хотя маржа вместе с объёмом тоже даёт ответ "
                              "(маржа up + объём down → «изменилось»): названо меньше измерений, чем участвует в достижимом ответе",
            "effect_on_classes": "нет: классы по DESIGN.md от списка не зависят; флаг valid_output у оценщика — по валидатору",
        },
        "observations": [
            {"topic": "единственный missed_alarm неустраним в пределах бюджета",
             "detail": "dev_20261122_00085 (out_of_model|reverse_sign, шум 0, бюджет 7): открыты upstream_cost (flat), sales_volume (down), "
                       "margin_share (flat, стоимость 8). Противоречие видно только с margin_share, а 2 + 5 + 8 > 7: оракул истины и "
                       "mc_verify дают alarm_detectable = false, misleading = true, declared_model_answer = conduct_changed. Ядро отвечает "
                       "conduct_changed — это ответ объявленной модели в пределах бюджета. По DESIGN.md класс missed_alarm верен; "
                       "но в долю wrong_among_determinate (1 из 52) входит ошибка, которой ни одна стратегия в пределах бюджета не избегает. "
                       "Предложение W2: сообщать missed_alarm отдельно для alarm_detectable = true и = false."},
            {"topic": "поле declared_model_answer",
             "detail": "в 74 сценариях истина заполняет поле при разрешимом вопросе; DESIGN.md п. 4 описывает его только при misleading. На классы не влияет."},
        ],
        "rows": rows,
    }
