"""Отчёт об одном исследовательском цикле, построенный только из пакета.

    python -m mc_report.report <bundle.json> -o <каталог>

Создаёт в каталоге report.md, самодостаточный report.html (без внешних ресурсов и скриптов) и trace.json.
Пакет перед построением проходит валидатор контрактов; готовый текст проходит проверку прослеживаемости
(mc_report.trace_check). Если хотя бы одна из проверок находит нарушение, файлы не записываются.

Числа не пересчитываются: каждое подставляется из записи calculation или observation и несёт её
идентификатор. Правила — mc_report/TRACE.md. Текущее время не используется: один и тот же пакет даёт
побайтно одинаковые файлы.

Код возврата: 0 — отчёт записан; 1 — пакет или отчёт не прошли проверку; 2 — ошибка в аргументах.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from mc_contracts.validate import validate

from . import REPORT_VERSION
from .doc import (CODE_OK, Badge, Bullets, Card, Code, Date, Heading, Label, Masked, Node, Num, Para, Source,
                  Table, joined, match_token, num, render_html, render_markdown, rich, spans, strong, to_decimal, walk)
from .trace_check import TAGGED_RE, check, date_strings, identifier_strings, is_identifier

SYNTHETIC = "СИНТЕТИКА"
TITLE = "MARKET COMMAND: отчёт об исследовательском цикле"
AXES = ("source_authenticity", "data_quality", "formula_correctness", "statistical_sufficiency",
        "coverage_match", "causal_interpretation")
DETERMINATE = ("supported_within_limits", "resolved_within_limits")

STATUS_RU = {
    "supported_within_limits": "поддержано в пределах ограничений",
    "refuted": "опровергнуто",
    "resolved_within_limits": "вопрос разрешён в пределах ограничений",
    "insufficient_evidence": "отказ: данных недостаточно",
    "non_identifiable": "отказ: по доступным данным не идентифицируется",
    "model_rejected": "тревога: наблюдения противоречат всем объявленным объяснениям",
    "depends_on_reading": "отказ: вывод зависит от прочтения утверждения",
}
STATUS_KIND = {"supported_within_limits": "result", "resolved_within_limits": "result", "refuted": "result",
               "insufficient_evidence": "refusal", "non_identifiable": "refusal", "depends_on_reading": "refusal",
               "model_rejected": "alarm"}
KIND_NOTE = {
    "result": "Определённый результат в пределах перечисленных ограничений.",
    "refusal": "Отказ — это результат исследования, а не ошибка: ниже названо, чего не хватает и какой шаг следующий.",
    "alarm": "Тревога — это результат исследования, а не ошибка: объявленные объяснения не описывают наблюдения; "
             "ниже назван следующий шаг.",
}
STOP_RU = {
    "protocol_complete": ("протокол завершён: все согласованные объяснения дают один ответ", "R2"),
    "budget_exhausted": ("бюджет исчерпан: информативное открытое измерение дороже остатка бюджета", "R4"),
    "noise_limited": ("шум измерения: исход выполненного измерения неоднозначен", "R5"),
    "data_unavailable": ("различающее измерение недоступно без запроса или аудита", "R6"),
    "non_identifiable": ("ни при каком исходе оставшихся измерений объяснения не дают один ответ", "R7"),
    "model_rejected": ("наблюдения противоречат всем объявленным объяснениям", "R1"),
    "proxy_limited": ("издержки измерены показателем-заместителем: его исход — сигнал, а не свидетельство", "RP"),
}
HYP_STATE_RU = {"open": "открыто", "consistent": "согласуется с наблюдениями", "eliminated": "исключено"}
AVAIL_RU = {"available_public": "открытые данные", "requires_request": "нужен запрос данных",
            "requires_audit": "нужен аудит", "unavailable": "недоступно"}
MSR_STATUS_RU = {"candidate": "кандидат", "selected": "выбрано", "executed": "выполнено", "unavailable": "недоступно"}
SEPARABLE_RU = {"yes": "разделяет при любом исходе", "no": "не разделяет",
                "outcome_dependent": "разделяет только при части исходов"}
AXIS_RU = {"source_authenticity": "подлинность источника", "data_quality": "качество данных",
           "formula_correctness": "корректность формулы", "statistical_sufficiency": "статистическая достаточность",
           "coverage_match": "соответствие охвата", "causal_interpretation": "причинная интерпретация"}
AXIS_RESULT_RU = {"pass": "пройдена", "fail": "не пройдена", "not_assessed": "не оценивалась",
                  "not_applicable": "неприменима"}
PRE_RU = {
    "frame_committed_before_seed": "список записей зафиксирован хешем до получения зерна",
    "sample_matches_committed_draw": "проверенные записи совпадают с жребием по зафиксированному списку и зерну",
    "fixed_n_no_interim_looks": "объём задан заранее, промежуточных просмотров не было",
    "reference_procedure_error_free": "эталонная проверка не ошибается",
    "boundary_fixed_before_data": "граница зафиксирована до данных",
}
PRE_STATUS_RU = {"verified": "проверена по протоколу", "declared": "заявлена без проверки",
                 "violated": "нарушена", "not_checked": "не проверялась"}
ENGINE_RU = {"proof_engine": "PROOF ENGINE", "blindspot": "BLINDSPOT", "discrimination": "ядро различения гипотез",
             "manual": "ручная проверка"}
METHOD_RU = {"recomputation": "пересчёт функциями реестра", "exact_binomial": "точный биномиальный расчёт",
             "exact_hypergeometric": "точный гипергеометрический расчёт",
             "confidence_sequence": "доверительная последовательность",
             "set_consistency": "согласованность множеств исходов", "none": "метод не задан"}
DATA_BASIS_RU = {"real": "реальные данные", "synthetic": "синтетические данные",
                 "mixed": "смешанные данные, среди них синтетические", "none": "наблюдений в основании нет"}
ACTION_RU = {
    "question_opened": "открыт вопрос", "observation_added": "добавлены наблюдения",
    "claim_stated": "зарегистрировано утверждение", "hypothesis_added": "объявлены объяснения",
    "measurement_selected": "выбрано измерение", "measurement_executed": "выполнено измерение",
    "verdict_issued": "выдан вердикт", "verdict_revised": "пересмотрен вердикт",
    "hypothesis_eliminated": "исключено объяснение", "error_corrected": "исправлена ошибка",
    "stopped": "остановка",
}
CLAIM_TYPE_RU = {"descriptive_quantity": "описательная величина", "threshold": "порог", "comparative": "сравнение",
                 "detector_performance": "качество детектора", "explanation_necessity": "необходимость объяснения"}
EPISTEMIC_RU = {"observed": "наблюдено", "computed": "рассчитано", "model_estimate": "оценка по модели",
                "assumption": "допущение", "unverified": "не проверено"}
AUTHOR_RU = {"system": "система", "analyst": "аналитик", "external": "внешний источник", "evaluator": "оценщик"}
OPERATOR_RU = {"eq": "равно", "le": "не больше", "ge": "не меньше", "in": "в интервале"}
BASIS_RU = {"published_at": "дата публикации", "declared_lag": "объявленный лаг публикации",
            "retrieved_at": "дата получения"}
FUNC_RU = {
    "difference": "разность", "pct_change": "процентное изменение", "ratio": "отношение", "mean": "среднее",
    "pass_through": "перенос издержек в цену", "jevons_index": "индекс Джевонса",
    "outcome_set_sign": "множество исходов по знаку", "clopper_pearson_upper": "верхняя граница Клоппера–Пирсона",
    "fnr_threshold_count": "допустимое число пропусков при заданной доле",
    "hypergeom_upper_bound": "верхняя граница числа пропусков",
    "hypergeom_support_pvalue": "p-значение поддержки", "hypergeom_refute_pvalue": "p-значение опровержения",
    "hypergeom_min_n_support": "минимальный объём выборки для поддержки",
}
# роли входов по порядку (mc_contracts/CALC.md); для индекса пары чередуются
INPUT_ROLES = {
    "difference": ("уменьшаемое", "вычитаемое"),
    "pct_change": ("новое значение", "база"),
    "ratio": ("числитель", "знаменатель"),
    "pass_through": ("цена, новый период", "цена, базовый период", "издержки, новый период", "издержки, базовый период"),
    "outcome_set_sign": ("величина",),
    "clopper_pearson_upper": ("число событий", "число испытаний"),
    "fnr_threshold_count": ("положительных среди отобранных",),
    "hypergeom_upper_bound": ("размер неотобранной совокупности", "объём выборки", "положительных в выборке"),
    "hypergeom_support_pvalue": ("размер неотобранной совокупности", "объём выборки", "положительных в выборке",
                                 "допустимое число пропусков"),
    "hypergeom_refute_pvalue": ("размер неотобранной совокупности", "объём выборки", "положительных в выборке",
                                "допустимое число пропусков"),
    "hypergeom_min_n_support": ("размер неотобранной совокупности", "допустимое число пропусков"),
}
INDEX_FUNCTIONS = ("jevons_index",)
PARAM_OK = re.compile(r"[a-z0-9_]{1,60}")  # имя параметра, пригодное для тега источника calc_x:имя
NOT_SHOWN = "в отчёт не подставляется: это не расчёт и не наблюдение"


class ReportError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = list(problems)


def role_of(function: str, i: int) -> str:
    if function in INDEX_FUNCTIONS:
        return "цена текущего периода" if i % 2 == 0 else "цена базового периода"
    if function == "mean":
        return "значение"
    roles = INPUT_ROLES.get(function, ())
    return roles[i] if i < len(roles) else "вход"


def is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


# ---------- индекс пакета ----------

class View:
    def __init__(self, bundle: dict):
        self.bundle = bundle
        self.case = bundle["case"]
        self.records = bundle["records"]
        self.journal = bundle["journal"]
        self.recs = {r["id"]: r for r in self.records}
        self.ids = identifier_strings(bundle)
        self.dates = date_strings(bundle)
        self.synthetic = bool(self.case["synthetic"]) or any(o["synthetic"] for o in self.of("observation"))
        self.badge = SYNTHETIC if self.synthetic else None
        self.answers = {(q["id"], a["label"]): a for q in self.case["questions"] for a in q["answers"]}
        self.answer_of: dict[str, list] = {}  # объяснение -> [(вопрос, метка ответа)]
        for q in self.case["questions"]:
            for a in q["answers"]:
                for h in a["hypothesis_ids"]:
                    self.answer_of.setdefault(h, []).append((q["id"], a["label"]))
        superseded = {v["supersedes"] for v in self.of("verdict") if v["supersedes"]}
        self.superseded_by = {v["supersedes"]: v["id"] for v in self.of("verdict") if v["supersedes"]}
        self.live = [v for v in self.of("verdict") if v["id"] not in superseded]
        self.stop = next((j["stop_condition"] for j in self.journal if j["action"] == "stopped"), None)
        self._candidates: dict[tuple, list] = {}

    def of(self, kind: str) -> list[dict]:
        return [r for r in self.records if r["type"] == kind]

    def typed(self, rid, kind):
        r = self.recs.get(rid)
        return r if r is not None and r["type"] == kind else None

    def entries(self, action: str, rid: str) -> list[dict]:
        return [j for j in self.journal if j["action"] == action and rid in j["refs"]]

    # --- основание записи: наблюдения и расчёты, на которые она опирается ---

    def closure(self, seeds) -> list[str]:
        out, stack, done = [], list(reversed(list(seeds))), set()
        while stack:
            rid = stack.pop()
            if rid in done:
                continue
            done.add(rid)
            r = self.recs.get(rid)
            if r is None:
                continue
            if r["type"] == "observation":
                out.append(rid)
            elif r["type"] == "calculation":
                out.append(rid)
                stack += reversed(r["inputs"])
            elif r["type"] == "evidence":
                stack += reversed(r["items"])
        return out

    def seeds(self, r: dict) -> list[str]:
        t = r["type"]
        if t in ("observation", "calculation"):
            return [r["id"]]
        if t == "evidence":
            return list(r["items"])
        if t == "claim":
            return ([r["calculation_id"]] if r["calculation_id"] else []) + list(r["evidence_ids"])
        if t == "hypothesis":
            return list((r["eliminated_by"] or {}).get("observation_ids", []))
        if t == "measurement":
            return list(r["result_observation_ids"]) + ([r["outcome"]["calculation_id"]] if r["outcome"] else [])
        if t == "verdict":
            out = list(r["calculation_ids"]) + list(r["evidence_ids"])
            wws = r["what_would_suffice"]
            if wws is not None and wws["required_n_calculation_id"]:
                out.append(wws["required_n_calculation_id"])
            claim = self.typed(r["subject"]["id"], "claim")
            return out + (self.seeds(claim) if claim is not None else [])
        return []

    def candidates(self, owners) -> list[Source]:
        """Числа основания: значения наблюдений, значения и параметры расчётов."""
        key = tuple(o["id"] for o in owners if o is not None)
        if key in self._candidates:
            return self._candidates[key]
        seeds: list[str] = []
        for o in owners:
            if o is not None:
                seeds += self.seeds(o)
        out: list[Source] = []
        for rid in sorted(set(self.closure(seeds))):
            r = self.recs[rid]
            if r["type"] == "observation":
                if is_number(r["value"]):
                    out.append(Source(rid, "value", r["value"]))
            else:
                out.append(Source(rid, "output.value", r["output"]["value"]))
                out += [Source(rid, f"params.{k}", r["params"][k]) for k in sorted(r["params"])
                        if is_number(r["params"][k]) and PARAM_OK.fullmatch(k)]
        self._candidates[key] = out
        return out

    # --- строчные элементы ---

    def text(self, value, owner: dict | None, fld: str, also=()) -> list:
        """Свободный текст записи: числа сопоставляются с основанием owner (и записей also) или скрываются."""
        owner_id = owner["id"] if owner is not None else self.case["id"]
        return rich(str(value), self.candidates([owner, *also]), self.ids, self.dates, owner_id, fld)

    def ident(self, value, owner: dict | None = None, fld: str = "") -> list:
        """Значение поля-идентификатора: код, если годится, иначе текст по общему правилу."""
        if isinstance(value, str) and is_identifier(value, self.ids) and CODE_OK.fullmatch(value):
            return [Code(value)]
        return self.text(value, owner, fld)

    def codes(self, values, empty: str = "нет") -> list:
        items = [self.ident(x) for x in values]
        return joined(items) if items else spans(empty)

    def date(self, value) -> list:
        return [Date(value)] if value in self.dates else self.text(value, None, "date")

    def value(self, rid: str) -> list:
        """Значение наблюдения или расчёта с единицей измерения."""
        r = self.recs.get(rid)
        if r is None:
            return spans("записи нет в пакете")
        if r["type"] == "observation":
            if not is_number(r["value"]):
                return spans("категория ", self.text(r["category"], r, "category"))
            return spans(num(Source(rid, "value", r["value"])), " ", self.text(r["unit"], r, "unit"))
        return spans(num(Source(rid, "output.value", r["output"]["value"])), " ",
                     self.text(r["output"]["unit"], r, "output.unit"))

    def params(self, c: dict) -> list:
        items = []
        for k in sorted(c["params"]):
            v = c["params"][k]
            if is_number(v) and PARAM_OK.fullmatch(k):
                items.append(spans(self.ident(k), " = ", num(Source(c["id"], f"params.{k}", v))))
            else:
                items.append(spans(self.text(k, c, "params"), " — значение параметра не подставляется, см. запись"))
        return joined(items) if items else spans("нет")


def kv(label: str, *value) -> Node:
    return Node(spans(strong(label + ":"), " ", *value))


def yes_no(flag: bool) -> str:
    return "да" if flag else "нет"


# ---------- деревья раскрытия: расчёт -> входы -> наблюдения ----------

def obs_node(v: View, oid: str, role: str | None = None, detail: bool = False) -> Node:
    """Наблюдение; detail=True добавляет источник, время доступности и исходный файл."""
    o = v.typed(oid, "observation")
    head = spans(f"{role}: " if role else None, v.ident(oid))
    if o is None:
        return Node(spans(head, " — наблюдения нет в пакете"))
    period = o["observed_period"]
    line = spans(head, " — наблюдение ", v.ident(o["variable"], o, "variable"), ", регион ",
                 v.ident(o["entity"]["region"], o, "entity.region"), ", период ", v.date(period["start"]), " — ",
                 v.date(period["end"]), ": ", v.value(oid))
    if not detail:
        return Node(line)
    src = o["source"]
    children = [
        Node(spans("источник: ", v.ident(src["name"], o, "source.name"), "; ссылка: ",
                   v.ident(src["ref"], o, "source.ref"), "; способ получения: ", v.ident(o["method"]))),
        Node(spans("доступно с ", v.date(o["available_at"]), " (основание: ", BASIS_RU[o["availability_basis"]],
                   ", ", v.ident(o["availability_basis"]), "); получено ", v.date(o["retrieved_at"]),
                   spans("; опубликовано ", v.date(o["published_at"])) if o["published_at"] else None)),
        Node(spans("исходный файл: ", v.ident(o["raw_ref"]["locator"], o, "raw_ref.locator"), ", хеш ",
                   v.ident(o["raw_ref"]["sha256"]))),
        Node(spans("статус: ", EPISTEMIC_RU[o["epistemic_status"]], " (", v.ident(o["epistemic_status"]),
                   "); синтетические данные: ", yes_no(o["synthetic"]),
                   spans("; заменяет наблюдение ", v.ident(o["supersedes"])) if o["supersedes"] else None,
                   "; неопределённость указана в записи" if o["uncertainty"] is not None else None)),
    ]
    return Node(line, children)


def calc_node(v: View, cid: str, role: str | None = None, seen: tuple = (), detail: bool = False) -> Node:
    """Расчёт, раскрытый до входов: расчёты-входы раскрываются дальше, наблюдения — листья."""
    c = v.typed(cid, "calculation")
    head = spans(f"{role}: " if role else None, v.ident(cid))
    if c is None:
        return Node(spans(head, " — расчёта нет в пакете"))
    name = c["function"]["name"]
    line = spans(head, " — расчёт: ", FUNC_RU.get(name, "функция реестра"), " (", v.ident(name, c, "function.name"),
                 spans(", версия реестра ", v.ident(c["function"]["version"], c, "function.version")) if detail else None,
                 "): ", v.value(cid), spans("; параметры: ", v.params(c)) if c["params"] else None,
                 "; рассчитано на ", v.date(c["as_of"]))
    if cid in seen:
        return Node(spans(line, "; входы показаны выше"))
    children = []
    for i, rid in enumerate(c["inputs"]):
        r = v.recs.get(rid)
        if r is not None and r["type"] == "calculation":
            children.append(calc_node(v, rid, role_of(name, i), (*seen, cid), detail))
        else:
            children.append(obs_node(v, rid, role_of(name, i), detail))
    return Node(line, children)


def calc_table(v: View, ids: list, marks: dict | None = None, anchors: bool = False) -> Table:
    """Таблица расчётов: величина, значение, параметры, входы с ролями."""
    rows, used = [], []
    for cid in ids:
        c = v.typed(cid, "calculation")
        if c is None:
            rows.append([v.ident(cid), spans("расчёта нет в пакете"), spans("—"), spans("—"), spans("—")])
            used.append(None)
            continue
        name = c["function"]["name"]
        mark = (marks or {}).get(cid)
        rows.append([
            spans(v.ident(cid), "; рассчитано на ", v.date(c["as_of"])),
            spans(FUNC_RU.get(name, "функция реестра"), " (", v.ident(name, c, "function.name"), ")",
                  f"; {mark}" if mark else None),
            v.value(cid), v.params(c),
            joined([spans(role_of(name, i), ": ", v.ident(rid)) for i, rid in enumerate(c["inputs"])], "; ")
            or spans("нет")])
        used.append(cid)
    return Table([spans("Расчёт"), spans("Величина"), spans("Значение"), spans("Параметры"), spans("Входы")],
                 rows, anchors=used if anchors else None)


# ---------- вердикт ----------

def formal_value(v: View, claim: dict, verdict: dict | None, fld: str) -> list:
    """Заявленное число утверждения показывается, только если оно равно значению записи из основания."""
    value = claim["formal"][fld]
    if value is None:
        return spans("не задано")
    hidden = spans(f"число записи утверждения {NOT_SHOWN} (поле ", Code("formal"), " записи ", v.ident(claim["id"]), ")")
    if fld != "value" or not is_number(value):
        return hidden
    # кандидаты: значение расчёта самого утверждения и параметры расчётов основания; наблюдения не берутся,
    # потому что равенство заявленного числа постороннему наблюдению было бы случайным совпадением
    owners = [claim] + ([verdict] if verdict is not None else [])
    allowed = [s for s in v.candidates(owners)
               if s.field.startswith("params.") or (s.field == "output.value" and s.id == claim["calculation_id"])]
    d = to_decimal(value)
    token = str(int(d)) if d == d.to_integral_value() else format(d.normalize(), "f")
    found = match_token(token, allowed)
    return [found] if found is not None else spans(hidden, "; равного значения среди расчётов основания нет")


def verdict_blocks(v: View, vd: dict) -> list:
    """Блоки одного вердикта: результат, шесть осей, контроль ошибки, предпосылки, расчёты, ограничения."""
    status, ec = vd["status"], vd["error_control"]
    claim = v.typed(vd["subject"]["id"], "claim")
    kind = STATUS_KIND[status]
    blocks: list = [Para(spans(strong("Результат:"), " ", STATUS_RU[status], " (", v.ident(status), "). ", KIND_NOTE[kind]))]
    if v.synthetic or vd["data_basis"] in ("synthetic", "mixed"):
        tail = ("Вывод относится к этим данным, а не к реальному рынку." if vd["data_basis"] in ("synthetic", "mixed")
                else "Пакет в целом помечен как синтетический.")
        blocks.append(Para(spans(Badge(SYNTHETIC), " Основание вердикта: ", DATA_BASIS_RU[vd["data_basis"]], " (",
                                 v.ident(vd["data_basis"]), "). ", tail), "banner"))
    else:
        blocks.append(Para(spans("Основание вердикта: ", DATA_BASIS_RU[vd["data_basis"]], " (", v.ident(vd["data_basis"]), ").")))

    facts = [kv("Предмет", v.ident(vd["subject"]["id"]))]
    if vd["answer"] is not None:
        answer = v.answers.get((vd["subject"]["id"], vd["answer"]))
        facts.append(kv("Ответ", v.ident(vd["answer"], vd, "answer"),
                        spans(" — ", v.text(answer["text"], None, "answers.text")) if answer else None))
    if vd["blocking_reason"] is not None:
        facts.append(kv("Блокирующая причина", v.text(vd["blocking_reason"], vd, "blocking_reason")))
    engine = vd["computed_by"]
    facts.append(kv("Выдан", v.date(vd["issued_at"]), "; механизм: ", ENGINE_RU[engine["engine"]], " (",
                    v.ident(engine["engine"]), ", версия ", v.ident(engine["version"], vd, "computed_by.version"), ")"))
    if vd["supersedes"]:
        facts.append(kv("Пересматривает вердикт", v.ident(vd["supersedes"])))
    if vd["id"] in v.superseded_by:
        facts.append(kv("Пересмотрен вердиктом", v.ident(v.superseded_by[vd["id"]]), " — действует более поздний вердикт"))
    facts.append(kv("Правовая оценка", "отчёт и вердикт её не содержат (поле ", Code("not_a_legal_finding"), " вердикта)"))
    blocks.append(Bullets(facts))

    blocks.append(Para(spans(strong("Шесть осей проверки"))))
    blocks.append(Table(
        [spans("Ось"), spans("Результат"), spans("Примечание записи")],
        [[spans(AXIS_RU[a], " (", v.ident(a), ")"),
          spans(AXIS_RESULT_RU[vd["axes"][a]["result"]], " (", v.ident(vd["axes"][a]["result"]), ")"),
          v.text(vd["axes"][a]["note"], vd, f"axes.{a}.note") if vd["axes"][a]["note"] else spans("—")]
         for a in AXES]))

    alpha = spans("не задан")
    if ec["alpha"] is not None:
        exact = [s for s in v.candidates([vd]) if s.field == "params.alpha" and s.value == ec["alpha"]]
        alpha = ([Num(num(exact[0]).shown, False, tuple(exact))] if exact else
                 spans(f"число записи вердикта {NOT_SHOWN}; параметра alpha с таким значением в расчётах основания нет"))
    control = [
        kv("Метод контроля ошибки", METHOD_RU[ec["method"]], " (", v.ident(ec["method"]), ")"),
        kv("Протокол задан до данных", yes_no(ec["prespecified"])),
        kv("Уровень alpha", alpha),
        kv("Размер семейства утверждений", f"число записи вердикта {NOT_SHOWN} (поле ", Code("error_control.family_size"), ")"),
        kv("Правило остановки", v.text(ec["stopping_rule"], vd, "error_control.stopping_rule")
           if ec["stopping_rule"] else "не задано"),
    ]
    blocks.append(Bullets(control))

    blocks.append(Para(spans(strong("Предпосылки гарантии"))))
    if ec["preconditions"]:
        blocks.append(Table(
            [spans("Предпосылка"), spans("Статус"), spans("Свидетельство проверки")],
            [[spans(PRE_RU.get(p["name"], "предпосылка"), " (", v.ident(p["name"], vd, "preconditions.name"), ")"),
              spans(PRE_STATUS_RU[p["status"]], " (", v.ident(p["status"]), ")"),
              v.ident(p["evidence_ref"], vd, "preconditions.evidence_ref") if p["evidence_ref"] else spans("не приложено")]
             for p in ec["preconditions"]]))
    else:
        blocks.append(Para(spans("Предпосылки в вердикте не перечислены: статистическая гарантия этим вердиктом не заявляется."), "note"))

    if vd["calculation_ids"]:
        marks = {claim["calculation_id"]: "расчёт утверждения"} if claim is not None and claim["calculation_id"] else {}
        blocks.append(Para(spans(strong("Расчёты вердикта"), " (входы каждого расчёта раскрыты в реестре в конце отчёта)")))
        blocks.append(calc_table(v, vd["calculation_ids"], marks))
    else:
        blocks.append(Para(spans(strong("Расчёты вердикта:"), " вердикт не ссылается на расчёты.")))
    blocks.append(Bullets([
        kv("Доказательства", v.codes(vd["evidence_ids"])),
        Node(spans(strong("Допущения:"), None if vd["assumptions"] else " не перечислены"),
             [Node(v.text(a, vd, "assumptions")) for a in vd["assumptions"]]),
        Node(spans(strong("Ограничения:"), None if vd["limits"] else " не перечислены"),
             [Node(v.text(x, vd, "limits")) for x in vd["limits"]]),
    ]))
    if claim is not None and status == "depends_on_reading":
        blocks.append(Bullets([Node(spans(strong("Прочтения утверждения:")),
                                    [Node(spans(v.ident(r["id"], claim, "readings.id"), " — ",
                                                v.text(r["text"], claim, "readings.text"))) for r in claim["readings"]])]))
    return blocks


# ---------- что нужно для продолжения ----------

def sanction(m: dict, stop: str | None, for_question: bool) -> str:
    a = m["availability"]
    if a == "requires_request":
        return ("нужна санкция на запрос данных: решение лица, уполномоченного направить запрос, и ответ владельца "
                "данных; основание запроса система не оценивает")
    if a == "requires_audit":
        return "нужна санкция на аудит: решение стороны, назначающей аудит, и согласие владельца проверяемых записей"
    if a == "unavailable":
        return "измерение объявлено недоступным: санкцией оно не открывается, нужен другой источник данных"
    if for_question and stop == "budget_exhausted":
        return ("данные открытые, но стоимость измерения выше остатка бюджета: нужна санкция владельца бюджета "
                "исследования на его увеличение")
    if m["status"] == "executed":
        return ("данные открытые, санкция на доступ не требуется; повторное измерение расходует бюджет — "
                "решение владельца бюджета исследования")
    return "данные открытые, санкция на доступ не требуется"


def measurement_need(v: View, mid: str, for_question: bool) -> Node:
    m = v.typed(mid, "measurement")
    if m is None:
        return Node(spans(strong("Какое измерение:"), " ", v.ident(mid), " — записи измерения нет в пакете"))
    children = [
        kv("Чья санкция", sanction(m, v.stop, for_question)),
        kv("Доступность", AVAIL_RU[m["availability"]], " (", v.ident(m["availability"]), "); состояние: ",
           MSR_STATUS_RU[m["status"]], " (", v.ident(m["status"]), ")"),
        kv("Стоимость", "число записи измерения ", NOT_SHOWN, " (поле ", Code("cost"), " записи ", v.ident(mid), "); ",
           "основание стоимости: ", v.text(m["cost"]["basis"], m, "cost.basis")),
    ]
    if m["legal_note"]:
        children.append(kv("Пометка записи", v.text(m["legal_note"], m, "legal_note")))
    return Node(spans(strong("Какое измерение:"), " ", v.ident(mid), " (переменная ", v.ident(m["variable"], m, "variable"),
                      ") — ", v.text(m["description"], m, "description")), children)


def required_records(v: View, vd: dict) -> Node:
    wws = vd["what_would_suffice"]
    cid = wws["required_n_calculation_id"] if wws is not None else None
    c = v.typed(cid, "calculation") if cid else None
    if wws is None or wws["required_n"] is None or c is None:
        return kv("Сколько записей", "объём не задан: в вердикте нет расчёта требуемого числа записей")
    name = c["function"]["name"]
    return Node(spans(strong("Сколько записей:"), " ", v.value(cid), " — ", FUNC_RU.get(name, "расчёт реестра"),
                      ", расчёт ", v.ident(cid)), [calc_node(v, cid)])


def next_step(v: View, vd: dict) -> list:
    """Что нужно для продолжения по вердикту: какое измерение, сколько записей, чья санкция."""
    status = vd["status"]
    for_question = vd["subject"]["type"] == "question"
    if status in DETERMINATE:
        return [Node(spans(strong("Продолжение не требуется:"), " результат определён в пределах ограничений, "
                           "перечисленных в вердикте ", v.ident(vd["id"]), "."))]
    if status == "refuted":
        return [Node(spans(strong("Продолжение не требуется:"), " утверждение опровергнуто; расчёты и оси — в вердикте ",
                           v.ident(vd["id"]), "."))]
    if status == "insufficient_evidence":
        wws = vd["what_would_suffice"]
        nodes = []
        if wws is not None:
            nodes.append(kv("Что может помочь получить ответ", v.text(wws["description"], vd,
                                                                   "what_would_suffice.description")))
            nodes += [measurement_need(v, mid, for_question) for mid in wws["measurement_ids"]]
        nodes.append(required_records(v, vd))
        return nodes
    if status == "non_identifiable":
        named = vd["measurements_that_would_identify"]
        if named:
            return [measurement_need(v, mid, for_question) for mid in named] + [required_records(v, vd)]
        return [
            kv("Какое измерение", "ни одно объявленное измерение не различает оставшиеся объяснения; следующий шаг — "
               "объявить новое измерение или новую наблюдаемую величину, по которой следствия объяснений расходятся"),
            required_records(v, vd),
            kv("Чья санкция", "решение аналитика, ведущего исследование: новое измерение объявляется до получения его данных"),
        ]
    if status == "model_rejected":
        return [
            kv("Следующий шаг", "пересмотреть набор объяснений и объявленные семейства моделей: текущие не описывают "
               "наблюдения. Новые объяснения объявляются до получения новых данных; пороги измерений задним числом не меняются"),
            kv("Какое измерение", "после пересмотра — измерения, по которым следствия новых объяснений расходятся; "
               "в текущем пакете такого измерения нет"),
            required_records(v, vd),
            kv("Чья санкция", "решение аналитика, ведущего исследование, о расширении набора объяснений"),
        ]
    return [kv("Следующий шаг", "выбрать одно прочтение утверждения из перечисленных в вердикте; "
               "решение принимает автор утверждения или аналитик"),
            required_records(v, vd)]


def next_step_brief(v: View, vd: dict) -> Para | None:
    """Одна строка в карточке отказа или тревоги: конкретный следующий шаг; подробности — в отдельном разделе."""
    status = vd["status"]
    if status in DETERMINATE or status == "refuted":
        return None
    wws = vd["what_would_suffice"]
    if status == "insufficient_evidence":
        ids = wws["measurement_ids"] if wws is not None else []
    elif status == "non_identifiable":
        ids = vd["measurements_that_would_identify"]
    else:
        ids = []
    if status == "model_rejected":
        step = spans("пересмотреть набор объяснений и объявленные семейства моделей")
    elif status == "depends_on_reading":
        step = spans("выбрать одно прочтение утверждения")
    elif ids:
        step = spans("измерение ", v.codes(ids))
    else:
        step = spans("объявить новое измерение, по которому следствия объяснений расходятся")
    cid = wws["required_n_calculation_id"] if wws is not None and wws["required_n"] is not None else None
    if cid and v.typed(cid, "calculation") is not None:
        step += spans("; требуемое число записей: ", v.value(cid))
    return Para(spans(strong("Следующий шаг:"), " ", step, ". Какое измерение, сколько записей и чья санкция — в разделе "
                      "«Что нужно для продолжения»."))


# ---------- разделы ----------

def section(v: View, n: int, *title) -> Heading:
    return Heading(2, spans(*title), number=str(n), anchor=f"sec-{n}", badge=v.badge)


def front(v: View) -> list:
    case, mo = v.case, v.case["market_object"]
    blocks: list = [Heading(1, spans(TITLE), badge=v.badge)]
    if v.synthetic:
        blocks.append(Para(spans(Badge(SYNTHETIC), " Пакет помечен как синтетический (поле ", Code("synthetic"),
                                 " записи case или наблюдений): выводы относятся к синтетическим данным, "
                                 "а не к реальному рынку."), "banner"))
    last = v.journal[-1] if v.journal else None
    blocks.append(Bullets([
        kv("Исследование", v.text(case["title"], None, "title"), " (", v.ident(case["id"]), ")"),
        kv("Объект", v.text(mo["product"], None, "market_object.product"), "; регионы: ",
           v.codes(mo["regions"]), "; единица: ", v.text(mo["unit"], None, "market_object.unit")),
        kv("Период", v.date(case["period"]["start"]), " — ", v.date(case["period"]["end"]),
           "; исследование создано ", v.date(case["created_at"])),
        kv("Версия контрактов", v.ident(v.bundle["schema_version"])),
        kv("Журнал", spans("последняя запись ", v.ident(last["id"]), ", хеш ", v.ident(last["entry_hash"]))
           if last else "пуст"),
    ]))
    blocks.append(Para(spans(
        "Как читать. Отчёт построен только из пакета. Каждое число подставлено из записи расчёта или наблюдения; "
        "в квадратных скобках после числа стоит идентификатор записи-источника, знак ≈ означает показанное округление. "
        f"Числа из текстов записей, которым нет равного значения в основании записи, скрыты пометкой «⟨число не из реестра⟩». "
        "Отчёт не содержит правовых оценок."), "note"))
    return blocks


def sec_question(v: View) -> list:
    blocks: list = [section(v, 1, "Вопрос и итог цикла")]
    for q in v.case["questions"]:
        blocks.append(Para(spans(strong("Вопрос"), " ", v.ident(q["id"]), ": ", v.text(q["text"], None, "questions.text"))))
        blocks.append(Table(
            [spans("Ответ"), spans("Формулировка"), spans("Объяснения, дающие этот ответ")],
            [[v.ident(a["label"]), v.text(a["text"], None, "answers.text"), v.codes(a["hypothesis_ids"])]
             for a in q["answers"]]))
        live = [x for x in v.live if x["subject"] == {"type": "question", "id": q["id"]}]
        if not live:
            blocks.append(Para(spans(strong("Итог цикла:"), " вердикт по вопросу не выдан — исследование не остановлено.")))
            continue
        vd = live[0]
        answer = v.answers.get((q["id"], vd["answer"])) if vd["answer"] is not None else None
        line = spans(strong("Итог цикла:"), " ", STATUS_RU[vd["status"]], " (", v.ident(vd["status"]), "), вердикт ",
                     v.ident(vd["id"]),
                     spans("; ответ: ", v.ident(vd["answer"], vd, "answer"),
                           spans(" — ", v.text(answer["text"], None, "answers.text")) if answer else None)
                     if vd["answer"] is not None else None, ".")
        blocks.append(Card(STATUS_KIND[vd["status"]], [Para(line), Para(spans(KIND_NOTE[STATUS_KIND[vd["status"]]]))]))
    if v.stop is not None:
        text, rule = STOP_RU[v.stop]
        blocks.append(Para(spans(strong("Условие остановки:"), " ", v.ident(v.stop), " — ", text, " (правило ",
                                 Label(rule), " контрактов).")))
    else:
        blocks.append(Para(spans(strong("Условие остановки:"), " не заявлено — записи об остановке в журнале нет.")))
    return blocks


def sec_hypotheses(v: View) -> list:
    blocks: list = [section(v, 2, "Конкурирующие объяснения и их состояния")]
    hyps = v.of("hypothesis")
    if not hyps:
        return blocks + [Para(spans("В пакете нет объявленных объяснений."))]
    order = [h for q in v.case["questions"] for a in q["answers"] for h in a["hypothesis_ids"] if v.typed(h, "hypothesis")]
    order = list(dict.fromkeys(order)) + sorted(h["id"] for h in hyps if h["id"] not in order)
    executed = {m["variable"]: m for m in v.of("measurement") if m["status"] == "executed" and m["outcome"]}
    rows = []
    for hid in order:
        h = v.recs[hid]
        why = spans("—")
        el = h["eliminated_by"]
        if h["state"] == "eliminated" and el is not None:
            why = spans("наблюдения ", v.codes(el["observation_ids"]))
            if el["implication_index"] is None:   # контракты 0.3.0: исключение только совместными исходами
                why += spans("; ни одно следствие в одиночку не противоречит наблюдению, объяснение исключено совместными исходами "
                             "выполненных прямых измерений")
            elif el["implication_index"] < len(h["implications"]):
                imp = h["implications"][el["implication_index"]]
                why += spans("; следствие по переменной ", v.ident(imp["variable"], h, "implications.variable"),
                             ": ожидалось ", v.codes(imp["predicted"]))
                m = executed.get(imp["variable"])
                if m is not None:
                    why += spans(", получено ", v.codes(m["outcome"]["labels"]), " (расчёт исхода ",
                                 v.ident(m["outcome"]["calculation_id"]), ")")
            why += spans("; причина записи: ", v.text(el["reason"], h, "eliminated_by.reason"))
        rows.append([
            v.ident(hid), v.text(h["label"], h, "label"), v.text(h["description"], h, "description"),
            joined([spans(v.ident(label)) if len(v.case["questions"]) == 1 else spans(v.ident(qid), ": ", v.ident(label))
                    for qid, label in v.answer_of.get(hid, [])], "; ") or spans("ответ не назначен"),
            spans(strong(HYP_STATE_RU[h["state"]]), " (", v.ident(h["state"]), ")"), why])
    blocks.append(Table([spans("Объяснение"), spans("Название"), spans("Описание"), spans("Ответ на вопрос"),
                         spans("Состояние"), spans("Чем исключено")], rows))

    variables = list(dict.fromkeys(imp["variable"] for hid in order for imp in v.recs[hid]["implications"]))
    blocks.append(Para(spans(strong("Следствия объяснений:"), " допустимые исходы по каждой переменной; исход вне множества "
                             "исключает объяснение. Без объявленного следствия допустим любой исход.")))
    blocks.append(Table(
        [spans("Объяснение")] + [v.ident(x) for x in variables],
        [[v.ident(hid)] + [next((v.codes(imp["predicted"]) for imp in v.recs[hid]["implications"]
                                 if imp["variable"] == var), spans("любой исход")) for var in variables]
         for hid in order]))
    blocks.append(Para(spans(strong("Объявленные семейства моделей"))))
    blocks.append(Bullets([Node(spans(v.ident(f["id"]), " — ", v.text(f["name"], None, "declared_families.name"), ": ",
                                      v.text(f["description"], None, "declared_families.description")))
                           for f in v.case["declared_families"]]))
    return blocks


def sec_measurements(v: View) -> list:
    blocks: list = [section(v, 3, "Измерение: выбор, причина, отвергнутые альтернативы")]
    msrs = v.of("measurement")
    position = {m["id"]: next((j["seq"] for j in v.entries("measurement_selected", m["id"])), len(v.journal) + 1)
                for m in msrs}
    chosen = sorted((m for m in msrs if m["selection_basis"] is not None), key=lambda m: (position[m["id"]], m["id"]))
    if not chosen:
        blocks.append(Para(spans("В пакете нет выбранных измерений.")))
    for m in chosen:
        mid, sb = m["id"], m["selection_basis"]
        blocks.append(Heading(3, spans("Измерение ", v.ident(mid), ": ", v.text(m["description"], m, "description"))))
        facts = [
            kv("Переменная", v.ident(m["variable"], m, "variable"), "; допустимые исходы: ",
               v.codes(m["resolution"]["outcomes"], "не перечислены")),
            kv("Доступность", AVAIL_RU[m["availability"]], " (", v.ident(m["availability"]), "); состояние: ",
               MSR_STATUS_RU[m["status"]], " (", v.ident(m["status"]), ")"),
            kv("Правило выбора", v.ident(sb["rule"], m, "selection_basis.rule")),
            kv("Причина выбора", v.text(sb["reason"], m, "selection_basis.reason")),
        ]
        alts = []
        for aid in sb["alternatives"]:
            alt = v.typed(aid, "measurement")
            alts.append(Node(spans(v.ident(aid), " — записи нет в пакете") if alt is None else
                             spans(v.ident(aid), " (доступность: ", AVAIL_RU[alt["availability"]], ", ",
                                   v.ident(alt["availability"]), "; состояние: ", MSR_STATUS_RU[alt["status"]], ", ",
                                   v.ident(alt["status"]), ") — ", v.text(alt["description"], alt, "description"))))
        facts.append(Node(spans(strong("Отвергнутые альтернативы:"), None if alts else " в записи не названы"), alts))
        for action, label in (("measurement_selected", "Выбор в журнале"), ("measurement_executed", "Выполнение в журнале")):
            for j in v.entries(action, mid)[:1]:
                facts.append(kv(label, v.ident(j["id"]), ", ", v.date(j["at"])))
        blocks.append(Bullets(facts))
        if m["status"] == "executed":
            out = m["outcome"]
            if out is not None:
                labels = out["labels"]
                blocks.append(Para(spans(
                    strong("Исход измерения:"), " ", v.codes(labels),
                    ". Исход неоднозначен: интервал шума допускает несколько исходов." if len(labels) > 1 else ".",
                    " Пороги объявлены в записи измерения до получения данных и переданы расчёту исхода как параметры.")))
                blocks.append(Bullets([calc_node(v, out["calculation_id"])], collapsible=True))
            else:
                blocks.append(Para(spans(strong("Результаты измерения:"), " исход в записи не задан.")))
                blocks.append(Bullets([obs_node(v, oid) for oid in m["result_observation_ids"]], collapsible=True))
        if m["discriminates"]:
            blocks.append(Table(
                [spans("Пара объяснений"), spans("Разделимость измерением")],
                [[v.codes(d["pair"]), spans(SEPARABLE_RU[d["separable"]], " (", v.ident(d["separable"]), ")")]
                 for d in m["discriminates"]]))
    others = [m for m in msrs if m["selection_basis"] is None]
    if others:
        blocks.append(Heading(3, spans("Остальные объявленные измерения")))
        blocks.append(Table(
            [spans("Измерение"), spans("Описание"), spans("Переменная"), spans("Доступность"), spans("Состояние"),
             spans("Пометка записи")],
            [[v.ident(m["id"]), v.text(m["description"], m, "description"), v.ident(m["variable"], m, "variable"),
              spans(AVAIL_RU[m["availability"]], " (", v.ident(m["availability"]), ")"),
              spans(MSR_STATUS_RU[m["status"]], " (", v.ident(m["status"]), ")"),
              v.text(m["legal_note"], m, "legal_note") if m["legal_note"] else spans("—")] for m in others]))
    blocks.append(Para(spans(
        "Стоимость измерений и бюджет исследования записаны в полях ", Code("cost"), " записей измерений и ",
        Code("budget"), " записи case. Это не расчёты и не наблюдения, поэтому в отчёт эти числа не подставляются. "
        "Превышение бюджета проверяет валидатор контрактов (правило ", Label("R4"), ", код ", Code("E_BUDGET"), ")."),
        "note"))
    return blocks


def chain(v: View, subject: dict) -> list[dict]:
    """Вердикты по предмету: от первого к действующему."""
    mine = [x for x in v.of("verdict") if x["subject"] == subject]
    place = {x["id"]: next((j["seq"] for j in v.journal if x["id"] in j["refs"]
                            and j["action"] in ("verdict_issued", "verdict_revised")), len(v.journal) + 1) for x in mine}
    return sorted(mine, key=lambda x: (place[x["id"]], x["id"]))


def verdict_card(v: View, vd: dict, title: list) -> Card:
    old = vd["id"] in v.superseded_by
    cls = STATUS_KIND[vd["status"]] + (" superseded" if old else "")
    head = Heading(3, spans(title, " ", v.ident(vd["id"]), " — ", STATUS_RU[vd["status"]],
                            "; пересмотрен, не действует" if old else None), badge=v.badge)
    brief = None if old else next_step_brief(v, vd)
    return Card(cls, [head, *verdict_blocks(v, vd), *([brief] if brief else [])])


def sec_question_verdict(v: View) -> list:
    blocks: list = [section(v, 4, "Результат по вопросу: вердикт, отказ или тревога")]
    for q in v.case["questions"]:
        verdicts = chain(v, {"type": "question", "id": q["id"]})
        if not verdicts:
            blocks.append(Para(spans("По вопросу ", v.ident(q["id"]), " вердикт не выдан.")))
            continue
        if len(verdicts) > 1:
            steps = []
            for vd in verdicts:
                fresh = [j for j in v.entries("verdict_revised", vd["id"])]
                steps.append(Node(spans(v.ident(vd["id"]), " — ", STATUS_RU[vd["status"]], ", выдан ", v.date(vd["issued_at"]),
                                        spans("; запись журнала ", v.ident(fresh[0]["id"]), ": ",
                                              v.text(fresh[0]["reason"], vd, "journal.reason")) if fresh else None)))
            blocks.append(Para(spans(strong("Пересмотр вердикта."), " По вопросу ", v.ident(q["id"]),
                                     " вердикт пересматривался; действует последний.")))
            blocks.append(Bullets(steps))
        current = [x for x in verdicts if x["id"] not in v.superseded_by]
        for vd in current + [x for x in reversed(verdicts) if x["id"] in v.superseded_by]:
            blocks.append(verdict_card(v, vd, spans("Вердикт по вопросу")))
    return blocks


def sec_next(v: View) -> list:
    blocks: list = [section(v, 5, "Что нужно для продолжения")]
    for q in v.case["questions"]:
        live = [x for x in v.live if x["subject"] == {"type": "question", "id": q["id"]}]
        if not live:
            waiting = [m for m in v.of("measurement") if m["status"] == "selected"]
            nodes = [measurement_need(v, m["id"], True) for m in waiting] or [
                kv("Следующий шаг", "выбрать следующее измерение по правилу выбора; вердикт по вопросу не выдан")]
            blocks += [Para(spans(strong("Вопрос"), " ", v.ident(q["id"]), ": исследование продолжается.")), Bullets(nodes)]
            continue
        vd = live[0]
        blocks.append(Para(spans(strong("Вопрос"), " ", v.ident(q["id"]), ", вердикт ", v.ident(vd["id"]), ": ",
                                 STATUS_RU[vd["status"]], ".")))
        blocks.append(Bullets(next_step(v, vd)))  # не сворачивается: измерение, объём и санкция видны сразу
    pending = [x for x in v.live if x["subject"]["type"] == "claim" and x["status"] not in DETERMINATE + ("refuted",)]
    for vd in pending:
        blocks.append(Para(spans(strong("Утверждение"), " ", v.ident(vd["subject"]["id"]), ", вердикт ", v.ident(vd["id"]),
                                 ": ", STATUS_RU[vd["status"]], ".")))
        blocks.append(Bullets(next_step(v, vd)))
    return blocks


def sec_claims(v: View) -> list:
    blocks: list = [section(v, 6, "Вердикты по утверждениям: PROOF ENGINE и BLINDSPOT")]
    claims = v.of("claim")
    judged, seen = [], set()
    for j in v.journal:
        if j["action"] in ("verdict_issued", "verdict_revised"):
            for rid in j["refs"]:
                vd = v.typed(rid, "verdict")
                if vd is not None and vd["subject"]["type"] == "claim" and vd["subject"]["id"] not in seen:
                    seen.add(vd["subject"]["id"])
                    judged.append(vd["subject"]["id"])
    if not judged:
        blocks.append(Para(spans("В пакете нет вердиктов по утверждениям.")))
    for cid in judged:
        claim = v.typed(cid, "claim")
        verdicts = chain(v, {"type": "claim", "id": cid})
        live = next((x for x in verdicts if x["id"] not in v.superseded_by), verdicts[-1])
        verdicts = [x for x in verdicts if x is not live] + [live]
        engine = ENGINE_RU[live["computed_by"]["engine"]]
        card: list = [Heading(3, spans(engine, ": вердикт ", v.ident(live["id"]), " по утверждению ", v.ident(cid), " — ",
                                       STATUS_RU[live["status"]]), badge=v.badge)]
        if claim is not None:
            author = claim["stated_by"]
            facts = [
                kv("Утверждение", v.text(claim["text"], claim, "text", also=[live])),
                kv("Автор", AUTHOR_RU[author["kind"]], " «", v.text(author["name"], claim, "stated_by.name"), "»; заявлено ",
                   v.date(claim["stated_at"])),
                kv("Вид", CLAIM_TYPE_RU[claim["claim_type"]], " (", v.ident(claim["claim_type"]), "); статус знания: ",
                   EPISTEMIC_RU[claim["epistemic_status"]], " (", v.ident(claim["epistemic_status"]), ")"),
            ]
            f = claim["formal"]
            if f is not None:
                facts.append(Node(spans(strong("Формальная запись:")), [
                    kv("Метрика", v.ident(f["metric"], claim, "formal.metric"), "; совокупность: ",
                       v.text(f["population"], claim, "formal.population", also=[live]), "; единица: ",
                       v.text(f["unit"], claim, "formal.unit", also=[live])),
                    kv("Условие", OPERATOR_RU[f["operator"]], " (", v.ident(f["operator"]), ")"),
                    kv("Заявленное значение", formal_value(v, claim, live, "value") if f["operator"] != "in" else
                       formal_value(v, claim, live, "interval")),
                    kv("Допуск", formal_value(v, claim, live, "tolerance")),
                ]))
            card.append(Bullets(facts))
            if claim["calculation_id"] and claim["calculation_id"] not in live["calculation_ids"]:
                card.append(Para(spans(strong("Расчёт утверждения"))))
                card.append(calc_table(v, [claim["calculation_id"]]))
        else:
            card.append(Para(spans("Записи утверждения ", v.ident(cid), " нет в пакете.")))
        card += verdict_blocks(v, live)
        brief = next_step_brief(v, live)
        if brief is not None:
            card.append(brief)
        blocks.append(Card(STATUS_KIND[live["status"]], card))
        for old in reversed(verdicts[:-1]):
            blocks.append(verdict_card(v, old, spans("Прежний вердикт по утверждению")))
    rest = [c for c in claims if c["id"] not in seen]
    if rest:
        blocks.append(Heading(3, spans("Утверждения без вердикта")))
        nodes = []
        for c in rest:
            author = c["stated_by"]
            children = [kv("Автор", AUTHOR_RU[author["kind"]], " «", v.text(author["name"], c, "stated_by.name"),
                           "»; заявлено ", v.date(c["stated_at"]), "; статус знания: ", EPISTEMIC_RU[c["epistemic_status"]],
                           " (", v.ident(c["epistemic_status"]), ")")]
            if c["hypothesis_ids"]:
                children.append(kv("Относится к объяснениям", v.codes(c["hypothesis_ids"])))
            if c["evidence_ids"]:
                children.append(kv("Доказательства", v.codes(c["evidence_ids"])))
            if c["calculation_id"]:
                children.append(calc_node(v, c["calculation_id"], "расчёт утверждения"))
            nodes.append(Node(spans(v.ident(c["id"]), " — ", v.text(c["text"], c, "text")), children))
        blocks.append(Bullets(nodes, collapsible=True))
    return blocks


def sec_index(v: View) -> list:
    blocks: list = [section(v, 7, "Мониторинг цен и индекс (", Label("AI-14"), ")")]
    indexes = [c for c in v.of("calculation") if c["function"]["name"] in INDEX_FUNCTIONS]
    if indexes:
        blocks.append(Para(spans("Значение индекса раскрывается до расчёта и исходных наблюдений: функция и параметры, "
                                 "затем пары цен, затем источник и время доступности каждого наблюдения.")))
    else:
        blocks.append(Para(spans("В пакете нет расчёта индекса цен (функция ", Code("jevons_index"), " реестра).")))
    for c in indexes:
        blocks.append(Para(spans(strong("Индекс цен"), " ", v.ident(c["id"]), ": ", v.value(c["id"]))))
        blocks.append(Bullets([calc_node(v, c["id"], detail=True)], collapsible=True))
    unit = v.case["market_object"]["unit"]
    in_index = {rid for c in indexes for rid in v.closure([c["id"]])}
    prices = [o for o in v.of("observation") if o["unit"] == unit and is_number(o["value"])]
    prices.sort(key=lambda o: (o["variable"], o["entity"]["region"], o["observed_period"]["start"], o["id"]))
    if prices:
        blocks.append(Para(spans(strong("Мониторинг цен:"), " наблюдения в единице объекта рынка (",
                                 v.text(unit, None, "market_object.unit"), ").")))
        blocks.append(Table(
            [spans("Наблюдение"), spans("Переменная"), spans("Регион"), spans("Период"), spans("Значение"),
             spans("Доступно с"), spans("Входит в индекс")],
            [[v.ident(o["id"]), v.ident(o["variable"], o, "variable"), v.ident(o["entity"]["region"], o, "entity.region"),
              spans(v.date(o["observed_period"]["start"]), " — ", v.date(o["observed_period"]["end"])), v.value(o["id"]),
              v.date(o["available_at"]), spans(yes_no(o["id"] in in_index))] for o in prices]))
    else:
        blocks.append(Para(spans("Наблюдений в единице объекта рынка в пакете нет.")))
    price_ids = {o["id"] for o in prices}
    changes = [c for c in v.of("calculation") if c["function"]["name"] in ("pct_change", "difference", "ratio", "mean")
               and c["inputs"] and set(c["inputs"]) <= price_ids]
    if changes:
        blocks.append(Para(spans(strong("Изменения цен по расчётам реестра"))))
        blocks.append(calc_table(v, [c["id"] for c in changes]))
    return blocks


def sec_journal(v: View) -> list:
    blocks: list = [section(v, 8, "Журнал исследования")]
    rows = []
    for j in v.journal:
        owners = [v.recs[r] for r in j["refs"] if r in v.recs]
        reason = rich(j["reason"], v.candidates(owners), v.ids, v.dates, j["id"], "reason")
        rows.append([v.ident(j["id"]), v.date(j["at"]), spans(ACTION_RU[j["action"]], " (", v.ident(j["action"]), ")"),
                     v.codes(j["refs"]), reason, v.ident(j["stop_condition"]) if j["stop_condition"] else spans("—")])
    blocks.append(Table([spans("Запись"), spans("Время"), spans("Действие"), spans("Ссылки"), spans("Причина"),
                         spans("Условие остановки")], rows))
    blocks.append(Para(spans(
        "Журнал пишет только сборщик пакета; записи связаны цепочкой хешей. Пакет прошёл валидатор контрактов перед "
        "построением отчёта: нумерация, порядок времени и цепочка хешей им проверены. Цепочка обнаруживает правку "
        "записи, но не защищает от полной пересборки журнала его автором."), "note"))
    return blocks


def sec_registry(v: View) -> list:
    blocks: list = [section(v, 9, "Реестр расчётов и наблюдений пакета")]
    obs = sorted(v.of("observation"), key=lambda o: o["id"])
    calcs = sorted(v.of("calculation"), key=lambda c: c["id"])
    blocks.append(Para(spans("Каждое число отчёта ссылается на строку одной из двух таблиц.")))
    if obs:
        blocks.append(Table(
            [spans("Наблюдение"), spans("Переменная"), spans("Регион"), spans("Период"), spans("Значение"),
             spans("Доступно с"), spans("Получено"), spans("Источник"), spans("Синтетика")],
            [[v.ident(o["id"]), v.ident(o["variable"], o, "variable"), v.ident(o["entity"]["region"], o, "entity.region"),
              spans(v.date(o["observed_period"]["start"]), " — ", v.date(o["observed_period"]["end"])), v.value(o["id"]),
              spans(v.date(o["available_at"]), " (", v.ident(o["availability_basis"]), ")"), v.date(o["retrieved_at"]),
              v.ident(o["source"]["name"], o, "source.name"), spans(yes_no(o["synthetic"]))] for o in obs],
            anchors=[o["id"] for o in obs]))
    if calcs:
        blocks.append(calc_table(v, [c["id"] for c in calcs], anchors=True))
    return blocks


def build_document(bundle: dict) -> list:
    v = View(bundle)
    return [*front(v), *sec_question(v), *sec_hypotheses(v), *sec_measurements(v), *sec_question_verdict(v),
            *sec_next(v), *sec_claims(v), *sec_index(v), *sec_journal(v), *sec_registry(v)]


# ---------- сборка файлов ----------

def build_trace(blocks: list, markdown: str, bundle: dict) -> dict:
    """trace.json: для каждого числа отчёта — запись-источник, поле и точное значение."""
    lines = [ln for ln, line in enumerate(markdown.splitlines(), 1) for _ in TAGGED_RE.finditer(line)]
    items = list(walk(blocks))
    nums = [s for s in items if isinstance(s, Num)]
    if len(lines) != len(nums):
        raise ReportError([f"в report.md найдено чисел с источником: {len(lines)}, в модели документа: {len(nums)}"])
    masked: dict[tuple, int] = {}
    for s in items:
        if isinstance(s, Masked):
            key = (s.owner, s.field, s.token, s.kind)
            masked[key] = masked.get(key, 0) + 1
    journal = bundle["journal"]
    return {
        "report": "report.md",
        "report_version": REPORT_VERSION,
        "report_sha256": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        "case": bundle["case"]["id"],
        "journal_head": journal[-1]["entry_hash"] if journal else None,
        "numbers": [{"index": i, "line": ln, "shown": n.shown, "approx": n.approx,
                     "sources": [{"tag": s.tag, "id": s.id, "field": s.field, "value": s.value} for s in n.sources]}
                    for i, (ln, n) in enumerate(zip(lines, nums), 1)],
        "hidden_text_numbers": [{"record": o, "field": f, "token": t, "kind": k, "occurrences": c}
                                for (o, f, t, k), c in sorted(masked.items())],
        "counts": {"numbers": len(nums), "numbers_without_source": 0,
                   "hidden_text_numbers": sum(masked.values())},
    }


def build_report(bundle: dict) -> dict:
    """Возвращает тексты файлов отчёта. Бросает ReportError, если пакет или отчёт не проходят проверку."""
    if not isinstance(bundle, dict) or "stream" in bundle or "journal" not in bundle:
        raise ReportError(["это не пакет: отчёт строится только из пакета с журналом, собранного mc_report.assemble"])
    try:
        issues = validate(bundle)
    except Exception as exc:
        raise ReportError([f"валидатор не смог разобрать пакет ({type(exc).__name__}: {exc})"]) from exc
    if issues:
        raise ReportError(["пакет не проходит валидатор контрактов:", *map(str, issues)])
    try:
        blocks = build_document(bundle)
        markdown = render_markdown(blocks)
        page = render_html(blocks, TITLE)
    except (ValueError, KeyError, TypeError) as exc:  # например, цифра в шаблонном тексте: отчёт не выпускается
        raise ReportError([f"отчёт не построен ({type(exc).__name__}: {exc})"]) from exc
    trace = build_trace(blocks, markdown, bundle)
    result = check(markdown, bundle, trace, page)
    if not result["ok"]:
        raise ReportError(["отчёт не прошёл проверку прослеживаемости:",
                           *(f"{p['kind']} {p['where']}: {p['detail']}" for p in result["problems"])])
    return {"report.md": markdown, "report.html": page,
            "trace.json": json.dumps(trace, ensure_ascii=False, indent=2) + "\n"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_report.report",
                                 description="Строит отчёт об исследовательском цикле из пакета.")
    ap.add_argument("bundle", metavar="bundle.json")
    ap.add_argument("-o", "--output", required=True, metavar="каталог")
    a = ap.parse_args(argv)
    try:
        bundle = json.loads(Path(a.bundle).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"пакет не читается: {type(exc).__name__}", file=sys.stderr)
        return 1
    try:
        files = build_report(bundle)
    except ReportError as exc:
        for line in exc.problems:
            print(line, file=sys.stderr)
        print("ОТЧЁТ НЕ ЗАПИСАН", file=sys.stderr)
        return 1
    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out / name).write_bytes(text.encode("utf-8"))
    trace = json.loads(files["trace.json"])
    print(f"OK {out.as_posix()}: чисел в отчёте {trace['counts']['numbers']}, "
          f"скрыто чисел из текстов записей {trace['counts']['hidden_text_numbers']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
