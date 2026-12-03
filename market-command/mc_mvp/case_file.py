"""F7. Дело специалиста: результаты шагов сессии -> печатаемый HTML и JSON-пакет с происхождением каждого шага.

    build(session: list[dict]) -> (html, bundle)

Чистая функция: сеть, файлы и часы не читаются, результат зависит только от сессии и версии кода. Сессия — список
шагов {"fn": имя функции, "request": запрос, "result": словарь, который функция вернула}. Модуль ничего не пересчитывает:
каждое число дела — поле результата шага, рядом указан его путь (`result.<путь>`), поэтому число прослеживается
до результата, а результат — до файлов по `provenance`.

Ошибка пользователя (неизвестная функция, не словарь, NaN в результате) — не исключение: html пустой, bundle со
status = refused, refusal_reason и номером шага. Пакет детерминирован: одинаковая сессия и версия кода — тот же
`bundle_sha256`. Время сборки в пакет не пишется.

HTML самодостаточен: свой CSS внутри, без скриптов, шрифтов, картинок и ссылок наружу; каждая строка из сессии
экранируется. Числа на экране округлены до 10 значащих цифр, в пакете — полные значения.

    python -m mc_mvp.case_file          # записать пример дела по настоящим вызовам в evidence/mvp/case/
"""
from __future__ import annotations

import html as _html
import json
import math
from pathlib import Path

from . import CORE_TAG, VERSION
from .provenance import ROOT, sha256_file, sha256_obj

SCHEMA = "mc_mvp.case_file/0.2"   # 0.2: EV steps (evidence.check_claim), EV contract C.9
MAX_STEPS = 100
MAX_BYTES = 20_000_000
SHOWN_JSON_CHARS = 4000
DISCLAIMER = "Не правовая квалификация; сигнал — не доказательство нарушения."
SCOPE_NOTE = ("Дело собрано из результатов функций MVP по шагам сессии. Вердикт и статистика относятся к числовым данным "
              "снимка; причины изменения цен и поведение отдельных продавцов не оцениваются.")

# функция -> (название, пути ключевых чисел: (подпись, путь в результате))
FUNCTIONS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "screening_live.run": ("Передача цен по паре (F3)", [
        ("пара", "pair.pair_id"), ("окно, начало", "window.start"), ("окно, конец", "window.end"),
        ("месяцев в расчёте", "statistics.n_months_used"), ("рост входа, месяцев", "statistics.n_input_up"),
        ("снижение входа, месяцев", "statistics.n_input_down"), ("CPT+ (рост входа)", "statistics.cpt_up"),
        ("CPT− (снижение входа)", "statistics.cpt_down"), ("асимметрия", "statistics.asymmetry"),
        ("p", "p_value"), ("p с поправкой Холма", "p_adjusted"), ("размер семьи для Холма", "holm.family_size"),
        ("причина отказа", "refusal_reason.code")]),
    "investigate.run": ("Почему изменилась цена (F4)", [
        ("пара", "pair.id"), ("окно, начало", "window.start"), ("окно, конец", "window.end"),
        ("вердикт ядра", "verdict.status"), ("условие остановки", "summary.stop_condition"),
        ("живых гипотез", "summary.alive_hypotheses"), ("основа данных", "summary.data_basis"),
        ("причина отказа", "refusal_reason")]),
    "claims_live.check": ("Проверить утверждение (F5)", [
        ("утверждение", "claim.text"), ("вердикт", "verdict.status"), ("пересчёт", "recomputed.value"),
        ("единица пересчёта", "recomputed.unit"), ("заявленное значение", "claim.formal.value"),
        ("оператор", "claim.formal.operator"), ("допуск", "claim.formal.tolerance"),
        ("данные покрывают область", "coverage.complete"), ("причина отказа", "refusal_reason")]),
    "claims_text.parse": ("Проверить утверждение: разбор фразы (F5)", [
        ("язык", "lang"), ("разбор", "status"), ("причина отказа", "refusal_reason")]),
    "blindspot_live.check": ("Контроль качества анализа (F6)", [
        ("вердикт", "verdict.status"), ("нужный объём", "required_n"),
        ("порог пропусков m*", "m_star"), ("причина отказа", "refusal_reason")]),
    "blindspot_live.plan": ("Контроль качества анализа: план выборки (F6)", [
        ("нужный объём выборки", "required_n"), ("порог пропусков m*", "m_star"), ("объём в расчёте", "sample_size_used"),
        ("опровергается от пропусков", "refute_at_misses"), ("уровень на проверку", "level_per_check"),
        ("размер семьи", "family_size"), ("причина отказа", "refusal_reason")]),
    "econ.note": ("Справка экономиста (F8)", [
        ("пара", "pair_id"), ("язык", "lang"), ("вид справки", "kind"), ("причина отказа", "refusal_reason")]),
    # EV: a company's explanation checked against documents (EV contract C.9); status and reasons are codes
    "evidence.check_claim": ("Проверить документы (EV)", [
        ("утверждение", "claim_id"), ("компания", "company_id"), ("тип утверждения", "type"), ("статус", "status"),
        ("заявленное число", "metric.value"), ("допуск", "metric.tolerance"), ("причина отказа", "refusal_reason")]),
}


class _Bad(Exception):
    pass


# ---------- утилиты ----------

def _plain(x, path: str = "result"):
    """JSON-совместимая копия: кортежи и множества — списки, ключи — строки; NaN и бесконечность не допускаются."""
    if isinstance(x, dict):
        return {str(k): _plain(v, f"{path}.{k}") for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v, f"{path}[{i}]") for i, v in enumerate(x)]
    if isinstance(x, (set, frozenset)):
        return sorted((_plain(v, path) for v in x), key=lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False))
    if isinstance(x, float) and not math.isfinite(x):
        raise _Bad(f"{path}: нечисловое значение (NaN или бесконечность) не входит в дело")
    if x is None or isinstance(x, (str, int, float, bool)):
        return x
    raise _Bad(f"{path}: значение типа {type(x).__name__} не сериализуется в JSON")


def _canon(x) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True, indent=1)


def _get(obj, path: str):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    return cur, True


def _fmt(v) -> str:
    if isinstance(v, bool):
        return "да" if v else "нет"
    if isinstance(v, float):
        return format(v, ".10g")
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    return str(v)


def _limits_of(fn: str, result: dict) -> list[str]:
    out: list[str] = []
    for src in (result.get("limits"), (result.get("verdict") or {}).get("limits") if isinstance(result.get("verdict"), dict) else None,
                result.get("confidence_notes") if fn == "claims_text.parse" else None):
        if isinstance(src, list):
            out += [x for x in src if isinstance(x, str)]
    for key in ("notice", "disclaimer", "refute_note_ru", "boundary_ru", "scope_note_ru"):
        if isinstance(result.get(key), str):
            out.append(result[key])
    return out


def _step_hash(result: dict) -> tuple[str, str]:
    if isinstance(result.get("content_hash"), str):
        return result["content_hash"], "content_hash результата"
    verdict = result.get("verdict")
    if isinstance(verdict, dict) and isinstance(verdict.get("content_hash"), str):
        return verdict["content_hash"], "content_hash вердикта"
    return sha256_obj(result), "sha256 канонического JSON результата"


def _evidence_numbers(result: dict) -> list[dict]:
    """Return EV key numbers: status reasons; per check rule, reason code and computed value; gaps."""
    out = []
    reasons = result.get("status_reasons")
    if isinstance(reasons, list) and reasons:
        out.append({"label": "причины статуса", "value": reasons, "path": "result.status_reasons"})
    checks = result.get("checks")
    for i, ch in enumerate(checks if isinstance(checks, list) else []):
        if not isinstance(ch, dict):
            continue
        doc = ch.get("doc") if isinstance(ch.get("doc"), dict) else {}
        title = f"проверка {i + 1}: {ch.get('rule')}" + (f", документ {doc['doc_id']}" if doc.get("doc_id") else "")
        out.append({"label": f"{title}, код причины", "value": ch.get("reason_code"),
                    "path": f"result.checks.{i}.reason_code"})
        computed = ch.get("computed")
        if isinstance(computed, dict) and isinstance(computed.get("value"), (int, float)):
            out.append({"label": f"{title}, расчёт", "value": computed["value"],
                        "path": f"result.checks.{i}.computed.value"})
    for i, c in enumerate(result.get("contradictions") or []):
        if isinstance(c, dict):
            out.append({"label": f"расхождение {i + 1}: заявлено / по расчёту",
                        "value": [c.get("stated"), c.get("computed")], "path": f"result.contradictions.{i}"})
    for i, m in enumerate(result.get("missing") or []):
        if isinstance(m, dict):
            out.append({"label": f"не хватает ({m.get('reason_code')})", "value": m.get("what_ru"),
                        "path": f"result.missing.{i}.what_ru"})
    return out


def _key_numbers(fn: str, result: dict) -> list[dict]:
    out = []
    for label, path in FUNCTIONS[fn][1]:
        value, found = _get(result, path)
        if found and value is not None:
            out.append({"label": label, "value": value, "path": f"result.{path}"})
    if fn == "investigate.run":
        changes, ok = _get(result, "summary.changes")
        for cid, ch in sorted(changes.items()) if ok and isinstance(changes, dict) else []:
            if isinstance(ch, dict) and "value" in ch:
                label = f"изменение {cid}" + (" (заместитель)" if ch.get("proxy") else "")
                out.append({"label": label, "value": ch["value"], "path": f"result.summary.changes.{cid}.value"})
    if fn == "investigate.run":
        for group, title in (("observed_changes", "наблюдение снимка"), ("entered_changes", "введено специалистом")):
            items = result.get(group)
            for i, e in enumerate(items if isinstance(items, list) else []):
                if not isinstance(e, dict):
                    continue
                name = e.get("label_ru") or e.get("data")
                for field, what in (("start_value", "начало окна"), ("end_value", "конец окна")):
                    if isinstance(e.get(field), (int, float)) and not isinstance(e.get(field), bool):
                        out.append({"label": f"{name}, {what} ({title})", "value": e[field], "path": f"result.{group}.{i}.{field}"})
                ch = e.get("change")
                if isinstance(ch, dict) and isinstance(ch.get("value"), (int, float)):
                    out.append({"label": f"{name}, изменение ({title})", "value": ch["value"], "path": f"result.{group}.{i}.change.value"})
    if fn == "claims_text.parse":
        fields = result.get("fields") if isinstance(result.get("fields"), dict) else {}
        for name in sorted(fields):
            out.append({"label": f"поле {name}", "value": fields[name], "path": f"result.fields.{name}"})
        if isinstance(result.get("unparsed"), list):
            out.append({"label": "не разобрано", "value": result["unparsed"], "path": "result.unparsed"})
    if fn == "evidence.check_claim":
        out += _evidence_numbers(result)
    if fn == "econ.note":
        sources = result.get("sources")
        if isinstance(sources, list):
            out.append({"label": "источников в справке", "value": len(sources), "path": "result.sources (число)"})
    return out


def _provenance_of(result: dict) -> dict | None:
    prov = result.get("provenance")
    if isinstance(prov, dict):
        return prov
    if "mvp_version" in result or "core_tag" in result:
        return {"mvp_version": result.get("mvp_version"), "core_tag": result.get("core_tag"),
                "note": "функция не возвращает перечня входов; указаны версии"}
    return None


# ---------- сборка ----------

def _refused(reason: str, index: int | None = None) -> tuple[str, dict]:
    return "", {"schema": SCHEMA, "function": "F7", "status": "refused", "refusal_reason": reason,
                "step_index": index, "mvp_version": VERSION, "core_tag": CORE_TAG}


def build(session: list[dict]) -> tuple[str, dict]:
    """session -> (html, bundle). Ошибка пользователя — ("", bundle со status = refused)."""
    if not isinstance(session, (list, tuple)) or not session:
        return _refused("session: ожидается непустой список шагов")
    if len(session) > MAX_STEPS:
        return _refused(f"session: не более {MAX_STEPS} шагов")
    steps = []
    for i, step in enumerate(session):
        if not isinstance(step, dict):
            return _refused(f"шаг {i}: ожидается словарь {{fn, request, result}}", i)
        fn = step.get("fn")
        if not isinstance(fn, str) or fn not in FUNCTIONS:
            return _refused(f"шаг {i}: неизвестная функция {fn!r}; допустимы: {', '.join(sorted(FUNCTIONS))}", i)
        if not isinstance(step.get("request"), dict) or not isinstance(step.get("result"), dict):
            return _refused(f"шаг {i}: request и result должны быть словарями", i)
        try:
            request, result = _plain(step["request"], "request"), _plain(step["result"], "result")
        except _Bad as exc:
            return _refused(f"шаг {i}: {exc}", i)
        h, kind = _step_hash(result)
        steps.append({"index": i + 1, "fn": fn, "title": FUNCTIONS[fn][0], "request": request,
                      "status": result.get("status") if isinstance(result.get("status"), str) else None,
                      "key_numbers": _key_numbers(fn, result), "hash": h, "hash_kind": kind,
                      "result_sha256": sha256_obj(result), "provenance": _provenance_of(result),
                      "limits": _dedup(_limits_of(fn, result)), "result": result})
    if len(json.dumps(steps, ensure_ascii=False)) > MAX_BYTES:
        return _refused("session: слишком большой объём результатов")
    limits = _dedup([x for s in steps for x in s["limits"]])
    body = {"schema": SCHEMA, "function": "F7", "status": "ok", "refusal_reason": None, "mvp_version": VERSION,
            "core_tag": CORE_TAG, "builder_sha256": sha256_file(Path(__file__)), "step_count": len(steps),
            "session_sha256": sha256_obj([{"fn": s["fn"], "request": s["request"], "result_sha256": s["result_sha256"]} for s in steps]),
            "steps": steps, "limits": limits, "scope_note": SCOPE_NOTE, "disclaimer": DISCLAIMER}
    bundle = {**body, "bundle_sha256": sha256_obj(body)}
    return _render(bundle), bundle


def _dedup(items: list[str]) -> list[str]:
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


# ---------- HTML ----------

_CSS = """
:root{--ink:#14110f;--paper:#fbf7ef;--accent:#c2410c;--band:#14110f;--line:#14110f;--soft:#efe6d4}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 Georgia,'Times New Roman',serif}
header{background:var(--band);color:#fbf7ef;padding:28px 40px 22px;border-bottom:8px solid var(--accent)}
header h1{margin:0 0 6px;font:700 34px/1.1 'Arial Black',Arial,sans-serif;letter-spacing:.5px;text-transform:uppercase}
header p{margin:2px 0;font:13px Arial,sans-serif;opacity:.85}
main{padding:24px 40px 40px;max-width:1000px}
h2{font:700 20px Arial,sans-serif;text-transform:uppercase;border-bottom:3px solid var(--line);padding-bottom:4px;margin:30px 0 12px}
.notice{border:3px solid var(--accent);background:var(--soft);padding:12px 16px;font-weight:700;margin:18px 0}
table{border-collapse:collapse;width:100%;margin:8px 0 14px;font:13px Arial,sans-serif}
th,td{border:1.5px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}
th{background:var(--soft)}
.step{border:3px solid var(--line);margin:22px 0;padding:0 16px 14px;break-inside:avoid-page}
.step h3{margin:0 -16px 10px;padding:8px 16px;background:var(--soft);border-bottom:3px solid var(--line);font:700 17px Arial,sans-serif}
.chip{display:inline-block;padding:1px 9px;border:2px solid var(--line);font:700 12px Arial,sans-serif;text-transform:uppercase}
.s-ok{background:#d9f2d0}.s-warn{background:#ffe7a8}.s-bad{background:#f6c3b8}.s-neutral{background:#fff}
pre{white-space:pre-wrap;word-break:break-word;background:#fff;border:1.5px solid var(--line);padding:8px;font:12px/1.4 Consolas,'Courier New',monospace;margin:6px 0}
code{font:12px Consolas,'Courier New',monospace;word-break:break-all}
ul{margin:6px 0;padding-left:22px}
.small{font:12px Arial,sans-serif;color:#4a4036}
@media print{header{-webkit-print-color-adjust:exact;print-color-adjust:exact}.step{page-break-inside:avoid}body{font-size:12px}main{padding:0 12px}}
"""
_CHIP = {"signal": "s-warn", "no_signal": "s-ok", "refused": "s-bad", "ok": "s-ok", "checked": "s-ok", "plan": "s-ok",
         "parsed": "s-ok", "partial": "s-warn", "unparsed": "s-bad", "insufficient_evidence": "s-warn",
         "supported_within_limits": "s-ok", "refuted": "s-warn", "non_identifiable": "s-warn", "error": "s-bad",
         # EV statuses
         "supported": "s-ok", "partially_supported": "s-warn", "contradicted": "s-warn", "insufficient_data": "s-warn"}


def _e(x) -> str:
    return _html.escape(str(x), quote=True)


def _json_block(x) -> str:
    text = _canon(x)
    cut = len(text) > SHOWN_JSON_CHARS
    if cut:
        text = text[:SHOWN_JSON_CHARS]
    return f"<pre>{_e(text)}</pre>" + ('<p class="small">показано начало, полный текст — в JSON-пакете</p>' if cut else "")


def _chip(status) -> str:
    cls = _CHIP.get(status, "s-neutral") if isinstance(status, str) else "s-neutral"
    return f'<span class="chip {cls}">{_e(status if status is not None else "нет статуса")}</span>'


def _render_provenance(prov) -> str:
    if not isinstance(prov, dict):
        return '<p class="small">функция не вернула происхождение</p>'
    rows = [("версия mc_mvp", prov.get("mvp_version")), ("тег ядра", prov.get("core_tag"))]
    html = "<table><tr><th>поле</th><th>значение</th></tr>" + "".join(
        f"<tr><td>{_e(k)}</td><td>{_e(v)}</td></tr>" for k, v in rows if v is not None) + "</table>"
    inputs = prov.get("inputs")
    if isinstance(inputs, dict) and inputs:
        html += "<table><tr><th>вход</th><th>путь</th><th>sha256</th><th>примечание</th></tr>"
        for name in sorted(inputs):
            v = inputs[name]
            path, sha = (v.get("path"), v.get("sha256")) if isinstance(v, dict) else (None, v)
            note = (v.get("note") if isinstance(v, dict) else None) or ("не читался" if sha is None else "")
            html += (f"<tr><td>{_e(name)}</td><td>{_e(path if path is not None else '')}</td>"
                     f"<td><code>{_e(sha if sha is not None else '')}</code></td><td>{_e(note)}</td></tr>")
        html += "</table>"
    extra = {k: v for k, v in prov.items() if k not in ("mvp_version", "core_tag", "inputs")}
    if extra:
        html += "<p class=\"small\">прочее происхождение:</p>" + _json_block(extra)
    return html


def _render(bundle: dict) -> str:
    out = ["<!DOCTYPE html>", '<html lang="ru"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           "<title>Дело специалиста — SABAB</title>", f"<style>{_CSS}</style></head><body>",
           "<header><h1>Дело специалиста</h1>",
           (f"<p>SABAB · шагов: {bundle['step_count']} · версия mc_mvp {_e(bundle['mvp_version'])}"
            f" · ядро {_e(bundle['core_tag'])}</p>"),
           f"<p>bundle sha256: {_e(bundle['bundle_sha256'])}</p></header><main>",
           f'<div class="notice">{_e(bundle["disclaimer"])}</div>', f"<p>{_e(bundle['scope_note'])}</p>",
           "<h2>Шаги сессии</h2><table><tr><th>№</th><th>Функция</th><th>Статус</th><th>Хеш результата</th></tr>"]
    for s in bundle["steps"]:
        out.append(f'<tr><td>{s["index"]}</td><td><a href="#step{s["index"]}">{_e(s["title"])}</a></td>'
                   f'<td>{_chip(s["status"])}</td><td><code>{_e(s["hash"])}</code></td></tr>')
    out.append("</table>")
    for s in bundle["steps"]:
        out.append(f'<section class="step" id="step{s["index"]}"><h3>{s["index"]}. {_e(s["title"])} · {_chip(s["status"])}</h3>')
        out.append(f'<p class="small">функция <code>{_e(s["fn"])}</code></p><p><b>Запрос</b></p>{_json_block(s["request"])}')
        if s["key_numbers"]:
            out.append("<p><b>Ключевые числа и поля результата</b></p><table><tr><th>что</th><th>значение</th><th>где в результате</th></tr>")
            for k in s["key_numbers"]:
                out.append(f"<tr><td>{_e(k['label'])}</td><td>{_e(_fmt(k['value']))}</td><td><code>{_e(k['path'])}</code></td></tr>")
            out.append("</table>")
        out.append(f'<p><b>Хеш</b> ({_e(s["hash_kind"])}): <code>{_e(s["hash"])}</code></p>')
        out.append("<p><b>Происхождение</b></p>" + _render_provenance(s["provenance"]))
        if s["limits"]:
            out.append("<p><b>Ограничения шага</b></p><ul>" + "".join(f"<li>{_e(x)}</li>" for x in s["limits"]) + "</ul>")
        out.append("</section>")
    out.append("<h2>Общий блок ограничений</h2>")
    out.append("<ul>" + "".join(f"<li>{_e(x)}</li>" for x in bundle["limits"]) + "</ul>" if bundle["limits"]
               else '<p class="small">шаги не вернули ограничений</p>')
    out.append(f'<div class="notice">{_e(bundle["disclaimer"])}</div>')
    out.append(f'<p class="small">Числа на экране округлены до 10 значащих цифр; полные значения и результаты шагов — в JSON-пакете '
               f'(sha256 {_e(bundle["bundle_sha256"])}).</p></main></body></html>')
    return "\n".join(out)


# ---------- пример дела по настоящим вызовам ----------

def demo_session() -> list[dict]:
    """Сессия из настоящих вызовов функций MVP: F3 сигнал, F4, F5 по тексту, F6 план, F8 справка."""
    from . import blindspot_live, claims_live, claims_text, econ, investigate, screening_live
    text = "Картофель подорожал более чем на 10% в октябре 2026 года к сентябрю 2026 года."
    parsed = claims_text.parse(text, "ru")
    detector = {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "data_kind": "real",
                "family_size": 2, "alpha": 0.05}
    f3 = {"input_id": "flour_first", "output_id": "bread_first", "start": "2021-01", "end": "2026-10"}
    f4 = {"pair_id": "bread_flour1", "start": "2021-10", "end": "2022-10", "available": []}
    return [
        {"fn": "screening_live.run", "request": f3, "result": screening_live.run(**f3)},
        {"fn": "investigate.run", "request": f4,
         "result": investigate.run(f4["pair_id"], f4["start"], f4["end"], f4["available"])},
        {"fn": "claims_text.parse", "request": {"text": text, "lang": "ru"}, "result": parsed},
        {"fn": "claims_live.check", "request": parsed["fields"], "result": claims_live.check(parsed["fields"])},
        {"fn": "blindspot_live.plan", "request": detector, "result": blindspot_live.plan(detector)},
        {"fn": "econ.note", "request": {"pair_id": "bread_flour1", "lang": "ru"}, "result": econ.note("bread_flour1", "ru")},
    ]


def main() -> int:
    html, bundle = build(demo_session())
    if bundle["status"] != "ok":
        print(bundle["refusal_reason"])
        return 1
    out = ROOT / "evidence/mvp/case"
    out.mkdir(parents=True, exist_ok=True)
    (out / "demo_case.html").write_text(html, encoding="utf-8")
    (out / "demo_bundle.json").write_text(json.dumps(bundle, ensure_ascii=False, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    print(f"записано: evidence/mvp/case/demo_case.html, demo_bundle.json; bundle_sha256 {bundle['bundle_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
