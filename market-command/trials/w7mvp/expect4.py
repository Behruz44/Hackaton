"""W7, T-W7-4, шаг 1: ожидания для F7 (case_file.build) и сквозного сценария. Пишутся ДО вызова проверяемых функций.

Не импортирует mc_mvp и пакеты mc_*. Результат — evidence/w7/mvp/expectations4/*.json и манифест с sha256.
Правила записаны по docstring case_file.build и по смыслу задачи; значения «истины» берутся из результатов самих функций
шагов (дело не должно ничего пересчитывать) и из сырого файла (изменения цен в шаге F4).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from fractions import Fraction
from pathlib import Path


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
EXP4 = L.EVID / "expectations4"
RULES_VERSION = "w7-expect-4"

HOSTILE = [
    "<script>alert(1)</script>", "</pre><script>alert(2)</script>", "\"><img src=x onerror=alert(3)>", "' onmouseover='alert(4)",
    "<svg/onload=alert(5)>", "&lt;b&gt; &amp; &#x3C;i&#x3E;", "javascript:alert(6)", "{{7*7}} ${7*7} <%= 7*7 %>", "<!-- c -->", "]]></style><style>@import url(http://evil.example/x.css)",
    "‮ rtl ‬", "a\u0000b", "<a href=\"http://evil.example/\">x</a>", "\n\r\t<br>",
]

SESSIONS = [
    {"id": "A_demo", "about": "сессия как в demo_session: F3 сигнал, F4, F5 разбор+проверка, F6 план, F8 справка", "calls": [
        {"fn": "screening_live.run", "args": {"pair": "bread_flour1", "start": "2021-01", "end": "2026-10"}},
        {"fn": "investigate.run", "args": {"pair_id": "bread_flour1", "start": "2021-10", "end": "2022-10", "available": []}},
        {"fn": "claims_text.parse", "args": {"text": "Картофель подорожал более чем на 10% в октябре 2026 года к сентябрю 2026 года.", "lang": "ru"}},
        {"fn": "claims_live.check", "args": {"from": "parse"}},
        {"fn": "blindspot_live.plan", "args": {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "data_kind": "real", "family_size": 2, "alpha": 0.05}},
        {"fn": "econ.note", "args": {"pair_id": "bread_flour1", "lang": "ru"}}]},
    {"id": "B_other", "about": "другие пары и окна: F3 пара экономиста (семья 8), F4 с введённым числом и отметкой, F5 по-узбекски, F6 check и plan, F8 по-узбекски", "calls": [
        {"fn": "screening_live.run", "args": {"pair": "poultry_feed", "start": "2022-01", "end": "2025-12"}},
        {"fn": "screening_live.run", "args": {"pair": "feed_corn", "start": "2021-01", "end": "2026-10"}},
        {"fn": "investigate.run", "args": {"pair_id": "milk_feed", "start": "2024-04", "end": "2025-04", "available": ["cost"], "values": {"cost": [100.0, 103.0]}}},
        {"fn": "investigate.run", "args": {"pair_id": "flour_high_wheat", "start": "2025-05", "end": "2025-11", "available": ["volume"]}},
        {"fn": "claims_text.parse", "args": {"text": "Un narxi 2026 yil oktyabrda sentyabrga nisbatan 5% oshdi.", "lang": "uz"}},
        {"fn": "claims_live.check", "args": {"from": "parse"}},
        {"fn": "blindspot_live.check", "args": {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "data_kind": "real", "family_size": 2, "alpha": 0.05}},
        {"fn": "blindspot_live.plan", "args": {"claimed_share": 0.1, "unflagged_records": 5000, "flagged_positive": 40, "data_kind": "real", "family_size": 1, "alpha": 0.05}},
        {"fn": "econ.note", "args": {"pair_id": "feed_corn", "lang": "uz"}}]},
    {"id": "C_refusals", "about": "все функции получают заведомо ошибочный ввод: результаты refused попадают в дело как есть", "calls": [
        {"fn": "screening_live.run", "args": {"pair": None, "raw": ["нет_такого", "bread_first", "2021-01", "2026-10"]}},
        {"fn": "investigate.run", "args": {"pair_id": "no_such_pair", "start": "2021-10", "end": "2022-10", "available": []}},
        {"fn": "claims_text.parse", "args": {"text": "Цены выросли.", "lang": "ru"}},
        {"fn": "econ.note", "args": {"pair_id": "no_such_pair", "lang": "ru"}},
        {"fn": "blindspot_live.plan", "args": {"claimed_share": 5.0}}]},
    {"id": "D_hostile", "about": "враждебный текст в запросах настоящих функций и в рукописных шагах", "calls": [
        {"fn": "claims_text.parse", "args": {"text_hostile": 0, "lang": "ru"}},
        {"fn": "claims_text.parse", "args": {"text_hostile": 1, "lang": "ru"}},
        {"fn": "investigate.run", "args": {"pair_id_hostile": 3, "start": "2021-10", "end": "2022-10", "available": []}},
        {"fn": "econ.note", "args": {"pair_id_hostile": 2, "lang": "ru"}},
        {"fn": "handmade", "args": {"fn": "econ.note", "request_hostile_key": 4, "result_status_hostile": 0, "limits_hostile": [1, 5, 9, 12]}},
        {"fn": "handmade", "args": {"fn": "investigate.run", "request_hostile_key": 7, "result_status_hostile": 4, "limits_hostile": [2, 8, 13]}}]},
]

KEY_MUST = {   # то, что специалист должен увидеть по шагу: (путь в результате); проверяется, если путь есть в результате
    "screening_live.run": ["p_value", "p_adjusted", "statistics.n_months_used", "statistics.n_input_up", "statistics.n_input_down",
                          "holm.family_size", "window.start", "window.end"],
    "investigate.run": ["verdict.status", "summary.alive_hypotheses", "window.start", "window.end"],
    "claims_live.check": ["verdict.status", "recomputed.value", "claim.formal.value"],
    "claims_text.parse": ["status"],
    "blindspot_live.plan": ["required_n", "m_star"],
    "blindspot_live.check": ["verdict.status"],
    "econ.note": ["pair_id", "lang"],
}

BAD_SESSIONS = [
    {"id": "empty_list", "kind": "refused"}, {"id": "not_list_str", "kind": "refused"}, {"id": "not_list_none", "kind": "refused"},
    {"id": "not_list_dict", "kind": "refused"}, {"id": "step_not_dict", "kind": "refused", "step": 1},
    {"id": "unknown_fn", "kind": "refused", "step": 0}, {"id": "fn_none", "kind": "refused", "step": 0}, {"id": "fn_not_str", "kind": "refused", "step": 0},
    {"id": "request_not_dict", "kind": "refused", "step": 0}, {"id": "result_not_dict", "kind": "refused", "step": 0},
    {"id": "result_missing", "kind": "refused", "step": 0}, {"id": "nan_in_result", "kind": "refused", "step": 0},
    {"id": "inf_in_request", "kind": "refused", "step": 0}, {"id": "bytes_in_result", "kind": "refused", "step": 0},
    {"id": "object_in_result", "kind": "refused", "step": 0}, {"id": "over_100_steps", "kind": "refused"},
    {"id": "exactly_100_steps", "kind": "ok"}, {"id": "huge_result_25MB", "kind": "refused"},
    {"id": "tuple_and_set_values", "kind": "ok", "note": "кортеж -> список, множество -> отсортированный список"},
    {"id": "int_keys", "kind": "ok", "note": "числовые ключи -> строки"},
]

RULES = {
    "R1_structure": "bundle: schema, status ok, step_count = число шагов, steps по порядку; у шага: fn, request = запрос (после JSON-копии), result = результат функции (глубокое равенство после JSON-копии), статус = result.status",
    "R2_hashes": "result_sha256 = sha256 канонического JSON результата (sort_keys, separators (',',':'), ensure_ascii=False); hash шага: result.content_hash, иначе result.verdict.content_hash, иначе result_sha256; bundle_sha256 = sha256 канонического JSON bundle без поля bundle_sha256; session_sha256 = sha256 списка {fn, request, result_sha256}",
    "R3_key_numbers": "каждое число в key_numbers = значению поля результата по указанному пути (мой разбор пути); обязательные поля (KEY_MUST) присутствуют, если есть в результате; у F4 все изменения summary.changes.*.value присутствуют",
    "R4_html_parse": "мой разбор HTML (html.parser): таблица шагов (номер, название, статус, хеш), по шагу — запрос (JSON в pre = запрос), таблица ключевых чисел (подпись, значение, путь), хеш в code, происхождение (пути и sha256 входов), ограничения; шапка и подвал содержат bundle_sha256 = bundle.bundle_sha256",
    "R5_display_rounding": "число на экране = format(value, '.10g') для float, str для int, да/нет для bool, JSON для списков и словарей; относительное отличие от полного значения не более 5e-10",
    "R6_hash_vs_function": "hash шага в bundle и в HTML = content_hash/verdict.content_hash результата функции, если функция его вернула; иначе = мой sha256 результата",
    "R7_provenance": "если результат функции содержит provenance, то он совпадает в bundle и в HTML (пути и sha256 входов); sha256 входов-файлов репозитория = sha256 этих файлов на диске (мой подсчёт)",
    "R8_self_contained": "в HTML нет script, iframe, object, embed, img, link, form, нет атрибутов on*, нет внешних адресов (http://, https://, //), нет url( и @import в CSS; ссылки только якорные #stepN",
    "R9_escaping": "каждая враждебная строка из запроса или результата попадает в HTML только как текст: мой разбор не находит ни одного элемента или атрибута, которых нет в шаблоне; после снятия экранирования строка найдена в тексте (не потеряна); нет сырого '<script' в тексте файла",
    "R10_determinism": "build дважды -> одинаковые html и bundle побайтно; сборка в отдельном процессе -> тот же bundle_sha256; та же сессия после JSON-копии и перестановки ключей -> тот же bundle_sha256; изменение одного числа на последний знак float -> другой bundle_sha256; перестановка шагов -> другой session_sha256",
    "R11_refusals": "BAD_SESSIONS: refused -> html пустой, status refused, refusal_reason непустая, step_index = номер шага (если указан), исключений нет; ok-случаи собираются",
    "R12_notice": "в HTML сверху и снизу есть строка «Не правовая квалификация; сигнал — не доказательство нарушения.»; в дело не добавляются утверждения о нарушении или сговоре, которых нет в результатах шагов (проверка: слова из списка находятся только в тексте результатов, запроса или в этой строке)",
    "R13_end_to_end_raw": "в шаге F4 изменение цены товара и входа в bundle и в HTML = мой пересчёт из сырого файла (процент, 10 значащих цифр)",
    "R14_D10_recheck": "если T-INV-1 влит: пример W7-D10 (объём 1200->1100, маржа 0.2->0.3, отметки volume и margin) возвращает введённые числа: объём -8.3333..., маржа 0.1; статус refused/not_expressible сохраняется. Если не влит — пометка «ещё не влит»",
}


def build():
    return {"rules_version": RULES_VERSION, "rules": RULES, "sessions": SESSIONS, "key_must": KEY_MUST, "bad_sessions": BAD_SESSIONS,
            "hostile": HOSTILE, "forbidden_tags": ["script", "iframe", "object", "embed", "img", "link", "form", "base", "svg", "style_import"],
            "notice": "Не правовая квалификация; сигнал — не доказательство нарушения."}


def main():
    EXP4.mkdir(parents=True, exist_ok=True)
    doc = build()
    p = EXP4 / "f7.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = {"rules_version": RULES_VERSION, "raw_sha256": L.sha256_file(L.RAW), "files": {"f7.json": L.sha256_file(p)},
           "mc_modules_loaded": sorted(m for m in sys.modules if m.startswith("mc_"))}
    (EXP4 / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("сессий:", len(SESSIONS), "шагов (вызовов):", sum(len(s["calls"]) for s in SESSIONS), "плохих сессий:", len(BAD_SESSIONS), "правил:", len(RULES))
    print("mc_* загружено:", man["mc_modules_loaded"]); print(json.dumps(man["files"], indent=1))


if __name__ == "__main__":
    main()
