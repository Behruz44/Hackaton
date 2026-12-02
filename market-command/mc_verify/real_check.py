"""python -m mc_verify.real_check → evidence/w7/semantic_check_real.json

Независимая проверка реальных выходов потоков (handoffs_real/): коды mc_verify и чёрного ящика по каждому
файлу, плюс содержательные замечания W7 к выводам потоков, которые не являются нарушением правил README.
Замечания записаны вручную после чтения записей; у каждого — класс, суть, на что опирается и что предлагается.
"""
import hashlib
import json
import sys
from pathlib import Path

from .blackbox import ROOT, run_validator_file
from .checker import check_file

OUT = ROOT / "evidence" / "w7" / "semantic_check_real.json"

# Замечания итерации 3 (2026-11-20). sha256 — версия файла, к которой относится разбор; при другой версии
# real_check помечает замечания устаревшими. w5/ в итерации 3 не перепроверялся по указанию координатора.
REVIEWED_SHA256 = {
    "w3/base.json": "24f765d341cf0bf9a0befe665ec2c446af952715f6df5a1839fc0055fff5e172",
    "w3/budget.json": "a9a250a9de26170ac9d782852f27a9aa78ccbeea3605c84ae9560ac12b95c74b",
    "w3/contradiction.json": "06cbaf7916fad7cb3e7f89ef803101e4be38accc69d7ee8f83286a6daf35287f",
    "w3/example_model.json": "e4ec9e6557756f3dc910fcf2f864345f5a5b51a1163533c0964717e255c02122",
    "w3/noise.json": "5898b98418cab8d77a136c788b9b5b2440d9789bce6ef0f6f80ef916901f4344",
    "w3/real_bread_flour1_202110_202210.json": "8c12d6b923a698f06d0d1228bf9809192eda08eea9a64b19f41c3ef8d8abcdf4",
    "w3/real_bread_flour1_202210_202310.json": "3ed402875a5c636d53113a38007fb5f49b6c7b7fc3420844f9f927df5aac2fb2",
    "w3/unattainable.json": "c9ca368ebeae906fec5f726dac9a99c21e0cae093a00d89bc8d7c89b853d0910",
    "w4/price_rise.json": "886d25ccc78ea830838c4fc8007b43f9dd4b1950edebed18926cdce6c46ab15b",
    "w5/detector_insufficient.json": "ac59e0ab2fc4d28a34e824d717859fab5bf30b4c3b5b07d0cd1b400538d288c6",
    "w5/detector_supported.json": "7d8d8f3f6bb03c56262eedf6ea92f01234b8fdf7a10f84eddc8685fdb7370ea5",
    "w6/bundle.json": "f537fdc06497faa3511bdc763842831d0f334d761bd0a653bc5b95ae39d3278f",
    "w6/bundle_real.json": "67582d54c083788241aa2bde67ad9562da1d38b81cf45765b07a32c2f26136fd",
}
NOT_RECHECKED = {}

# Статус находки High итерации 3 (рекомендованный объём при семействе из двух, Q24) после исправления W5
HIGH_Q24_STATUS = {
    "status": "закрыта в файлах; в правилах контракта не выражена",
    "closed_by": "w5/detector_insufficient.json: family_size = 2, required_n = 1255 (alpha/2), запрет дополнять просмотренную выборку; "
                 "w5/detector_supported.json: новая выборка 1255, p поддержки 0.0249964 <= 0.025; w6/bundle_real.json пересобран с этим первым прогоном",
    "recalc": "evidence/w7/blindspot_family_recalc.json: 1255, p-значения обоих прогонов и три вероятности семейства совпали с W5",
    "residual": "оба валидатора принимают те же файлы с family_size = 1 у первого прогона (вероятность неверного вердикта семейства 0.0547 > alpha) "
                "и с prior_runs_counted_in_family = violated: защита — только инструмент W5, не контракт",
}

REMARKS = {
    "w3/real_bread_flour1_202110_202210.json": [
        {"class": "High", "topic": "«ни при каком сочетании исходов» неверно по формулам самой модели (Q34 на реальных данных)",
         "finding": "Вердикт R7: «ни при каком сочетании исходов оставшихся измерений (msr_margin_share, msr_sales_volume) неисключённые "
                    "гипотезы не дают один ответ». Это верно для поштучных следствий, но не для модели 0.3.0: при цене up и издержках up "
                    "сочетание «объём flat, маржа up» в линейном семействе возможно только со сдвигом поведения (без него при неизменном "
                    "объёме a − c не меняется, знаменатель a·theta + c растёт и L падает; в CES L = theta/eps постоянна). То есть объём и "
                    "маржа вместе могли бы дать ответ «изменилось». По совместным исходам сетки так у всех 185 окон с выводом R7. "
                    "Правильный по модели вывод — R6 (data_unavailable) с названными объёмом и маржой, а не «вопрос неразрешим».",
         "evidence": "evidence/w7/real_verdicts_check.json attainability_marginal_vs_joint; аналитический разбор выше", "proposal": "схема 0.3.0 с совместными исходами (решение уже принято); до неё — в тексте вердикта «неразрешим по поштучным следствиям»"},
        {"class": "Medium", "topic": "база окна — значения 2021 года, которые источник называет расчётными",
         "finding": "t0 = 2021-10. В примечании набора: «Наблюдение велась с 2022 года; Расчеты ведутся с 2021 года»; W1 по этой причине "
                    "начинает окно индекса с 2022-01. Здесь 2021-10 — база окна, а ось data_quality = pass. Таких окон 12 из 334.",
         "evidence": "obs_*_t0.observed_period; примечание источника", "proposal": "не брать окна с базой до 2022-01 или помечать их в limits"},
        {"class": "Medium", "topic": "издержки записаны на товар кейса",
         "finding": "obs_upstream_cost_t0/t1: entity.product = «Хлеб пшеничный из муки 1-го сорта», а значение — розничная цена муки первого сорта. "
                    "Оговорка есть в source.name и в assumptions, но поле entity, которое читают программы и таблицы, говорит «хлеб».",
         "evidence": "obs_upstream_cost_t0", "proposal": "entity.product = вход («Мука…»), а связь с товаром кейса — в описании измерения"},
        {"class": "Medium", "topic": "оговорка «объявлено после просмотра данных» не дошла до вердикта",
         "finding": "Пометка есть в note входа и в real_windows.json («применение метода, не его проверка»), но не в assumptions и limits вердикта.",
         "evidence": "vrd_conduct.limits", "proposal": "добавить в limits вердикта реального случая"},
    ],
    "w3/real_bread_flour1_202210_202310.json": [
        {"class": "High", "topic": "то же, что в окне 2021-10…2022-10: R7 «неразрешим» верен только для поштучных следствий",
         "finding": "Цена up, издержки up; по совместным исходам модели «объём flat, маржа up» оставляет только гипотезы со сдвигом поведения.",
         "evidence": "real_verdicts_check.json", "proposal": "как выше"},
        {"class": "Medium", "topic": "издержки записаны на товар кейса; оговорка о post hoc не в вердикте", "finding": "как в окне 2021-10…2022-10 (без замечания о базе 2021)."},
    ],
    "w3/unattainable.json": [],
    "w3/base.json": [{"class": "—", "finding": "итерация 6: правила перепроверены (обе реализации OK); содержание новой версии (ядро 0.3.0) не перечитывалось"}],
    "w3/budget.json": [{"class": "—", "finding": "итерация 6: правила перепроверены; содержание не перечитывалось"}],
    "w3/contradiction.json": [{"class": "—", "finding": "итерация 6: правила перепроверены; содержание не перечитывалось"}],
    "w3/noise.json": [{"class": "Low", "topic": "Q22 (отложен W0)", "finding": "what_would_suffice по-прежнему называет то же шумное измерение msr_wholesale_cost"}],
    "w6/bundle_real.json": [
        {"class": "Закрыто (было High)", "topic": "рекомендованный объём противоречил решению по Q24",
         "finding": "Пересобран с новым первым прогоном W5: family_size = 2, required_n = 1255 при alpha/2 (пересчёт mc_verify совпал), "
                    "msr_audit_new_sample — новая выборка по новому протоколу, прямой запрет дополнять просмотренную выборку. "
                    "Все 35 записей совпадают с w3/base.json, w4/price_rise.json и w5/detector_insufficient.json текущих версий.",
         "evidence": "vrd_detector_fnr.what_would_suffice, calc_required_n; evidence/w7/blindspot_family_recalc.json", "proposal": "нет"},
        {"class": "Medium", "topic": "при сборке потеряна привязка к проверке протокола выборки",
         "finding": "Записи W3, W4, W5 перенесены без изменений (все 35 записей совпадают с handoffs_real/w3/base.json, w4/price_rise.json, "
                    "w5/detector_insufficient.json; лишних нет). Но поле note передач не переносится: в note W5 был sha256 файла "
                    "evidence/w5/protocol_check_detector_insufficient.json, на котором стоят три предпосылки verified. В пакете осталась "
                    "только текстовая ссылка evidence_ref без хеша — проверенность предпосылок в пакете не прослеживается.",
         "evidence": "note в w5/detector_insufficient.json; error_control.preconditions[*].evidence_ref в bundle_real.json",
         "proposal": "переносить хеш проверки протокола в пакет (например, в evidence_ref как «путь#sha256:…» или отдельной записью evidence)"},
        {"class": "Medium", "topic": "журнал восстановлен, порядок «до данных» не засвидетельствован",
         "finding": "Журнал честно помечает восстановление: гипотезы — «в записях гипотез нет метки времени, принято время создания case»; "
                    "выбор измерения — «нет метки времени выбора: принята верхняя граница — получение первого результата» "
                    "(measurement_selected и measurement_executed оба 12:00). Значит, свойства «гипотезы объявлены до данных» и "
                    "«измерение выбрано до результата» в пакете приняты, а не записаны; хеш-цепочка удостоверяет только сборку. "
                    "Правило README Q3 («измерения, выполненные до записи вердикта в журнале») проверяет порядок, который сборщик вывел сам.",
         "evidence": "journal[1], journal[6], journal[7]: поле reason",
         "proposal": "передавать метки времени выбора и объявления гипотез из потоков (поля в контракте или в записях журнала потоков)"},
        {"class": "Medium", "topic": "сквозной пакет не связывает выводы потоков",
         "finding": "Вопрос q_cost_only — «достаточно ли роста издержек, чтобы объяснить рост цены». Рост цены подтверждён вердиктом W4 "
                    "(+25 %), рост оптовых издержек — +26.7 % (W3), но ни одна запись не соединяет их: расчёта переноса издержек в "
                    "цену нет (в фикстуре он был — calc_pass_through_a), вердикт по вопросу опирается только на издержки. Пакет — "
                    "объединение трёх независимых выводов, а не сквозной вывод по вопросу. Не нарушение правил.",
         "evidence": "vrd_cost_only.calculation_ids, records без pass_through", "proposal": "явно записать в limits пакета, что выводы потоков не связаны"},
        {"class": "Low", "topic": "эпистемический статус внешнего утверждения изменён потоком",
         "finding": "clm_price_rise — заявление внешнего «вымышленного отчёта»; во входе W4 (fixtures/streams/w4.in.json) оно unverified, "
                    "в выходе и в пакете — computed с тем же stated_at. Поддержать unverified нельзя (Q9), смена статуса снимает запрет. "
                    "Здесь пересчёт действительно выполнен, но «computed» описывает вердикт, а не заявление автора.",
         "evidence": "clm_price_rise.epistemic_status", "proposal": "уточнить в README, кто и когда меняет epistemic_status внешнего утверждения"},
        {"class": "Low", "topic": "пакет не пересобран после обновления W3 (итерация 6)",
         "finding": "bundle_real.json не изменился, а w3/base.json пересоздан ядром 0.3.0: запись vrd_cost_only в пакете отличается от "
                    "текущей передачи W3 (новая версия называет исходы, при которых ответ определится). Пакет собран из прежней версии W3.",
         "evidence": "сравнение vrd_cost_only в bundle_real.json и w3/base.json", "proposal": "пересобрать пакет"},
        {"class": "Low", "topic": "условие остановки взято из передачи W3",
         "finding": "stopped.reason: «заявлено: передача потока W3». Совпадает с выводимым R6 (проверено mc_verify), но сборщик не выводит его сам.",
         "evidence": "journal[13]", "proposal": "нет"},
        {"class": "Low", "topic": "неиспользуемые наблюдения",
         "finding": "obs_price_b_oct и obs_price_b_sep (регион B) пришли из передачи W3 и входят в пакет и журнал, но ни один расчёт и "
                    "ни одно доказательство их не использует. W3 вообще несёт в выходе розничные цены региона A и B и не использует их.",
         "evidence": "records; handoffs_real/w3/base.json", "proposal": "нет"},
    ],
    "w5/detector_insufficient.json": [
        {"class": "Medium", "topic": "«первый прогон» — заявленная предпосылка",
         "finding": "prior_runs_counted_in_family = declared: что прежних проверок не было, заявлено и не проверяется (W5 сам так пишет в "
                    "assumptions и limits). Если до этого прогона был непредъявленный прогон на полном уровне, вероятность неверного "
                    "определённого вердикта семейства — как в варианте first_run_at_full_alpha: 0.0547 > alpha (пересчёт mc_verify).",
         "evidence": "error_control.preconditions[4]; blindspot_family_recalc.json",
         "proposal": "фиксировать прогоны семейства у стороны, выдающей зерно (она видит все запросы зерна под один хеш списка)"},
        {"class": "Low", "topic": "первый прогон сам может дать неверное опровержение",
         "finding": "При n = 300 и уровне 0.025 поддержка невозможна ни при каком k, опровержение — при k >= 4; при M = 25 (утверждение верно) "
                    "вероятность неверного опровержения 0.0073. Это учтено в вероятности семейства; отмечаю, что первый прогон заранее "
                    "мог закончиться только отказом или опровержением.", "evidence": "blindspot_family_recalc.json family_of_two.runs[0]", "proposal": "нет"},
    ],
    "w5/detector_supported.json": [
        {"class": "High", "topic": "связь прогонов не выражена в правилах контракта",
         "finding": "supersedes и пятая предпосылка prior_runs_counted_in_family выражены существующими полями законно (оба валидатора OK, "
                    "E_REVISION выполнен: новые наблюдения выборки после первого вердикта). Но правило S1 знает только четыре предпосылки, "
                    "и ни одна реализация не проверяет семейство: проба на этом файле — prior_runs_counted_in_family = violated или "
                    "not_checked или удалена, family_size первого прогона = 1 (вероятность неверного вердикта семейства 0.0547 > 0.05), "
                    "family_size второго = 1, первый прогон не предъявлен — во всех шести случаях mc_verify и валидатор 0.2.4 дают OK. "
                    "Исправление держится только на инструменте W5; в пакете его не проверить.",
         "evidence": "probes в blindspot_family_recalc.json",
         "proposal": "в README: при supersedes у вердикта exact_hypergeometric — тот же предмет и совокупность, family_size обоих >= числа "
                     "прогонов, сумма alpha/family_size по цепочке <= alpha; пятая предпосылка обязательна у повторного прогона и должна быть verified"},
        {"class": "Medium", "topic": "первый прогон предъявлен ссылкой без хеша",
         "finding": "evidence_ref пятой предпосылки — путь к файлу проверки протокола первого прогона; хеш этого файла есть только в note "
                    "файла detector_insufficient.json, а note при сборке пакета теряется (то же замечание к bundle_real.json).",
         "evidence": "error_control.preconditions[4].evidence_ref", "proposal": "ссылка вида «путь#sha256:…»"},
        {"class": "Low", "topic": "статус утверждения поставщика unverified → computed",
         "finding": "Изменение теперь записано W5 в limits и assumptions («прямого правила в контракте нет»). Запись утверждения одна на оба "
                    "прогона, поэтому и первый (недостаточный) вердикт в этом файле ссылается на утверждение со статусом computed. Без смены "
                    "статуса поддержка была бы запрещена (Q9). Правило, кто меняет статус внешнего утверждения, нужно в README.",
         "evidence": "clm_detector_fnr; limits[9]", "proposal": "отдельное поле «статус после проверки» или правило в README"},
        {"class": "Low", "topic": "запас поддержки",
         "finding": "p поддержки 0.0249964 при пороге 0.025: запас 3.6e-6; при n = 1254 поддержки не было бы. Объём выбран минимальным — это "
                    "законно, но вывод не устойчив к одной записи эталонной ошибки (предпосылка reference_procedure_error_free — declared).",
         "evidence": "blindspot_family_recalc.json pvalues.run2", "proposal": "нет"},
    ],
    "w6/bundle.json": [
        {"class": "Low", "topic": "пакет — пересборка фикстуры",
         "finding": "Все записи и case совпадают с текущей fixtures/valid/bundle_valid.json (включая исправленную «новую выборку» "
                    "msr_audit_extension), журнал восстановлен сборщиком. High-находка итерации 2 (устаревшая версия с расширением "
                    "выборки) к этому файлу больше не относится. Остаются замечания о восстановленном журнале (как у bundle_real.json) и "
                    "о тексте обоснования выбора msr_wholesale_cost («разделяющее пары при любом исходе» при паре со separable = no).",
         "evidence": "сравнение с fixtures/valid/bundle_valid.json; journal", "proposal": "нет"},
    ],
    "w3/example_model.json": [
        {"class": "Medium", "topic": "ответ получен только исключением, прямое измерение поведения не выполнено (замечание по версии итерации 3; новая версия — только правила)",
         "finding": "Модель 0.2.0 добавила hyp_none; здесь она исключена ростом розничной цены. Остаются hyp_conduct и hyp_conduct_demand, "
                    "ответ conduct_changed, causal_interpretation = pass. Прямое следствие поведения (margin_share, up) не измерено "
                    "(requires_request), бюджет 7 израсходован полностью (0 + 2 + 5), stopping_rule: «проверочные измерения не выполнялись». "
                    "Вывод держится на замкнутости объявленной модели; на оценке W2 такой риск проявился как missed_alarm вне модели "
                    "(dev_20261122_00085: определённый ответ conduct_changed при истинном conduct_unchanged).",
         "evidence": "vrd_conduct, msr_margin_share.status, eval_recalc.json", "proposal": "в limits — «ответ получен исключением без прямого измерения»"},
    ],
    "w4/price_rise.json": [
        {"class": "Low", "topic": "охват утверждения не сверен с текстом",
         "finding": "Сам W4 оговаривает (CM-7, limits): охват утверждения структурно не выражен. Поддержка относится к паре наблюдений набора.",
         "evidence": "axes.coverage_match.note", "proposal": "структурный охват в следующей версии контракта"},
    ],
}


def real_dir(root=None):
    """Каталог реальных выходов: handoffs_real/ (чистая комната W7) или handoffs/ (общий репозиторий); None — нет ни одного."""
    root = root or ROOT
    for name in ("handoffs_real", "handoffs"):
        d = root / name
        if d.is_dir() and any(d.rglob("*.json")):
            return d
    return None


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m mc_verify.real_check")
    ap.add_argument("--dir", help="каталог реальных выходов (по умолчанию handoffs_real/ или handoffs/)")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--no-blackbox", action="store_true")
    a = ap.parse_args(argv)
    real = Path(a.dir) if a.dir else real_dir()
    if real is None:
        print("нет каталога реальных выходов (handoffs_real/ или handoffs/)", file=sys.stderr)
        return 2
    rows = []
    for p in sorted(real.rglob("*.json")):
        rel = str(p.relative_to(real))
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        row = {"file": f"{real.name}/{rel}", "sha256": sha}
        if rel in NOT_RECHECKED:
            row.update(status="не перепроверялся в итерации 3", reason=NOT_RECHECKED[rel])
            rows.append(row)
            continue
        ch = check_file(p)
        mine = sorted({f.code for f in ch.findings})
        if a.no_blackbox:
            bb, lines = None, None
        else:
            rc, bbs, lines = run_validator_file(p)
            bb = sorted(bbs)
        remarks = REMARKS.get(rel)
        row.update({
            "kind": "handoff" if ch.is_handoff else "bundle",
            "mc_verify_codes": mine, "validator_codes": bb,
            "mc_verify_output": [f.line() for f in ch.findings] or ["OK"], "validator_output": lines,
            "codes_match": (set(mine) == set(bb)) if bb is not None else None, "mc_verify_notes": ch.notes,
            "remarks_reviewed_for_sha256": REVIEWED_SHA256.get(rel),
            "remarks_current": REVIEWED_SHA256.get(rel) == sha,
            "substantive_remarks": remarks if remarks is not None else [{"class": "—", "finding": "файл не разобран вручную"}],
        })
        rows.append(row)
    checked = [r for r in rows if "codes_match" in r]
    rep = {
        "what": "Независимая проверка реальных выходов потоков: mc_verify и валидатор 0.2.4 (чёрный ящик), содержательные замечания W7",
        "iteration": "6 (реальные вердикты W3 модели 0.3.0); w4–w6 — по итерации 3 и узкой перепроверке BLINDSPOT",
        "high_q24_status": HIGH_Q24_STATUS,
        "command": "python -m mc_verify.real_check",
        "files_found": len(rows), "files_checked": len(checked),
        "files_not_rechecked": [r["file"] for r in rows if "codes_match" not in r],
        "files_codes_match": sum(1 for r in checked if r["codes_match"]),
        "files_with_rule_violations_mc_verify": sum(1 for r in checked if r["mc_verify_codes"]),
        "files_with_rule_violations_validator": sum(1 for r in checked if r["validator_codes"]),
        "remarks_by_class": {c: sum(1 for r in checked for m in r["substantive_remarks"] if m.get("class") == c) for c in ("Critical", "High", "Medium", "Low")},
        "remarks_outdated_files": [r["file"] for r in checked if not r["remarks_current"]],
        "history": {"iteration_3": "w6/bundle_real.json: High — required_n = 1033 при семействе из двух (нужно 1255); закрыто, см. high_q24_status; "
                                   "w6/bundle.json не изменился с итерации 3 (тот же sha256)",
                    "iteration_2": "w6/bundle.json (копия первой итерации): High — расширение просмотренной выборки, High — не из реальных выходов; "
                                   "w5/detector_supported.json: High — повторная проверка при family_size = 1 (Q24), Medium — смена epistemic_status; "
                                   "теперь: bundle.json пересоздан (замечания сняты), Q24 решён координатором, w5 ждёт переделки"},
        "caveat": "Отсутствие нарушений у обеих реализаций означает только, что правила README не сработали. Замечания — суждение W7 по содержанию.",
        "files": rows,
    }
    Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in rows:
        if "codes_match" in r:
            print(f"{r['file']}: mc_verify={r['mc_verify_codes'] or 'OK'} validator={r['validator_codes'] or 'OK'} "
                  f"совпадение={r['codes_match']} замечаний={len(r['substantive_remarks'])}")
        else:
            print(f"{r['file']}: {r['status']}")
    print("записано:", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
