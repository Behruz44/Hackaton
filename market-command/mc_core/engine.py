"""Исследовательский цикл ядра различения гипотез: правила R1–R7, RP и N1, P1 контрактов 0.3.0.

Вход — передача потока W3 (направление in): case с одним вопросом, записи измерений-кандидатов,
наблюдения и, возможно, записи гипотез. Выход — передача потока W3 (направление out) с состояниями
гипотез, выполненными измерениями, расчётами, вердиктом по вопросу и полем stop_condition.

Определения (спецификация контрактов 0.3.0, раздел «Вывод статуса по вопросу»; счёт — mc_core/rules.py)
-----------------------------------------------------------------------------------------------------
J(h)   совместные исходы гипотезы: допустимые сочетания исходов по её переменным. Для гипотез объявленной
       модели — из таблицы mc_core/joint_table.json (поле joint_implications, а implications — её проекции);
       для гипотез, заданных во входе, — поле joint_implications, а без него произведение множеств predicted;
E      свидетельство: исходы выполненных прямых измерений. Измерение с indicator = proxy (показатель-
       заместитель) выполняется и записывается, но свидетельством не является и гипотез не исключает (P1);
C      гипотезы вопроса, согласованные со свидетельством: в J(h) есть сочетание, которое по каждой
       измеренной переменной попадает в множество её исходов;
O      открытые измерения: невыполненные знаковые (при любой доступности и стоимости), выполненные с
       неоднозначным из-за шума исходом, выполненные заместители;
M*     объединение минимальных по включению достаточных наборов открытых измерений: набор достаточен,
       если при некоторых исходах его измерений согласованные гипотезы существуют и дают один ответ;
K      кандидаты продолжения: невыполненные знаковые измерения с доступностью available_public и стоимостью
       не больше остатка бюджета, которые информативны или входят в M*.

Остановка
---------
R1  C пусто — model_rejected. R2  все гипотезы из C дают один ответ — resolved_within_limits.
R3  K не пусто — цикл продолжается. Иначе по порядку: R7  M* пусто — non_identifiable; R4  в M* есть открытое
измерение дороже остатка бюджета — budget_exhausted; R5  в M* есть шумное — noise_limited; RP  в M* есть
заместитель — proxy_limited; R6  иначе — data_unavailable. Список измерений в вердикте равен M*.

Правило выбора следующего измерения — SELECTION_RULE (одно, детерминированное)
-----------------------------------------------------------------------------
Шаг повторяется, пока не наступит условие остановки.

A. Этап различения: гипотезы из C дают разные ответы. Рассматриваются кандидаты из K. Для кандидата m по
   каждому одиночному исходу o, при котором согласована хотя бы одна гипотеза из C, считается K(o) — число
   пар гипотез с разными ответами среди согласованных со свидетельством и исходом o. Kp — число пар сейчас.
       g = Kp − max K(o)       пары, которые будут разделены при любом исходе;
       t = сумма (Kp − K(o))   пары, разделяемые суммарно по исходам.
   Для заместителя g = t = 0: его исход ничего не исключит. Для измерения, которое попало в K только как
   часть достаточного набора (в одиночку не информативно), g и t считаются тем же способом; ненулевыми они
   бывают только за счёт пар, в которых исход исключает обе гипотезы сразу.
   Выбирается кандидат с наименьшим ключом: бесплатные (стоимость c = 0) раньше платных; затем
   больше g / c (для бесплатных — больше g); затем больше t / c (для бесплатных — больше t);
   затем меньше c; затем меньший идентификатор.

B. Этап проверки: все гипотезы из C дают один ответ (выполнено условие R2). До выдачи ответа
   выполняются проверочные измерения — прямые кандидаты (открытые, в пределах бюджета), исход которых
   способен противоречить всем гипотезам из C: u — число исходов, с которыми не согласована ни одна
   гипотеза из C. Выбирается кандидат с наименьшим ключом: бесплатные раньше платных; затем
   больше u / c (для бесплатных — больше u); затем меньше c; затем меньший идентификатор.
   Число проверок ограничено параметром max_checks, заданным до запуска; по умолчанию ограничения
   нет. Если проверка исключила все гипотезы, выдаётся model_rejected (R1), иначе — ответ (R2).

Отличие от правила select_v1 (ядро до 0.4.0): согласованность считается по совместным исходам, а не по
множествам отдельных переменных; в пул этапа A добавлены измерения из M*; заместитель получает g = t = 0.
Порядок критериев ключа не менялся. Арифметика ключа точная (Fraction).

Что считается выполненным измерением
------------------------------------
Измерение выполнено только после выбора. До выбора ядро проверяет лишь наличие, периоды и единицы
наблюдений; значения читаются в момент выполнения. Изменение считает функция реестра (pct_change
или difference) по наблюдениям [t1, t0], исход — outcome_set_sign с порогами из записи измерения.
Гипотеза исключается, когда перестаёт быть согласованной со свидетельством. В записи исключения
implication_index указывает на следствие, которое в одиночку нарушено исходом одного измерения; если
такого нет (исключение только совместными исходами) — null, а наблюдения берутся из всех выполненных
прямых измерений переменных гипотезы.

Что вердикт говорит об измерениях и о пределах вывода
-----------------------------------------------------
В assumptions вердикта для каждого выполненного измерения (в порядке выполнения) стоит строка
«измерение <id>: <description>», где description взято из записи измерения во входе дословно. Ядро
текст описания не разбирает. В limits для кейса с case.synthetic = false стоит предел
DECLARED_MODEL_LIMIT; пометка о синтетике SYNTHETIC_LIMIT ставится, если кейс синтетический или среди
использованных наблюдений есть синтетические; если выполнен заместитель — предел PROXY_LIMIT. При
остановке без ответа вердикт называет сигнал заместителя, оставшиеся гипотезы, препятствия и нужные
данные (M*); определённого вывода в таком вердикте нет.

Метки времени детерминированы: часы стартуют от case.created_at, каждый расчёт и вердикт сдвигают
их на минуту; расчёт не может быть раньше available_at своих наблюдений. Текущее время не читается.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
from fractions import Fraction
from math import inf

from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.hashing import content_hash, sha256_hex
from mc_contracts.validate import validate
from mc_model import declared

from . import CORE_VERSION, joint, rules, signatures

SELECTION_RULE = (
    "mc_core.select_v2 (этап различения: кандидаты — информативные измерения и измерения из достаточных наборов; "
    "наибольшее гарантированное число разделяемых разноответных пар на единицу стоимости, согласованность по "
    "совместным исходам; этап проверки перед определённым ответом: наибольшее число исходов, противоречащих всем "
    "оставшимся гипотезам, на единицу стоимости; бесплатные измерения раньше платных)")
PUBLIC = "available_public"
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
TICK = timedelta(minutes=1)
SHARE_UNITS = {"доля"}
TYPE_ORDER = {"observation": 0, "calculation": 1, "evidence": 2, "claim": 3, "hypothesis": 4,
              "measurement": 5, "verdict": 6}
SHOCK_WORDS = {"cost_up": "издержки выросли", "cost_down": "издержки снизились",
               "conduct_up": "рыночная власть усилилась", "conduct_down": "рыночная власть ослабла",
               "demand_up": "спрос вырос", "demand_down": "спрос снизился"}
NO_SHOCK = "none"
LISTED_HYPOTHESES = 6      # в тексте вердикта перечисляется не больше стольких гипотез; остальные — в записях
# Допущение вердикта о выполненном измерении: описание берётся из записи измерения во входе дословно.
MEASUREMENT_ASSUMPTION = "измерение {id}: {description}"
SYNTHETIC_LIMIT = "синтетические данные: вердикт относится к сценарию, а не к реальному рынку"
# Предел вердикта для кейса с case.synthetic = false.
DECLARED_MODEL_LIMIT = ("вывод сделан в рамках объявленной модели и описанных допущений об измерениях; "
                        "причин изменения цен и поведения конкретных продавцов не устанавливает")
CONTRADICTION_LIMIT = ("противоречие обнаруживается только по выполненным измерениям: истина вне объявленных семейств, "
                       "повторяющая следствия оставшихся гипотез, не обнаруживается")
# Предел вердикта, когда выполнено хотя бы одно измерение с indicator = proxy.
PROXY_LIMIT = ("исход измерения-заместителя показан как сигнал: гипотез он не исключает и основанием вывода "
               "не служит (правило P1 контрактов)")
PROXY = "proxy"
TWINS_MAX_OPEN = 6          # при большем числе открытых измерений неразличимая пара в тексте R7 не ищется


class CoreError(Exception):
    """Сценарий не обработан; kind попадает в первую строку файла <имя>.error.txt."""
    kind = "internal_error"


class InputError(CoreError):
    """Вход не соответствует тому, что ядро умеет обрабатывать. Молчаливых пропусков нет."""
    kind = "input_error"


class TableError(CoreError):
    """Таблица следствий отсутствует или выведена для другой объявленной модели."""
    kind = "signature_table_error"


class NotExpressibleError(CoreError):
    """Результат по правилам R1–R7 определён, но записать его по контракту честно нельзя."""
    kind = "not_expressible"


class SelfCheckError(CoreError):
    """Собранный выход не прошёл mc_contracts.validate."""
    kind = "self_check_failed"


def _frac(x) -> Fraction:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise InputError(f"ожидалось число, получено {x!r}")
    return Fraction(x) if isinstance(x, int) else Fraction(str(x))


def _ts(s: str) -> datetime:
    return datetime.strptime(s, TS_FORMAT)


def _seal(rec: dict) -> dict:
    rec["content_hash"] = content_hash(rec)
    return rec


def _join(ids) -> str:
    return ", ".join(ids)


def _sentence(text: str) -> str:
    """Первая буква прописная, остальное без изменений (str.capitalize переводит остальное в строчные)."""
    return text[:1].upper() + text[1:]


def verdict_id(question_id: str) -> str:
    """vrd_<id вопроса без приставки q_>: так названы вердикты в эталонных выходах (q_cost_only -> vrd_cost_only)."""
    return "vrd_" + (question_id[2:] if question_id.startswith("q_") else question_id)


def _short_id(prefix: str, body: str, suffix: str = "") -> str:
    """Идентификатор по шаблону контракта: не длиннее 60 знаков после приставки."""
    tail = body + suffix
    if len(tail) > 60:
        tail = body[:60 - len(suffix) - 9] + "_" + sha256_hex(body.encode("utf-8"))[:8] + suffix
    return prefix + tail


class _Run:
    def __init__(self, doc: dict, max_checks: int | None, check_input: bool, declare_separability: bool = False):
        if max_checks is not None and (isinstance(max_checks, bool) or not isinstance(max_checks, int) or max_checks < 0):
            raise InputError("max_checks: ожидается целое неотрицательное число или None")
        self.max_checks = max_checks
        if not isinstance(doc, dict):
            raise InputError("вход не является объектом JSON")
        if check_input:
            try:
                issues = validate(doc)
            except Exception as exc:  # вход настолько не похож на контракт, что валидатор не смог его разобрать
                raise InputError(f"вход не разбирается валидатором контрактов: {type(exc).__name__}: {exc}") from exc
            if issues:
                shown = "; ".join(str(i) for i in issues[:5])
                more = f"; и ещё нарушений: {len(issues) - 5}" if len(issues) > 5 else ""
                raise InputError(f"вход не проходит валидатор контрактов: {shown}{more}")
        if doc.get("stream") != "w3" or doc.get("direction", "in") != "in":
            raise InputError("ожидается передача потока w3 с направлением in")
        if doc.get("stop_condition") is not None:
            raise InputError("во входе уже задано условие остановки")
        if "case" not in doc:
            raise InputError("во входе нет case")
        self.case = doc["case"]
        if len(self.case["questions"]) != 1:
            raise InputError("первая поставка ядра обрабатывает ровно один вопрос в case")
        self.question = self.case["questions"][0]
        self.budget = self.case["budget"]

        records = doc["records"]
        ids = [r["id"] for r in records]
        if len(set(ids)) != len(ids):
            raise InputError("во входе повторяются идентификаторы записей")
        self.taken = set(ids) | {self.case["id"], self.question["id"]} | {f["id"] for f in self.case["declared_families"]}
        self.original = {r["id"]: r for r in records}
        self.observations = {r["id"]: r for r in records if r["type"] == "observation"}
        self.passthrough = [r for r in records if r["type"] not in ("observation", "hypothesis", "measurement")]
        for r in self.passthrough:
            if r["type"] == "verdict" and r["subject"]["type"] == "question":
                raise InputError(f"во входе уже есть вердикт по вопросу: {r['id']}")
        self.msrs = {r["id"]: deepcopy(r) for r in records if r["type"] == "measurement"}
        sign_variables: dict[str, str] = {}
        for m in self.msrs.values():
            if m["status"] not in ("candidate", "unavailable") or m["selection_basis"] is not None \
                    or m["result_observation_ids"] or m["outcome"] is not None:
                raise InputError(f"измерение {m['id']} во входе уже выбрано или выполнено: продолжение чужого цикла не поддерживается")
            if (m["status"] == "unavailable") != (m["availability"] == "unavailable"):
                raise InputError(f"измерение {m['id']}: status и availability не согласованы")
            if self.budget is not None and m["cost"]["unit"] != self.budget["unit"]:
                raise InputError(f"измерение {m['id']}: единица стоимости {m['cost']['unit']!r} отличается от единицы бюджета "
                                 f"{self.budget['unit']!r}; сравнить их нельзя")
            if m.get("indicator", "direct") not in ("direct", PROXY):
                raise InputError(f"измерение {m['id']}: indicator допускает только direct и proxy")
            if self._is_sign(m):
                res = m["resolution"]
                if res["dead_zone"] is None or res["noise_halfwidth"] is None:
                    raise InputError(f"измерение {m['id']}: dead_zone и noise_halfwidth должны быть объявлены до данных")
                if not res["outcomes"] or not set(res["outcomes"]) <= set(signatures.LABELS):
                    raise InputError(f"измерение {m['id']}: знаковое измерение допускает только исходы down, flat, up")
                if m["variable"] in sign_variables:
                    # контракт: у знаковых измерений одного дела попарно разные переменные; иначе свидетельство
                    # по переменной определено неоднозначно
                    raise InputError(f"знаковые измерения {sign_variables[m['variable']]} и {m['id']} измеряют одну "
                                     f"переменную {m['variable']}")
                sign_variables[m["variable"]] = m["id"]
        self.proxy = {mid for mid, m in self.msrs.items() if m.get("indicator") == PROXY}

        self.cls: dict[str, str] = {}
        for answer in self.question["answers"]:
            for hid in answer["hypothesis_ids"]:
                if hid in self.cls:
                    raise InputError(f"гипотеза {hid} отнесена к двум ответам")
                self.cls[hid] = answer["label"]

        given = [r for r in records if r["type"] == "hypothesis"]
        self.mode = "given" if given else "model"
        if given:
            self.hyps = {r["id"]: deepcopy(r) for r in given}
            for h in self.hyps.values():
                if h["state"] == "eliminated" or h["eliminated_by"] is not None:
                    raise InputError(f"гипотеза {h['id']} во входе уже исключена: продолжение чужого цикла не поддерживается")
            missing = sorted(set(self.cls) - set(self.hyps))
            if missing:
                raise InputError(f"ответы вопроса ссылаются на гипотезы без записей: {missing}")
        else:
            self.hyps = self._declared_hypotheses()

        # J(h): совместные исходы каждой гипотезы (D1); множества по отдельным переменным — для записи
        # исключения и для поля discriminates
        self.joint: dict[str, tuple] = {}
        for h in self.hyps.values():
            try:
                self.joint[h["id"]] = rules.joint_rows(h["implications"], h.get("joint_implications"))
            except ValueError as exc:
                raise InputError(f"гипотеза {h['id']}: {exc}") from exc
        self.pred: dict[tuple[str, str], frozenset] = {}
        self.pred_index: dict[tuple[str, str], int | None] = {}
        for h in self.hyps.values():
            for m in self.msrs.values():
                labels, index = frozenset(m["resolution"]["outcomes"]), None
                for i, imp in enumerate(h["implications"]):
                    if imp["variable"] == m["variable"]:
                        labels, index = frozenset(imp["predicted"]), i
                        break
                self.pred[h["id"], m["id"]] = labels
                self.pred_index[h["id"], m["id"]] = index
        if self.mode == "model" and declare_separability:
            self._fill_discriminates()

        # наличие и структура наблюдений проверяются заранее; значения читаются только при выполнении
        self.pairs: dict[str, tuple[str, str]] = {}
        for mid in sorted(self.msrs):
            m = self.msrs[mid]
            if self._is_sign(m) and m["availability"] == PUBLIC and \
                    (self.budget is None or m["cost"]["amount"] <= self.budget["amount"]):
                self.pairs[mid] = self._observation_pair(m)

        self.executed: list[str] = []
        self.checks: list[str] = []
        self.labels: dict[str, frozenset] = {}
        self.steps: dict[str, dict] = {}
        self.eliminated: list[str] = []
        self.new_calcs: list[dict] = []
        self.new_evidence: list[dict] = []
        self.clock = _ts(self.case["created_at"])

    # ---------- подготовка ----------

    @staticmethod
    def _is_sign(m: dict) -> bool:
        return m["resolution"]["type"] == "sign"

    def _declared_hypotheses(self) -> dict:
        """Объявленные гипотезы (declared.HYPOTHESES) с совместными исходами из таблицы ядра для семейств из case."""
        families = [f["id"] for f in self.case["declared_families"]]
        unknown = sorted(set(families) - set(declared.FAMILIES))
        if unknown:
            raise InputError(f"семейства {unknown} объявлены в case, но их нет в объявленной модели: вывести следствия нельзя")
        families = [f for f in declared.FAMILIES if f in families]
        if not families:
            raise InputError("в case нет ни одного семейства объявленной модели")
        stray = sorted(set(self.cls) - set(declared.HYPOTHESES))
        if stray:
            raise InputError(f"ответы вопроса ссылаются на гипотезы вне объявленной модели: {stray}")
        by_id = {s["id"]: s for s in declared.MEASUREMENTS}
        by_var = {s["variable"]: s for s in declared.MEASUREMENTS}
        for m in self.msrs.values():
            spec = by_id.get(m["id"]) or by_var.get(m["variable"])
            if spec is None:
                continue
            if spec["id"] != m["id"] or spec["variable"] != m["variable"]:
                raise InputError(f"измерение {m['id']} ({m['variable']}) не совпадает с объявленным {spec['id']} ({spec['variable']})")
            if not self._is_sign(m) or m["resolution"]["dead_zone"] != spec["dead_zone"]:
                raise InputError(f"измерение {m['id']}: порог dead_zone отличается от объявленного {spec['dead_zone']}; "
                                 "таблица следствий выведена для объявленного порога")
        try:
            table = {h: joint.allowed(h, families) for h in declared.HYPOTHESES}
        except signatures.SignatureError as exc:
            raise TableError(f"таблица совместных исходов недоступна: {exc}") from exc
        hyps = {}
        for hid, shocks in declared.HYPOTHESES.items():
            if hid in self.taken:
                raise InputError(f"идентификатор {hid} уже занят во входе")
            self.taken.add(hid)
            words = [SHOCK_WORDS.get(s, s) for s in shocks]     # новый объявленный шок без перевода называется как в модели
            hyps[hid] = {
                "type": "hypothesis", "id": hid,
                "label": _sentence(", ".join(words)) if shocks else "Изменений нет",
                "description": ("Между периодами произошли шоки: " + ", ".join(shocks)
                                + "; остальные факторы не менялись.") if shocks
                else "Между периодами не произошло ни одного объявленного шока.",
                # mechanism — шоки гипотезы со знаком, как в declared.HYPOTHESES; у нулевой гипотезы контракт
                # требует непустой список, поэтому механизм назван словом NO_SHOCK (mc_model/README.md, правило 1)
                "mechanism": list(shocks) or [NO_SHOCK], "model_family_ids": list(families),
                # implications — проекции совместных исходов на переменные (условие D1 контрактов)
                "implications": [{"variable": v, "predicted": labels, "derived_by": "model_enumeration"}
                                 for v, labels in joint.projections(table[hid])],
                "joint_implications": {"variables": list(joint.VARIABLES), "allowed": [list(row) for row in table[hid]],
                                       "derived_by": "model_enumeration"},
                "state": "open", "eliminated_by": None,
            }
        return hyps

    def _fill_discriminates(self) -> None:
        """Разделимость разноответных пар по каждому измерению, выведенная из множеств отдельных переменных."""
        qh = sorted(self.cls)
        for m in self.msrs.values():
            out = []
            for i, a in enumerate(qh):
                for b in qh[i + 1:]:
                    if self.cls[a] == self.cls[b] or a not in self.hyps or b not in self.hyps:
                        continue
                    pa, pb = self.pred[a, m["id"]], self.pred[b, m["id"]]
                    if pa != pb:
                        out.append({"pair": [a, b], "separable": "outcome_dependent" if pa & pb else "yes"})
            m["discriminates"] = out

    def _observation_pair(self, m: dict) -> tuple[str, str]:
        """Идентификаторы наблюдений t0 и t1 переменной измерения. Значения здесь не читаются."""
        mid, var = m["id"], m["variable"]
        superseded = {o["supersedes"] for o in self.observations.values() if o["supersedes"]}
        found = [o for o in self.observations.values() if o["variable"] == var and o["id"] not in superseded]
        if not found:
            raise InputError(f"измерение {mid} открыто (available_public) и укладывается в бюджет, "
                             f"но во входе нет наблюдений переменной {var}")
        if len({(o["entity"]["product"], o["entity"]["region"]) for o in found}) != 1:
            raise InputError(f"измерение {mid}: наблюдения переменной {var} относятся к разным товарам или регионам, выбор неоднозначен")
        if len(found) != 2:
            raise InputError(f"измерение {mid}: ожидаются два наблюдения переменной {var} (t0 и t1), найдено {len(found)}")
        t0, t1 = sorted(found, key=lambda o: (o["observed_period"]["start"], o["id"]))
        if not t0["observed_period"]["end"] < t1["observed_period"]["start"]:
            raise InputError(f"измерение {mid}: периоды наблюдений {t0['id']} и {t1['id']} пересекаются или совпадают")
        if t0["unit"] != t1["unit"]:
            raise InputError(f"измерение {mid}: наблюдения {t0['id']} и {t1['id']} в разных единицах")
        if any(o["category"] is not None for o in (t0, t1)):
            raise InputError(f"измерение {mid}: категориальное наблюдение не может быть входом расчёта изменения")
        obj, period = self.case["market_object"], self.case["period"]
        if t0["entity"]["product"] != obj["product"] or t0["entity"]["region"] not in obj["regions"] \
                or t0["observed_period"]["start"] < period["start"] or t1["observed_period"]["end"] > period["end"]:
            raise InputError(f"измерение {mid}: наблюдения {t0['id']}, {t1['id']} вне предмета исследования (товар, регион или период case)")
        return t0["id"], t1["id"]

    def _change_function(self, m: dict, unit: str) -> tuple[str, str]:
        """Функция реестра для изменения и единица результата.

        Объявленные измерения — по полю change объявленной модели. Для остальных контракт функцию не
        задаёт: доля сравнивается разностью, уровень — процентным изменением.
        """
        for spec in declared.MEASUREMENTS:
            if spec["id"] == m["id"]:
                if spec["variable"] != m["variable"]:
                    raise InputError(f"измерение {m['id']}: переменная {m['variable']} не совпадает с объявленной {spec['variable']}")
                return spec["change"], spec["change_unit"]
        return ("difference", unit) if unit in SHARE_UNITS else ("pct_change", "процент")

    # ---------- состояние ----------

    def _alive(self) -> list[str]:
        gone = set(self.eliminated)
        return sorted(h for h in self.cls if h not in gone)

    def _direct(self) -> list[str]:
        """Выполненные прямые измерения в порядке выполнения: только они дают свидетельство (D2, P1)."""
        return [mid for mid in self.executed if mid not in self.proxy]

    def _evidence(self) -> dict:
        return {self.msrs[mid]["variable"]: self.labels[mid] for mid in self._direct()}

    def _open(self) -> dict:
        """Открытые измерения (D4): {измерение: (переменная, возможные исходы, вид)}."""
        out = {}
        for mid in sorted(self.msrs):
            m = self.msrs[mid]
            if not self._is_sign(m):
                continue
            outcomes = signatures.ordered(m["resolution"]["outcomes"])
            if mid not in self.labels:
                out[mid] = (m["variable"], outcomes, "unexecuted")
            elif mid in self.proxy:
                out[mid] = (m["variable"], outcomes, "proxy")
            elif len(self.labels[mid]) > 1:
                out[mid] = (m["variable"], signatures.ordered(self.labels[mid]), "noisy")
        return out

    def _analysis(self, alive: list[str]) -> rules.Analysis:
        try:
            return rules.Analysis({h: self.joint[h] for h in alive}, self.cls, self._evidence(), self._open())
        except rules.TooManyOpen as exc:
            raise InputError(f"дело не поддерживается: {exc}") from exc

    def _remaining(self):
        """Остаток бюджета тем же счётом, что у валидатора: сумма по выполненным в порядке записей выхода."""
        if self.budget is None:
            return inf
        return self.budget["amount"] - sum(self.msrs[mid]["cost"]["amount"] for mid in sorted(self.executed))

    def _candidates(self) -> list[str]:
        """Невыполненные знаковые измерения, открытые и в пределах остатка бюджета."""
        left = self._remaining()
        return [mid for mid in sorted(self.msrs)
                if mid not in self.labels and self._is_sign(self.msrs[mid])
                and self.msrs[mid]["availability"] == PUBLIC and self.msrs[mid]["cost"]["amount"] <= left]

    def _continuation(self, analysis: rules.Analysis) -> list[str]:
        """K (D8): кандидаты, которые информативны или входят в M*."""
        wanted = set(analysis.informative) | set(analysis.m_star)
        return [mid for mid in self._candidates() if mid in wanted]

    @staticmethod
    def _uncovered(mid: str, analysis: rules.Analysis) -> list[str]:
        """Исходы измерения, с которыми не согласована ни одна гипотеза из C."""
        return [o for o in analysis.outcomes[mid] if not analysis.class_sizes({mid: o})]

    # ---------- правило выбора ----------

    def _key_discriminate(self, mid: str, analysis: rules.Analysis) -> tuple:
        g = t = 0
        if mid not in self.proxy:                 # исход заместителя ничего не исключит (P1)
            now = rules.cross_pairs(analysis.class_sizes({}).values())
            left = [rules.cross_pairs(sizes.values())
                    for sizes in (analysis.class_sizes({mid: o}) for o in analysis.outcomes[mid]) if sizes]
            g = now - max(left, default=0)
            t = sum(now - x for x in left)
        c = _frac(self.msrs[mid]["cost"]["amount"])
        if c == 0:
            return (0, Fraction(-g), Fraction(-t), c, mid)
        return (1, Fraction(-g) / c, Fraction(-t) / c, c, mid)

    def _key_check(self, mid: str, analysis: rules.Analysis) -> tuple:
        u = len(self._uncovered(mid, analysis))
        c = _frac(self.msrs[mid]["cost"]["amount"])
        if c == 0:
            return (0, Fraction(-u), c, mid)
        return (1, Fraction(-u) / c, c, mid)

    def _why(self, keys: list[tuple], phrases: list[str], single: str) -> str:
        """Чем победитель отличается от следующего по ключу: первая различающаяся часть ключа."""
        if len(keys) == 1:
            return single
        first = next(i for i, (x, y) in enumerate(zip(keys[0], keys[1])) if x != y)
        if first in (1, 2) and keys[0][0] == 0:
            return phrases[first].replace(" на единицу стоимости", " среди бесплатных")
        return phrases[first]

    def _alternatives(self, chosen: str, losers: set, phase_reject: str) -> tuple[list[str], str]:
        """Отвергнутые альтернативы: все остальные невыполненные измерения и причина по каждому."""
        left = self._remaining()
        notes = []
        others = [mid for mid in sorted(self.msrs) if mid != chosen and mid not in self.labels]
        for mid in others:
            m = self.msrs[mid]
            if mid in losers:
                why = "уступает по правилу"
            elif m["availability"] != PUBLIC:
                why = f"доступность {m['availability']}"
            elif not self._is_sign(m):
                why = "не знаковое измерение"
            elif m["cost"]["amount"] > left:
                why = "дороже остатка бюджета"
            else:
                why = phase_reject
            notes.append(f"{mid} — {why}")
        return others, ("отвергнуты: " + "; ".join(notes)) if notes else "других невыполненных измерений нет"

    def _select(self, analysis: rules.Analysis) -> tuple[str, str] | None:
        """Следующее измерение по SELECTION_RULE и этап, либо None, если выбирать нечего."""
        if len(analysis.classes) > 1:
            pool = self._continuation(analysis)
            if not pool:
                return None
            keys = sorted(self._key_discriminate(mid, analysis) for mid in pool)
            why = self._why(keys, [
                "бесплатное измерение выполняется раньше платных",
                "наибольшее гарантированное число разделяемых разноответных пар на единицу стоимости",
                "при равной гарантированной разделимости — наибольшее суммарное по исходам число разделяемых пар на единицу стоимости",
                "при равной разделимости — меньшая стоимость",
                "при равенстве по всем критериям — меньший идентификатор",
            ], "единственное открытое измерение в пределах остатка бюджета, которое информативно или входит в достаточный набор")
            phase, head = "discriminate", "этап различения"
            reject = "не информативно и не входит ни в один минимальный достаточный набор"
        else:
            if self.max_checks is not None and len(self.checks) >= self.max_checks:
                return None
            pool = [mid for mid in self._candidates() if mid not in self.proxy and self._uncovered(mid, analysis)]
            if not pool:
                return None
            keys = sorted(self._key_check(mid, analysis) for mid in pool)
            why = self._why(keys, [
                "бесплатное проверочное измерение выполняется раньше платных",
                "наибольшее число исходов, противоречащих всем оставшимся гипотезам, на единицу стоимости",
                "при равном числе противоречащих исходов — меньшая стоимость",
                "при равенстве по всем критериям — меньший идентификатор",
            ], "единственное открытое измерение в пределах остатка бюджета, исход которого способен противоречить всем оставшимся гипотезам")
            phase, head = "check", "этап проверки перед определённым ответом"
            reject = "любой исход согласуется хотя бы с одной оставшейся гипотезой либо измерение — заместитель"
        chosen = keys[0][-1]
        others, rejected = self._alternatives(chosen, set(pool) - {chosen}, reject)
        self.msrs[chosen]["status"] = "selected"
        self.msrs[chosen]["selection_basis"] = {"rule": SELECTION_RULE, "reason": f"{head}: {why}; {rejected}",
                                                "alternatives": others}
        return chosen, phase

    # ---------- выполнение ----------

    def _new_id(self, rid: str) -> str:
        if rid in self.taken:
            raise InputError(f"идентификатор {rid} уже занят во входе")
        self.taken.add(rid)
        return rid

    def _execute(self, mid: str, phase: str) -> None:
        m = self.msrs[mid]
        if m["status"] != "selected":
            raise CoreError(f"измерение {mid} выполняется без выбора")
        t0, t1 = (self.observations[i] for i in self.pairs[mid])
        fn, unit = self._change_function(m, t0["unit"])
        body = mid[len("msr_"):] if mid.startswith("msr_") else mid
        self.clock = max(self.clock + TICK, _ts(t0["available_at"]), _ts(t1["available_at"]))
        try:
            change = calc.compute(fn, calc.VERSION, [t1["value"], t0["value"]], {})
        except calc.CalcError as exc:
            raise InputError(f"измерение {mid}: изменение не вычисляется: {exc}") from exc
        c_change = _seal({
            "type": "calculation", "id": self._new_id(_short_id("calc_", body, "_change")),
            "function": {"name": fn, "version": calc.VERSION}, "inputs": [t1["id"], t0["id"]], "params": {},
            "as_of": self.clock.strftime(TS_FORMAT), "output": {"value": change, "unit": unit},
        })
        res = m["resolution"]
        params = {"dead_zone": res["dead_zone"], "noise_halfwidth": res["noise_halfwidth"]}
        try:
            mask = calc.compute("outcome_set_sign", calc.VERSION, [change], params)
        except calc.CalcError as exc:
            raise InputError(f"измерение {mid}: исход не вычисляется: {exc}") from exc
        self.clock += TICK
        c_outcome = _seal({
            "type": "calculation", "id": self._new_id(_short_id("calc_", body, "_outcome")),
            "function": {"name": "outcome_set_sign", "version": calc.VERSION}, "inputs": [c_change["id"]],
            "params": params, "as_of": self.clock.strftime(TS_FORMAT),
            "output": {"value": mask, "unit": "маска исходов"},
        })
        labels = signatures.ordered(calc.decode_sign_mask(mask))
        if not set(labels) <= set(res["outcomes"]):
            raise InputError(f"измерение {mid}: исход {labels} вне объявленного списка исходов {res['outcomes']}")
        evidence = _seal({
            "type": "evidence", "id": self._new_id(_short_id("ev_", body)),
            "items": [t0["id"], t1["id"], c_change["id"], c_outcome["id"]],
            "coverage": {"product": t0["entity"]["product"], "regions": [t0["entity"]["region"]],
                         "period": {"start": t0["observed_period"]["start"], "end": t1["observed_period"]["end"]}},
            "provenance": {"independence_group": " + ".join(sorted({t0["source"]["name"], t1["source"]["name"]})),
                           "attestation": "none", "attested_by": None},
        })
        self.new_calcs += [c_change, c_outcome]
        self.new_evidence.append(evidence)
        m["status"] = "executed"
        m["result_observation_ids"] = [t0["id"], t1["id"]]
        m["outcome"] = {"calculation_id": c_outcome["id"], "labels": labels}
        self.executed.append(mid)
        if phase == "check":
            self.checks.append(mid)
        self.labels[mid] = frozenset(labels)
        self.steps[mid] = {"calcs": [c_change["id"], c_outcome["id"]], "evidence": evidence["id"], "obs": [t0, t1]}
        if mid in self.proxy:
            return                              # P1: исход заместителя записан как сигнал, гипотез он не исключает
        evidence_now = self._evidence()
        gone = set(self.eliminated)
        for hid in sorted(self.hyps):
            if hid not in gone and not rules.consistent(*self.joint[hid], evidence_now):
                self.eliminated.append(hid)

    def _record_eliminations(self) -> None:
        """Записи исключения по итоговому свидетельству (требование контракта к eliminated_by).

        Если исход хотя бы одного выполненного прямого измерения в одиночку не пересекается со следствием
        гипотезы, называется первое такое измерение по порядку выполнения. Иначе гипотеза исключена только
        совместными исходами: implication_index = null, наблюдения — всех выполненных прямых измерений её переменных.
        """
        direct = self._direct()
        for hid in self.eliminated:
            h = self.hyps[hid]
            variables = set(self.joint[hid][0])
            alone = next((mid for mid in direct if self.pred_index[hid, mid] is not None
                          and not self.pred[hid, mid] & self.labels[mid]), None)
            if alone is not None:
                got, calc_id = signatures.ordered(self.labels[alone]), self.steps[alone]["calcs"][1]
                by = {"observation_ids": [o["id"] for o in self.steps[alone]["obs"]],
                      "implication_index": self.pred_index[hid, alone],
                      "reason": f"исход измерения {alone} {got} вне предсказанного множества "
                                f"{signatures.ordered(self.pred[hid, alone])} ({calc_id})"}
            else:
                used = [mid for mid in direct if self.msrs[mid]["variable"] in variables]
                seen = "; ".join(f"{mid} = {signatures.ordered(self.labels[mid])}" for mid in used)
                by = {"observation_ids": [o["id"] for mid in used for o in self.steps[mid]["obs"]],
                      "implication_index": None,
                      "reason": "ни одно следствие в одиночку не нарушено; сочетание исходов выполненных измерений "
                                f"({seen}) не входит в совместные исходы гипотезы"}
            h["state"], h["eliminated_by"] = "eliminated", by

    # ---------- остановка ----------

    def _terminal(self, alive: list[str], analysis: rules.Analysis | None) -> dict:
        """Статус и условие остановки по R1–R7 и RP; вызывается, когда выбирать больше нечего."""
        if not alive:
            return {"rule": "R1", "status": "model_rejected", "stop": "model_rejected"}
        if len({self.cls[h] for h in alive}) == 1:
            return {"rule": "R2", "status": "resolved_within_limits", "stop": "protocol_complete",
                    "answer": self.cls[alive[0]]}
        if self._continuation(analysis):
            raise CoreError("остановка при непустом множестве кандидатов продолжения (нарушение R3)")
        m_star = analysis.m_star
        end = {"ids": m_star, "analysis": analysis}
        if not m_star:
            return dict(end, rule="R7", status="non_identifiable", stop="non_identifiable")
        kinds = analysis.kind
        if any(kinds[mid] == "unexecuted" and self.msrs[mid]["availability"] == PUBLIC for mid in m_star):
            return dict(end, rule="R4", status="insufficient_evidence", stop="budget_exhausted")
        if any(kinds[mid] == "noisy" for mid in m_star):
            return dict(end, rule="R5", status="insufficient_evidence", stop="noise_limited")
        if any(kinds[mid] == PROXY for mid in m_star):
            return dict(end, rule="RP", status="insufficient_evidence", stop="proxy_limited")
        return dict(end, rule="R6", status="non_identifiable", stop="data_unavailable")

    def _obstacles(self, analysis: rules.Analysis) -> str:
        """Что мешает получить каждое измерение из M*: по видам препятствий."""
        m_star, kinds = analysis.m_star, analysis.kind
        costly = [mid for mid in m_star if kinds[mid] == "unexecuted" and self.msrs[mid]["availability"] == PUBLIC]
        noisy = [mid for mid in m_star if kinds[mid] == "noisy"]
        proxy = [mid for mid in m_star if kinds[mid] == PROXY]
        gated = [mid for mid in m_star if kinds[mid] == "unexecuted" and self.msrs[mid]["availability"] != PUBLIC]
        parts = []
        if costly:
            parts.append(f"открыты, но стоят больше остатка бюджета: {_join(costly)}")
        if noisy:
            parts.append(f"выполнены, но исход неоднозначен из-за шума (нужно повторное измерение с шумом меньше "
                         f"расстояния до порога): {_join(noisy)}")
        if proxy:
            parts.append(f"выполнены по показателю-заместителю (нужно прямое измерение той же переменной): {_join(proxy)}")
        if gated:
            parts.append("не открыты, доступность: " + _join(f"{mid} ({self.msrs[mid]['availability']})" for mid in gated))
        return "; ".join(parts)

    def _signal(self) -> str:
        """Исходы выполненных заместителей — сигнал, не свидетельство."""
        done = [mid for mid in self.executed if mid in self.proxy]
        if not done:
            return ""
        shown = "; ".join(f"{mid} = {signatures.ordered(self.labels[mid])} (расчёт {self.steps[mid]['calcs'][1]})" for mid in done)
        return (f" Сигнал показателя-заместителя: {shown}. Это сигнал, а не свидетельство: гипотез он не исключает "
                "и в вывод не входит.")

    def _verdict(self, end: dict, alive: list[str]) -> dict:
        used = [o for mid in self.executed for o in self.steps[mid]["obs"]]
        flags = {o["synthetic"] for o in used}
        basis = "none" if not flags else "mixed" if len(flags) == 2 else "synthetic" if True in flags else "real"
        rule, status = end["rule"], end["status"]
        if not used:
            source = ("not_applicable", "наблюдения не использованы: ни одно измерение не выполнено")
            quality = ("not_applicable", "измерения не выполнялись")
            formula = ("not_applicable", "расчёты не выполнялись")
            coverage = ("not_applicable", "измерения не выполнялись")
        else:
            source = (("not_applicable", "синтетические данные, внешнего источника нет") if basis == "synthetic"
                      else ("not_assessed", "подлинность источника ядро не проверяет"))
            quality = ("pass", "для каждого выполненного измерения есть по одному числовому наблюдению на период в одних "
                               "единицах, изменение вычислимо; иные свойства качества данных ядро не проверяет")
            formula = ("pass", f"все величины получены функциями реестра расчётов {calc.VERSION} и пересчитываются валидатором")
            coverage = ("pass", "товар, регион и периоды, объявленные в записях наблюдений выполненных измерений (entity, "
                                "observed_period), лежат в пределах предмета исследования; соответствует ли объявленное "
                                "тому, что измерено на деле, ядро не проверяет")
        sufficiency = ("not_applicable", "выборочный вывод не используется; шум учтён множеством исходов (N1)")
        checks = (f"выполнены проверочные измерения: {_join(self.checks)}" if self.checks
                  else "проверочные измерения не выполнялись")
        limit = "без ограничения числа" if self.max_checks is None else f"не больше {self.max_checks}"
        what, blocking, identify = None, None, []
        who = (f"Неисключённые гипотезы: {_join(alive)}" if len(alive) <= LISTED_HYPOTHESES
               else f"Неисключённых гипотез {len(alive)}: они перечислены в записях гипотез (состояние не eliminated)")
        signal = self._signal()
        direct = self._direct()
        if rule == "R1":
            causal = ("fail", "наблюдения противоречат всем объявленным гипотезам вопроса")
            stopping = "остановка при пустом множестве неисключённых гипотез (R1)"
            if direct:
                last = direct[-1]
                how = ("противоречие обнаружено проверочным измерением перед определённым ответом"
                       if last in self.checks else "противоречие обнаружено на этапе различения")
                blocking = (f"Исходы выполненных прямых измерений ({_join(direct)}) не согласуются ни с одной объявленной "
                            f"гипотезой вопроса; последняя гипотеза исключена после измерения {last}: {how}. "
                            f"Ответ не выдаётся.{signal}")
            else:
                blocking = "У вопроса нет ни одной гипотезы: ответ не выдаётся."
        elif rule == "R2":
            if source[0] == "not_assessed":
                raise NotExpressibleError(
                    "по R2 положен определённый ответ, но данные не синтетические: ось source_authenticity ядро "
                    "оценить не может, а определённый вердикт с непроверенной осью контракт запрещает")
            causal = ("pass", "все неисключённые гипотезы вопроса дают один ответ; вывод действует при допущениях вердикта")
            stopping = ("остановка, когда все неисключённые гипотезы дают один ответ (R2); перед ответом выполняются "
                        f"открытые прямые измерения в пределах бюджета, исход которых способен противоречить всем оставшимся "
                        f"гипотезам ({limit}); {checks}")
        elif rule == "R7":
            analysis = end["analysis"]
            causal = ("fail", "объявленными измерениями вопрос неразрешим")
            stopping = ("остановка, когда кандидатов продолжения нет и ни один набор открытых измерений не достаточен: "
                        "ни при каких их исходах согласованные гипотезы не дают один ответ (R7)")
            if analysis.order:
                blocking = ("Объявленными измерениями вопрос неразрешим: ни при каком сочетании исходов открытых измерений "
                            f"({_join(analysis.order)}) согласованные с ним неисключённые гипотезы не дают один ответ.")
                if analysis.informative:
                    blocking += (f" Измерения {_join(analysis.informative)} различают отдельные гипотезы, "
                                 "но ответа не определяют ни при каком сочетании исходов.")
            else:
                blocking = ("Объявленными измерениями вопрос неразрешим: открытых измерений не осталось, "
                            "а неисключённые гипотезы дают разные ответы.")
            twins = analysis.twins() if len(analysis.order) <= TWINS_MAX_OPEN else None
            if twins:
                blocking += (f" Гипотезы {twins[0]} и {twins[1]} дают разные ответы и согласованы с одними и теми же "
                             "сочетаниями исходов открытых измерений.")
            blocking += f" {who}.{signal}"
        else:
            analysis = end["analysis"]
            ids = _join(end["ids"])
            body = ("Определённый ответ не выдаётся: неисключённые гипотезы дают разные ответы. "
                    f"{who}. Ответ достижим: он может определиться при таких исходах открытых измерений: "
                    f"{rules.describe(analysis.conditions)}. Названы все измерения, входящие хотя бы в один минимальный "
                    f"достаточный набор: {ids}. Что мешает их получить — {self._obstacles(analysis)}.{signal}")
            if not self.case["synthetic"]:
                body += (" Перечисленные сочетания — условия на данные, которых сейчас нет, а не вывод: определённого "
                         "вывода о поведении продавцов вердикт не содержит.")
            if rule == "R4":
                causal = ("not_assessed", "измерение из достаточного набора не выполнено: его стоимость превышает остаток бюджета")
                stopping = ("остановка, когда кандидатов продолжения нет, ответ достижим и в достаточные наборы входит "
                            "открытое измерение дороже остатка бюджета (R4)")
            elif rule == "R5":
                sufficiency = ("fail", "интервал шума перекрывает порог: исход измерения из достаточного набора неоднозначен")
                causal = ("not_assessed", "до однозначного исхода не оценивается")
                stopping = ("остановка, когда кандидатов продолжения нет, ответ достижим, измерений дороже бюджета в "
                            "достаточных наборах нет, но есть измерение с неоднозначным из-за шума исходом (R5)")
            elif rule == "RP":
                causal = ("not_assessed", "переменная из достаточного набора измерена показателем-заместителем: "
                                          "по заместителю вывод не делается")
                stopping = ("остановка, когда кандидатов продолжения нет, ответ достижим, в достаточных наборах нет "
                            "измерений дороже бюджета и шумных, но есть измерение-заместитель (RP)")
            else:
                causal = ("fail", "открытые измерения не разделяют оставшиеся гипотезы")
                stopping = ("остановка, когда кандидатов продолжения нет, ответ достижим, а в достаточные наборы входят "
                            "только невыполненные измерения с доступностью по запросу, по аудиту или недоступные (R6)")
            if status == "insufficient_evidence":
                what = {"description": body, "measurement_ids": end["ids"], "required_n": None, "required_n_calculation_id": None}
            else:
                blocking, identify = body, end["ids"]
        axes = {"source_authenticity": source, "data_quality": quality, "formula_correctness": formula,
                "statistical_sufficiency": sufficiency, "coverage_match": coverage, "causal_interpretation": causal}
        families = _join(f["id"] for f in self.case["declared_families"])
        assumptions = [
            f"истинный механизм принадлежит объединению объявленных семейств: {families}",
            f"набор гипотез ограничен объявленными: {_join(sorted(self.cls))}",
            "шум каждого измерения не превышает объявленной полуширины noise_halfwidth",
            ("совместные следствия гипотез выведены ядром перебором объявленных семейств (mc_core.joint) для объявленных порогов dead_zone"
             if self.mode == "model" else "следствия гипотез приняты такими, как заданы во входе"),
        ]
        # что именно измерено, вердикт берёт из входа дословно: показатель-заместитель или допущение о шуме,
        # объявленные в описании измерения, попадают в вердикт без разбора текста описания
        assumptions += [MEASUREMENT_ASSUMPTION.format(id=mid, description=self.msrs[mid]["description"])
                        for mid in self.executed]
        limits = []
        if basis in ("synthetic", "mixed") or self.case["synthetic"]:
            limits.append(SYNTHETIC_LIMIT)
        if not self.case["synthetic"]:
            limits.append(DECLARED_MODEL_LIMIT)
        if any(mid in self.proxy for mid in self.executed):
            limits.append(PROXY_LIMIT)
        limits.append(CONTRADICTION_LIMIT)
        self.clock += TICK
        return _seal({
            "type": "verdict", "id": self._new_id(verdict_id(self.question["id"])),
            "subject": {"type": "question", "id": self.question["id"]},
            "status": status, "answer": end.get("answer"),
            "axes": {name: {"result": r, "note": note} for name, (r, note) in axes.items()},
            "error_control": {"method": "set_consistency", "alpha": None, "prespecified": True, "family_size": 1,
                              "stopping_rule": stopping, "preconditions": []},
            "computed_by": {"engine": "discrimination", "version": CORE_VERSION},
            "calculation_ids": [c["id"] for c in self.new_calcs],
            "evidence_ids": [e["id"] for e in self.new_evidence],
            "assumptions": assumptions, "limits": limits,
            "what_would_suffice": what, "blocking_reason": blocking,
            "measurements_that_would_identify": identify,
            "data_basis": basis, "supersedes": None,
            "issued_at": self.clock.strftime(TS_FORMAT), "not_a_legal_finding": True,
        })

    # ---------- цикл ----------

    def run(self) -> dict:
        while True:
            alive = self._alive()
            if not alive:
                analysis = None
                break
            analysis = self._analysis(alive)
            choice = self._select(analysis)
            if choice is None:
                break
            self._execute(*choice)
        end = self._terminal(alive, analysis)
        self._record_eliminations()
        if self._direct():
            for h in self.hyps.values():
                if h["state"] != "eliminated":
                    h["state"] = "consistent"
        verdict = self._verdict(end, alive)
        return {
            "schema_version": SCHEMA_VERSION, "stream": "w3", "direction": "out",
            "note": f"ядро mc_core {CORE_VERSION}: состояния гипотез, выполненные измерения, вердикт по вопросу {self.question['id']}",
            "case": deepcopy(self.case), "stop_condition": end["stop"], "records": self._records(verdict),
        }

    def _records(self, verdict: dict) -> list[dict]:
        """Записи выхода в каноническом порядке: по типу, внутри типа записи входа по идентификатору, затем созданные ядром."""
        def resealed(rec: dict) -> dict:
            original = self.original.get(rec["id"])
            if original is not None and {k: v for k, v in rec.items() if k != "content_hash"} == \
                    {k: v for k, v in original.items() if k != "content_hash"}:
                return original          # запись не менялась: хеш входа сохраняется как есть
            return _seal(rec)

        created = {"calculation": self.new_calcs, "evidence": self.new_evidence, "verdict": [verdict]}
        kept = list(self.observations.values()) + self.passthrough \
            + [resealed(h) for h in self.hyps.values()] + [resealed(m) for m in self.msrs.values()]
        out = []
        for kind in sorted(TYPE_ORDER, key=TYPE_ORDER.get):
            out += sorted((r for r in kept if r["type"] == kind), key=lambda r: r["id"])
            out += created.get(kind, [])
        return out


def run_case(doc: dict, *, max_checks: int | None = None, check_input: bool = True, self_check: bool = True,
             declare_separability: bool = False) -> dict:
    """Обрабатывает один сценарий и возвращает выходную передачу потока W3.

    max_checks   предел числа проверочных измерений перед определённым ответом; None — все доступные
                 в пределах бюджета, исход которых способен противоречить всем оставшимся гипотезам
    check_input  проверить вход валидатором контрактов до начала работы
    self_check   проверить собранный выход валидатором контрактов; при нарушении — SelfCheckError
    declare_separability  для сценария объявленной модели записать в измерения поле discriminates:
                 разделимость каждой разноответной пары. По умолчанию не пишется: при 27 гипотезах это больше
                 ста записей на измерение, а разделимость выводится из следствий гипотез в том же файле
    """
    out = _Run(doc, max_checks, check_input, declare_separability).run()
    if self_check:
        issues = validate(out)
        if issues:
            raise SelfCheckError("выход не проходит валидатор контрактов: " + "; ".join(str(i) for i in issues[:8]))
    return out


def verdict_of(out: dict) -> dict:
    """Вердикт ядра по вопросу в выходной передаче."""
    qid = out["case"]["questions"][0]["id"]
    return next(r for r in out["records"] if r["type"] == "verdict" and r["subject"] == {"type": "question", "id": qid})
