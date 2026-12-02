"""Независимая проверка пакета (bundle) и передачи потока (handoff).

Реализация написана по mc_contracts/README.md, CALC.md и contracts.schema.json.
Каждая находка — (код, путь, сообщение); коды совпадают с таблицей README.
Решения по неоднозначным местам спецификации отмечены комментарием «ПРОЧТЕНИЕ» и
перечислены в evidence/w7/questions.md.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from fractions import Fraction
from pathlib import Path

from . import calc as C
from .canon import ZERO_HASH, content_hash, entry_hash
from .rules030 import Rules030Mixin

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "mc_contracts" / "contracts.schema.json"

TS_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")

PRECONDITIONS_HYPERGEOM = ["frame_committed_before_seed", "sample_matches_committed_draw", "fixed_n_no_interim_looks",
                           "reference_procedure_error_free"]
PRECONDITIONS_CS = ["frame_committed_before_seed", "sample_matches_committed_draw", "boundary_fixed_before_data",
                    "reference_procedure_error_free"]

ACTION_PREFIX = {
    "question_opened": ("q_",), "observation_added": ("obs_",), "claim_stated": ("clm_",),
    "hypothesis_added": ("hyp_",), "measurement_selected": ("msr_",), "measurement_executed": ("msr_",),
    "verdict_issued": ("vrd_",), "verdict_revised": ("vrd_",), "hypothesis_eliminated": ("hyp_",),
    "stopped": ("q_",),
}

# Правила, которые эта реализация НЕ проверяет (выводится в JSON и в first_delivery.json).
NOT_IMPLEMENTED = [
    "Подлинность источника, честность выборки аудита, верность экономических следствий (README: «Чего валидатор не проверяет»).",
    "Совпадение raw_ref.sha256 с сырыми файлами: сырых файлов в чистой комнате нет.",
    "Соответствие осей вердикта (data_quality, coverage_match и т. п.) фактическому содержимому данных: проверяется только запрет fail/not_assessed для определённых статусов и Q4 для refuted.",
    "Вывод статуса для метода confidence_sequence: функции реестра для него нет; проверяются только предпосылки.",
    "Соответствие формального утверждения о детекторе (fnr) значению calc_m_upper напрямую: проверяется через S1 (p-значения) и через tau = formal.value.",
    "Время записи журнала относительно issued_at/stated_at/retrieved_at соответствующей записи.",
    "Корректность supersedes/revision у наблюдений сверх ссылочной целостности.",
    "Что измерение из what_would_suffice не нарушает предпосылок гарантии (например, расширение просмотренной выборки): в README нет; отмечается в semantic_check_real.json как замечание.",
]


class Finding(tuple):
    __slots__ = ()

    def __new__(cls, code, path, message):
        return super().__new__(cls, (code, path, message))

    code = property(lambda s: s[0])
    path = property(lambda s: s[1])
    message = property(lambda s: s[2])

    def line(self):
        return f"{self.code} {self.path}: {self.message}"


def parse_ts(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def parse_date(s):
    return dt.datetime.strptime(s, "%Y-%m-%d")


def _load_schema():
    with open(SCHEMA_PATH, encoding="utf-8") as fh:
        return json.load(fh)


_SCHEMA = None


def schema():
    global _SCHEMA
    if _SCHEMA is None:
        _SCHEMA = _load_schema()
    return _SCHEMA


INF_TIME = dt.datetime.max


class Checker(Rules030Mixin):
    def __init__(self, doc):
        self.doc = doc
        self.findings: list[Finding] = []
        self.notes: list[str] = []  # что не удалось проверить (например, вход не включён в передачу)
        self.is_handoff = isinstance(doc, dict) and "stream" in doc and "journal" not in doc
        # Версия правил: 0.3.0 — редакция README 0.3.0; 0.2.0 — прежние правила (фикстуры и передачи 0.2.x)
        self.version = doc.get("schema_version") if isinstance(doc, dict) else None
        self.v030 = self.version == "0.3.0"
        self.INF = INF_TIME

    # ------------------------------------------------------------------ util
    def add(self, code, path, msg):
        f = Finding(code, path, msg)
        if f not in self.findings:
            self.findings.append(f)

    def missing_ref(self, path, ref, kind=None):
        """Ссылка на отсутствующую запись — E_REF и в пакете, и в передаче потока (README исключений не делает)."""
        self.add("E_REF", path, f"ссылка на отсутствующую запись {ref}" + (f" (ожидался тип {kind})" if kind else ""))

    # ------------------------------------------------------------------ run
    def run(self):
        if not self.check_schema():
            return self
        self.index()
        self.check_dates()
        if any(f.code == "E_SCHEMA" for f in self.findings):
            return self  # дальнейшие правила опираются на корректную форму записей
        self.check_dup_ids()
        self.check_hashes()
        self.check_refs()
        self.check_avail()
        self.recompute_all()
        self.check_calcs()
        self.check_pit_calcs_claims()
        self.check_claims()
        self.check_measurements()
        if self.v030:
            self.check_hypotheses030()
        else:
            self.check_hypotheses()
        self.check_budget()
        self.check_verdicts()
        if not self.is_handoff:
            self.check_journal()
            self.check_unjournaled()
            self.check_stops()
        else:
            self.check_handoff_stop()
        return self

    # ---------------------------------------------------------------- schema
    def check_schema(self) -> bool:
        import jsonschema

        sch = schema()
        doc = self.doc
        if isinstance(doc, dict) and doc.get("schema_version") == "0.2.0":
            # документы 0.2.x: схема 0.3.0 — надмножество (новые поля необязательны); версия 0.2.0 допускается,
            # новых полей 0.3.0 в документе 0.2.0 быть не должно
            import copy as _copy
            sch = _copy.deepcopy(sch)
            sch["properties"]["schema_version"] = {"const": "0.2.0"}
            sch["$defs"]["handoff"]["properties"]["schema_version"] = {"const": "0.2.0"}
            for r in doc.get("records", []) if isinstance(doc.get("records"), list) else []:
                if isinstance(r, dict) and (r.get("joint_implications") is not None or "indicator" in r
                                            or ((r.get("formal") or {}).get("scope") is not None if isinstance(r.get("formal"), dict) else False)):
                    self.add("E_SCHEMA", r.get("id", "?"), "поле версии 0.3.0 в документе 0.2.0")
        defs = sch["$defs"]
        ok = True
        if not isinstance(doc, dict):
            self.add("E_SCHEMA", "$", "документ не является объектом")
            return False
        if self.is_handoff:
            top = {"$schema": sch["$schema"], "$defs": defs, "$ref": "#/$defs/handoff"}
        else:
            top = {k: v for k, v in sch.items()}
        v = jsonschema.Draft202012Validator(top)
        for e in sorted(v.iter_errors(doc), key=lambda e: list(map(str, e.absolute_path))):
            p = "/".join(str(x) for x in e.absolute_path) or "$"
            if len(e.absolute_path) >= 2 and e.absolute_path[0] == "records":
                continue  # записи проверяются ниже по своему типу
            self.add("E_SCHEMA", p, e.message)
            ok = False
        for i, r in enumerate(doc.get("records", []) if isinstance(doc.get("records"), list) else []):
            if not isinstance(r, dict) or r.get("type") not in defs:
                self.add("E_SCHEMA", f"records[{i}]", "неизвестный тип записи")
                ok = False
                continue
            rv = jsonschema.Draft202012Validator({"$schema": sch["$schema"], "$defs": defs, "$ref": f"#/$defs/{r['type']}"})
            for e in rv.iter_errors(r):
                sub = "/".join(str(x) for x in e.absolute_path)
                self.add("E_SCHEMA", f"records[{i}]({r.get('id')})" + (f"/{sub}" if sub else ""), e.message)
                ok = False
        return ok

    def check_dates(self):
        """«Несуществующая дата» и period.start <= period.end — E_SCHEMA."""
        def walk(o, path):
            if isinstance(o, dict):
                if set(o.keys()) >= {"start", "end"} and all(isinstance(o[k], str) and DATE_RE.match(o[k]) for k in ("start", "end")):
                    try:
                        if parse_date(o["start"]) > parse_date(o["end"]):
                            self.add("E_SCHEMA", path, "начало периода позже конца")
                    except ValueError:
                        pass
                for k, v in o.items():
                    walk(v, f"{path}/{k}")
            elif isinstance(o, list):
                for i, v in enumerate(o):
                    walk(v, f"{path}[{i}]")
            elif isinstance(o, str):
                try:
                    if TS_RE.match(o):
                        parse_ts(o)
                    elif DATE_RE.match(o):
                        parse_date(o)
                except ValueError:
                    self.add("E_SCHEMA", path, f"несуществующая дата {o}")
        walk(self.doc, "$")

    # ----------------------------------------------------------------- index
    def index(self):
        d = self.doc
        self.records = d.get("records", [])
        self.by_id = {}
        for r in self.records:
            self.by_id.setdefault(r["id"], r)
        self.case = d.get("case")
        self.journal = d.get("journal", []) if not self.is_handoff else []
        self.questions = {q["id"]: q for q in (self.case["questions"] if self.case else [])}
        T = lambda t: [r for r in self.records if r["type"] == t]
        self.obs = {r["id"]: r for r in T("observation")}
        self.calcs = {r["id"]: r for r in T("calculation")}
        self.evs = {r["id"]: r for r in T("evidence")}
        self.claims = {r["id"]: r for r in T("claim")}
        self.hyps = {r["id"]: r for r in T("hypothesis")}
        self.msrs = {r["id"]: r for r in T("measurement")}
        self.verdicts = {r["id"]: r for r in T("verdict")}
        superseded = {v["supersedes"] for v in self.verdicts.values() if v["supersedes"]}
        self.live_verdicts = [v for v in self.verdicts.values() if v["id"] not in superseded]

    def check_dup_ids(self):
        seen = {}
        for i, r in enumerate(self.records):
            if r["id"] in seen:
                self.add("E_DUP_ID", f"records[{i}]", f"повтор идентификатора {r['id']} (впервые records[{seen[r['id']]}])")
            else:
                seen[r["id"]] = i
        if self.case:
            for kind, items in (("question", self.case["questions"]), ("family", self.case["declared_families"])):
                s = set()
                for it in items:
                    if it["id"] in s:
                        self.add("E_DUP_ID", f"case/{kind}", f"повтор идентификатора {it['id']}")
                    s.add(it["id"])
            for q in self.case["questions"]:
                labs = [a["label"] for a in q["answers"]]
                for lab in set(labs):
                    if labs.count(lab) > 1:
                        self.add("E_DUP_ID", f"case/{q['id']}/answers", f"повтор метки ответа {lab}")
        s = {}
        for i, e in enumerate(self.journal):
            if e["id"] in s:
                self.add("E_DUP_ID", f"journal[{i}]", f"повтор идентификатора {e['id']}")
            s[e["id"]] = i

    def check_hashes(self):
        for i, r in enumerate(self.records):
            if content_hash(r) != r["content_hash"]:
                self.add("E_HASH", f"records[{i}]({r['id']})", "content_hash не соответствует содержимому")

    # ------------------------------------------------------------------ refs
    def _ref(self, path, ref, types):
        r = self.by_id.get(ref)
        if r is None:
            self.missing_ref(path, ref, "/".join(types))
            return None
        if r["type"] not in types:
            self.add("E_REF", path, f"{ref} — запись типа {r['type']}, ожидался {'/'.join(types)}")
            return None
        return r

    def check_refs(self):
        fams = {f["id"] for f in self.case["declared_families"]} if self.case else None
        for r in self.records:
            rid, t = r["id"], r["type"]
            if t == "observation" and r["supersedes"]:
                self._ref(f"{rid}/supersedes", r["supersedes"], ["observation"])
            elif t == "calculation":
                for j, x in enumerate(r["inputs"]):
                    self._ref(f"{rid}/inputs[{j}]", x, ["observation", "calculation"])
            elif t == "evidence":
                for j, x in enumerate(r["items"]):
                    self._ref(f"{rid}/items[{j}]", x, ["observation", "calculation"])
            elif t == "claim":
                if r["calculation_id"]:
                    self._ref(f"{rid}/calculation_id", r["calculation_id"], ["calculation"])
                for j, x in enumerate(r["evidence_ids"]):
                    self._ref(f"{rid}/evidence_ids[{j}]", x, ["evidence"])
                for j, x in enumerate(r["hypothesis_ids"]):
                    self._ref(f"{rid}/hypothesis_ids[{j}]", x, ["hypothesis"])
            elif t == "hypothesis":
                if fams is not None:
                    for x in r["model_family_ids"]:
                        if x not in fams:
                            self.add("E_REF", f"{rid}/model_family_ids", f"семейство {x} не объявлено в case")
                if r["eliminated_by"]:
                    for j, x in enumerate(r["eliminated_by"]["observation_ids"]):
                        self._ref(f"{rid}/eliminated_by/observation_ids[{j}]", x, ["observation"])
            elif t == "measurement":
                for j, dsc in enumerate(r["discriminates"]):
                    for x in dsc["pair"]:
                        self._ref(f"{rid}/discriminates[{j}]", x, ["hypothesis"])
                    if dsc["pair"][0] == dsc["pair"][1]:
                        self.add("E_REF", f"{rid}/discriminates[{j}]", "пара из одной гипотезы")
                if r["selection_basis"]:
                    for x in r["selection_basis"]["alternatives"]:
                        self._ref(f"{rid}/selection_basis/alternatives", x, ["measurement"])
                for j, x in enumerate(r["result_observation_ids"]):
                    self._ref(f"{rid}/result_observation_ids[{j}]", x, ["observation"])
                if r["outcome"]:
                    self._ref(f"{rid}/outcome/calculation_id", r["outcome"]["calculation_id"], ["calculation"])
            elif t == "verdict":
                s = r["subject"]
                if s["type"] == "claim":
                    if not s["id"].startswith("clm_"):
                        self.add("E_REF", f"{rid}/subject", "предмет типа claim с идентификатором не утверждения")
                    else:
                        self._ref(f"{rid}/subject", s["id"], ["claim"])
                else:
                    if not s["id"].startswith("q_"):
                        self.add("E_REF", f"{rid}/subject", "предмет типа question с идентификатором не вопроса")
                    elif self.case is None:
                        self.missing_ref(f"{rid}/subject", s["id"], "question")
                    elif s["id"] not in self.questions:
                        self.add("E_REF", f"{rid}/subject", f"вопроса {s['id']} нет в case")
                for j, x in enumerate(r["calculation_ids"]):
                    self._ref(f"{rid}/calculation_ids[{j}]", x, ["calculation"])
                for j, x in enumerate(r["evidence_ids"]):
                    self._ref(f"{rid}/evidence_ids[{j}]", x, ["evidence"])
                for j, x in enumerate(r["measurements_that_would_identify"]):
                    self._ref(f"{rid}/measurements_that_would_identify[{j}]", x, ["measurement"])
                w = r["what_would_suffice"]
                if w:
                    for j, x in enumerate(w["measurement_ids"]):
                        self._ref(f"{rid}/what_would_suffice/measurement_ids[{j}]", x, ["measurement"])
                    if w["required_n_calculation_id"]:
                        self._ref(f"{rid}/what_would_suffice/required_n_calculation_id", w["required_n_calculation_id"], ["calculation"])
                if r["supersedes"]:
                    old = self._ref(f"{rid}/supersedes", r["supersedes"], ["verdict"])
                    if old and old["subject"] != r["subject"]:
                        self.add("E_REF", f"{rid}/supersedes", "пересматриваемый вердикт относится к другому предмету")
                    if r["supersedes"] == rid:
                        self.add("E_REF", f"{rid}/supersedes", "вердикт пересматривает сам себя")
        # гипотезы в ответах
        for q in self.questions.values():
            seen = {}
            for a in q["answers"]:
                for h in a["hypothesis_ids"]:
                    if h in seen:
                        self.add("E_REF", f"case/{q['id']}", f"гипотеза {h} в двух ответах: {seen[h]} и {a['label']}")
                    seen[h] = a["label"]
                    if h not in self.hyps and not self.is_handoff:
                        # README 0.2.1, Q8: в передаче гипотезы ответов может создавать получатель
                        self.missing_ref(f"case/{q['id']}/{a['label']}", h, "hypothesis")
        # циклы расчётов
        state = {}

        def visit(cid, stack):
            if state.get(cid) == 2:
                return
            if state.get(cid) == 1:
                self.add("E_REF", cid, "цикл расчётов: " + " -> ".join(stack + [cid]))
                return
            state[cid] = 1
            for x in self.calcs[cid]["inputs"]:
                if x in self.calcs:
                    visit(x, stack + [cid])
            state[cid] = 2

        for cid in self.calcs:
            visit(cid, [])
        self.has_cycle = any(f.code == "E_REF" and f.message.startswith("цикл") for f in self.findings)
        # ссылки журнала
        for i, e in enumerate(self.journal):
            for x in e["refs"]:
                p = f"journal[{i}]({e['id']})"
                if x.startswith("q_"):
                    if x not in self.questions:
                        self.add("E_REF", p, f"вопроса {x} нет в case")
                elif x not in self.by_id:
                    self.add("E_REF", p, f"ссылка на отсутствующую запись {x}")
                pref = ACTION_PREFIX.get(e["action"])
                if pref and not x.startswith(pref):
                    self.add("E_REF", p, f"действие {e['action']} ссылается на {x} — запись другого типа")

    # ----------------------------------------------------------------- avail
    def check_avail(self):
        for oid, o in self.obs.items():
            av = parse_ts(o["available_at"])
            end = parse_date(o["observed_period"]["end"])
            b = o["availability_basis"]
            # ПРОЧТЕНИЕ: «конец периода» = дата end, 00:00Z (так же, как в формуле declared_lag).
            if b == "published_at":
                if o["published_at"] is None:
                    self.add("E_AVAIL", oid, "basis=published_at при published_at = null")
                elif parse_ts(o["published_at"]) != av:
                    self.add("E_AVAIL", oid, "basis=published_at требует available_at == published_at")
            elif b == "retrieved_at":
                if parse_ts(o["retrieved_at"]) != av:
                    self.add("E_AVAIL", oid, "basis=retrieved_at требует available_at == retrieved_at")
            elif b == "declared_lag":
                if o["declared_lag_days"] is None:
                    self.add("E_AVAIL", oid, "basis=declared_lag при declared_lag_days = null")
                elif end + dt.timedelta(days=o["declared_lag_days"]) != av:
                    self.add("E_AVAIL", oid, "basis=declared_lag требует available_at == end + declared_lag_days")
            if av < end:
                self.add("E_AVAIL", oid, "available_at раньше конца наблюдаемого периода")
            # README 0.2.1, Q6: retrieved_at не раньше available_at и не раньше published_at
            ret = parse_ts(o["retrieved_at"])
            if ret < av:
                self.add("E_AVAIL", oid, "retrieved_at раньше available_at")
            if o["published_at"] is not None and ret < parse_ts(o["published_at"]):
                self.add("E_AVAIL", oid, "retrieved_at раньше published_at")

    # ------------------------------------------------------------ recompute
    def recompute_all(self):
        """Собственный пересчёт всех расчётов. self.value[id] — значение (наблюдения — как есть,
        расчёты — пересчитанное), self.calc_err[id] — причина невоспроизводимости."""
        self.value = {}
        self.calc_err = {}
        self.unknown_fn = set()
        for oid, o in self.obs.items():
            self.value[oid] = o["value"]
        for cid in self.calcs:
            self._eval(cid, set())

    def _eval(self, cid, active):
        if cid in self.value or cid in self.calc_err:
            return
        c = self.calcs[cid]
        if cid in active:
            self.calc_err[cid] = ("cycle", "цикл расчётов")
            return
        name, ver = c["function"]["name"], c["function"]["version"]
        if not C.in_registry(name, ver):
            self.unknown_fn.add(cid)
            self.calc_err[cid] = ("unknown", f"функции {name}@{ver} нет в реестре")
            return
        ins = []
        for x in c["inputs"]:
            if x in self.calcs:
                self._eval(x, active | {cid})
            if x in self.value:
                v = self.value[x]
                if v is None:
                    self.calc_err[cid] = ("input", f"вход {x} не числовой")
                    return
                ins.append(v)
            elif x in self.calc_err:
                self.calc_err[cid] = ("upstream", f"вход {x} не воспроизводится")
                return
            else:
                self.calc_err[cid] = ("missing", f"вход {x} отсутствует")
                return
        try:
            self.value[cid] = C.compute(name, ins, c["params"])
        except C.CalcError as e:
            self.calc_err[cid] = ("calc", str(e))
        except (ValueError, OverflowError, ZeroDivisionError, TypeError) as e:
            self.calc_err[cid] = ("calc", f"ошибка вычисления: {e}")

    def check_calcs(self):
        for cid, c in self.calcs.items():
            name = c["function"]["name"]
            if cid in self.unknown_fn:
                self.add("E_CALC_UNKNOWN_FN", cid, f"функции {name}@{c['function']['version']} нет в реестре")
                continue
            if cid in self.calc_err:
                kind, msg = self.calc_err[cid]
                if kind == "missing":
                    pass  # уже E_REF
                elif kind == "cycle":
                    pass  # уже E_REF
                elif kind == "upstream":
                    self.notes.append(f"{cid}: {msg}")
                else:
                    self.add("E_CALC_MISMATCH", cid, f"расчёт не воспроизводится: {msg}")
                continue
            v = self.value[cid]
            if not C.values_match(c["output"]["value"], v, name):
                self.add("E_CALC_MISMATCH", cid, f"заявлено {c['output']['value']}, пересчёт даёт {float(v)!r}")

    # ---------------------------------------------------------------- times
    def avail_time(self, rid):
        """Момент доступности данных записи: наблюдение — available_at, расчёт — as_of."""
        if rid in self.obs:
            return parse_ts(self.obs[rid]["available_at"])
        if rid in self.calcs:
            return parse_ts(self.calcs[rid]["as_of"])
        return None

    def check_pit_calcs_claims(self):
        for cid, c in self.calcs.items():
            t = parse_ts(c["as_of"])
            for x in c["inputs"]:
                a = self.avail_time(x)
                if a is not None and a > t:
                    self.add("E_PIT", cid, f"вход {x} доступен с {a:%Y-%m-%dT%H:%M:%SZ}, позже as_of расчёта {c['as_of']}")
        for clid, cl in self.claims.items():
            if cl["stated_by"]["kind"] != "system":
                continue
            t = parse_ts(cl["stated_at"])
            for x in self._claim_data(cl):
                a = self.avail_time(x)
                if a is not None and a > t:
                    self.add("E_PIT", clid, f"системное утверждение использует {x}, доступный позже stated_at")

    def _claim_data(self, cl):
        out = []
        if cl["calculation_id"]:
            out.append(cl["calculation_id"])
        for e in cl["evidence_ids"]:
            out += self.evs.get(e, {}).get("items", [])
        return out

    def observations_behind(self, ids):
        """Все наблюдения, достижимые от записей ids через входы расчётов и элементы доказательств."""
        seen, out, stack = set(), set(), list(ids)
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            if x in self.obs:
                out.add(x)
            elif x in self.calcs:
                stack += self.calcs[x]["inputs"]
            elif x in self.evs:
                stack += self.evs[x]["items"]
        return out

    # ---------------------------------------------------------------- claims
    def claim_holds(self, cl):
        """True/False — выполняется ли формальное утверждение на пересчитанном значении; None — нельзя оценить."""
        if not cl["formal"] or not cl["calculation_id"] or cl["claim_type"] == "detector_performance":
            return None
        v = self.value.get(cl["calculation_id"])
        if v is None:
            return None
        f = cl["formal"]
        v, tol = float(v), float(f["tolerance"])
        op = f["operator"]
        # ПРОЧТЕНИЕ: tolerance — абсолютный допуск в единицах утверждения.
        if op in ("eq", "le", "ge") and f["value"] is None:
            return None
        if op == "eq":
            return abs(v - f["value"]) <= tol + 1e-12 * max(1.0, abs(v))
        if op == "le":
            return v <= f["value"] + tol
        if op == "ge":
            return v >= f["value"] - tol
        if op == "in":
            if not f["interval"]:
                return None
            lo, hi = f["interval"]
            return lo - tol <= v <= hi + tol
        return None

    def check_claims(self):
        for clid, cl in self.claims.items():
            has_verdict = any(v["subject"] == {"type": "claim", "id": clid} for v in self.verdicts.values())
            if cl["quantitative"] and not cl["calculation_id"]:
                # README 0.2.1, Q9: утверждение со статусом unverified может не иметь расчёта, пока не проверено
                # (поддержать его нельзя — это E_EPISTEMIC в check_verdict).
                exempt = cl["epistemic_status"] == "unverified"
                if not exempt:
                    self.add("E_CALC_REQUIRED", clid, "количественное утверждение без ссылки на расчёт")
            if cl["formal"] and cl["formal"]["operator"] == "in" and not cl["formal"]["interval"]:
                self.add("E_SCHEMA", clid, "operator=in без interval")
            # README 0.2.4, Q19: неколичественное утверждение со статусом computed без расчёта — E_EPISTEMIC
            if not cl["quantitative"] and cl["epistemic_status"] == "computed" and not cl["calculation_id"]:
                self.add("E_EPISTEMIC", clid, "неколичественное утверждение со статусом computed без calculation_id")
            holds = self.claim_holds(cl)
            if holds is False and cl["stated_by"]["kind"] == "system":
                self.add("E_CALC_MISMATCH", clid, f"расчёт {cl['calculation_id']} = {float(self.value[cl['calculation_id']])!r} не соответствует утверждению")

    # ---------------------------------------------------------- measurements
    def predicted(self, h, m):
        """Множество допустимых исходов гипотезы h для измерения m; None — любые исходы."""
        sets = [set(i["predicted"]) for i in h["implications"] if i["variable"] == m["variable"]]
        if not sets:
            return None
        s = sets[0]
        for x in sets[1:]:
            s &= x
        return s

    def universe(self, m):
        return set(m["resolution"]["outcomes"])

    def pset(self, h, m):
        """Множество допустимых исходов для сравнения пар: без следствия — все объявленные исходы
        (если исходы не перечислены — условный символ «*», означающий «любые»)."""
        p = self.predicted(h, m)
        if p is None:
            return set(self.universe(m)) or {"*"}
        return p

    def outcome_labels(self, m):
        """Множество исходов L выполненного измерения: из пересчёта расчёта исхода, иначе из объявленного."""
        oc = m["outcome"]
        if not oc:
            return None
        cid = oc["calculation_id"]
        c = self.calcs.get(cid)
        if c is not None and c["function"]["name"] == "outcome_set_sign":
            v = self.value.get(cid)
            if isinstance(v, int):
                return C.mask_to_labels(v)
            dv = c["output"]["value"]
            if isinstance(dv, (int, float)) and float(dv).is_integer():
                return C.mask_to_labels(int(dv))
        return set(oc["labels"])

    def separability(self, h1, h2, m):
        p1, p2 = self.pset(h1, m), self.pset(h2, m)
        if p1 == p2:
            return "no"
        if not (p1 & p2):
            return "yes"
        return "outcome_dependent"

    def check_measurements(self):
        # порядок действий берётся по позиции в журнале, а не по полю seq (seq проверяется отдельно)
        sel_seq, exe_seq = {}, {}
        for pos, e in enumerate(self.journal):
            for x in e["refs"]:
                if e["action"] == "measurement_selected":
                    sel_seq.setdefault(x, pos)
                if e["action"] == "measurement_executed":
                    exe_seq.setdefault(x, pos)
        budget = self.case["budget"] if self.case else None
        for mid, m in self.msrs.items():
            st = m["status"]
            # README 0.2.1, Q2
            if (st == "unavailable") != (m["availability"] == "unavailable"):
                self.add("E_MSR_STATE", mid, f"status={st} и availability={m['availability']}: unavailable должно совпадать")
            # README 0.2.1, Q12
            if budget is not None and m["resolution"]["type"] == "sign" and m["cost"]["unit"] != budget["unit"]:
                self.add("E_BUDGET", mid, f"стоимость знакового измерения в «{m['cost']['unit']}», бюджет в «{budget['unit']}»")
            if st in ("selected", "executed") and not m["selection_basis"]:
                self.add("E_MSR_STATE", mid, "измерение выбрано без обоснования выбора (selection_basis)")
            if st == "executed":
                if not m["result_observation_ids"]:
                    self.add("E_MSR_STATE", mid, "измерение выполнено без наблюдений-результатов")
                if not m["outcome"]:
                    self.add("E_MSR_STATE", mid, "измерение выполнено без исхода (outcome)")
                if mid in exe_seq and (mid not in sel_seq or sel_seq[mid] > exe_seq[mid]):
                    self.add("E_MSR_STATE", mid, "измерение выполнено раньше, чем обоснован его выбор")
            else:
                if m["outcome"] or m["result_observation_ids"]:
                    self.add("E_MSR_STATE", mid, f"исход или результаты у измерения в статусе {st}")
            oc = m["outcome"]
            if oc:
                cid = oc["calculation_id"]
                c = self.calcs.get(cid)
                bad = [x for x in oc["labels"] if x not in self.universe(m)]
                if bad:
                    self.add("E_MSR_STATE", mid, f"исходы {bad} не объявлены в resolution.outcomes")
                if c is not None:
                    if c["function"]["name"] != "outcome_set_sign":
                        self.add("E_MSR_STATE", mid, f"исход рассчитан не функцией outcome_set_sign, а {c['function']['name']}")
                    else:
                        res = m["resolution"]
                        pd_, pe = c["params"].get("dead_zone"), c["params"].get("noise_halfwidth")
                        if pd_ != res["dead_zone"] or pe != res["noise_halfwidth"]:
                            self.add("E_MSR_STATE", mid, "пороги расчёта исхода не совпадают с объявленными в измерении")
                        behind = self.observations_behind([cid])
                        if m["result_observation_ids"] and not (behind and behind <= set(m["result_observation_ids"])):
                            self.add("E_MSR_STATE", mid, "исход рассчитан не по наблюдениям-результатам этого измерения")
                        elif not m["result_observation_ids"]:
                            self.add("E_MSR_STATE", mid, "исход рассчитан не по наблюдениям-результатам этого измерения")
                        v = self.value.get(cid)
                        lm = C.labels_to_mask(oc["labels"])
                        if isinstance(v, int) and lm != v:
                            self.add("E_CALC_MISMATCH", mid, f"исходы {oc['labels']} не совпадают с пересчётом {cid}: {sorted(C.mask_to_labels(v))}")
                        elif v is None and lm != c["output"]["value"]:
                            self.add("E_CALC_MISMATCH", mid, f"исходы {oc['labels']} не совпадают с заявленным выходом {cid}")
            for j, dsc in enumerate(m["discriminates"]):
                a, b = dsc["pair"]
                if a in self.hyps and b in self.hyps:
                    der = self.separability(self.hyps[a], self.hyps[b], m)
                    if der != dsc["separable"]:
                        self.add("E_MSR_STATE", f"{mid}/discriminates[{j}]", f"заявлено {dsc['separable']}, из следствий выводится {der}")

    # ------------------------------------------------------------ hypotheses
    def _exec_pos(self, mid):
        for pos, e in enumerate(self.journal):
            if e["action"] == "measurement_executed" and mid in e["refs"]:
                return pos
        return None

    def executed_at(self, m, t, pos=None):
        """Выполнено ли измерение: статус executed; при pos — запись measurement_executed раньше позиции pos
        журнала (README 0.2.1, Q3); при t — результаты и расчёт исхода доступны к моменту t."""
        if m["status"] != "executed" or not m["outcome"]:
            return False
        if pos is not None:
            ep = self._exec_pos(m["id"])
            if ep is None or ep >= pos:
                return False
        if t is INF_TIME:
            return True
        for o in m["result_observation_ids"]:
            a = self.avail_time(o)
            if a is not None and a > t:
                return False
        a = self.avail_time(m["outcome"]["calculation_id"])
        if a is not None and a > t:
            return False
        return True

    def eliminated_set(self, t=INF_TIME, pos=None):
        out = {}
        for mid, m in self.msrs.items():
            if not self.executed_at(m, t, pos):
                continue
            L = self.outcome_labels(m)
            if L is None:
                continue
            for hid, h in self.hyps.items():
                p = self.predicted(h, m)
                if p is not None and not (p & L):  # без следствия допустимы все исходы — не исключается
                    out.setdefault(hid, []).append(mid)
        return out

    def check_hypotheses(self):
        elim = self.eliminated_set()
        for hid, h in self.hyps.items():
            st, eb = h["state"], h["eliminated_by"]
            vs = [i["variable"] for i in h["implications"]]
            dup = sorted({x for x in vs if vs.count(x) > 1})
            if dup:  # README 0.2.1, Q16
                self.add("E_HYP_STATE", hid, f"несколько следствий для одной переменной: {dup}")
            if st == "eliminated" and not eb:
                self.add("E_HYP_STATE", hid, "гипотеза исключена без указания наблюдения и следствия")
            if st != "eliminated" and eb:
                self.add("E_HYP_STATE", hid, f"eliminated_by задано при состоянии {st}")
            if st == "eliminated" and eb:
                idx = eb["implication_index"]
                if idx >= len(h["implications"]):
                    self.add("E_HYP_STATE", hid, f"implication_index={idx} вне списка следствий")
                else:
                    imp = h["implications"][idx]
                    ok = False
                    for mid, m in self.msrs.items():
                        if m["variable"] != imp["variable"] or not self.executed_at(m, INF_TIME):
                            continue
                        # наблюдения исключения — результаты измерения или наблюдения, из которых рассчитан его исход
                        linked = set(m["result_observation_ids"]) | self.observations_behind([m["outcome"]["calculation_id"]])
                        if not set(eb["observation_ids"]) <= linked:
                            continue
                        L = self.outcome_labels(m)
                        if L is not None and not (L & set(imp["predicted"])):
                            ok = True
                    if not ok:
                        self.add("E_HYP_STATE", hid, "исключение не подтверждается: указанные наблюдения не противоречат указанному следствию")
            if hid in elim and st != "eliminated":
                self.add("E_HYP_STATE", hid, f"исход измерения {elim[hid]} вне предсказанного множества: гипотеза должна быть исключена")

    # ---------------------------------------------------------------- budget
    def spent(self, t=INF_TIME, pos=None):
        b = self.case["budget"] if self.case else None
        s = Fraction(0)
        for m in self.msrs.values():
            if self.executed_at(m, t, pos) or (t is INF_TIME and pos is None and m["status"] == "executed"):
                if b is None or m["cost"]["unit"] == b["unit"]:
                    s += C.dec(m["cost"]["amount"])
        return s

    def check_budget(self):
        if not self.case or self.case["budget"] is None:
            return
        b = self.case["budget"]
        s = self.spent()
        if s > C.dec(b["amount"]):
            self.add("E_BUDGET", "case/budget", f"стоимость выполненных измерений {float(s):g} превышает бюджет {b['amount']}")
        for m in self.msrs.values():
            if m["status"] == "executed" and m["cost"]["unit"] != b["unit"]:
                self.notes.append(f"{m['id']}: единица стоимости «{m['cost']['unit']}» отличается от единицы бюджета, в сумму не включена")

    # ------------------------------------------------------------ derivation
    def derive_question(self, qid, t=INF_TIME, pos=None):
        """R1–R7 на момент t. Возвращает dict(rule, status, stop, named, answer)."""
        if self.v030:
            return self.derive030(qid, t, pos)
        q = self.questions[qid]
        ans_of = {}
        for a in q["answers"]:
            for h in a["hypothesis_ids"]:
                ans_of[h] = a["label"]
        elim = self.eliminated_set(t, pos)
        Cset = [h for h in ans_of if h in self.hyps and h not in elim]
        if not Cset:
            return dict(rule="R1", status="model_rejected", stop="model_rejected", named=set(), answer=None)
        answers = {ans_of[h] for h in Cset}
        if len(answers) == 1:
            return dict(rule="R2", status="resolved_within_limits", stop="protocol_complete", named=set(), answer=answers.pop())
        pairs = [(a, b) for i, a in enumerate(Cset) for b in Cset[i + 1:] if ans_of[a] != ans_of[b]]

        def informative(m):
            return any(self.pset(self.hyps[a], m) != self.pset(self.hyps[b], m) for a, b in pairs)

        b = self.case["budget"]
        remaining = None if b is None else C.dec(b["amount"]) - self.spent(t, pos)

        def affordable(m):
            if remaining is None:
                return True
            if m["cost"]["unit"] != b["unit"]:
                return False  # ПРОЧТЕНИЕ: стоимость в другой единице не сравнима с бюджетом
            return C.dec(m["cost"]["amount"]) <= remaining

        pending = [m for m in self.msrs.values() if not self.executed_at(m, t, pos) and informative(m)]
        open_ = [m for m in pending if m["availability"] == "available_public"]
        r3 = [m["id"] for m in open_ if affordable(m)]
        if r3:
            return dict(rule="R3", status=None, stop=None, named=set(r3), answer=None)
        # README 0.2.5: R4–R6 только если ответ достижим, иначе R7 (проверяется после R3, раньше R4–R6)
        if not self.answer_attainable(Cset, ans_of, t, pos):
            return dict(rule="R7", status="non_identifiable", stop="non_identifiable", named=set(), answer=None, attainable=False)
        if open_:
            return dict(rule="R4", status="insufficient_evidence", stop="budget_exhausted", named={m["id"] for m in open_}, answer=None)
        noisy = []
        for m in self.msrs.values():
            if self.executed_at(m, t, pos) and informative(m):
                L = self.outcome_labels(m)
                if L is not None and len(L) > 1:
                    noisy.append(m["id"])
        if noisy:
            return dict(rule="R5", status="insufficient_evidence", stop="noise_limited", named=set(noisy), answer=None)
        if pending:
            return dict(rule="R6", status="non_identifiable", stop="data_unavailable", named={m["id"] for m in pending}, answer=None)
        return dict(rule="R7", status="non_identifiable", stop="non_identifiable", named=set(), answer=None)

    def answer_attainable(self, Cset, ans_of, t=INF_TIME, pos=None):
        """README 0.2.5. Ответ достижим, если есть сочетание исходов ещё возможных измерений (невыполненные — любой
        исход при любой доступности и стоимости; выполненные шумные — один из полученных), при котором все гипотезы
        из C, согласованные с сочетанием, дают один ответ.
        ПРОЧТЕНИЕ (Q31): согласованных гипотез должно быть не меньше одной (пустое множество — противоречие, а не ответ).
        ПРОЧТЕНИЕ (Q32): «любой исход» невыполненного измерения — любой из объявленных resolution.outcomes; у измерения
        без объявленных исходов (count) исходов нет, и на достижимость оно не влияет. Гипотеза без следствия допускает
        любой исход."""
        import itertools
        choices = []
        for m in self.msrs.values():
            preds = [self.predicted(self.hyps[h], m) for h in Cset]
            if self.executed_at(m, t, pos):
                L = self.outcome_labels(m)
                if L is None or len(L) <= 1:
                    continue  # однозначный исход уже учтён в C
                opts = sorted(L)
            else:
                opts = sorted(set(m["resolution"]["outcomes"]))
            if not opts:
                continue
            # измерение, у которого все гипотезы C допускают одни и те же исходы, ничего не различает
            sets = [frozenset(opts) if p is None else frozenset(p) & frozenset(opts) for p in preds]
            if len(set(sets)) == 1:
                continue
            choices.append((opts, preds))
        if not choices:
            return len({ans_of[h] for h in Cset}) == 1
        for combo in itertools.product(*[o for o, _ in choices]):
            alive = [h for i, h in enumerate(Cset)
                     if all(p[i] is None or x in p[i] for x, (_, p) in zip(combo, choices))]
            if alive and len({ans_of[h] for h in alive}) == 1:
                return True
        return False

    # -------------------------------------------------------------- verdicts
    def check_verdicts(self):
        by_subject = {}
        for v in self.live_verdicts:
            by_subject.setdefault((v["subject"]["type"], v["subject"]["id"]), []).append(v["id"])
        for (st, sid), ids in by_subject.items():
            if len(ids) > 1:
                self.add("E_VERDICT_RULE", sid, f"несколько действующих вердиктов по одному предмету: {sorted(ids)}")
        for vid, v in self.verdicts.items():
            self.check_verdict(vid, v)
        if self.v030:
            self.check_s2()

    def check_verdict(self, vid, v):
        st = v["status"]
        subj = v["subject"]
        ec = v["error_control"]
        axes = {k: a["result"] for k, a in v["axes"].items()}
        t = parse_ts(v["issued_at"])
        claim_only = {"supported_within_limits", "refuted", "depends_on_reading"}
        question_only = {"resolved_within_limits", "model_rejected"}
        if st in claim_only and subj["type"] != "claim":
            self.add("E_VERDICT_RULE", vid, f"статус {st} применим только к утверждению")
        if st in question_only and subj["type"] != "question":
            self.add("E_VERDICT_RULE", vid, f"статус {st} применим только к вопросу")
        if st in ("supported_within_limits", "resolved_within_limits"):
            bad = sorted(k for k, r in axes.items() if r in ("fail", "not_assessed"))
            if bad:
                self.add("E_VERDICT_RULE", vid, f"определённый вердикт при непройденных или непроверенных осях: {bad}")
            if not v["limits"]:
                self.add("E_VERDICT_RULE", vid, "вердикт «в пределах ограничений» без перечня ограничений")
        if st == "supported_within_limits" and ec["method"] == "none":
            self.add("E_VERDICT_RULE", vid, "поддержка без метода контроля ошибки")
        if st == "refuted" and not v["calculation_ids"] and "fail" not in axes.values():
            self.add("E_VERDICT_RULE", vid, "refuted без расчёта и без оси fail")
        if st == "insufficient_evidence":
            if not v["what_would_suffice"]:
                self.add("E_VERDICT_RULE", vid, "insufficient_evidence обязан указать what_would_suffice")
            if v["blocking_reason"]:
                self.add("E_VERDICT_RULE", vid, "insufficient_evidence не совмещается с blocking_reason")
        if st in ("non_identifiable", "model_rejected") and not v["blocking_reason"]:
            self.add("E_VERDICT_RULE", vid, f"{st} обязан назвать blocking_reason")
        if st == "depends_on_reading" and subj["type"] == "claim":
            cl = self.claims.get(subj["id"])
            if cl is not None and len(cl["readings"]) < 2:
                self.add("E_VERDICT_RULE", vid, "depends_on_reading требует не менее двух прочтений")
        if st != "resolved_within_limits" and v["answer"] is not None:
            self.add("E_VERDICT_RULE", vid, f"answer задан при статусе {st}")
        # required_n
        w = v["what_would_suffice"]
        if w and w["required_n"] is not None:
            if not w["required_n_calculation_id"]:
                self.add("E_CALC_REQUIRED", vid, "required_n без ссылки на расчёт")
            else:
                rc = w["required_n_calculation_id"]
                rv = self.value.get(rc)
                if rv is not None and not C.values_match(w["required_n"], rv, "hypergeom_min_n_support"):
                    self.add("E_CALC_MISMATCH", vid, f"required_n={w['required_n']} не совпадает с расчётом {rc} = {rv}")
        # предпосылки
        for p in ec["preconditions"]:
            if p["status"] == "verified" and not p["evidence_ref"]:
                self.add("E_VERDICT_RULE", vid, f"предпосылка {p['name']} помечена verified без evidence_ref")
        # время
        used = list(v["calculation_ids"])
        if w and w["required_n_calculation_id"]:
            used.append(w["required_n_calculation_id"])
        for e in v["evidence_ids"]:
            used += self.evs.get(e, {}).get("items", [])
        t_eff = t
        for x in sorted(set(used) | self.observations_behind(used)):
            a = self.avail_time(x)
            if a is not None and a > t:
                self.add("E_PIT", vid, f"вердикт использует {x}, доступный с {a:%Y-%m-%dT%H:%M:%SZ}, позже issued_at {v['issued_at']}")
                t_eff = max(t_eff, a)
        # эпистемика
        if subj["type"] == "claim":
            cl = self.claims.get(subj["id"])
            if cl is not None and st == "supported_within_limits" and cl["epistemic_status"] in ("assumption", "unverified"):
                self.add("E_EPISTEMIC", vid, f"поддержано утверждение со статусом {cl['epistemic_status']}")
        behind = self.observations_behind(v["calculation_ids"] + v["evidence_ids"])
        if behind:
            syn = {self.obs[o]["synthetic"] for o in behind}
            basis = "mixed" if len(syn) == 2 else ("synthetic" if True in syn else "real")
        else:
            basis = "none"
        if basis != v["data_basis"]:
            self.add("E_EPISTEMIC", vid, f"data_basis={v['data_basis']}, по составу наблюдений должно быть {basis}")
        if self.case and self.case["synthetic"] and v["data_basis"] == "real":
            self.add("E_EPISTEMIC", vid, "data_basis=real в синтетическом кейсе")
        # ревизия
        if v["supersedes"] and v["supersedes"] in self.verdicts:
            old = self.verdicts[v["supersedes"]]
            t_old = parse_ts(old["issued_at"])
            if t_old > t:
                self.add("E_REVISION", vid, "пересматривающий вердикт выпущен раньше пересматриваемого")
            new_obs = [o for o in behind if t_old < parse_ts(self.obs[o]["available_at"]) <= t]
            corrected = any(e["action"] == "error_corrected" and t_old <= parse_ts(e["at"]) <= t for e in self.journal)
            if not new_obs and not corrected and not self.is_handoff:
                self.add("E_REVISION", vid, "вердикт пересмотрен без новых наблюдений и без записи error_corrected")
            if not new_obs and self.is_handoff:
                self.notes.append(f"{vid}: в передаче нет журнала, наличие error_corrected не проверяется")
        # предмет-специфичные правила
        if subj["type"] == "claim" and subj["id"] in self.claims:
            self.check_claim_verdict(vid, v, self.claims[subj["id"]])
        if subj["type"] == "question" and subj["id"] in self.questions:
            # при E_PIT статус дополнительно выводится на момент, когда использованные данные уже доступны
            self.check_question_verdict(vid, v, t, t_eff)

    def check_claim_verdict(self, vid, v, cl):
        if self.v030:
            self.check_scope030(vid, v, cl)
        st = v["status"]
        holds = self.claim_holds(cl)
        if holds is False and st == "supported_within_limits":
            self.add("E_VERDICT_RULE", vid, "поддержано утверждение, которому противоречит пересчёт")
        if holds is True and st == "refuted" and "fail" not in [a["result"] for a in v["axes"].values()]:
            self.add("E_VERDICT_RULE", vid, "опровергнуто утверждение, которое подтверждает пересчёт")
        ec = v["error_control"]
        if ec["method"] in ("exact_hypergeometric", "confidence_sequence"):
            self.check_s1(vid, v, cl)

    def check_s1(self, vid, v, cl):
        ec = v["error_control"]
        st = v["status"]
        method = ec["method"]
        need = PRECONDITIONS_HYPERGEOM if method == "exact_hypergeometric" else PRECONDITIONS_CS
        pre = {p["name"]: p["status"] for p in ec["preconditions"]}
        missing = [n for n in need if n not in pre]
        if missing:
            self.add("E_VERDICT_RULE", vid, f"не перечислены предпосылки гарантии: {missing}")
        met = not missing and all(pre[n] == "verified" for n in need[:3]) and pre[need[3]] in ("verified", "declared")
        # проверенные предпосылки без evidence_ref не считаются выполненными
        for p in ec["preconditions"]:
            if p["name"] in need and p["status"] == "verified" and not p["evidence_ref"]:
                met = False
        if not met and st in ("supported_within_limits", "refuted"):
            self.add("E_VERDICT_RULE", vid, "статистическая гарантия неприменима: предпосылки не проверены или нарушены")
        if method != "exact_hypergeometric":
            return
        fn = {cid: self.calcs[cid]["function"]["name"] for cid in v["calculation_ids"] if cid in self.calcs}
        sup = [c for c, n in fn.items() if n == "hypergeom_support_pvalue"]
        ref = [c for c, n in fn.items() if n == "hypergeom_refute_pvalue"]
        if not sup or not ref:
            self.add("E_VERDICT_RULE", vid, "вердикт по exact_hypergeometric обязан ссылаться на p-значения поддержки и опровержения")
            return
        if ec["alpha"] is None:
            self.add("E_VERDICT_RULE", vid, "exact_hypergeometric без alpha")
            return
        thr = C.dec(ec["alpha"]) / ec["family_size"]
        ps, pr = self.value.get(sup[0]), self.value.get(ref[0])
        # README 0.2.4, Q20: оба p-значения используют один расчёт fnr_threshold_count
        def fnr_inputs(c):
            return {x for x in self.calcs[c]["inputs"] if x in self.calcs and self.calcs[x]["function"]["name"] == "fnr_threshold_count"}
        fs, fr = fnr_inputs(sup[0]), fnr_inputs(ref[0])
        if len(fs) != 1 or fs != fr:
            self.add("E_CALC_MISMATCH", vid, f"p-значения поддержки и опровержения опираются на разные расчёты порога: {sorted(fs)} и {sorted(fr)}")
        # tau расчёта порога должен совпадать с порогом утверждения
        if cl["formal"] and cl["formal"]["metric"] == "fnr" and cl["formal"]["operator"] == "le" and cl["formal"]["value"] is not None:
            for c in (sup[0], ref[0]):
                for x in self.calcs[c]["inputs"]:
                    cc = self.calcs.get(x)
                    if cc and cc["function"]["name"] == "fnr_threshold_count" and "tau" in cc["params"]:
                        if C.dec(cc["params"]["tau"]) != C.dec(cl["formal"]["value"]):
                            self.add("E_CALC_MISMATCH", cl["id"], f"порог tau={cc['params']['tau']} расчёта {x} не совпадает с утверждением {cl['formal']['value']}")
        if ps is None or pr is None:
            self.notes.append(f"{vid}: p-значения не пересчитаны, вывод статуса S1 не проверен")
            return
        if not met:
            der = "insufficient_evidence"
        elif Fraction(ps) <= thr:
            der = "supported_within_limits"
        elif Fraction(pr) <= thr:
            der = "refuted"
        else:
            der = "insufficient_evidence"
        if der != st:
            self.add("E_VERDICT_RULE", vid, f"статус {st} не следует из расчётов и предпосылок: должен быть {der}")

    def check_question_verdict(self, vid, v, t, t_eff=None):
        qid = v["subject"]["id"]
        st = v["status"]
        pos = None
        for k, e in enumerate(self.journal):
            if e["action"] in ("verdict_issued", "verdict_revised") and vid in e["refs"]:
                pos = k
                break
        # README 0.2.1, Q3: вердикт следует из R1–R7 по измерениям, выполненным до его записи в журнале.
        # Без журнала (передача) или без записи вердикта — по итоговому состоянию.
        d = self.derive_question(qid, INF_TIME, pos)
        if d["rule"] == "R3":
            self.add("E_VERDICT_RULE", vid, f"вердикт запрещён (R3): доступно информативное измерение в пределах бюджета {sorted(d['named'])}")
            return
        if st != d["status"]:
            self.add("E_VERDICT_RULE", vid, f"статус {st} не следует из записей: по гипотезам и измерениям должен быть {d['status']} ({d['rule']})")
            return
        # ПРОЧТЕНИЕ mc_verify (Q14 не закрыт): статус, выводимый только по измерениям, результаты которых
        # доступны после issued_at, — E_PIT.
        dt_ = self.derive_question(qid, t, pos)
        if dt_["rule"] == "R3" or dt_["status"] != st:
            self.add("E_PIT", vid, f"статус {st} опирается на измерения, результаты которых доступны после issued_at {v['issued_at']}")
        # README 0.2.1, Q14: действующий вердикт сверяется и с итоговым состоянием
        if vid in {x["id"] for x in self.live_verdicts} and pos is not None:
            dfin = self.derive_question(qid)
            if dfin["rule"] == "R3" or dfin["status"] != st:
                self.add("E_VERDICT_RULE", vid, f"действующий вердикт {st} не соответствует итоговому состоянию: "
                                                f"{dfin['status'] or 'вердикт запрещён (R3)'} ({dfin['rule']}); нужен пересмотр")
        if d["rule"] == "R2" and v["answer"] != d["answer"]:
            self.add("E_VERDICT_RULE", vid, f"answer={v['answer']}, из записей выводится {d['answer']}")
        mwi = set(v["measurements_that_would_identify"])
        w = v["what_would_suffice"]
        if d["rule"] in ("R4", "R5", "RP"):
            if w and set(w["measurement_ids"]) != d["named"]:
                self.add("E_VERDICT_RULE", vid, f"what_would_suffice.measurement_ids={sorted(w['measurement_ids'])}, по {d['rule']} должны быть {sorted(d['named'])}")
        elif w is not None:
            self.add("E_VERDICT_RULE", vid, f"what_would_suffice задан при {d['rule']}")
        if d["rule"] in ("R6", "R7"):
            if mwi != d["named"]:
                self.add("E_VERDICT_RULE", vid, f"measurements_that_would_identify={sorted(mwi)}, по {d['rule']} должны быть {sorted(d['named'])}")
        elif mwi:
            self.add("E_VERDICT_RULE", vid, f"measurements_that_would_identify задан при {d['rule']}")
        if d["rule"] in ("R2", "R4", "R5", "RP") and v["blocking_reason"]:
            self.add("E_VERDICT_RULE", vid, f"blocking_reason задан при {d['rule']}")

    # --------------------------------------------------------------- journal
    def check_journal(self):
        prev = ZERO_HASH
        last_at = None
        for i, e in enumerate(self.journal):
            p = f"journal[{i}]({e['id']})"
            if e["seq"] != i + 1:
                self.add("E_JOURNAL_SEQ", p, f"ожидался seq={i + 1}, найден {e['seq']}")
            at = parse_ts(e["at"])
            if last_at is not None and at < last_at:
                self.add("E_JOURNAL_SEQ", p, "время записи журнала раньше предыдущей")
            last_at = at
            if e["prev_hash"] != prev:
                self.add("E_JOURNAL_CHAIN", p, "prev_hash не равен entry_hash предыдущей записи")
            if entry_hash(e, e["prev_hash"]) != e["entry_hash"]:
                self.add("E_JOURNAL_CHAIN", p, "entry_hash не соответствует содержимому записи")
            prev = e["entry_hash"]
            if e["action"] == "stopped" and i != len(self.journal) - 1:
                self.add("E_STOP", p, "запись stopped не последняя в журнале (README 0.2.1, Q5)")
            if (e["action"] == "stopped") != (e["stop_condition"] is not None):
                self.add("E_STOP", p, "stop_condition задаётся только и обязательно при действии stopped")

    def _journaled(self, action, rid):
        return any(e["action"] == action and rid in e["refs"] for e in self.journal)

    def check_unjournaled(self):
        for qid in self.questions:
            if not self._journaled("question_opened", qid):
                self.add("E_UNJOURNALED", qid, "вопрос не открыт в журнале (question_opened)")
        for oid in self.obs:
            if not self._journaled("observation_added", oid):
                self.add("E_UNJOURNALED", oid, "наблюдение не отражено в журнале (observation_added)")
        for cid in self.claims:
            if not self._journaled("claim_stated", cid):
                self.add("E_UNJOURNALED", cid, "утверждение не отражено в журнале (claim_stated)")
        for hid, h in self.hyps.items():
            if not self._journaled("hypothesis_added", hid):
                self.add("E_UNJOURNALED", hid, "гипотеза не отражена в журнале (hypothesis_added)")
            if h["state"] == "eliminated" and not self._journaled("hypothesis_eliminated", hid):
                self.add("E_UNJOURNALED", hid, "исключение гипотезы не отражено в журнале (hypothesis_eliminated)")
        for mid, m in self.msrs.items():
            if m["status"] in ("selected", "executed") and not self._journaled("measurement_selected", mid):
                self.add("E_UNJOURNALED", mid, "выбор измерения не отражён в журнале (measurement_selected)")
            if m["status"] == "executed" and not self._journaled("measurement_executed", mid):
                self.add("E_UNJOURNALED", mid, "выполнение измерения не отражено в журнале (measurement_executed)")
        for vid, v in self.verdicts.items():
            act = "verdict_revised" if v["supersedes"] else "verdict_issued"
            if not self._journaled(act, vid):
                self.add("E_UNJOURNALED", vid, f"вердикт не отражён в журнале действием {act}")

    def _verdict_seq(self, vid):
        for e in self.journal:
            if e["action"] in ("verdict_issued", "verdict_revised") and vid in e["refs"]:
                return e["seq"]
        return None

    def check_stops(self):
        for i, e in enumerate(self.journal):
            if e["action"] != "stopped":
                continue
            p = f"journal[{i}]({e['id']})"
            qids = [x for x in e["refs"] if x in self.questions] or list(self.questions)
            no_verdict = []
            for qid in qids:
                vs = [v for v in self.verdicts.values() if v["subject"] == {"type": "question", "id": qid}
                      and (self._verdict_seq(v["id"]) or 10 ** 9) < e["seq"]]
                sup = {v["supersedes"] for v in vs if v["supersedes"]}
                if not [v for v in vs if v["id"] not in sup]:
                    no_verdict.append(qid)
            if no_verdict:
                self.add("E_STOP", p, f"остановка без действующего вердикта по вопросам: {no_verdict}")
            if e["stop_condition"] is None:
                continue
            for qid in qids:
                # ПРОЧТЕНИЕ: условие остановки сверяется с итоговым состоянием записей пакета.
                d = self.derive_question(qid, INF_TIME)
                if d["rule"] == "R3":
                    self.add("E_STOP", p, f"преждевременная остановка по {qid}: в пределах бюджета доступно информативное измерение {sorted(d['named'])}")
                elif d["stop"] != e["stop_condition"]:
                    self.add("E_STOP", p, f"stop_condition={e['stop_condition']}, из записей по {qid} выводится {d['stop']} ({d['rule']})")

    def check_handoff_stop(self):
        sc = self.doc.get("stop_condition")
        if sc is None:
            return
        if not self.case:
            self.add("E_STOP", "stop_condition", "условие остановки без case")
            return
        for qid in self.questions:
            if not [v for v in self.live_verdicts if v["subject"] == {"type": "question", "id": qid}]:
                self.add("E_STOP", "stop_condition", f"остановка без действующего вердикта по вопросу {qid}")
            d = self.derive_question(qid, INF_TIME)
            if d["rule"] == "R3":
                self.add("E_STOP", "stop_condition", f"преждевременная остановка по {qid}: доступно {sorted(d['named'])}")
            elif d["stop"] != sc:
                self.add("E_STOP", "stop_condition", f"stop_condition={sc}, из записей по {qid} выводится {d['stop']} ({d['rule']})")


def check_document(doc):
    ch = Checker(doc)
    try:
        ch.run()
    except Exception as exc:  # дефект реализации не должен выглядеть как «нарушений нет»
        ch.add("E_INTERNAL", "$", f"внутренняя ошибка mc_verify: {type(exc).__name__}: {exc}")
    return ch


def check_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        ch = Checker({})
        ch.findings = [Finding("E_SCHEMA", "$", f"файл не читается как JSON: {exc}")]
        return ch
    return check_document(doc)
