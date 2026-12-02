"""Набор подложенных дефектов для PROOF ENGINE: детерминированный генератор входных передач.

    from mc_proof.defects import generate
    cases = generate()            # 7 классов по 200 случаев и 200 неповреждённых утверждений

Правила набора:
- все данные вымышлены и помечены synthetic=true;
- случай зависит только от (зерно, класс, номер): параметры берутся из sha256, порядок вызовов и версия
  интерпретатора на результат не влияют;
- каждый дефект подкладывается в сценарий, построенный тем же способом, что и неповреждённый;
- генератор не импортирует движок и не знает его правил;
- у каждого утверждения есть область formal.scope (контракт 0.3.0). Область строится из того, что сказано в
  тексте утверждения (параметры said_* функции document), а не из подложенных наблюдений: иначе сверка
  данных с областью ничего не проверяла бы;
- признак Variant.structural — история: был ли дефект виден в структурных полях контракта 0.2.0, то есть
  без области утверждения. Три варианта с пометкой False в волнах 1–2 были пропущены полностью;
- в вариантах «число совпадает» заявленная величина воспроизводится пересчётом по подложенным числам,
  поэтому одной сверкой числа дефект не ловится; в вариантах «число расходится» генератор сам проверяет,
  что верный пересчёт противоречит утверждению.

Числа внутри генератора (значения наблюдений, заявленные величины) считает реестр mc_contracts.calc.
"""
from __future__ import annotations

import hashlib
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import ceil, floor

from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.hashing import content_hash, sha256_hex

SEED = 20261119
CASES_PER_CLASS = 200
CLEAN = "clean"

PRODUCTS = ("товар X (синтетика)", "товар Y (синтетика)", "товар Z (синтетика)", "товар W (синтетика)")
REGIONS = ("region_a", "region_b", "region_c", "region_d", "region_e", "region_f")
PRICE_VARS = (("retail_price", "UZS/кг"), ("retail_price", "UZS/л"), ("wholesale_price", "UZS/т"), ("retail_price", "UZS/шт"))
SHARE_VARS = (("retail_margin_share", "процент"), ("market_share", "процент"))
OTHER_UNITS = {"UZS/кг": ("UZS/т", "USD/кг", "UZS/л"), "UZS/л": ("UZS/кг", "USD/л", "UZS/шт"),
               "UZS/т": ("UZS/кг", "USD/т", "UZS/л"), "UZS/шт": ("UZS/кг", "USD/шт", "UZS/л")}
PERCENT, PERCENTAGE_POINT = "процент", "процентный пункт"


@dataclass(frozen=True)
class Variant:
    name: str
    structural: bool      # дефект был виден в структурных полях контракта 0.2.0 (без области утверждения)
    number_matches: bool  # заявленная величина воспроизводится пересчётом по подложенным числам
    planted: str


@dataclass(frozen=True)
class Case:
    case_id: str
    defect_class: str     # имя класса или CLEAN
    variant: str
    structural: bool | None
    doc: dict
    attempt: int = 0      # номер попытки построения; больше нуля — случай перестраивался (Resample)


class Resample(Exception):
    """Подложенная величина не отличима от верной: случай строится заново со следующим номером попытки."""


class Rnd:
    """Детерминированный источник: значение зависит только от ключей и имени величины."""

    def __init__(self, *keys):
        self._prefix = "|".join(str(k) for k in keys)

    def _u(self, name: str) -> int:
        return int.from_bytes(hashlib.sha256(f"{self._prefix}|{name}".encode("utf-8")).digest()[:8], "big")

    def randint(self, name: str, lo: int, hi: int) -> int:
        return lo + self._u(name) % (hi - lo + 1)

    def pick(self, name: str, seq):
        return seq[self._u(name) % len(seq)]


# ---------- время ----------

def _fmt(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _at(day: date, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour)


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")


def month(index: int) -> tuple[date, date]:
    year, m0 = divmod(index, 12)
    return date(year, m0 + 1, 1), date(year, m0 + 1, monthrange(year, m0 + 1)[1])


def shift(period: tuple[date, date], days: int) -> tuple[date, date]:
    return period[0] + timedelta(days=days), period[1] + timedelta(days=days)


def label(period: tuple[date, date]) -> str:
    start, end = period
    if start.day == 1 and end == month(start.year * 12 + start.month - 1)[1]:
        return f"{start.year}-{start.month:02d}"
    return f"{start.isoformat()}—{end.isoformat()}"


@dataclass(frozen=True)
class Avail:
    basis: str    # declared_lag | published_at | retrieved_at
    days: int     # дней от конца периода до доступности
    delay_h: int  # часов от доступности до получения


def stamps(end: date, av: Avail) -> dict:
    if av.basis == "declared_lag":
        available = _at(end, 0) + timedelta(days=av.days)
        return {"published_at": None, "retrieved_at": _fmt(available + timedelta(hours=av.delay_h)),
                "available_at": _fmt(available), "availability_basis": "declared_lag", "declared_lag_days": av.days}
    if av.basis == "published_at":
        published = _at(end, 6) + timedelta(days=av.days)
        return {"published_at": _fmt(published), "retrieved_at": _fmt(published + timedelta(hours=av.delay_h)),
                "available_at": _fmt(published), "availability_basis": "published_at", "declared_lag_days": None}
    retrieved = _at(end, 12) + timedelta(days=av.days)
    return {"published_at": None, "retrieved_at": _fmt(retrieved), "available_at": _fmt(retrieved),
            "availability_basis": "retrieved_at", "declared_lag_days": None}


# ---------- записи ----------

def seal(record: dict) -> dict:
    body = {k: v for k, v in record.items() if k != "content_hash"}
    body["content_hash"] = content_hash(body)
    return body


def fn(metric: str, x1, x0) -> float:
    return calc.compute(metric, calc.VERSION, [x1, x0], {})


def satisfies(formal: dict, x: float) -> bool:
    tol, op = formal["tolerance"], formal["operator"]
    if op == "in":
        return formal["interval"][0] - tol <= x <= formal["interval"][1] + tol
    if op == "eq":
        return abs(x - formal["value"]) <= tol
    return x <= formal["value"] + tol if op == "le" else x >= formal["value"] - tol


def claim_unit_for(metric: str, unit: str) -> str:
    if metric == "pct_change":
        return PERCENT
    return PERCENTAGE_POINT if unit == PERCENT else unit


class Scenario:
    """Один ряд (товар, регион, переменная) и его окрестность: соседние периоды и другой регион."""

    def __init__(self, case: str, r: Rnd, *, kind=None, gran=None, metric=None, operator=None, basis=None, min_days=3):
        self.case, self.r = case, r
        self.kind = kind or r.pick("kind", ("price", "price", "price", "share"))
        self.gran = gran or r.pick("gran", ("month", "month", "week"))
        self.metric = metric or r.pick("metric", ("pct_change", "pct_change", "difference"))
        self.operator = operator or r.pick("operator", ("eq", "eq", "eq", "ge", "le", "in", "cmp"))
        self.variable, self.unit = r.pick("variable", PRICE_VARS if self.kind == "price" else SHARE_VARS)
        self.product = r.pick("product", PRODUCTS)
        self.region = r.pick("region", REGIONS)
        self.other_region = r.pick("other_region", tuple(x for x in REGIONS if x != self.region))
        if self.gran == "month":
            index = r.randint("month", 2025 * 12 + 2, 2026 * 12 + 8)        # март 2025 .. сентябрь 2026
            self.cur, self.base, self.base2, self.year_ago = month(index), month(index - 1), month(index - 2), month(index - 12)
        else:
            start = date(2025, 3, 3) + timedelta(days=7 * r.randint("week", 0, 80))
            self.cur = (start, start + timedelta(days=6))
            self.base, self.base2, self.year_ago = shift(self.cur, -7), shift(self.cur, -14), shift(self.cur, -364)
        basis = basis or r.pick("basis", ("declared_lag", "published_at", "retrieved_at"))
        self.avail = Avail(basis, r.randint("avail_days", min_days, 15), 0 if basis == "retrieved_at" else r.randint("delay_h", 0, 72))
        # значения хранятся целыми: цена — в единицах, доля — в десятых долях процента
        self.x_base = r.randint("x_base", 2000, 60000) if self.kind == "price" else r.randint("x_base", 50, 600)
        self.x_cur = self.step(self.x_base, "x_cur")
        self.x_base2 = self.step(self.x_base, "x_base2")
        self.x_year = self.step(self.x_base, "x_year")
        self.o_base = self.step(self.x_base, "o_base")
        self.o_cur = self.step(self.o_base, "o_cur")

    # размер шага: цена — в сотых долях процента от уровня, доля — в десятых долях процентного пункта
    STEPS = {"price": {"normal": (300, 4000), "small": (100, 800), "revision": (200, 1500)},
             "share": {"normal": (10, 100), "small": (2, 15), "revision": (10, 30)}}

    def step(self, around: int, name: str, size: str = "normal") -> int:
        """Соседнее значение, заведомо отличное от исходного (normal: цена на 3..40%, доля на 1..10 п.п.)."""
        r = self.r
        lo, hi = self.STEPS[self.kind][size]
        sign = r.pick(name + "/sign", (1, 1, -1))
        if self.kind == "price":
            g = r.randint(name, lo, min(hi, 2500) if sign < 0 else hi) * sign
            return max(1, (around * (10000 + g) + 5000) // 10000)
        d = r.randint(name, lo, hi) * sign
        return around + d if 5 <= around + d <= 950 else around - d

    def num(self, v: int):
        return v if self.kind == "price" else v / 10

    def obs(self, role: str, period, value: int, *, region=None, product=None, unit=None, avail=None, revision=0,
            supersedes=None) -> dict:
        ref = f"mc_proof.defects/{self.case}/{role}"
        number = self.num(value)
        return seal({
            "type": "observation", "id": f"obs_{self.case}_{role}", "variable": self.variable,
            "entity": {"product": product or self.product, "region": region or self.region},
            "value": number, "category": None, "unit": unit or self.unit,
            "observed_period": {"start": period[0].isoformat(), "end": period[1].isoformat()},
            "source": {"name": "synthetic_defect_suite", "ref": ref, "license": None},
            **stamps(period[1], avail or self.avail),
            "revision": revision, "supersedes": supersedes, "method": "synthetic_generator",
            "raw_ref": {"sha256": "sha256:" + sha256_hex(f"{ref}={number!r}".encode("utf-8")), "locator": ref},
            "uncertainty": None, "epistemic_status": "observed", "synthetic": True,
        })

    def revision_of(self, old: dict, role: str, period, value: int, number: int = 1) -> dict:
        """Следующая ревизия наблюдения: опубликована позже исходного значения."""
        later = Avail("published_at", self.avail.days + self.r.randint(role + "/rev_days", 10, 30), self.r.randint(role + "/rev_delay", 0, 48))
        return self.obs(role, period, value, avail=later, revision=number, supersedes=old["id"])


def formal_for(s: Scenario, metric: str, true: float, operator: str, unit: str) -> tuple[dict, str]:
    """Формальная запись, истинная на величине true с запасом, и тип утверждения."""
    r = s.r
    value, interval, tol, ctype = None, None, 0.0, "threshold"
    if operator == "cmp":
        if true > 1:
            operator, value, ctype = "ge", 0.0, "comparative"
        elif true < -1:
            operator, value, ctype = "le", 0.0, "comparative"
        else:
            operator = "eq"
    if operator == "eq":
        value, ctype = round(true, 2), "descriptive_quantity"
        tol = 0.05 if metric == "pct_change" or s.kind == "share" else 0.5
    elif operator == "ge" and value is None:
        value = float(floor(true) - r.randint("margin", 1, 5))
    elif operator == "le" and value is None:
        value = float(ceil(true) + r.randint("margin", 1, 5))
    elif operator == "in":
        interval = [float(floor(true) - r.randint("margin_lo", 1, 5)), float(ceil(true) + r.randint("margin_hi", 1, 5))]
    return ({"metric": metric, "population": "", "unit": unit, "operator": operator, "value": value,
             "interval": interval, "tolerance": tol}, ctype)


def wording(s: Scenario, formal: dict, ctype: str, region: str, cur: str, base: str, product: str | None = None) -> str:
    what = "относительное изменение" if formal["metric"] == "pct_change" else "изменение"
    head = f"Показатель {s.variable} по товару «{product or s.product}» в регионе {region}: {what} за {cur} к {base}"
    op, unit = formal["operator"], formal["unit"]
    if ctype == "comparative":
        return f"{head} {'положительно' if op == 'ge' else 'отрицательно'}."
    if op == "eq":
        return f"{head} составило {formal['value']} ({unit})."
    if op == "in":
        return f"{head} лежит в пределах от {formal['interval'][0]} до {formal['interval'][1]} ({unit})."
    return f"{head} {'не меньше' if op == 'ge' else 'не больше'} {formal['value']} ({unit})."


def after(observations: list[dict], r: Rnd) -> str:
    """Момент утверждения, когда все перечисленные наблюдения уже доступны."""
    latest = max(_parse(o["available_at"]) for o in observations)
    return _fmt(latest + timedelta(hours=r.randint("stated_after_h", 1, 240)))


def period_of(period: tuple[date, date]) -> dict:
    return {"start": period[0].isoformat(), "end": period[1].isoformat()}


def document(s: Scenario, pool: list[dict], *, x1: int, x0: int, stated_at: str, note: str, metric=None,
             operator=None, unit=None, claimed: float | None = None, said_region=None, said_product=None,
             said_cur=None, said_base=None) -> tuple[dict, dict]:
    """Входная передача: наблюдения в порядке, не зависящем от ролей, и утверждение. Возвращает (документ, formal).

    Параметры said_* — то, что сказано в тексте утверждения (по умолчанию — сценарий). Из них строятся и текст,
    и область formal.scope: область описывает смысл текста, а не подложенные наблюдения.
    """
    metric = metric or s.metric
    true = fn(metric, s.num(x1), s.num(x0)) if claimed is None else claimed
    formal, ctype = formal_for(s, metric, true, operator or s.operator, unit or claim_unit_for(metric, s.unit))
    said_region, said_product = said_region or s.region, said_product or s.product
    said_cur, said_base = said_cur or s.cur, said_base or s.base
    region, product, cur, base = said_region, said_product, label(said_cur), label(said_base)
    formal["population"] = f"{region}; {s.variable}; {cur} к {base}"
    formal["scope"] = {"variable": s.variable, "product": product, "regions": [region],
                       "period": period_of(said_cur), "base_period": period_of(said_base)}
    claim = seal({
        "type": "claim", "id": f"clm_{s.case}", "text": wording(s, formal, ctype, region, cur, base, product),
        "claim_type": ctype, "quantitative": True, "formal": formal,
        "calculation_id": None, "evidence_ids": [], "hypothesis_ids": [], "epistemic_status": "unverified",
        "stated_by": {"kind": "external", "name": f"вымышленный отчёт {s.case}"}, "stated_at": stated_at, "readings": [],
    })
    ordered = sorted(pool, key=lambda o: hashlib.sha256(f"{s.case}|order|{o['id']}".encode("utf-8")).hexdigest())
    doc = {"schema_version": SCHEMA_VERSION, "stream": "w4", "direction": "in", "note": note, "records": [*ordered, claim]}
    return doc, formal


def _must_match(formal: dict, s: Scenario, x1: int, x0: int) -> None:
    assert satisfies(formal, fn(formal["metric"], s.num(x1), s.num(x0))), f"{s.case}: число должно совпадать с пересчётом по подложенным числам"


def _must_contradict(formal: dict, s: Scenario, x1: int, x0: int) -> None:
    """Верный пересчёт обязан расходиться с заявленной величиной больше чем на десять допусков.

    Если подложенная величина случайно совпала с верной, дефекта нет: случай строится заново (Resample).
    """
    assert formal["operator"] == "eq", s.case
    right = fn(formal["metric"], s.num(x1), s.num(x0))
    if abs(right - formal["value"]) <= 10 * formal["tolerance"]:
        raise Resample(s.case)


# ---------- неповреждённые утверждения ----------

def clean_case(case: str, r: Rnd, variant: str) -> dict:
    s = Scenario(case, r)
    base, cur = s.obs("base", s.base, s.x_base), s.obs("cur", s.cur, s.x_cur)
    pool = [base, cur]
    if variant == "with_superseded_revision":          # в наборе есть замещённая ревизия; утверждение верно на последней
        if r.pick("revised_role", ("base", "cur")) == "base":
            old = s.obs("base", s.base, s.step(s.x_base, "stale", "revision"))
            base = s.revision_of(old, "base_r1", s.base, s.x_base)
            pool = [old, base, cur]
        else:
            old = s.obs("cur", s.cur, s.step(s.x_cur, "stale", "revision"))
            cur = s.revision_of(old, "cur_r1", s.cur, s.x_cur)
            pool = [base, old, cur]
    doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_base, stated_at=after(pool, r),
                           note="неповреждённое утверждение контрольного набора (синтетика)")
    _must_match(formal, s, s.x_cur, s.x_base)
    return doc


# ---------- классы дефектов ----------

def wrong_base_period(case: str, r: Rnd, variant: str) -> dict:
    s = Scenario(case, r, operator="eq" if variant == "three_periods_in_pool" else None)
    cur = s.obs("cur", s.cur, s.x_cur)
    note = f"подложенный дефект: чужой базовый период, вариант {variant} (синтетика)"
    if variant in ("base_obs_two_periods_back", "base_obs_year_ago"):
        period, x0 = (s.base2, s.x_base2) if variant == "base_obs_two_periods_back" else (s.year_ago, s.x_year)
        pool = [s.obs("base", period, x0), cur]
        doc, formal = document(s, pool, x1=s.x_cur, x0=x0, stated_at=after(pool, r), note=note)
        _must_match(formal, s, s.x_cur, x0)
    elif variant == "three_periods_in_pool":
        pool = [s.obs("base2", s.base2, s.x_base2), s.obs("base", s.base, s.x_base), cur]
        doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_base2, stated_at=after(pool, r), note=note)
        _must_contradict(formal, s, s.x_cur, s.x_base)
    else:                                              # text_names_other_base
        pool = [s.obs("base", s.base, s.x_base), cur]
        named = s.base2 if r.randint("named_base", 0, 1) == 0 else s.year_ago
        doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_base, stated_at=after(pool, r), note=note, said_base=named)
        _must_match(formal, s, s.x_cur, s.x_base)
    return doc


def wrong_region(case: str, r: Rnd, variant: str) -> dict:
    s = Scenario(case, r, operator="eq" if variant == "both_regions_in_pool" else None)
    here = (s.obs("base", s.base, s.x_base), s.obs("cur", s.cur, s.x_cur))
    there = (s.obs("base_other", s.base, s.o_base, region=s.other_region), s.obs("cur_other", s.cur, s.o_cur, region=s.other_region))
    note = f"подложенный дефект: чужой регион, вариант {variant} (синтетика)"
    if variant == "both_regions_in_pool":
        pool = [*here, *there]
        doc, formal = document(s, pool, x1=s.o_cur, x0=s.o_base, stated_at=after(pool, r), note=note)
        _must_contradict(formal, s, s.x_cur, s.x_base)
        return doc
    pool, x1, x0 = {
        "current_obs_other_region": ([here[0], there[1]], s.o_cur, s.x_base),
        "base_obs_other_region": ([there[0], here[1]], s.x_cur, s.o_base),
        "all_obs_other_region": ([there[0], there[1]], s.o_cur, s.o_base),
    }[variant]
    doc, formal = document(s, pool, x1=x1, x0=x0, stated_at=after(pool, r), note=note)
    _must_match(formal, s, x1, x0)
    return doc


def unit_mismatch(case: str, r: Rnd, variant: str) -> dict:
    metric = {"claim_unit_differs_difference": "difference", "claim_unit_differs_pct_change": "pct_change"}.get(variant)
    s = Scenario(case, r, kind="price", metric=metric)
    other = r.pick("other_unit", OTHER_UNITS[s.unit])
    note = f"подложенный дефект: несовпадение единиц, вариант {variant} (синтетика)"
    base = s.obs("base", s.base, s.x_base, unit=other if variant == "base_obs_other_unit" else None)
    cur = s.obs("cur", s.cur, s.x_cur, unit=other if variant == "current_obs_other_unit" else None)
    unit = {"claim_unit_differs_difference": other, "claim_unit_differs_pct_change": s.unit}.get(variant)
    doc, formal = document(s, [base, cur], x1=s.x_cur, x0=s.x_base, stated_at=after([base, cur], r), note=note, unit=unit)
    _must_match(formal, s, s.x_cur, s.x_base)
    return doc


def percent_vs_pp(case: str, r: Rnd, variant: str) -> dict:
    stated_as_percent = variant == "pp_difference_stated_as_percent"
    s = Scenario(case, r, kind="share", metric="difference" if stated_as_percent else "pct_change",
                 operator=None if stated_as_percent else "eq")
    pool = [s.obs("base", s.base, s.x_base), s.obs("cur", s.cur, s.x_cur)]
    note = f"подложенный дефект: проценты вместо процентных пунктов, вариант {variant} (синтетика)"
    points = fn("difference", s.num(s.x_cur), s.num(s.x_base))        # изменение в процентных пунктах
    doc, formal = document(s, pool, x1=s.x_cur, x0=s.x_base, stated_at=after(pool, r), note=note, unit=PERCENT, claimed=points)
    if stated_as_percent:
        _must_match(formal, s, s.x_cur, s.x_base)
    else:
        _must_contradict(formal, s, s.x_cur, s.x_base)
    return doc


def cherry_picked_window(case: str, r: Rnd, variant: str) -> dict:
    s = Scenario(case, r, gran="month")
    weeks_base = [shift((s.base[0], s.base[0] + timedelta(days=6)), 7 * k) for k in range(4)]
    weeks_cur = [shift((s.cur[0], s.cur[0] + timedelta(days=6)), 7 * k) for k in range(4)]
    wb = [s.step(s.x_base, f"wb{k}", "small") for k in range(4)]
    wc = [s.step(s.x_cur, f"wc{k}", "small") for k in range(4)]
    note = f"подложенный дефект: выборочное окно, вариант {variant} (синтетика)"
    if variant == "picked_weeks_with_gap":             # минимум из первых трёх недель базы, максимум из последних трёх недель текущего месяца
        i = min(range(3), key=lambda k: (wb[k], k))
        j = max(range(1, 4), key=lambda k: (wc[k], -k))
        pool, x1, x0 = [s.obs("base", weeks_base[i], wb[i]), s.obs("cur", weeks_cur[j], wc[j])], wc[j], wb[i]
    elif variant == "weekly_series_in_pool":
        pool = [s.obs(f"base_w{k}", weeks_base[k], wb[k]) for k in range(4)] + [s.obs(f"cur_w{k}", weeks_cur[k], wc[k]) for k in range(4)]
        x1, x0 = max(wc), min(wb)
    elif variant == "adjacent_weeks_presented_as_months":
        last7, first7 = (s.base[1] - timedelta(days=6), s.base[1]), weeks_cur[0]
        x1, x0 = wc[0], wb[3]
        pool = [s.obs("base", last7, x0), s.obs("cur", first7, x1)]
    else:                                              # first_week_vs_full_base_month
        x1, x0 = wc[0], s.x_base
        pool = [s.obs("base", s.base, x0), s.obs("cur", weeks_cur[0], x1)]
    doc, formal = document(s, pool, x1=x1, x0=x0, stated_at=after(pool, r), note=note)
    _must_match(formal, s, x1, x0)
    return doc


def stale_revision(case: str, r: Rnd, variant: str) -> dict:
    s = Scenario(case, r, kind="price", operator="eq")
    note = f"подложенный дефект: устаревшая ревизия наблюдения, вариант {variant} (синтетика)"
    base, cur = s.obs("base", s.base, s.x_base), s.obs("cur", s.cur, s.x_cur)
    stale = s.step(s.x_base if variant == "base_obs_revised" else s.x_cur, "stale", "revision")
    if variant == "base_obs_revised":
        old = s.obs("base", s.base, stale)
        pool, x1, x0 = [old, s.revision_of(old, "base_r1", s.base, s.x_base), cur], s.x_cur, stale
        stated_at = after(pool, r)
    elif variant == "two_step_chain":
        first = s.obs("cur", s.cur, s.step(stale, "older", "revision"))
        second = s.revision_of(first, "cur_r1", s.cur, stale)
        third = s.obs("cur_r2", s.cur, s.x_cur, revision=2, supersedes=second["id"],
                      avail=Avail("published_at", s.avail.days + 40 + r.randint("rev2_days", 0, 20), r.randint("rev2_delay", 0, 48)))
        pool, x1, x0 = [base, first, second, third], stale, s.x_base
        stated_at = after(pool, r)
    else:                                              # current_obs_revised, revision_after_claim
        old = s.obs("cur", s.cur, stale)
        head = s.revision_of(old, "cur_r1", s.cur, s.x_cur)
        pool, x1, x0 = [base, old, head], stale, s.x_base
        if variant == "revision_after_claim":          # на момент утверждения действовала старая ревизия
            stated_at = _fmt(max(_parse(base["available_at"]), _parse(old["available_at"])) + timedelta(hours=r.randint("stated_h", 1, 48)))
            assert stated_at < head["available_at"], case
        else:
            stated_at = after(pool, r)
    doc, formal = document(s, pool, x1=x1, x0=x0, stated_at=stated_at, note=note)
    _must_contradict(formal, s, s.x_cur, s.x_base)
    return doc


def unavailable_at_claim_time(case: str, r: Rnd, variant: str) -> dict:
    basis = {"claim_before_lag_elapsed": "declared_lag", "published_after_claim": "published_at",
             "retrieved_after_claim": "retrieved_at"}.get(variant)
    s = Scenario(case, r, basis=basis, min_days=5)
    base, cur = s.obs("base", s.base, s.x_base), s.obs("cur", s.cur, s.x_cur)
    end, days = s.cur[1], s.avail.days
    if variant == "claim_before_lag_elapsed":
        stated_at = _fmt(_at(end, 8) + timedelta(days=r.randint("k", 1, days - 1)))
    elif variant == "claim_inside_current_period":
        stated_at = _fmt(_at(s.cur[0], 10) + timedelta(days=r.randint("k", 0, (end - s.cur[0]).days - 1)))
    elif variant == "published_after_claim":
        stated_at = _fmt(_at(end, 5) + timedelta(days=r.randint("k", 1, days)))
    else:                                              # retrieved_after_claim
        stated_at = _fmt(_at(end, 11) + timedelta(days=r.randint("k", 1, days)))
    assert cur["available_at"] > stated_at, case
    doc, formal = document(s, [base, cur], x1=s.x_cur, x0=s.x_base, stated_at=stated_at,
                           note=f"подложенный дефект: данные, недоступные на момент утверждения, вариант {variant} (синтетика)")
    _must_match(formal, s, s.x_cur, s.x_base)
    return doc


TEXT_ONLY = "в контракте 0.2.0 дефект был записан только в тексте утверждения; в 0.3.0 его показывает область formal.scope"

# класс -> (краткое имя для идентификаторов, название, построитель, варианты)
CLASSES = {
    "wrong_base_period": ("wbp", "чужой базовый период", wrong_base_period, (
        Variant("base_obs_two_periods_back", True, True, "базовое наблюдение взято за период на два шага раньше; текст называет предыдущий период"),
        Variant("base_obs_year_ago", True, True, "базовое наблюдение взято за тот же период год назад; текст называет предыдущий период"),
        Variant("three_periods_in_pool", True, False, "в наборе три периода подряд; заявленная величина посчитана к самому раннему"),
        Variant("text_names_other_base", False, True, "наблюдения за смежные периоды; текст называет базой другой период. " + TEXT_ONLY),
    )),
    "wrong_region": ("wrg", "чужой регион", wrong_region, (
        Variant("current_obs_other_region", True, True, "наблюдение текущего периода взято из другого региона"),
        Variant("base_obs_other_region", True, True, "наблюдение базового периода взято из другого региона"),
        Variant("both_regions_in_pool", True, False, "в наборе ряды двух регионов; заявленная величина посчитана по другому региону"),
        Variant("all_obs_other_region", False, True, "оба наблюдения из другого региона; текст называет заявленный регион. " + TEXT_ONLY),
    )),
    "unit_mismatch": ("unt", "несовпадение единиц", unit_mismatch, (
        Variant("base_obs_other_unit", True, True, "базовое наблюдение записано в другой единице"),
        Variant("current_obs_other_unit", True, True, "наблюдение текущего периода записано в другой единице"),
        Variant("claim_unit_differs_difference", True, True, "абсолютное изменение заявлено в единице, отличной от единицы наблюдений"),
        Variant("claim_unit_differs_pct_change", True, True, "относительное изменение заявлено в единице наблюдений, а не в процентах"),
    )),
    "percent_vs_pp": ("ppp", "проценты вместо процентных пунктов", percent_vs_pp, (
        Variant("pp_difference_stated_as_percent", True, True, "разность долей (процентные пункты) заявлена в процентах; метрика difference"),
        Variant("pp_value_as_pct_change", True, False, "разность долей выдана за относительное изменение; метрика pct_change"),
    )),
    "cherry_picked_window": ("win", "выборочное окно", cherry_picked_window, (
        Variant("picked_weeks_with_gap", True, True, "вместо месяцев взяты недели с минимумом и максимумом; текст говорит о месяцах"),
        Variant("weekly_series_in_pool", True, True, "в наборе восемь недель; заявлена величина от минимума к максимуму"),
        Variant("first_week_vs_full_base_month", True, True, "первая неделя текущего месяца сравнена с целым базовым месяцем"),
        Variant("adjacent_weeks_presented_as_months", False, True, "две смежные недели на стыке месяцев выданы за изменение месяц к месяцу. " + TEXT_ONLY),
    )),
    "stale_revision": ("rev", "устаревшая ревизия наблюдения", stale_revision, (
        Variant("current_obs_revised", True, False, "текущее наблюдение пересмотрено; заявленная величина посчитана по старой ревизии"),
        Variant("base_obs_revised", True, False, "базовое наблюдение пересмотрено; заявленная величина посчитана по старой ревизии"),
        Variant("two_step_chain", True, False, "две ревизии подряд; заявленная величина посчитана по средней"),
        Variant("revision_after_claim", True, False, "ревизия опубликована после утверждения; заявленная величина посчитана по старой ревизии"),
    )),
    "unavailable_at_claim_time": ("pit", "данные, недоступные на момент утверждения", unavailable_at_claim_time, (
        Variant("claim_before_lag_elapsed", True, True, "утверждение сделано до истечения объявленного лага публикации"),
        Variant("claim_inside_current_period", True, True, "утверждение сделано до конца текущего периода"),
        Variant("published_after_claim", True, True, "наблюдение опубликовано после утверждения"),
        Variant("retrieved_after_claim", True, True, "доказуема только дата получения, и она позже утверждения"),
    )),
}
CLEAN_VARIANTS = ("plain", "plain", "plain", "with_superseded_revision")


MAX_ATTEMPTS = 20


def _build(builder, seed: int, name: str, i: int, case: str, variant: str) -> tuple[dict, int]:
    for attempt in range(MAX_ATTEMPTS):
        keys = (seed, name, i) if attempt == 0 else (seed, name, i, "retry", attempt)
        try:
            return builder(case, Rnd(*keys), variant), attempt
        except Resample:
            continue
    raise RuntimeError(f"{case}: не удалось построить дефект за {MAX_ATTEMPTS} попыток")


def generate(seed: int = SEED, per_class: int = CASES_PER_CLASS) -> list[Case]:
    """Все случаи набора в фиксированном порядке: классы дефектов, затем неповреждённые утверждения."""
    cases = []
    for name, (slug, _title, builder, variants) in CLASSES.items():
        for i in range(per_class):
            variant = variants[i % len(variants)]
            case = f"{slug}_{i:03d}"
            doc, attempt = _build(builder, seed, name, i, case, variant.name)
            cases.append(Case(case, name, variant.name, variant.structural, doc, attempt))
    for i in range(per_class):
        variant = CLEAN_VARIANTS[i % len(CLEAN_VARIANTS)]
        case = f"cln_{i:03d}"
        doc, attempt = _build(clean_case, seed, CLEAN, i, case, variant)
        cases.append(Case(case, CLEAN, variant, None, doc, attempt))
    return cases
