"""Правила шести осей проверки и правило статуса. Описание каждого правила — mc_proof/axes.md.

Охват (coverage_match) сверяется с областью утверждения claim.formal.scope (контракт 0.3.0, правило C1);
разбор области — mc_proof/scope.py.
Модуль не читает файлов и не знает о времени запуска: результат зависит только от переданного контекста.
Каждое правило возвращает находки (ось, идентификатор правила, результат, пояснение). Итог по оси —
наихудший результат её находок: fail > not_assessed > pass > not_applicable. Ось, по которой ни одно
правило не дало результата, получает not_assessed.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import scope as sc

AXES = ("source_authenticity", "data_quality", "formula_correctness",
        "statistical_sufficiency", "coverage_match", "causal_interpretation")
SA, DQ, FC, SS, CM, CI = AXES

PASS, FAIL, NOT_ASSESSED, NOT_APPLICABLE = "pass", "fail", "not_assessed", "not_applicable"
_RANK = {FAIL: 3, NOT_ASSESSED: 2, PASS: 1, NOT_APPLICABLE: 0}

SUPPORTED, REFUTED = "supported_within_limits", "refuted"
NON_IDENTIFIABLE, DEPENDS_ON_READING = "non_identifiable", "depends_on_reading"

# Метрики, для которых в этой поставке задано правило подбора входов: сравнение двух периодов одного ряда,
# входы функции реестра — [текущий период, базовый период].
METRICS = ("pct_change", "difference")
DIRECT_CLAIMS = ("descriptive_quantity", "threshold", "comparative")

PERCENT, PERCENTAGE_POINT = "процент", "процентный пункт"
_UNIT_ALIASES = {
    "%": PERCENT, "процент": PERCENT, "процента": PERCENT, "проценты": PERCENT, "процентов": PERCENT,
    "п.п.": PERCENTAGE_POINT, "п. п.": PERCENTAGE_POINT, "пп": PERCENTAGE_POINT,
    "процентный пункт": PERCENTAGE_POINT, "процентных пункта": PERCENTAGE_POINT,
    "процентных пунктов": PERCENTAGE_POINT, "процентные пункты": PERCENTAGE_POINT,
}

# CI-3: маркеры причинных и правовых формулировок в тексте утверждения. Совпадение по подстроке без учёта
# регистра. Список способен только запретить определённый вердикт; отсутствие маркера ничего не доказывает.
CAUSAL_MARKERS = (
    "из-за", "вследствие", "в результате", "потому что", "поскольку", "благодаря", "по причине",
    "привел к", "привёл к", "привела к", "привело к", "привели к", "вызван", "обусловлен",
    "стал причиной", "стала причиной", "стало причиной", "стали причиной",
)
LEGAL_MARKERS = (
    "сговор", "картел", "нарушени", "незаконн", "противоправн", "злоупотреблен",
    "монопольно высок", "недобросовестн",
)


# ---------- вспомогательные определения ----------

def canon_unit(unit: str) -> str:
    """Единица в сравнимом виде: пробелы схлопнуты; известные написания процента и процентного пункта сведены."""
    flat = " ".join(unit.split())
    return _UNIT_ALIASES.get(flat.casefold(), flat)


def result_unit(metric: str, input_unit: str) -> str:
    """Единица результата функции реестра по метрике и единице входов."""
    if metric == "pct_change":
        return PERCENT
    if metric == "difference":
        return PERCENTAGE_POINT if canon_unit(input_unit) in (PERCENT, PERCENTAGE_POINT) else " ".join(input_unit.split())
    raise ValueError(f"для метрики {metric} единица результата не определена")


def well_formed(formal: dict) -> bool:
    if formal["operator"] == "in":
        return formal["interval"] is not None and formal["interval"][0] <= formal["interval"][1]
    return formal["value"] is not None


def satisfies(formal: dict, x: float) -> bool:
    """Выполняется ли формальная запись на значении x. Арифметика та же, что в валидаторе контрактов."""
    tol, op = formal["tolerance"], formal["operator"]
    if op == "in":
        lo, hi = formal["interval"]
        return lo - tol <= x <= hi + tol
    v = formal["value"]
    if op == "eq":
        return abs(x - v) <= tol
    if op == "le":
        return x <= v + tol
    return x >= v - tol


# ---------- контекст и находки ----------

@dataclass(frozen=True)
class Finding:
    axis: str
    rule: str
    result: str | None            # None — пояснение без результата
    note: str
    blocks_calc: bool = False     # расчёт на таких входах не выполняется


@dataclass(frozen=True)
class Trusted:
    """Доверенная передача наблюдений (выход W1): с ней сверяются несинтетические наблюдения (SA-3)."""
    label: str                                 # имя файла без каталога
    sha256: str                                # sha256 файла передачи
    records: int                               # число наблюдений в передаче
    hashes: dict                               # идентификатор наблюдения -> content_hash


@dataclass
class Context:
    """Всё, что правилам известно об утверждении и входах расчёта."""
    claim: dict
    trusted: Trusted | None = None
    selection: sc.Selection | None = None      # наблюдения набора относительно области утверждения
    undetermined: str | None = None            # почему входы расчёта не определены
    base: dict | None = None                   # роли задаёт область: наблюдение базового периода
    current: dict | None = None                # и наблюдение периода утверждения
    superseded: list[str] = field(default_factory=list)
    categorical: list[str] = field(default_factory=list)
    # заполняется после попытки расчёта
    calc_blockers: list[str] = field(default_factory=list)
    calc_value: float | None = None
    calc_error: str | None = None
    calc_unit: str | None = None
    value_verdict: bool | None = None          # None — значение с утверждением не сравнивалось

    @property
    def formal(self) -> dict:
        return self.claim["formal"]

    @property
    def pair(self) -> tuple[dict, dict] | None:
        """(базовое, текущее) — только когда оба входа расчёта определены."""
        return None if self.base is None or self.current is None else (self.base, self.current)


def _undetermined(axis: str, rule: str, ctx: Context) -> list[Finding]:
    return [Finding(axis, rule, NOT_ASSESSED, f"входы расчёта не определены: {ctx.undetermined}")]


# ---------- подлинность источника ----------

def rule_source(ctx: Context) -> list[Finding]:
    if ctx.pair is None:
        return _undetermined(SA, "SA-0", ctx)
    real = sorted(o["id"] for o in ctx.pair if not o["synthetic"])
    if not real:
        return [Finding(SA, "SA-1", NOT_APPLICABLE, "все входы расчёта синтетические, внешнего источника нет")]
    trusted = ctx.trusted
    if trusted is None:
        return [Finding(SA, "SA-2", NOT_ASSESSED,
                        f"наблюдения {real} не синтетические, доверенная передача наблюдений для сверки не указана")]
    known = {o["id"]: o["content_hash"] for o in ctx.pair if not o["synthetic"]}
    foreign = sorted(i for i, h in known.items() if trusted.hashes.get(i) != h)
    where = f"доверенной передачи «{trusted.label}» (sha256:{trusted.sha256}, наблюдений {trusted.records})"
    if foreign:
        return [Finding(SA, "SA-3", FAIL, f"наблюдения {foreign} отсутствуют среди записей {where} или отличаются от них")]
    return [Finding(SA, "SA-3", PASS,
                    f"несинтетические наблюдения {real} совпадают по идентификатору и content_hash с записями {where}; "
                    "сырой файл источника движок не открывал")]


# ---------- качество данных ----------

def rule_data_quality(ctx: Context) -> list[Finding]:
    if ctx.pair is None:
        return _undetermined(DQ, "DQ-0", ctx)
    out = []
    unverified = sorted(o["id"] for o in ctx.pair if o["epistemic_status"] != "observed")
    out.append(Finding(DQ, "DQ-1", FAIL, f"наблюдения {unverified} не имеют статуса observed") if unverified
               else Finding(DQ, "DQ-1", PASS, "оба входа имеют статус observed"))
    units = sorted({canon_unit(o["unit"]) for o in ctx.pair})
    out.append(Finding(DQ, "DQ-2", FAIL, f"входы в разных единицах {units}; правила пересчёта единиц нет", blocks_calc=True)
               if len(units) > 1 else Finding(DQ, "DQ-2", PASS, f"единица входов одна: {units[0]}"))
    stated = ctx.claim["stated_at"]
    late = sorted(f"{o['id']} (доступно с {o['available_at']})" for o in ctx.pair if o["available_at"] > stated)
    out.append(Finding(DQ, "DQ-3", FAIL, f"на момент утверждения {stated} данные ещё не были доступны: {late}") if late
               else Finding(DQ, "DQ-3", PASS, f"оба входа доступны не позже момента утверждения {stated}"))
    if ctx.claim["formal"]["metric"] == "pct_change" and ctx.base is not None:
        out.append(Finding(DQ, "DQ-4", FAIL, f"база {ctx.base['id']} не положительна: относительное изменение не определено",
                           blocks_calc=True) if ctx.base["value"] <= 0
                   else Finding(DQ, "DQ-4", PASS, "база относительного изменения положительна"))
    out.append(Finding(DQ, "DQ-5", PASS,
                       "входы — последние ревизии в наборе" + (f"; замещённые ревизии исключены: {ctx.superseded}" if ctx.superseded else "")))
    return out


# ---------- статистическая достаточность ----------

def rule_statistics(ctx: Context) -> list[Finding]:
    if ctx.pair is None:
        return _undetermined(SS, "SS-0", ctx)
    sampled = sorted(o["id"] for o in ctx.pair if o["method"] == "audit_sample")
    uncertain = sorted(o["id"] for o in ctx.pair if o["uncertainty"] is not None)
    if sampled or uncertain:
        why = []
        if sampled:
            why.append(f"выборочные наблюдения {sampled}")
        if uncertain:
            why.append(f"наблюдения с объявленной неопределённостью {uncertain}")
        return [Finding(SS, "SS-2", NOT_ASSESSED,
                        "; ".join(why) + "; правило переноса неопределённости на результат в этой поставке не задано")]
    return [Finding(SS, "SS-1", NOT_APPLICABLE, "выборочный вывод не используется, неопределённость входов не объявлена")]


# ---------- охват ----------

def rule_coverage(ctx: Context) -> list[Finding]:
    metric = ctx.formal["metric"]
    if metric not in METRICS:
        return [Finding(CM, "CM-0", NOT_ASSESSED, f"для метрики {metric} правило сверки данных с областью утверждения не задано")]
    scope = ctx.formal.get("scope")
    if scope is None:
        return [Finding(CM, "CM-1", NOT_ASSESSED,
                        "область утверждения (formal.scope) не задана: сверить данные с утверждением нечем, определённый вердикт не выдаётся")]
    sel = ctx.selection
    out = [Finding(CM, "CM-1", PASS, f"область утверждения: {sc.claimed(scope)}")]
    if sel.problems:
        out.append(Finding(CM, "CM-2", NOT_ASSESSED, f"область непригодна для метрики {metric}: " + "; ".join(sel.problems), blocks_calc=True))
        return out
    out.append(Finding(CM, "CM-2", PASS, "область пригодна для сравнения двух периодов одного ряда"))
    for rule, label, period, found, missing in (("CM-3", "период", scope["period"], sel.current, sel.gaps_current),
                                                ("CM-4", "базовый период", scope["base_period"], sel.base, sel.gaps_base)):
        if missing:
            lost = sum(sc.days(g) for g in missing)
            out.append(Finding(CM, rule, FAIL,
                               f"{label} {sc.span(period)} покрыт данными не полностью: наблюдений в нём {len(found)}, "
                               f"покрыто {sc.days(period) - lost} из {sc.days(period)} дней, нет данных за {', '.join(sc.span(g) for g in missing)}",
                               blocks_calc=True))
        else:
            out.append(Finding(CM, rule, PASS, f"{label} {sc.span(period)} покрыт: {', '.join(o['id'] for o in found)}"))
    crowded = [f"{label} — {len(found)}" for label, found in (("период", sel.current), ("базовый период", sel.base)) if len(found) > 1]
    if crowded:
        out.append(Finding(CM, "CM-5", NOT_ASSESSED,
                           f"в периоде несколько наблюдений ({'; '.join(crowded)}): правило сведения нескольких наблюдений к одному значению не задано",
                           blocks_calc=True))
    elif sel.single:
        out.append(Finding(CM, "CM-5", PASS, "в каждом периоде одно наблюдение, оно покрывает период целиком"))
    if sel.outside:
        out.append(Finding(CM, "CM-6", None, f"наблюдений набора вне области: {len(sel.outside)}, в расчёт они не входят"))
    if sel.single:
        out.append(Finding(CM, "CM-7", None, "данные покрывают область целиком; что область верно передаёт текст утверждения, подтверждает человек"))
    else:
        out.append(Finding(CM, "CM-7", None, sc.story(sel)))
    return out


# ---------- причинная интерпретация ----------

def rule_causal(ctx: Context) -> list[Finding]:
    claim, out = ctx.claim, []
    if claim["claim_type"] not in DIRECT_CLAIMS:
        out.append(Finding(CI, "CI-4", NOT_ASSESSED, f"тип утверждения {claim['claim_type']} вне области PROOF ENGINE"))
    if claim["hypothesis_ids"]:
        out.append(Finding(CI, "CI-2", NOT_ASSESSED, "утверждение привязано к гипотезам: причинная интерпретация вне области PROOF ENGINE"))
    text = claim["text"].casefold()
    hits = sum(1 for m in (*CAUSAL_MARKERS, *LEGAL_MARKERS) if m in text)
    if hits:
        out.append(Finding(CI, "CI-3", NOT_ASSESSED,
                           f"в тексте утверждения найдены причинные или оценочные формулировки (совпадений со списком: {hits}); "
                           "такое утверждение числовой пересчёт не подтверждает"))
    return out or [Finding(CI, "CI-1", NOT_APPLICABLE, "причинный вывод не делается: утверждение описывает величину, гипотезы не привязаны")]


# ---------- корректность формулы ----------

def rule_formula(ctx: Context) -> list[Finding]:
    formal = ctx.formal
    metric = formal["metric"]
    if metric not in METRICS:
        return [Finding(FC, "FC-1", NOT_ASSESSED, f"для метрики {metric} правило подбора входов в этой поставке не задано")]
    out = [Finding(FC, "FC-1", PASS, f"метрика {metric}: входы [текущий период, базовый период]")]
    if ctx.calc_value is None:
        if ctx.pair is None:
            why = f"входы расчёта не определены: {ctx.undetermined}"
            if ctx.calc_blockers:
                why += f" (правила {ctx.calc_blockers})"
        elif ctx.calc_error is not None:
            why = f"функция реестра отказала: {ctx.calc_error}"
        else:
            why = f"входы недопустимы по правилам {ctx.calc_blockers}"
        out.append(Finding(FC, "FC-2", NOT_ASSESSED, f"расчёт не выполнен; {why}"))
        return out
    out.append(Finding(FC, "FC-2", PASS, f"пересчёт функцией реестра: {ctx.calc_value} ({ctx.calc_unit})"))
    if canon_unit(formal["unit"]) != canon_unit(ctx.calc_unit):
        out.append(Finding(FC, "FC-3", FAIL, f"единица утверждения «{formal['unit']}» не совпадает с единицей результата «{ctx.calc_unit}»; "
                                             "величины в разных единицах не сравниваются"))
        return out
    out.append(Finding(FC, "FC-3", PASS, "единица утверждения совпадает с единицей результата"))
    if not well_formed(formal):
        out.append(Finding(FC, "FC-4", NOT_ASSESSED, f"формальная запись неполна для оператора {formal['operator']}"))
        return out
    ctx.value_verdict = satisfies(formal, ctx.calc_value)
    target = formal["interval"] if formal["operator"] == "in" else formal["value"]
    stated = f"{formal['operator']} {target} при допуске {formal['tolerance']}"
    out.append(Finding(FC, "FC-5", PASS, f"пересчёт удовлетворяет записи {stated}") if ctx.value_verdict
               else Finding(FC, "FC-5", FAIL, f"пересчёт не удовлетворяет записи {stated}"))
    return out


# Правила до расчёта и после него. Ось без правил получает not_assessed.
PRE_CALC_RULES = {SA: (rule_source,), DQ: (rule_data_quality,), SS: (rule_statistics,),
                  CM: (rule_coverage,), CI: (rule_causal,)}
POST_CALC_RULES = {FC: (rule_formula,)}


def run_rules(table: dict, ctx: Context) -> list[Finding]:
    return [f for axis in AXES for rule in table.get(axis, ()) for f in rule(ctx)]


def combine(findings: list[Finding]) -> dict[str, dict]:
    """Итог по каждой оси: наихудший результат, пояснения всех находок с идентификаторами правил."""
    axes = {}
    for axis in AXES:
        mine = [f for f in findings if f.axis == axis]
        rated = [f.result for f in mine if f.result is not None]
        if not rated:
            axes[axis] = {"result": NOT_ASSESSED, "note": "[нет правила] для оси не применено ни одно правило"}
            continue
        axes[axis] = {"result": max(rated, key=_RANK.__getitem__),
                      "note": "; ".join(f"[{f.rule}] {f.note}" for f in mine)}
    return axes


def decide(axes: dict[str, dict], value_verdict: bool | None) -> str:
    """Статус вердикта по осям. Прочтения (ST-1) проверяются до оценки осей, в engine.verify_claim."""
    clean = (PASS, NOT_APPLICABLE)
    others = all(axes[a]["result"] in clean for a in AXES if a != FC)
    if others and axes[FC]["result"] == PASS:                                    # ST-2
        return SUPPORTED
    if others and axes[FC]["result"] == FAIL and value_verdict is False:         # ST-3: расхождение установлено правилом FC-5
        return REFUTED
    return NON_IDENTIFIABLE                                                      # ST-4


def reading_axes(n: int) -> dict[str, dict]:
    note = f"[RD-1] ось не оценивалась: у утверждения {n} прочтения(й), прочтение выбирает человек"
    return {axis: {"result": NOT_ASSESSED, "note": note} for axis in AXES}
