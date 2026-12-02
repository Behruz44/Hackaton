"""Разбор расхождений мутационного испытания. Ключ — предикат над строкой результата, значение — разбор.

Каждый разбор относит расхождение к одному классу: ошибка mc_verify (исправлена), неоднозначность
или пробел спецификации (точная цитата README и два прочтения), предполагаемая ошибка валидатора.
"""


def _d(r):
    m, v = set(r["mc_verify_codes"]), set(r["validator_codes"])
    return m - v, v - m


def only_validator(code):
    return lambda r: _d(r) == (set(), {code})


A_UNAVAILABLE = {
    "class": "пробел спецификации: правило есть в валидаторе, в README его нет",
    "readme_quote": "`E_MSR_STATE` | Измерение выбрано без обоснования, выполнено без результата, пороги или разделимость не согласованы",
    "reading_validator": "status = unavailable тогда и только тогда, когда availability = unavailable (сообщение «status=unavailable и availability=unavailable должны совпадать»)",
    "reading_mc_verify": "README не связывает status и availability; R3–R6 опираются только на availability, поэтому несовпадение не нарушение",
    "decision": "в mc_verify не добавлено, чтобы не подгонять реализацию под валидатор; предложено внести правило в README (questions.md, Q2)",
}
A_Q1 = {
    "class": "предполагаемая ошибка валидатора (непоследовательность), та же, что в differential.json для E_STOP__premature_stop...",
    "readme_quote": "R3 | Есть невыполненное информативное измерение с `available_public` и стоимостью в пределах остатка бюджета | остановка и вердикт запрещены | —",
    "reading_mc_verify": "при R3 запрещены и вердикт по вопросу (E_VERDICT_RULE), и остановка (E_STOP)",
    "reading_validator": "при наличии записи stopped сообщается только E_STOP; без неё тот же вердикт получает E_VERDICT_RULE (probe_r3_verdict_without_stop в differential.json)",
    "decision": "не подгонялось; questions.md, Q1",
}
A_SUPERSEDED = {
    "class": "неоднозначность спецификации: проверяются ли правила статуса у пересмотренного (недействующего) вердикта",
    "readme_quote": "Вывод статуса по вопросу (R1–R7) … `E_VERDICT_RULE` | Статус не следует из записей, расчётов или предпосылок; нарушено правило статуса",
    "reading_mc_verify": "каждый вердикт, включая пересмотренный, должен следовать из записей, доступных на момент его issued_at; иначе пересмотр может скрыть ошибочный первый вердикт",
    "reading_validator": "проверяется только действующий вердикт; пересмотренный вердикт по правилам статуса не проверяется",
    "decision": "оставлено прочтение mc_verify; questions.md, Q3",
}
A_REFUTED = {
    "class": "неоднозначность спецификации / предполагаемый пробел валидатора",
    "readme_quote": "`refuted` | утверждение | расчёт или ось `fail`; `E_VERDICT_RULE` | Статус не следует из записей, расчётов или предпосылок",
    "reading_mc_verify": "опровержение утверждения, которое пересчёт подтверждает (claim_holds = True) и при котором нет оси fail, не следует из расчётов — E_VERDICT_RULE",
    "reading_validator": "для refuted достаточно наличия любого расчёта в calculation_ids",
    "decision": "оставлено прочтение mc_verify; questions.md, Q4",
}
A_STOP_LAST = {
    "class": "пробел спецификации: правило есть в валидаторе, в README его нет (вердикт «есть нарушение» совпадает за счёт E_JOURNAL_SEQ)",
    "readme_quote": "`E_STOP` | Остановка преждевременна, без условия, без вердикта или с условием, не следующим из записей",
    "reading_validator": "запись stopped должна быть последней в журнале",
    "reading_mc_verify": "README не запрещает записи после stopped; «преждевременна» понимается как R3 на момент остановки",
    "decision": "не добавлено; questions.md, Q5",
}
A_RETRIEVED = {
    "class": "пробел спецификации: дополнительное правило валидатора (вердикт совпадает, код тот же E_AVAIL)",
    "readme_quote": "`E_AVAIL` | `available_at` не согласован с основанием доступности",
    "reading_validator": "retrieved_at не может быть раньше available_at (отдельное сообщение E_AVAIL)",
    "reading_mc_verify": "проверяется только согласование available_at с выбранным основанием и с концом периода",
    "decision": "не добавлено; questions.md, Q6",
}
A_REVISION_ORDER = {
    "class": "mc_verify строже валидатора: пересматривающий вердикт выпущен раньше пересматриваемого",
    "readme_quote": "`E_REVISION` | Вердикт пересмотрен без новых наблюдений и без записи `error_corrected`",
    "reading_mc_verify": "окно (issued_at старого, issued_at нового] пусто или отрицательно — новых наблюдений в нём быть не может, это E_REVISION",
    "reading_validator": "при сдвиге issued_at нового вердикта сообщается только E_PIT",
    "decision": "оставлено; questions.md, Q7",
}

A_COMPUTED_NO_CALC = {
    "class": "пробел спецификации: правило есть в валидаторе 0.2.3, в README его нет (закрыто в 0.2.4, реализовано)",
    "readme_quote": "`E_EPISTEMIC` | Синтетика выдана за реальные данные; поддержано допущение или непроверенное утверждение",
    "reading_validator": "утверждение со статусом computed без calculation_id — E_EPISTEMIC (в том числе неколичественное)",
    "reading_mc_verify": "README связывает отсутствие расчёта только с количественными утверждениями (E_CALC_REQUIRED) и не связывает с epistemic_status",
    "decision": "не добавлено; правило разумное, предложено записать его в README (questions.md, Q19)",
}
A_TAU_CLAIM = {
    "class": "предполагаемый пробел валидатора / неоднозначность спецификации",
    "readme_quote": "`E_CALC_MISMATCH` | Пересчёт не совпал с заявленным значением, исходом или утверждением",
    "reading_mc_verify": "утверждение о детекторе «FNR ≤ value» проверяется расчётами с порогом tau; если tau ≠ formal.value, расчёты проверяют другое утверждение — E_CALC_MISMATCH",
    "reading_validator": "порог tau расчёта calc_m_star с formal.value утверждения не сверяется",
    "decision": "оставлено прочтение mc_verify; questions.md, Q20",
}

ANALYSIS = {
    (lambda r: _d(r) == (set(), {"E_EPISTEMIC"}) and r["kind"] == "claim_epistemic" and r["change"].endswith("-> computed")): A_COMPUTED_NO_CALC,
    (lambda r: _d(r) == ({"E_CALC_MISMATCH"}, set()) and r["kind"] == "claim_value" and "clm_detector_fnr" in r["change"]): A_TAU_CLAIM,
    only_validator("E_MSR_STATE"): A_UNAVAILABLE,
    (lambda r: _d(r) == ({"E_VERDICT_RULE"}, {"E_MSR_STATE"}) and r["kind"] == "measurement_availability"):
        dict(A_UNAVAILABLE, note="плюс расхождение класса Q1 (вердикт при R3 и остановке)"),
    (lambda r: _d(r) == ({"E_VERDICT_RULE"}, set()) and "vrd_price_rise.status" in r["change"] and r["change"].endswith("-> refuted")): A_REFUTED,
    (lambda r: r["base"] == "bundle_with_revision.json" and _d(r)[1] == set() and _d(r)[0] <= {"E_VERDICT_RULE", "E_PIT"}
     and any(" vrd_cost_only:" in f for f in r["mc_verify_findings"])
     and not any(" vrd_cost_only_v2:" in f for f in r["mc_verify_findings"] if f.split()[0] in _d(r)[0])): A_SUPERSEDED,
    (lambda r: _d(r) == ({"E_VERDICT_RULE"}, set()) and any("E_STOP" in f and "преждевременная" in f for f in r["mc_verify_findings"])): A_Q1,
    only_validator("E_STOP"): A_STOP_LAST,
    (lambda r: _d(r)[0] == {"E_REVISION"} and not _d(r)[1]): A_REVISION_ORDER,
    (lambda r: not _d(r)[0] and not _d(r)[1] and any("retrieved_at раньше available_at" in x for x in r["validator_output"])): A_RETRIEVED,
}
