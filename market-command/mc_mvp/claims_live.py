"""F5 «Проверка своего утверждения»: форма специалиста -> замороженный PROOF ENGINE на реальном индексе.

Специалист выбирает товар из каталога, период A (о котором говорится в утверждении) и период B (с чем
сравнивается), направление, величину и единицу. Модуль превращает форму в формальную запись утверждения и
отдаёт её замороженному движку (`mc_proof.engine.verify_document`), не повторяя его логики: подбор входов,
оси, расчёт и вердикт — функции ядра. Данные — реальный снимок набора 1329 (siat.stat.uz), передача W1.

Границы честно: вердикт относится только к числу; текст утверждения формируется из полей формы (свободного
текста нет), поэтому правило CI-3 движка текст не оценивает; момент утверждения принимается равным моменту
получения снимка, поэтому правило DQ-3 (данные не позже утверждения) здесь выполняется по построению.
Ошибка пользователя (поле вне допустимого) — отказ с причиной, а не исключение.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from mc_contracts import SCHEMA_VERSION
from mc_proof import VERSION as PROOF_VERSION
from mc_proof import axes as ax
from mc_proof import scope as sc
from mc_proof.engine import EngineError, InputError, load_trusted, select_inputs, seal, verify_document
from mc_proof.real_claims import months

from . import CORE_TAG, VERSION
from .provenance import ROOT, provenance

OBS_PATH = "handoffs/w1/siat_1329_observations.json"
FREEZE_PATH = "protocol/freeze/core_freeze_1_0.json"
VARIABLE = "retail_price_stores"

PERCENT = ax.PERCENT                      # единица «процент» -> метрика pct_change
MAX_SPAN_MONTHS = 12
LIMITS = {
    "percent": {"magnitude": (0.0, 1000.0), "tolerance": (0.0, 10.0)},
    "absolute": {"magnitude": (0.0, 10_000_000.0), "tolerance": (0.0, 1000.0)},
}
DIRECTIONS = ("up", "down", "same")
QUALIFIERS = ("about", "at_least", "at_most")
FIELD_IDS = ("product", "region", "period_a", "period_a_to", "period_b", "period_b_to",
             "direction", "magnitude", "unit", "qualifier", "tolerance")

STATUS_RU = {
    ax.SUPPORTED: "Число подтверждается пересчётом в пределах перечисленных ограничений",
    ax.REFUTED: "Число расходится с пересчётом по данным области утверждения",
    ax.NON_IDENTIFIABLE: "Определённый вердикт невозможен: данных или оснований недостаточно",
    ax.DEPENDS_ON_READING: "Зависит от прочтения утверждения",
}
DISCLAIMER = ("Вердикт относится только к числовой величине по данным снимка; это не правовая квалификация, "
              "причины изменения цен не оцениваются. Подлинность источника проверена как совпадение с передачей W1, "
              "сырой файл siat.stat.uz движок не открывал.")


# ---------- снимок данных ----------

@lru_cache(maxsize=1)
def _snapshot() -> dict:
    path = ROOT / OBS_PATH
    doc = json.loads(path.read_text(encoding="utf-8"))
    by_product: dict[str, list[dict]] = {}
    for rec in doc["records"]:
        if rec.get("type") == "observation" and rec["variable"] == VARIABLE:
            by_product.setdefault(rec["entity"]["product"], []).append(rec)
    everything = [o for obs in by_product.values() for o in obs]
    regions = sorted({o["entity"]["region"] for o in everything})
    info = {}
    for name, obs in sorted(by_product.items()):
        numeric = [o for o in obs if o["value"] is not None]
        have = sorted({o["observed_period"]["start"][:7] for o in numeric})
        units = Counter(o["unit"] for o in numeric)
        info[name] = {"unit": units.most_common(1)[0][0], "first": have[0], "last": have[-1], "n_obs": len(numeric),
                      "months": have}
    return {"trusted": load_trusted(str(path)), "by_product": by_product, "regions": regions, "info": info,
            "first": min(o["observed_period"]["start"][:7] for o in everything),
            "last": max(o["observed_period"]["end"][:7] for o in everything),
            "stated_at": max(o["available_at"] for o in everything)}


# ---------- форма ----------

UZ_NOTE = "Узбекский текст (латиница, официальная орфография) не вычитан носителем языка"

# Подсказки RU/UZ к полям и значениям. UZ — латиница по официальной орфографии (oʻ, gʻ, ʼ); не вычитано носителем.
TEXTS = {
    "product": {
        "ru": ("Товар", "Выберите товар из каталога. Цена — средняя по стране из открытой статистики; в списке только то, что есть в снимке."),
        "uz": ("Mahsulot", "Katalogdan mahsulotni tanlang. Narx — ochiq statistikadagi respublika boʻyicha oʻrtacha narx; roʻyxatda faqat snimokdagi mahsulotlar bor.")},
    "region": {
        "ru": ("Регион", "Сейчас в снимке только средние цены по стране."),
        "uz": ("Hudud", "Hozircha snimokda faqat respublika boʻyicha oʻrtacha narxlar bor.")},
    "period_a": {
        "ru": ("Период A: первый месяц", "Период, о котором говорится в утверждении. Формат ГГГГ-ММ, например 2026-10."),
        "uz": ("A davr: birinchi oy", "Tasdiqda tilga olingan davr. Format YYYY-MM, masalan 2026-10.")},
    "period_a_to": {
        "ru": ("Период A: последний месяц", "Нужен, только если период длиннее одного месяца (не более 12 месяцев)."),
        "uz": ("A davr: oxirgi oy", "Faqat davr bir oydan uzun boʻlsa kerak (12 oydan oshmasin).")},
    "period_b": {
        "ru": ("Период B (база сравнения): первый месяц", "С каким периодом сравнивается утверждение. Не должен пересекаться с периодом A."),
        "uz": ("B davr (taqqoslash bazasi): birinchi oy", "Tasdiq qaysi davr bilan taqqoslanadi. A davr bilan kesishmasligi kerak.")},
    "period_b_to": {
        "ru": ("Период B: последний месяц", "Нужен, только если база длиннее одного месяца (не более 12 месяцев)."),
        "uz": ("B davr: oxirgi oy", "Faqat baza bir oydan uzun boʻlsa kerak (12 oydan oshmasin).")},
    "direction": {
        "ru": ("Направление", "Что утверждается про цену в периоде A по сравнению с периодом B."),
        "uz": ("Yoʻnalish", "A davrda narx B davrga nisbatan qanday oʻzgargani tasdiqlanmoqda.")},
    "magnitude": {
        "ru": ("Величина изменения", "Число без знака (знак задаёт направление). Для «не изменилась» — 0. Проценты: 0–1000, снижение не больше 100."),
        "uz": ("Oʻzgarish miqdori", "Belgisiz son (belgini yoʻnalish beradi). «Oʻzgarmadi» uchun — 0. Foiz: 0–1000, kamayish 100 dan oshmaydi.")},
    "unit": {
        "ru": ("Единица", "Процент или сумы в единице товара (сум/кг, сум/л, сум/10 шт)."),
        "uz": ("Birlik", "Foiz yoki mahsulot birligidagi soʻm (soʻm/kg, soʻm/l, soʻm/10 dona).")},
    "qualifier": {
        "ru": ("Точность", "«Около» — с допуском; «не менее» и «не более» — порог. При «не более» направление тоже проверяется."),
        "uz": ("Aniqlik", "«Taxminan» — ruxsat etilgan chetlanish bilan; «kamida» va «koʻpi bilan» — chegara. «Koʻpi bilan» da yoʻnalish ham tekshiriladi.")},
    "tolerance": {
        "ru": ("Допуск", "Насколько пересчёт может отличаться от названной величины. Если пусто: для «около» — полшага последнего названного знака (0,15 → 0,005), иначе 0."),
        "uz": ("Ruxsat etilgan chetlanish", "Qayta hisob nomi aytilgan miqdordan qanchaga farq qilishi mumkin. Boʻsh qoldirilsa: «taxminan» uchun — oxirgi raqamning yarmi (0,15 → 0,005), qolganda 0.")},
}
VALUE_TEXTS = {
    "direction": {"up": ("выросла", "oshdi"), "down": ("снизилась", "kamaydi"), "same": ("не изменилась", "oʻzgarmadi")},
    "unit": {"percent": ("процент", "foiz"),
             "absolute": ("сум в единице товара (абсолютное изменение цены)", "mahsulot birligidagi soʻm (narxning mutlaq oʻzgarishi)")},
    "qualifier": {"about": ("около (с допуском)", "taxminan (ruxsat etilgan chetlanish bilan)"),
                  "at_least": ("не менее чем", "kamida"), "at_most": ("не более чем", "koʻpi bilan")},
}
STATUS_UZ = {
    ax.SUPPORTED: "Raqam qayta hisob bilan tasdiqlanadi (sanab oʻtilgan cheklovlar doirasida)",
    ax.REFUTED: "Raqam tasdiq doirasidagi maʼlumotlar boʻyicha qayta hisobga mos kelmaydi",
    ax.NON_IDENTIFIABLE: "Aniq xulosa chiqarib boʻlmaydi: maʼlumot yoki asos yetarli emas",
    ax.DEPENDS_ON_READING: "Tasdiqning talqiniga bogʻliq",
}
DISCLAIMER_UZ = ("Xulosa faqat snimokdagi maʼlumotlar boʻyicha raqamli kattalikka tegishli; bu huquqiy baho emas, narx "
                 "oʻzgarishi sabablari baholanmaydi. Manba haqiqiyligi W1 uzatmasi bilan moslik sifatida tekshirilgan.")

# Примеры из записанных реальных утверждений: известный вердикт берётся из handoffs/w4/real_claims_1329.json.
EXAMPLES = [
    {"id": "supported", "source_claim_id": "clm_real1329_bread_mom", "expected_verdict": ax.SUPPORTED,
     "title_ru": "Верное число: хлеб, октябрь к сентябрю 2026", "title_uz": "Toʻgʻri raqam: non, 2026-yil oktyabr sentyabrga nisbatan",
     "explain_ru": "Заявлено +0,15%; пересчёт даёт 0,155% — в пределах допуска 0,01.",
     "explain_uz": "Daʼvo qilingan +0,15%; qayta hisob 0,155% beradi — 0,01 chetlanish doirasida.",
     "form": {"product": "Хлеб пшеничный из муки 1-го сорта", "period_a": "2026-10", "period_b": "2026-09", "direction": "up",
              "magnitude": 0.15, "unit": "percent", "qualifier": "about", "tolerance": 0.01}},
    {"id": "refuted", "source_claim_id": "clm_real1329_potato_mom", "expected_verdict": ax.REFUTED,
     "title_ru": "Неверный порог: картофель «более чем на 10%»", "title_uz": "Notoʻgʻri chegara: kartoshka «10% dan koʻproq»",
     "explain_ru": "Утверждается рост не менее 10%; пересчёт по данным области этого порога не достигает.",
     "explain_uz": "Kamida 10% oʻsish daʼvo qilinmoqda; hudud maʼlumotlari boʻyicha qayta hisob bu chegaraga yetmaydi.",
     "form": {"product": "Картофель", "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 10,
              "unit": "percent", "qualifier": "at_least", "tolerance": 0}},
    {"id": "non_identifiable", "source_claim_id": "clm_real1329_melon_gap", "expected_verdict": ax.NON_IDENTIFIABLE,
     "title_ru": "Нет данных: арбуз, март к февралю 2026", "title_uz": "Maʼlumot yoʻq: tarvuz, 2026-yil mart fevralga nisbatan",
     "explain_ru": "В снимке нет наблюдений за эти месяцы (сезонный пропуск): вердикт невозможен, система называет, чего не хватает.",
     "explain_uz": "Snimokda bu oylar uchun kuzatuvlar yoʻq (mavsumiy uzilish): xulosa chiqarib boʻlmaydi, tizim nima yetishmayotganini koʻrsatadi.",
     "form": {"product": "Арбуз", "period_a": "2026-03", "period_b": "2026-02", "direction": "down", "magnitude": 4,
              "unit": "percent", "qualifier": "about", "tolerance": 0.05}},
]


def _texts(field_id: str) -> dict:
    (lru, hru), (lu, hu) = TEXTS[field_id]["ru"], TEXTS[field_id]["uz"]
    return {"label_ru": lru, "hint_ru": hru, "label_uz": lu, "hint_uz": hu}


def _choices(field_id: str, values: list[str]) -> list[dict]:
    return [{"value": v, "label_ru": VALUE_TEXTS[field_id][v][0], "label_uz": VALUE_TEXTS[field_id][v][1]} for v in values]


def fields() -> dict:
    """Описание полей формы и допустимых значений (RU/UZ). Каталог, месяцы и единицы берутся из снимка."""
    snap = _snapshot()
    region = snap["regions"][0]
    catalog = [{"value": name, "unit": i["unit"], "first_month": i["first"], "last_month": i["last"],
                "n_obs": i["n_obs"], "months_missing_inside": _gaps_inside(i)} for name, i in snap["info"].items()]
    span_note = {"min": snap["first"], "max": snap["last"], "outside_rule_ru":
                 "месяц целиком вне снимка — отказ; частично вне — вердикт назовёт, чего не хватает"}
    ranges = {"percent": {k: LIMITS["percent"][k] for k in ("magnitude", "tolerance")},
              "absolute": {k: LIMITS["absolute"][k] for k in ("magnitude", "tolerance")}}
    spec = [
        ("product", "choice", True, {"values": catalog}),
        ("region", "choice", False, {"default": region, "values": [{"value": r} for r in snap["regions"]]}),
        ("period_a", "month", True, dict(span_note)),
        ("period_a_to", "month", False, {"default": "= period_a", "max_span_months": MAX_SPAN_MONTHS}),
        ("period_b", "month", True, dict(span_note)),
        ("period_b_to", "month", False, {"default": "= period_b", "max_span_months": MAX_SPAN_MONTHS}),
        ("direction", "choice", True, {"values": _choices("direction", list(DIRECTIONS))}),
        ("magnitude", "number", True, {"ranges": {u: r["magnitude"] for u, r in ranges.items()}}),
        ("unit", "choice", True, {"values": _choices("unit", ["percent", "absolute"])}),
        ("qualifier", "choice", False, {"default": "about", "values": _choices("qualifier", list(QUALIFIERS))}),
        ("tolerance", "number", False, {"ranges": {u: r["tolerance"] for u, r in ranges.items()}}),
    ]
    return {
        "form": "F5", "mvp_version": VERSION, "core_tag": CORE_TAG, "uz_note": UZ_NOTE, "uz_reviewed_by_native": False,
        "snapshot": {"first_month": snap["first"], "last_month": snap["last"], "variable": VARIABLE, "source": OBS_PATH,
                     "observations_sha256": snap["trusted"].sha256, "regions": snap["regions"], "frequency": "месяц"},
        "fields": [{"id": fid, "type": kind, "required": req, **_texts(fid), **extra} for fid, kind, req, extra in spec],
        "examples": [dict(e, form=dict(e["form"])) for e in EXAMPLES],
        "disclaimer_ru": DISCLAIMER, "disclaimer_uz": DISCLAIMER_UZ,
    }


def _gaps_inside(info: dict) -> int:
    """Сколько месяцев между первым и последним наблюдением товара без наблюдений."""
    y, m, n = int(info["first"][:4]), int(info["first"][5:7]), 0
    have = set(info["months"])
    while f"{y:04d}-{m:02d}" <= info["last"]:
        n += f"{y:04d}-{m:02d}" not in have
        y, m = y + (m == 12), m % 12 + 1
    return n


# ---------- разбор формы ----------

class _Refusal(Exception):
    def __init__(self, field: str, reason: str, similar: list[str] | None = None):
        super().__init__(reason)
        self.field, self.reason, self.similar = field, reason, similar


# ---------- товар вне каталога: похожие товары каталога ----------

_LAT_TO_CYR = {"a": "а", "b": "б", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х", "i": "и", "j": "ж", "k": "к",
               "l": "л", "m": "м", "n": "н", "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
               "v": "в", "x": "х", "y": "й", "z": "з"}
SIMILAR_MIN, SIMILAR_MAX = 0.62, 5
SHOWN_NAME_MAX = 200          # знаков названия товара в причине отказа


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", text.casefold().replace("ё", "е")).split())


def _translit(text: str) -> str:
    """Латиница (узбекская запись) -> кириллица, грубо: только для сравнения написаний, не для разбора."""
    t = text.replace("sh", "ш").replace("ch", "ч").replace("yo", "ё").replace("ya", "я").replace("yu", "ю")
    return "".join(_LAT_TO_CYR.get(c, c) for c in t)


def similar_products(product: str, names) -> list[str]:
    """Ближайшие к названию товары каталога: по синонимам разбора текста RU/UZ, затем по сходству написания.

    Только подсказка для выбора из списка fields(); название товара из неё автоматически не подставляется.
    """
    from difflib import SequenceMatcher

    from . import claims_text as ct
    names = list(names)
    raw = product.strip() if isinstance(product, str) else ""
    low = _norm(raw)
    if not low:
        return []
    found: list[str] = []

    def add(name):
        if name in names and name not in found:
            found.append(name)
    for rx, pid in (*ct._RU_PRODUCTS, *ct._UZ_PRODUCTS):
        if re.search(rf"\b(?:{rx})", low, re.I):
            if pid == ct.GRADE_BREAD:
                for n in names:
                    if n.startswith("Хлеб"):
                        add(n)
            elif pid == ct.GRADE_FLOUR:
                for n in names:
                    if n.startswith("Мука"):
                        add(n)
            else:
                add(pid)
    if found:                                   # синоним разбора текста назвал товар каталога: догадок по написанию не добавляем
        return found[:SIMILAR_MAX]
    variants = {low, _norm(_translit(low))} if re.fullmatch(r"[a-z' ]+", low) else {low}
    scored = []
    for n in names:
        nn = _norm(n)
        best = 0.0
        for q in variants:
            whole = SequenceMatcher(None, q, nn).ratio()
            tokens = max((SequenceMatcher(None, a, b).ratio() for a in q.split() if len(a) >= 3
                          for b in nn.split() if len(b) >= 3), default=0.0)
            best = max(best, whole, 0.9 * tokens)
        if best >= SIMILAR_MIN:
            scored.append((-best, n))
    for _, n in sorted(scored):
        add(n)
    return found[:SIMILAR_MAX]



def _number(raw, field: str, lo: float, hi: float) -> tuple[float, int]:
    """Число из формы и число знаков после запятой, как оно названо."""
    if isinstance(raw, bool) or raw is None:
        raise _Refusal(field, f"поле {field}: ожидается число")
    if isinstance(raw, (int, float)):
        text = repr(raw)
    elif isinstance(raw, str) and re.fullmatch(r"\s*-?\d+([.,]\d+)?\s*", raw):
        text = raw.strip().replace(",", ".")
    else:
        raise _Refusal(field, f"поле {field}: ожидается число, получено {raw!r}")
    try:
        dec = Decimal(text)
    except InvalidOperation:
        raise _Refusal(field, f"поле {field}: ожидается число, получено {raw!r}") from None
    if not dec.is_finite():
        raise _Refusal(field, f"поле {field}: число должно быть конечным")
    x = float(dec)
    if not lo <= x <= hi:
        raise _Refusal(field, f"поле {field}: значение {text} вне допустимого диапазона [{lo:g}; {hi:g}]")
    return x, max(0, -dec.as_tuple().exponent)


def _month(raw, field: str) -> tuple[int, int]:
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", raw):
        raise _Refusal(field, f"поле {field}: ожидается месяц вида ГГГГ-ММ, получено {raw!r}")
    return int(raw[:4]), int(raw[5:7])


def _span(claim: dict, first: str, last: str, snap: dict, label: str) -> tuple[str, str]:
    start = claim.get(first)
    if start is None:
        raise _Refusal(first, f"поле {first}: период {label} не задан")
    a = _month(start, first)
    b = _month(claim[last], last) if claim.get(last) is not None else a
    lo, hi = f"{a[0]:04d}-{a[1]:02d}", f"{b[0]:04d}-{b[1]:02d}"
    if hi < lo:
        raise _Refusal(last, f"период {label}: последний месяц {hi} раньше первого {lo}")
    if (b[0] - a[0]) * 12 + b[1] - a[1] + 1 > MAX_SPAN_MONTHS:
        raise _Refusal(last, f"период {label}: не более {MAX_SPAN_MONTHS} месяцев")
    if hi < snap["first"] or lo > snap["last"]:
        raise _Refusal(first, f"период {label} {lo}..{hi} целиком вне снимка данных ({snap['first']}..{snap['last']}); "
                              "проверять нечем")
    return lo, hi


def _parse(claim: dict, snap: dict) -> dict:
    extra = sorted(set(claim) - set(FIELD_IDS))
    if extra:
        raise _Refusal(extra[0], f"неизвестные поля формы: {', '.join(extra)}")
    product = claim.get("product")
    if not isinstance(product, str) or not product.strip():
        raise _Refusal("product", "поле product: выберите товар")
    if product not in snap["info"]:
        similar = similar_products(product[:SHOWN_NAME_MAX], snap["info"])
        shown = product.strip()
        shown = shown[:SHOWN_NAME_MAX] + "…" if len(shown) > SHOWN_NAME_MAX else shown   # W7-D16: длинное название целиком не повторяем
        raise _Refusal("product", f"товара «{shown}» нет в каталоге снимка: выберите товар из списка fields()"
                       + (f"; похожие: {', '.join(similar)}" if similar else "; похожих названий в каталоге нет"), similar)
    region = claim.get("region") or snap["regions"][0]
    if not isinstance(region, str):
        raise _Refusal("region", "поле region: ожидается строка")
    a_from, a_to = _span(claim, "period_a", "period_a_to", snap, "A")
    b_from, b_to = _span(claim, "period_b", "period_b_to", snap, "B")
    if not (a_to < b_from or b_to < a_from):
        raise _Refusal("period_b", f"периоды A ({a_from}..{a_to}) и B ({b_from}..{b_to}) пересекаются: сравнивать нужно разные месяцы")

    direction = claim.get("direction")
    if direction not in DIRECTIONS:
        raise _Refusal("direction", f"поле direction: допустимо {', '.join(DIRECTIONS)}, получено {direction!r}")
    qualifier = claim.get("qualifier") or "about"
    if qualifier not in QUALIFIERS:
        raise _Refusal("qualifier", f"поле qualifier: допустимо {', '.join(QUALIFIERS)}, получено {qualifier!r}")
    if direction == "same" and qualifier != "about":
        raise _Refusal("qualifier", "для направления «не изменилась» допустима только точность «около»")

    unit_raw = claim.get("unit")
    info = snap["info"][product]
    if not isinstance(unit_raw, str) or not unit_raw.strip():
        raise _Refusal("unit", "поле unit: выберите единицу (percent или absolute)")
    canon = ax.canon_unit(unit_raw)
    if unit_raw == "percent" or canon == PERCENT:
        kind, unit, metric = "percent", PERCENT, "pct_change"
    elif unit_raw == "absolute" or canon == info["unit"]:
        kind, unit, metric = "absolute", (info["unit"] if unit_raw == "absolute" else canon), "difference"
    else:
        raise _Refusal("unit", f"единица «{unit_raw}» не подходит к товару «{product}»: цена измеряется в «{info['unit']}»; "
                               "допустимо percent или absolute")

    lo, hi = LIMITS[kind]["magnitude"]
    if direction == "same":
        raw = claim.get("magnitude", 0)
        mag, decimals = _number(0 if raw is None else raw, "magnitude", lo, hi)
        if mag != 0:
            raise _Refusal("magnitude", "для направления «не изменилась» величина равна 0")
    else:
        mag, decimals = _number(claim.get("magnitude"), "magnitude", lo, hi)
        if kind == "percent" and direction == "down" and mag > 100:
            raise _Refusal("magnitude", "снижение не может превышать 100%")
    if claim.get("tolerance") is None:
        tol = round(0.5 * 10 ** -decimals, 12) if qualifier == "about" else 0.0
    else:
        tol, _ = _number(claim["tolerance"], "tolerance", *LIMITS[kind]["tolerance"])
    return {"product": product, "region": region, "a": (a_from, a_to), "b": (b_from, b_to), "direction": direction,
            "qualifier": qualifier, "magnitude": mag, "kind": kind, "unit": unit, "metric": metric, "tolerance": tol}


# ---------- формальная запись ----------

def _formal(p: dict) -> tuple[str, dict]:
    """(тип утверждения, формальная запись без области)."""
    mag, d, q = p["magnitude"], p["direction"], p["qualifier"]
    signed = 0.0 if mag == 0 else (mag if d == "up" else -mag)
    interval = None
    if d == "same" or q == "about":
        ctype, op, value = "descriptive_quantity", "eq", signed
    elif q == "at_least":
        ctype = "comparative" if mag == 0 else "threshold"
        op, value = ("ge", signed) if d == "up" else ("le", signed)
    else:                                                    # at_most: величина не больше названной и направление то же
        ctype, op, value = "threshold", "in", None
        interval = [0.0, mag] if d == "up" else [-mag, 0.0]
    return ctype, {"metric": p["metric"], "unit": p["unit"], "operator": op, "value": value, "interval": interval,
                   "tolerance": p["tolerance"]}


def _period_text(span: tuple[str, str]) -> str:
    return span[0] if span[0] == span[1] else f"{span[0]}..{span[1]}"


def _text(p: dict) -> str:
    words = {"up": "выросла", "down": "снизилась", "same": "не изменилась"}
    qual = {"about": "на", "at_least": "не менее чем на", "at_most": "не более чем на"}
    size = "" if p["direction"] == "same" else f" {qual[p['qualifier']]} {p['magnitude']:g} {p['unit']}"
    return (f"Цена товара «{p['product']}» ({p['region']}) в периоде {_period_text(p['a'])} {words[p['direction']]}{size} "
            f"по сравнению с периодом {_period_text(p['b'])}. Утверждение составлено по форме F5.")


def _claim_record(p: dict, snap: dict) -> dict:
    ctype, formal = _formal(p)
    scope = {"variable": VARIABLE, "product": p["product"], "regions": [p["region"]],
             "period": months(*p["a"]), "base_period": months(*p["b"])}
    formal["population"] = (f"{p['region']}; {VARIABLE}; {p['product']}; {scope['period']['start']}..{scope['period']['end']} "
                            f"к {scope['base_period']['start']}..{scope['base_period']['end']}")
    formal["scope"] = scope
    key = json.dumps({"p": p, "formal": formal}, ensure_ascii=False, sort_keys=True, default=list)
    cid = "clm_form_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return seal({
        "type": "claim", "id": cid, "text": _text(p), "claim_type": ctype, "quantitative": True, "formal": formal,
        "calculation_id": None, "evidence_ids": [], "hypothesis_ids": [], "epistemic_status": "unverified",
        "stated_by": {"kind": "analyst", "name": "специалист (форма F5)"}, "stated_at": snap["stated_at"], "readings": [],
    })


# ---------- проверка ----------

def _prov(snap: dict, params: dict) -> dict:
    return provenance({"observations": OBS_PATH, "core_freeze": FREEZE_PATH},
                      {"proof_engine_version": PROOF_VERSION, "form": params})


def _refused(claim, snap: dict, field: str, reason: str, similar: list[str] | None = None) -> dict:
    out = {"status": "refused", "refusal_field": field, "refusal_reason": reason, "verdict": None, "recomputed": None,
           "coverage": None, "missing": [], "claim": None, "disclaimer": DISCLAIMER,
           "provenance": _prov(snap, json.loads(json.dumps(claim, ensure_ascii=False, default=repr))
                               if isinstance(claim, dict) else {})}
    if similar is not None:
        out["similar_products"] = list(similar)
    return out


def check(claim: dict) -> dict:
    """Форма F5 -> вердикт замороженного PROOF ENGINE. Ошибка пользователя — status = refused с причиной."""
    snap = _snapshot()
    if not isinstance(claim, dict):
        return _refused({}, snap, "claim", "ожидается словарь с полями формы F5")
    try:
        p = _parse(claim, snap)
    except _Refusal as exc:
        return _refused(claim, snap, exc.field, exc.reason, exc.similar)

    record = _claim_record(p, snap)
    pool = snap["by_product"].get(p["product"], [])
    doc = {"schema_version": SCHEMA_VERSION, "stream": "w4", "direction": "in",
           "note": f"форма F5, снимок {OBS_PATH} sha256:{snap['trusted'].sha256}", "records": [*pool, record]}
    try:
        out, _report = verify_document(doc, trusted=snap["trusted"])
    except InputError as exc:
        return _refused(claim, snap, "claim", f"{exc}: {'; '.join(exc.issues)}" if exc.issues else str(exc))
    except EngineError as exc:
        return {"status": "error", "refusal_field": None, "refusal_reason": f"внутренняя ошибка движка: {exc}",
                "verdict": None, "recomputed": None, "coverage": None, "missing": [], "claim": None,
                "disclaimer": DISCLAIMER, "provenance": _prov(snap, claim)}

    by_type = {t: [r for r in out["records"] if r["type"] == t] for t in ("verdict", "calculation", "claim")}
    verdict, claim_out = by_type["verdict"][0], next(r for r in by_type["claim"] if r["id"] == record["id"])
    calc = by_type["calculation"][0] if by_type["calculation"] else None
    ctx = select_inputs(record, pool, snap["trusted"])
    sel = ctx.selection
    in_catalog, region_known = p["product"] in snap["info"], p["region"] in snap["regions"]
    missing = []
    if not in_catalog:
        missing.append(f"товара «{p['product']}» нет в каталоге снимка")
    elif not region_known:
        missing.append(f"региона «{p['region']}» нет в снимке (есть: {', '.join(snap['regions'])})")
    if sel is not None and sel.problems:
        missing.append("область непригодна: " + "; ".join(sel.problems))
    elif sel is not None and sc.missing_text(sel):
        missing.append("не хватает " + sc.missing_text(sel))
    if sel is not None and not sel.problems and not sel.single and not sc.missing_text(sel):
        missing.append("в периоде несколько наблюдений, правило сведения их к одному значению не задано")
    coverage = {
        "complete": bool(sel is not None and sel.covered), "claimed": sc.claimed(sel.scope),
        "found": sc.covered_text(sel) if not sel.problems else None,
        "product_in_catalog": in_catalog, "region_in_snapshot": region_known,
        "period_a": {"period": sc.span(sel.scope["period"]), "observation_ids": [o["id"] for o in sel.current],
                     "gaps": [sc.span(g) for g in sel.gaps_current]},
        "period_b": {"period": sc.span(sel.scope["base_period"]), "observation_ids": [o["id"] for o in sel.base],
                     "gaps": [sc.span(g) for g in sel.gaps_base]},
        "observations_outside_scope": len(sel.outside), "scope_problems": list(sel.problems),
    }
    formal = claim_out["formal"]
    params = {"product": p["product"], "region": p["region"], "period_a": list(p["a"]), "period_b": list(p["b"]),
              "direction": p["direction"], "qualifier": p["qualifier"], "magnitude": p["magnitude"], "unit": p["unit"],
              "tolerance": p["tolerance"], "claim_id": record["id"], "verdict_id": verdict["id"],
              "verdict_content_hash": verdict["content_hash"]}
    return {
        "status": "checked", "refusal_field": None, "refusal_reason": None,
        "claim": {"id": record["id"], "text": record["text"], "claim_type": record["claim_type"],
                  "formal": {k: formal[k] for k in ("metric", "unit", "operator", "value", "interval", "tolerance")}},
        "verdict": {"id": verdict["id"], "status": verdict["status"], "label_ru": STATUS_RU[verdict["status"]],
                    "label_uz": STATUS_UZ[verdict["status"]], "uz_note": UZ_NOTE,
                    "axes": {a: dict(v) for a, v in verdict["axes"].items()}, "limits": list(verdict["limits"]),
                    "assumptions": list(verdict["assumptions"]), "blocking_reason": verdict["blocking_reason"],
                    "data_basis": verdict["data_basis"], "not_a_legal_finding": verdict["not_a_legal_finding"],
                    "content_hash": verdict["content_hash"], "engine": dict(verdict["computed_by"])},
        "recomputed": None if calc is None else {"value": calc["output"]["value"], "unit": calc["output"]["unit"],
                                                 "function": dict(calc["function"]), "inputs": list(calc["inputs"])},
        "coverage": coverage, "missing": missing, "disclaimer": DISCLAIMER, "disclaimer_uz": DISCLAIMER_UZ, "provenance": _prov(snap, params),
    }
