"""EV — сверка числовых объяснений компаний с документами и рыночными данными.

Контракт: docs/ev/EV_CONTRACT_v0.2.1.md (часть C с поправками §C.11, §C.12).
Публичные функции: load_case(path), check_claim(case, claim_id), check_case(case), dumps(obj).

Числа: только Decimal. Кейс читается json.loads(text, parse_float=Decimal); вещественный тип Python в модуле
не используется ни в расчётах, ни в выходе (§C.12.3). Выход сериализуется dumps(): ключи отсортированы, числа
из Decimal записываются как JSON-числа без промежуточного перевода.

EV не даёт правовой квалификации и не оценивает обоснованность цены: проверяется число.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
from decimal import ROUND_HALF_EVEN, Context, Decimal, DivisionByZero, InvalidOperation, Overflow, localcontext
from pathlib import Path

import jsonschema

from . import provenance as _provenance

EV_VERSION = "ev-0.2"
RULES_VERSION = "ev-rules/0.2"
CASE_SCHEMA_ID = "mc_mvp.evidence_case/0.2"
SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "evidence_case.schema.json"
ROOT = _provenance.ROOT

# §C.4: точность 28, ROUND_HALF_EVEN, ошибки арифметики — исключения, а не NaN/Infinity.
_CTX = Context(prec=28, rounding=ROUND_HALF_EVEN, traps=[InvalidOperation, DivisionByZero, Overflow])
_OUT_Q = Decimal("1e-10")              # числа выхода: 10 знаков после запятой, ROUND_HALF_EVEN (§C.6.3, §C.12.3)
_SUM_TOL = Decimal("0.005")            # допуск суммы doc_integrity: относительный, граница включительно (§C.4.1)
_ZERO, _ONE, _HUNDRED = Decimal(0), Decimal(1), Decimal(100)

SERIES_KINDS = ("invoice_series", "delivery_log", "sales_report")
SOURCE_FILTERED = ("cost_pass_through", "cost_level", "supply_volume", "demand_change")

# §C.3.2: тип утверждения -> правило -> допустимые виды документов.
ALLOWED = {
    "cost_pass_through": {"pass_through_bound": {"cost_breakdown"}},
    "cost_level": {"value_match": {"cost_breakdown"}, "series_change": {"invoice_series"}},
    "supply_volume": {"value_match": {"supply_contract", "delivery_log"}, "series_change": {"delivery_log"}},
    "demand_change": {"value_match": {"sales_report"}, "series_change": {"sales_report"}},
    "market_price_change": {"market_context": set()},
}
VALUE_FIELD_PREFIX = {"cost_level": "cost_change.", "supply_volume": "supply_change.", "demand_change": "sales_change."}
AGGREGATION_BY_KIND = {"invoice_series": "qty_weighted_price", "delivery_log": "sum_qty", "sales_report": "sum_qty"}

DEFECT_ORDER = ("bad_period", "dated_before_period_end", "dated_after_check", "incomplete", "sum_mismatch",
                "unit_mismatch", "date_out_of_period", "duplicate_row", "null_value", "share_out_of_range",
                "share_sum_exceeds_one", "change_below_minus_one", "negative_quantity", "nonpositive_price",
                "cost_share_out_of_range")

STATUS_LABELS = {
    "supported": ("Подтверждается приложенными документами", "Ilova qilingan hujjatlar bilan tasdiqlanadi"),
    "partially_supported": ("Подтверждается частично; остальная часть не проверена",
                            "Qisman tasdiqlanadi; qolgan qismi tekshirilmagan"),
    "contradicted": ("Число расходится с приложенными документами", "Raqam ilova qilingan hujjatlarga mos kelmaydi"),
    "insufficient_data": ("Недостаточно данных для проверки", "Tekshirish uchun maʼlumot yetarli emas"),
}
STATUS_LABELS_MARKET = {
    "supported": ("Подтверждается рыночными данными снимка", "Snimokdagi bozor maʼlumotlari bilan tasdiqlanadi"),
    "contradicted": ("Число расходится с рыночными данными снимка", "Raqam snimokdagi bozor maʼlumotlariga mos kelmaydi"),
}
UZ_NOTE = "Узбекский текст (латиница) не вычитан носителем языка"

# §C.8.2 — единственный перечень фиксированных оговорок.
NOTE_BASE = ("Проверено конкретное числовое утверждение по приложенным документам и, где указано, по рыночным данным "
             "снимка. Это не оценка обоснованности цены и не правовая квалификация. Числа номинальные, без поправки на "
             "инфляцию.")
NOTE_BASE_UZ = ("Ilova qilingan hujjatlar va, koʻrsatilgan joyda, snimokdagi bozor maʼlumotlari boʻyicha aniq raqamli "
                "tasdiq tekshirildi. Bu narx asoslanganligiga baho emas va huquqiy baho emas. Raqamlar nominal, "
                "inflyatsiyaga tuzatishsiz.")
NOTE_PASS_THROUGH = ("Расчёт вклада предполагает пропорциональный перенос: доли статей от себестоимости единицы на "
                     "начало периода и неизменную процентную наценку. Совпадение с расчётом не исключает других причин "
                     "роста цены.")
NOTE_PASS_THROUGH_UZ = ("Hissa hisobi mutanosib oʻtkazishni nazarda tutadi: moddalar ulushi davr boshidagi birlik "
                        "tannarxidan olinadi va foiz ustamasi oʻzgarmaydi. Hisob bilan moslik narx oshishining boshqa "
                        "sabablarini istisno qilmaydi.")
NOTE_MARKET = ("Сверка с агрегированными средними ценами по стране на момент снимка; дата заявления компании не "
               "учитывается, отдельные компании в этих данных не видны.")
NOTE_MARKET_UZ = ("Snimok paytidagi mamlakat boʻyicha agregatlangan oʻrtacha narxlar bilan solishtirish; kompaniya "
                  "bayonoti sanasi hisobga olinmaydi, alohida kompaniyalar bu maʼlumotlarda koʻrinmaydi.")
NOTE_NUMBER_ONLY = "Проверено число, а не причинная связь между ним и ценой."
NOTE_NUMBER_ONLY_UZ = "Raqam tekshirildi, uning narx bilan sababiy bogʻliqligi emas."
NOTE_SELF_SUPPORTED = "Согласуется с документами самой компании; независимого подтверждения нет."
NOTE_SELF_SUPPORTED_UZ = "Kompaniyaning oʻz hujjatlariga mos keladi; mustaqil tasdiq yoʻq."
NOTE_SELF_CONTRADICTED = "Сверка проведена только по документам самой компании."
NOTE_SELF_CONTRADICTED_UZ = "Solishtirish faqat kompaniyaning oʻz hujjatlari boʻyicha oʻtkazildi."
NOTE_AFTER_STATEMENT = "Документ {doc_id} выпущен после заявления компании ({date})."
NOTE_AFTER_STATEMENT_UZ = "{doc_id} hujjati kompaniya bayonotidan keyin chiqarilgan ({date})."
NOTE_INDEPENDENT_AFTER = "Подтверждение выпущено после заявления."
NOTE_INDEPENDENT_AFTER_UZ = "Tasdiq bayonotdan keyin chiqarilgan."
NOTE_OBSERVATION = ("Наблюдение: даты и величины изменения цен компаний по их уведомлениям. Это не доказательство "
                    "координации.")
NOTE_OBSERVATION_UZ = ("Kuzatuv: kompaniyalar xabarnomalari boʻyicha narx oʻzgarishi sanalari va miqdorlari. Bu "
                       "muvofiqlashtirish dalili emas.")
NOTE_DOC_GEOGRAPHY = "Документы другой географии в сверку не входят."

GEO_LEVEL_RU = {"country": "страна", "region": "регион", "city": "город", "company": "компания"}


# ---------------------------------------------------------------- числа и канонический JSON

def _d(x) -> Decimal:
    """int или Decimal из кейса -> Decimal без потерь. Иное — ошибка (bool и прочее сюда не попадают: схема)."""
    if isinstance(x, bool) or not isinstance(x, (int, Decimal)):
        raise TypeError(f"ожидается число Decimal или int, получено {type(x).__name__}")
    return x if isinstance(x, Decimal) else Decimal(x)


def _num_text(x) -> str:
    """Каноническая запись числа: без экспоненты, без хвостовых нулей, -0 -> 0."""
    d = _d(x)
    if not d.is_finite():
        raise ValueError("число должно быть конечным")
    if d == d.to_integral_value():
        return str(int(d))
    return format(d.normalize(), "f")


def _out(x):
    """Число выхода: Decimal, округлённый до 10 знаков (ROUND_HALF_EVEN), без хвостовых нулей."""
    if x is None:
        return None
    d = _d(x)
    with localcontext(_CTX):
        if d.adjusted() < 17:
            d = d.quantize(_OUT_Q, rounding=ROUND_HALF_EVEN)
    return Decimal(_num_text(d))


def _dump(obj, out: list) -> None:
    if obj is None:
        out.append("null")
    elif obj is True:
        out.append("true")
    elif obj is False:
        out.append("false")
    elif isinstance(obj, str):
        out.append(json.dumps(obj, ensure_ascii=False))
    elif isinstance(obj, (int, Decimal)):
        out.append(_num_text(obj))
    elif isinstance(obj, dict):
        out.append("{")
        for i, k in enumerate(sorted(obj)):
            if not isinstance(k, str):
                raise TypeError("ключ JSON должен быть строкой")
            if i:
                out.append(",")
            out.append(json.dumps(k, ensure_ascii=False))
            out.append(":")
            _dump(obj[k], out)
        out.append("}")
    elif isinstance(obj, (list, tuple)):
        out.append("[")
        for i, v in enumerate(obj):
            if i:
                out.append(",")
            _dump(v, out)
        out.append("]")
    else:
        raise TypeError(f"тип {type(obj).__name__} не допускается в JSON EV (вещественные числа запрещены)")


def dumps(obj) -> str:
    """Стабильный JSON: ключи отсортированы, разделители без пробелов, UTF-8 без экранирования, числа из Decimal."""
    out: list[str] = []
    _dump(obj, out)
    return "".join(out)


def sha256_canonical(obj) -> str:
    """sha256 канонического JSON (§C.6.3): не зависит от порядка ключей, CRLF/LF и записи числа (0.42 = 0.420)."""
    return hashlib.sha256(dumps(obj).encode("utf-8")).hexdigest()


def _pct(x) -> str:
    """Доля -> проценты для текста: 0.0504 -> «5,04%» (до двух знаков, ROUND_HALF_EVEN)."""
    with localcontext(_CTX):
        p = (_d(x) * _HUNDRED).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
    t = _num_text(p).replace(".", ",")
    return ("−" + t[1:] if t.startswith("-") else t) + "%"


def _ru(x) -> str:
    """Число для русского текста: десятичная запятая, минус «−»."""
    t = _num_text(x).replace(".", ",")
    return "−" + t[1:] if t.startswith("-") else t


def _pp(x) -> str:
    """Допуск в процентных пунктах: 0.005 -> «0,5 п.п.»."""
    with localcontext(_CTX):
        return _num_text(_d(x) * _HUNDRED).replace(".", ",") + " п.п."


# ---------------------------------------------------------------- загрузка (§C.3.3)

class _Refused(Exception):
    def __init__(self, code: str, errors: list[dict]):
        super().__init__(code)
        self.code, self.errors = code, errors


def _err(code: str, path: str, message_ru: str) -> dict:
    return {"code": code, "path": path, "message_ru": message_ru}


def _reject_constant(name: str):
    raise ValueError(f"недопустимое число {name}")


def _no_duplicate_keys(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"ключ «{k}» повторяется в одном объекте")
        obj[k] = v
    return obj


def parse_json(text: str):
    """Текст JSON -> объект; дробные числа — Decimal (§C.12.3), NaN/Infinity и повтор ключей — ошибка."""
    return json.loads(text, parse_float=Decimal, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys)


_VALIDATOR = None


def _validator():
    global _VALIDATOR
    if _VALIDATOR is None:
        schema = parse_json(SCHEMA_PATH.read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)
        _VALIDATOR = jsonschema.Draft202012Validator(schema)
    return _VALIDATOR


def _json_path(parts) -> str:
    out = "$"
    for p in parts:
        out += f"[{p}]" if isinstance(p, int) else f".{p}"
    return out


def _find_foreign(obj, path="$") -> str | None:
    """Путь к первому значению не из JSON-типов (в т.ч. вещественному числу) или None."""
    if obj is None or isinstance(obj, (bool, str, int, Decimal)):
        return None
    if isinstance(obj, dict):
        for k in sorted(obj, key=str):
            if not isinstance(k, str):
                return f"{path} (ключ не строка)"
            found = _find_foreign(obj[k], f"{path}.{k}")
            if found:
                return found
        return None
    if isinstance(obj, list):
        for i, v in enumerate(obj):
            found = _find_foreign(v, f"{path}[{i}]")
            if found:
                return found
        return None
    return f"{path} ({type(obj).__name__})"


def _check_dates(case: dict, errs: list) -> None:
    def chk(value, path):
        if isinstance(value, str) and len(value) == 10:
            try:
                _dt.date.fromisoformat(value)
            except ValueError:
                errs.append(_err("bad_date", path, f"{path}: даты {value} нет в календаре"))
    chk(case["check_date"], "$.check_date")
    for i, s in enumerate(case["statements"]):
        chk(s["date"], f"$.statements[{i}].date")
    for i, d in enumerate(case["documents"]):
        chk(d["date"], f"$.documents[{i}].date")
        if "effective_date" in d:
            chk(d["effective_date"], f"$.documents[{i}].effective_date")
        for j, b in enumerate(d["integrity"]):
            for k, ln in enumerate(b["lines"] or []):
                if "date" in ln:
                    chk(ln["date"], f"$.documents[{i}].integrity[{j}].lines[{k}].date")


def _market_products(pair_id: str) -> set[str] | None:
    """Названия товара и входа пары из каталога F3 (для L6); None — пары нет."""
    from . import catalog
    for p in catalog.pairs():
        if p["id"] == pair_id:
            names = {p["input_name_ru"], p["output_name_ru"]}
            index = {s["id"]: s for s in catalog.list_series()}
            names |= {index[p["input_id"]]["product_ru"], index[p["output_id"]]["product_ru"]}
            return names
    return None


def _semantic(case: dict) -> list[dict]:
    """Проверки L1–L12 и календарь дат. Пустой список — кейс принят."""
    errs: list[dict] = []
    _check_dates(case, errs)

    # L1: уникальность идентификаторов
    for key, coll in (("company_id", "companies"), ("statement_id", "statements"), ("doc_id", "documents"),
                      ("claim_id", "claims")):
        seen = set()
        for i, item in enumerate(case[coll]):
            if item[key] in seen:
                errs.append(_err("L1", f"$.{coll}[{i}].{key}", f"идентификатор {key} = «{item[key]}» повторяется"))
            seen.add(item[key])
    for i, d in enumerate(case["documents"]):
        seen = set()
        for j, b in enumerate(d["integrity"]):
            if b["block_id"] in seen:
                errs.append(_err("L1", f"$.documents[{i}].integrity[{j}].block_id",
                                 f"блок «{b['block_id']}» повторяется в документе {d['doc_id']}"))
            seen.add(b["block_id"])

    companies = {c["company_id"] for c in case["companies"]}
    statements = {s["statement_id"]: s for s in case["statements"]}
    docs = {d["doc_id"]: d for d in case["documents"]}

    # L2: company_id из companies
    for coll in ("statements", "documents", "claims"):
        for i, item in enumerate(case[coll]):
            if item["company_id"] not in companies:
                errs.append(_err("L2", f"$.{coll}[{i}].company_id",
                                 f"компании «{item['company_id']}» нет в companies"))

    # L7: синтетика
    if case["synthetic"] is False and (any(c["synthetic"] for c in case["companies"])
                                       or any(d["synthetic"] for d in case["documents"])):
        errs.append(_err("L7", "$.synthetic", "кейс помечен как не синтетический, а компании или документы — синтетические"))

    # L11: дата заявления не позже даты проверки
    for i, s in enumerate(case["statements"]):
        if s["date"] > case["check_date"]:
            errs.append(_err("L11", f"$.statements[{i}].date",
                             f"заявление {s['statement_id']} датировано {s['date']}, позже даты проверки {case['check_date']}"))

    mc = case.get("market_context")
    if mc and mc["window"]["start"] > mc["window"]["end"]:
        errs.append(_err("L4", "$.market_context.window", "окно рынка: начало позже конца"))

    market_names = None
    for i, c in enumerate(case["claims"]):
        p = f"$.claims[{i}]"
        st = statements.get(c["statement_id"])
        if st is None:
            errs.append(_err("L3", f"{p}.statement_id", f"заявления «{c['statement_id']}» нет"))
        elif st["company_id"] != c["company_id"]:
            errs.append(_err("L3", f"{p}.statement_id",
                             f"заявление «{c['statement_id']}» принадлежит компании {st['company_id']}, "
                             f"утверждение — компании {c['company_id']}"))
        per = c["metric"]["period"]
        if per["from"] > per["to"]:
            errs.append(_err("L4", f"{p}.metric.period", "период утверждения: начало позже конца"))
        if c["type"] == "market_price_change" and per["from"] == per["to"]:
            errs.append(_err("L4", f"{p}.metric.period", "для изменения рыночной цены нужны два разных месяца"))

        reqs = c["required_evidence"]
        allowed = ALLOWED[c["type"]]
        if c["type"] in ("cost_pass_through", "market_price_change"):
            if len(reqs) != 1 or reqs[0]["rule"] not in allowed:
                errs.append(_err("L8", f"{p}.required_evidence",
                                 f"для типа {c['type']} допустима ровно одна запись {next(iter(allowed))}"))
        for j, r in enumerate(reqs):
            rp = f"{p}.required_evidence[{j}]"
            rule = r["rule"]
            if rule == "market_context":
                if r["doc_kinds"]:
                    errs.append(_err("L8", f"{rp}.doc_kinds", "у market_context документов нет: doc_kinds должен быть пустым"))
                continue
            if rule not in allowed:
                errs.append(_err("L8", f"{rp}.rule", f"правило {rule} недопустимо для типа {c['type']}"))
                continue
            bad_kinds = sorted(set(r["doc_kinds"]) - allowed[rule])
            if bad_kinds:
                errs.append(_err("L8", f"{rp}.doc_kinds",
                                 f"виды документов {', '.join(bad_kinds)} недопустимы для {rule} у типа {c['type']}"))
            if rule == "value_match":
                f = r["inputs"][0]
                if not f.startswith(VALUE_FIELD_PREFIX[c["type"]]):
                    errs.append(_err("L9", f"{rp}.inputs",
                                     f"для типа {c['type']} поле должно начинаться с {VALUE_FIELD_PREFIX[c['type']]}"))
            if rule == "pass_through_bound":
                shares, changes, bad = [], [], []
                for name in r["inputs"]:
                    if name.startswith("cost_share."):
                        shares.append(name[len("cost_share."):])
                    elif name.startswith("cost_change."):
                        changes.append(name[len("cost_change."):])
                    else:
                        bad.append(name)
                if bad or sorted(shares) != sorted(changes) or len(set(shares)) != len(shares):
                    errs.append(_err("L5", f"{rp}.inputs",
                                     "статьи cost_share.X и cost_change.X должны быть парными, каждая один раз"))
            if rule == "series_change":
                for k in r["doc_kinds"]:
                    if AGGREGATION_BY_KIND.get(k) != r["aggregation"]:
                        errs.append(_err("L10", f"{rp}.aggregation",
                                         f"свёртка {r['aggregation']} не подходит к виду {k}"))
            if "doc_id" in r and r["doc_id"] in docs and docs[r["doc_id"]]["kind"] not in r["doc_kinds"]:
                errs.append(_err("L12", f"{rp}.doc_id",
                                 f"документ {r['doc_id']} вида {docs[r['doc_id']]['kind']} не из doc_kinds"))

        # L6: рынок
        if c["type"] == "market_price_change":
            if not mc:
                errs.append(_err("L6", f"{p}.metric", "для изменения рыночной цены в кейсе нет market_context"))
                continue
            if market_names is None:
                try:
                    market_names = _market_products(mc["pair_id"])
                except Exception as exc:  # каталог недоступен — кейс не принимаем, а не гадаем
                    errs.append(_err("L6", "$.market_context.pair_id", f"каталог пар не читается: {exc}"))
                    market_names = set()
                    continue
                if market_names is None:
                    errs.append(_err("L6", "$.market_context.pair_id", f"пары «{mc['pair_id']}» нет в каталоге"))
                    market_names = set()
                    continue
            if market_names and c["metric"]["product"] not in market_names:
                errs.append(_err("L6", f"{p}.metric.product",
                                 f"товар «{c['metric']['product']}» не входит в пару {mc['pair_id']}"))
            w = mc["window"]
            if per["from"] < w["start"] or per["to"] > w["end"]:
                errs.append(_err("L6", f"{p}.metric.period", f"период утверждения вне окна {w['start']}…{w['end']}"))
    return errs


def _relpath(path: Path) -> str | None:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return None


def _refusal(code: str, errors: list[dict]) -> dict:
    first = errors[0]["message_ru"] if errors else code
    more = f" (и ещё ошибок: {len(errors) - 1})" if len(errors) > 1 else ""
    return {"status": "refused", "refusal_code": code, "refusal_reason": f"кейс не принят: {first}{more}",
            "errors": errors}


def _accept(obj, case_path: str | None, file_sha256: str | None) -> dict:
    """Проверка объекта кейса: типы, схема, L1–L12. Ошибка — _Refused."""
    foreign = _find_foreign(obj)
    if foreign:
        raise _Refused("not_decimal", [_err("not_decimal", foreign,
                                            f"{foreign}: недопустимый тип значения; числа кейса — только Decimal или int")])
    errors = sorted(_validator().iter_errors(obj), key=lambda e: (_json_path(e.absolute_path), e.message))
    if errors:
        raise _Refused("schema", [_err("schema", _json_path(e.absolute_path), f"{_json_path(e.absolute_path)}: {e.message}")
                                  for e in errors])
    sem = _semantic(obj)
    if sem:
        raise _Refused(sem[0]["code"], sem)
    return {"status": "loaded", "case": obj, "case_path": case_path, "file_sha256": file_sha256,
            "case_sha256": sha256_canonical(obj)}


def load_case(path) -> dict:
    """Файл кейса -> {"status": "loaded", "case", "case_path", "file_sha256", "case_sha256"}
    или {"status": "refused", "refusal_code", "refusal_reason", "errors"}. Исключений наружу нет."""
    try:
        p = Path(path)
        raw = p.read_bytes()
    except (OSError, TypeError, ValueError) as exc:
        return _refusal("unreadable", [_err("unreadable", "$", f"файл кейса не читается: {exc}")])
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return _refusal("encoding", [_err("encoding", "$", f"файл кейса не в UTF-8: {exc}")])
    try:
        obj = parse_json(text)
    except (ValueError, RecursionError) as exc:
        return _refusal("bad_json", [_err("bad_json", "$", f"файл кейса — не корректный JSON: {exc}")])
    try:
        return _accept(obj, _relpath(p), hashlib.sha256(raw).hexdigest())
    except _Refused as exc:
        return _refusal(exc.code, exc.errors)
    except Exception as exc:  # noqa: BLE001 — обещание контракта: без исключений наружу
        return _refusal("internal", [_err("internal", "$", f"внутренняя ошибка проверки кейса: {exc}")])


def load_case_data(obj, case_path: str | None = None) -> dict:
    """Уже разобранный объект кейса (например, из parse_json) -> как load_case."""
    try:
        return _accept(obj, case_path, None)
    except _Refused as exc:
        return _refusal(exc.code, exc.errors)
    except Exception as exc:  # noqa: BLE001
        return _refusal("internal", [_err("internal", "$", f"внутренняя ошибка проверки кейса: {exc}")])


def _as_loaded(case) -> dict:
    if isinstance(case, dict) and case.get("status") in ("loaded", "refused") and ("case" in case or "errors" in case):
        return case
    if isinstance(case, (str, Path)):
        return load_case(case)
    return load_case_data(case)


# ---------------------------------------------------------------- doc_integrity (§C.4.1, §C.11.1 п.5, §C.12.2)

def doc_integrity(doc: dict, check_date: str) -> dict:
    """Целостность документа: {"integrity": "ok"|"defective", "defects": [коды], "defect_details": [...],
    "sum_check": "not_applicable"|"ok"|"mismatch"|"incomplete"}."""
    found: dict[str, list[str]] = {}

    def add(code, where, text):
        found.setdefault(code, []).append(f"{where}: {text}")

    kind, period = doc["kind"], doc.get("period")
    pf = pt = None
    if period:
        pf, pt = period["from"], period["to"]
        if pf > pt:
            add("bad_period", "period", f"начало {pf} позже конца {pt}")
        # §C.12.2 п.1: у договора период действия может быть позже подписания — не дефект.
        if kind != "supply_contract" and doc["date"][:7] <= pt:
            add("dated_before_period_end", "date",
                f"документ от {doc['date']} не может содержать итог месяца {pt}")
    if doc["date"] > check_date:
        add("dated_after_check", "date", f"документ от {doc['date']} позже даты проверки {check_date}")

    with localcontext(_CTX):
        sums = []
        for b in doc["integrity"]:
            bid, tot, lines = b["block_id"], b["declared_total"], b["lines"]
            if tot is None and lines is None:
                sums.append("not_applicable")
                continue
            if tot is None or lines is None or lines == []:
                add("incomplete", f"integrity.{bid}", "нет итога или строк")
                sums.append("incomplete")
                continue
            ok = True
            for k, ln in enumerate(lines):
                if ln["unit"] != tot["unit"]:
                    add("unit_mismatch", f"integrity.{bid}.lines[{k}]",
                        f"единица строки «{ln['unit']}», итога «{tot['unit']}»")
                    ok = False
                if ln["value"] is None:
                    add("incomplete", f"integrity.{bid}.lines[{k}]", "у строки нет значения")
                    ok = False
                if "date" in ln and pf is not None and not pf <= ln["date"][:7] <= pt:
                    add("date_out_of_period", f"integrity.{bid}.lines[{k}]", f"дата {ln['date']} вне {pf}…{pt}")
            if tot["value"] is None:
                add("incomplete", f"integrity.{bid}.declared_total", "у итога нет значения")
                ok = False
            if not ok:
                sums.append("incomplete")
                continue
            s = sum((_d(ln["value"]) for ln in lines), _ZERO)
            t = _d(tot["value"])
            bad = (abs(s - t) > _SUM_TOL * abs(t)) if t != 0 else (s != 0)
            if bad:
                add("sum_mismatch", f"integrity.{bid}", f"сумма строк {_num_text(s)} при итоге {_num_text(t)}")
            sums.append("mismatch" if bad else "ok")

        shares = []
        for name in sorted(doc.get("fields") or {}):
            f = doc["fields"][name]
            v, unit = f["value"], f["unit"]
            if name.startswith("cost_share.") and unit != "share":
                add("unit_mismatch", f"fields.{name}", f"доля в «{unit}», нужно share")
            if name.split(".")[0].endswith("_change") and unit != "ratio":
                add("unit_mismatch", f"fields.{name}", f"изменение в «{unit}», нужно ratio")
            if v is None:
                add("null_value", f"fields.{name}", "значение не указано")
                continue
            v = _d(v)
            if name.startswith("cost_share."):
                if not _ZERO <= v <= _ONE:
                    add("share_out_of_range", f"fields.{name}", f"доля {_num_text(v)} вне [0; 1]")
                shares.append(v)
            if name.split(".")[0].endswith("_change") and v < -_ONE:
                add("change_below_minus_one", f"fields.{name}", f"изменение {_num_text(v)} меньше −1")
        if shares and sum(shares, _ZERO) > _ONE:      # §C.12.3 п.2: точно, без допуска
            add("share_sum_exceeds_one", "fields", f"сумма долей {_num_text(sum(shares, _ZERO))} больше 1")

        # §C.11.1 п.5: доля себестоимости в цене s_cost = себестоимость ÷ цена, обе из документа.
        fields = doc.get("fields") or {}
        uc, up = fields.get("unit_cost_at_period_start"), fields.get("unit_price_at_period_start")
        if uc is not None and up is not None and uc["value"] is not None and up["value"] is not None:
            if uc["unit"] != up["unit"] or uc["unit"] in ("share", "ratio"):
                add("unit_mismatch", "fields.unit_cost_at_period_start",
                    f"себестоимость в «{uc['unit']}», цена в «{up['unit']}»: нужна одна денежная единица")
            c, p = _d(uc["value"]), _d(up["value"])
            if p <= 0:
                add("nonpositive_price", "fields.unit_price_at_period_start", f"цена {_num_text(p)} не больше нуля")
            elif c <= 0 or c > p:
                add("cost_share_out_of_range", "fields.unit_cost_at_period_start",
                    f"доля себестоимости в цене {_num_text(c)} / {_num_text(p)} вне (0; 1]")

        s = doc.get("series")
        if s is not None and kind in SERIES_KINDS:
            if not s["qty_unit"]:
                add("unit_mismatch", "series.qty_unit", "не указана единица количества")
            if kind == "invoice_series" and not s["price_unit"]:
                add("unit_mismatch", "series.price_unit", "не указана единица цены")
            if kind != "invoice_series" and (s["price_unit"] is not None or any("price" in r for r in s["rows"])):
                add("unit_mismatch", "series.price_unit", f"у ряда {kind} цены нет")
            seen = set()
            for k, r in enumerate(s["rows"]):
                where = f"series.rows[{k}]"
                if pf is not None and not pf <= r["month"] <= pt:
                    add("date_out_of_period", where, f"месяц {r['month']} вне {pf}…{pt}")
                key = (r["month"], r.get("supplier"), r.get("row_id"))
                if key in seen:
                    add("duplicate_row", where, f"строка {r['month']} повторяется")
                seen.add(key)
                if r["qty"] is None:
                    if kind != "invoice_series":
                        add("null_value", f"{where}.qty", "количество не указано")
                elif _d(r["qty"]) < 0:
                    add("negative_quantity", f"{where}.qty", f"количество {_num_text(r['qty'])} меньше нуля")
                if kind == "invoice_series":
                    if r.get("price") is None:
                        add("null_value", f"{where}.price", "цена не указана")
                    elif _d(r["price"]) <= 0:
                        add("nonpositive_price", f"{where}.price", f"цена {_num_text(r['price'])} не больше нуля")

        if kind == "price_notice":
            for key in ("price_before", "price_after"):
                if _d(doc[key]) <= 0:
                    add("nonpositive_price", key, f"цена {_num_text(doc[key])} не больше нуля")

    if not sums or all(x == "not_applicable" for x in sums):
        sum_check = "not_applicable"
    elif "mismatch" in sums:
        sum_check = "mismatch"
    elif "incomplete" in sums:
        sum_check = "incomplete"
    else:
        sum_check = "ok"
    defects = [c for c in DEFECT_ORDER if c in found]
    return {"integrity": "defective" if defects else "ok", "defects": defects,
            "defect_details": [{"code": c, "details_ru": found[c]} for c in defects], "sum_check": sum_check}


# ---------------------------------------------------------------- сравнение (§C.4.2)

def _expected(metric: dict) -> dict:
    v, t, op = _d(metric["value"]), _d(metric["tolerance"]), metric["operator"]
    with localcontext(_CTX):
        if op == ">=":
            return {"operator": ">=", "value": v - t, "from": "claim.metric.value − tolerance"}
        if op == "<=":
            return {"operator": "<=", "value": v + t, "from": "claim.metric.value + tolerance"}
        return {"operator": "in", "value": [v - t, v + t], "from": "claim.metric.value ± tolerance"}


def _passes(x: Decimal, exp: dict) -> bool:
    if exp["operator"] == ">=":
        return x >= exp["value"]
    if exp["operator"] == "<=":
        return x <= exp["value"]
    lo, hi = exp["value"]
    return lo <= x <= hi


def _expected_text(exp: dict) -> str:
    if exp["operator"] == ">=":
        return f"не меньше {_pct(exp['value'])}"
    if exp["operator"] == "<=":
        return f"не больше {_pct(exp['value'])}"
    return f"от {_pct(exp['value'][0])} до {_pct(exp['value'][1])}"


def _expected_text_uz(exp: dict) -> str:
    if exp["operator"] == ">=":
        return f"kamida {_pct(exp['value'])}"
    if exp["operator"] == "<=":
        return f"koʻpi bilan {_pct(exp['value'])}"
    return f"{_pct(exp['value'][0])} dan {_pct(exp['value'][1])} gacha"


def _out_expected(exp: dict) -> dict:
    v = exp["value"]
    return {**exp, "value": [_out(v[0]), _out(v[1])] if isinstance(v, list) else _out(v)}


# ---------------------------------------------------------------- правила

def _geo_text(g: dict) -> str:
    return f"{GEO_LEVEL_RU[g['level']]}: {g['name']}"


def _same_geo(a: dict, b: dict) -> bool:
    return a["level"] == b["level"] and a["name"] == b["name"]


def _doc_ref(doc: dict) -> dict:
    return {"doc_id": doc["doc_id"], "date": doc["date"], "issuer": dict(doc["issuer"])}


ORIGIN_KEYS = ("source", "source_span", "doc_ref")   # расширение v0.2.1: происхождение значения, на статус не влияет


def _origin(src: dict) -> dict:
    """Происхождение значения из кейса — без изменений."""
    return {k: src[k] for k in ORIGIN_KEYS if k in src}


def _field_input(doc: dict, name: str) -> dict:
    f = doc["fields"][name]
    return {"doc_id": doc["doc_id"], "field": name, "value": f["value"], "unit": f["unit"], "date": doc["date"],
            **_origin(f)}


def _check(i: int, rule: str, doc: dict | None, exp: dict, *, inputs=None, computed=None, passed=None,
           null_reason=None, reason_ru="", reason_uz="") -> dict:
    return {"requirement_index": i, "rule": rule, "doc": _doc_ref(doc) if doc else None, "inputs": inputs or [],
            "computed": computed, "expected": exp, "passed": passed, "null_reason": null_reason,
            "reason_ru": reason_ru, "reason_uz": reason_uz}


NULL_UZ = {
    "no_document": "kerakli turdagi hujjat yoʻq",
    "missing_field": "hujjatlarda kerakli koʻrsatkich yoʻq",
    "period_mismatch": "hujjat davri tasdiq davriga toʻgʻri kelmaydi",
    "wrong_company": "hujjat boshqa kompaniyaga tegishli",
    "document_defective": "hujjat yaxlitlik tekshiruvidan oʻtmadi",
    "share_basis_not_unit_cost": "ulushlar davr boshidagi birlik tannarxidan olinmagan",
    "scope_partial_not_checked": "qisman tushuntirish haqidagi tasdiq bu qoida bilan tekshirilmaydi",
    "series_point_missing": "qatorda kerakli oy satrlari yoʻq",
    "quantity_missing": "qatorda miqdor koʻrsatilmagan; narx miqdor boʻyicha tortilgan oʻrtacha sifatida hisoblanadi",
    "division_by_zero": "bazaviy oy miqdori nolga teng; noldan oʻzgarish aniqlanmagan",
    "aggregate_series_not_disclosing": "agregatlangan qator bu koʻrsatkichni ochib bermaydi",
    "f5_inexpressible": "tasdiq sharti F5 shaklida ifodalanmaydi",
    "f5_non_identifiable": "bozor bilan solishtirish aniq natija bermadi",
    "f5_depends_on_reading": "bozor bilan solishtirish aniq natija bermadi",
    "f5_refused": "bozor bilan solishtirish aniq natija bermadi",
    "f5_error": "bozor bilan solishtirish aniq natija bermadi",
    "cost_share_in_price_missing": "kalkulyatsiya kerak: hujjatdan birlik tannarxi va birlik narxi",
    "geography_mismatch": "hujjat yoki qator boshqa geografiyaga tegishli",
    "contract_terms_only": "shartnoma yetkazib berish faktini emas, shartlarni tasdiqlaydi",
}


def _null(i, rule, doc, exp, reason, text, inputs=None) -> dict:
    return _check(i, rule, doc, exp, inputs=inputs, null_reason=reason, reason_ru=text, reason_uz=NULL_UZ[reason])


def _value_match(i: int, claim: dict, req: dict, doc: dict, exp: dict) -> dict:
    """§C.4.2."""
    name = req["inputs"][0]
    f = doc["fields"][name]
    x = _d(f["value"])
    ok = _passes(x, exp)
    computed = {"value": _out(x), "unit": f["unit"], "formula": f"{name} = {_num_text(x)}"}
    where = "в пределах" if ok else "вне пределов"
    return _check(i, "value_match", doc, exp, inputs=[_field_input(doc, name)], computed=computed, passed=ok,
                  reason_ru=f"{name} по документу {doc['doc_id']}: {_pct(x)}, {where} заявленного "
                            f"({_expected_text(exp)}, допуск {_pp(claim['metric']['tolerance'])})",
                  reason_uz=f"{doc['doc_id']} hujjati boʻyicha {name}: {_pct(x)}; tasdiq: {_expected_text_uz(exp)}")


def _pass_through_bound(i: int, claim: dict, req: dict, doc: dict, exp: dict) -> dict:
    """§C.4.3 с РД-4 (§C.11.1): B = s_cost × Σ share_i × change_i, s_cost = себестоимость ÷ цена единицы из документа."""
    rule = "pass_through_bound"
    if claim["scope"] == "partial":
        return _null(i, rule, doc, exp, "scope_partial_not_checked",
                     "утверждение о частичном объяснении этим правилом не проверяется")
    if doc.get("share_basis") != "unit_cost_at_period_start":
        return _null(i, rule, doc, exp, "share_basis_not_unit_cost",
                     f"доли статей в документе {doc['doc_id']} указаны не от себестоимости единицы на начало периода")
    fields = doc["fields"]
    cost_name, price_name = "unit_cost_at_period_start", "unit_price_at_period_start"
    cost, price = _d(fields[cost_name]["value"]), _d(fields[price_name]["value"])
    items = []
    for name in req["inputs"]:
        item = name.split(".", 1)[1]
        if item not in items:
            items.append(item)
    inputs = [_field_input(doc, f"cost_share.{x}") for x in items] + [_field_input(doc, f"cost_change.{x}") for x in items]
    inputs += [_field_input(doc, cost_name), _field_input(doc, price_name)]
    if cost == price:
        # §C.11.1 п.4: доля 1,0 по умолчанию запрещена — такая калькуляция источником s_cost не служит.
        return _null(i, rule, doc, exp, "cost_share_in_price_missing",
                     f"в документе {doc['doc_id']} себестоимость единицы равна цене (доля 1,0): значение по умолчанию "
                     "не подставляется, нужна калькуляция себестоимости и цены единицы", inputs=inputs)
    terms = [(_d(fields[f"cost_share.{x}"]["value"]), _d(fields[f"cost_change.{x}"]["value"])) for x in items]
    raw = sum((s * c for s, c in terms), _ZERO)
    b = cost * raw / price
    ok = _passes(b, exp)
    formula = (f"{_num_text(cost)} / {_num_text(price)} × ("
               + " + ".join(f"{_num_text(s)} × {_num_text(c)}" for s, c in terms) + ")")
    computed = {"value": _out(b), "unit": "ratio", "formula": formula, "cost_share_in_price": _out(cost / price),
                "cost_share_in_price_doc": doc["doc_id"], "items_contribution": _out(raw)}
    where = "в пределах" if ok else "вне пределов"
    return _check(i, rule, doc, exp, inputs=inputs, computed=computed, passed=ok,
                  reason_ru=f"вклад статей при пропорциональном переносе {_pct(b)} (доля себестоимости в цене "
                            f"{_pct(cost / price)} по документу {doc['doc_id']}), {where} заявленного "
                            f"({_expected_text(exp)}, допуск {_pp(claim['metric']['tolerance'])})",
                  reason_uz=f"mutanosib oʻtkazishda moddalar hissasi {_pct(b)} ({doc['doc_id']} hujjati); "
                            f"tasdiq: {_expected_text_uz(exp)}")


def _series_change(i: int, claim: dict, req: dict, doc: dict, exp: dict) -> dict:
    """§C.4.4: цена — средняя, взвешенная по количеству; объём — сумма за месяц. Невзвешенная средняя не считается."""
    rule = "series_change"
    s = doc["series"]
    m0, m1 = claim["metric"]["period"]["from"], claim["metric"]["period"]["to"]
    inputs = []
    for r in s["rows"]:
        row = {"doc_id": doc["doc_id"], "month": r["month"], "qty": r["qty"], "qty_unit": s["qty_unit"]}
        if "price" in r:
            row.update(price=r["price"], price_unit=s["price_unit"])
        for k in ("supplier", "row_id"):
            if k in r:
                row[k] = r[k]
        row.update(_origin(r))
        inputs.append(row)
    rows0 = [r for r in s["rows"] if r["month"] == m0]
    rows1 = [r for r in s["rows"] if r["month"] == m1]
    absent = [m for m, rows in ((m0, rows0), (m1, rows1)) if not rows]
    if absent:
        return _null(i, rule, doc, exp, "series_point_missing",
                     f"в ряду документа {doc['doc_id']} нет строк за {', '.join(absent)}", inputs=inputs)
    agg = req["aggregation"]
    if agg == "qty_weighted_price":
        if any(r["qty"] is None for r in rows0 + rows1):
            return _null(i, rule, doc, exp, "quantity_missing",
                         f"в ряду документа {doc['doc_id']} нет количества по строкам за {m0} или {m1}; цена "
                         "считается как средняя, взвешенная по количеству", inputs=inputs)
        q0 = sum((_d(r["qty"]) for r in rows0), _ZERO)
        q1 = sum((_d(r["qty"]) for r in rows1), _ZERO)
        if q0 == 0 or q1 == 0:
            return _null(i, rule, doc, exp, "division_by_zero",
                         f"количество за {m0 if q0 == 0 else m1} равно нулю: средняя цена не определена", inputs=inputs)
        p0 = sum((_d(r["qty"]) * _d(r["price"]) for r in rows0), _ZERO) / q0
        p1 = sum((_d(r["qty"]) * _d(r["price"]) for r in rows1), _ZERO) / q1
        x = p1 / p0 - _ONE

        def part(rows, q):
            return "((" + " + ".join(f"{_num_text(r['qty'])}×{_num_text(r['price'])}" for r in rows) + f")/{_num_text(q)})"
        formula = f"{part(rows1, q1)} / {part(rows0, q0)} − 1"
        computed = {"value": _out(x), "unit": "ratio", "formula": formula, "aggregation": agg,
                    "from": {"month": m0, "qty_weighted_price": _out(p0), "qty": _out(q0)},
                    "to": {"month": m1, "qty_weighted_price": _out(p1), "qty": _out(q1)},
                    "price_unit": s["price_unit"]}
        what = (f"средняя цена, взвешенная по количеству: {m0} — {_ru(_out(p0))}, {m1} — "
                f"{_ru(_out(p1))} {s['price_unit']}; изменение {_pct(x)}")
    else:
        q0 = sum((_d(r["qty"]) for r in rows0), _ZERO)
        q1 = sum((_d(r["qty"]) for r in rows1), _ZERO)
        if q0 == 0:
            return _null(i, rule, doc, exp, "division_by_zero",
                         f"количество за {m0} равно нулю: изменение от нуля не определено", inputs=inputs)
        x = q1 / q0 - _ONE
        formula = ("(" + " + ".join(_num_text(r["qty"]) for r in rows1) + ") / ("
                   + " + ".join(_num_text(r["qty"]) for r in rows0) + ") − 1")
        computed = {"value": _out(x), "unit": "ratio", "formula": formula, "aggregation": agg,
                    "from": {"month": m0, "qty": _out(q0)}, "to": {"month": m1, "qty": _out(q1)},
                    "qty_unit": s["qty_unit"]}
        what = f"количество за месяц: {m0} — {_ru(q0)}, {m1} — {_ru(q1)} {s['qty_unit']}; изменение {_pct(x)}"
    ok = _passes(x, exp)
    where = "в пределах" if ok else "вне пределов"
    return _check(i, rule, doc, exp, inputs=inputs, computed=computed, passed=ok,
                  reason_ru=f"{what} по документу {doc['doc_id']}, {where} заявленного ({_expected_text(exp)}, "
                            f"допуск {_pp(claim['metric']['tolerance'])})",
                  reason_uz=f"{doc['doc_id']} hujjati qatori boʻyicha oʻzgarish {_pct(x)}; tasdiq: {_expected_text_uz(exp)}")


RULES = {"value_match": _value_match, "pass_through_bound": _pass_through_bound, "series_change": _series_change}


def _has_inputs(doc: dict, req: dict) -> bool:
    if req["rule"] == "series_change":
        return doc.get("series") is not None
    fields = doc.get("fields") or {}
    return all(name in fields for name in req.get("inputs", []))


def _period_ok(doc: dict, claim: dict, rule: str) -> bool:
    dp, cp = doc.get("period"), claim["metric"]["period"]
    if dp is None:
        return False
    if rule == "series_change":
        return dp["from"] <= cp["from"] and dp["to"] >= cp["to"]
    return dp["from"] == cp["from"] and dp["to"] == cp["to"]


def _run_requirement(case: dict, claim: dict, i: int, req: dict, integrity: dict, doc_notes: dict) -> list[dict]:
    """§C.4.0: отбор документов и проверки по одной записи required_evidence.
    doc_notes[doc_id] = (used: bool, not_used_reason | None) — для блока documents."""
    rule, exp = req["rule"], _expected(claim["metric"])
    kinds = ", ".join(req["doc_kinds"]) or "—"
    per = claim["metric"]["period"]
    period_txt = f"{per['from']}…{per['to']}"
    if rule == "market_context":
        return [_market_context(case, claim, i, exp)]

    docs = {d["doc_id"]: d for d in case["documents"]}
    if "doc_id" in req:
        d = docs.get(req["doc_id"])
        if d is None:
            return [_null(i, rule, None, exp, "no_document", f"документа {req['doc_id']} в кейсе нет")]
        if d["company_id"] != claim["company_id"]:
            doc_notes.setdefault(d["doc_id"], [False, "wrong_company"])
            return [_null(i, rule, d, exp, "wrong_company",
                          f"документ {d['doc_id']} относится к компании {d['company_id']}, "
                          f"утверждение — к компании {claim['company_id']}")]
        D = [d]
    else:
        D = sorted((d for d in case["documents"]
                    if d["company_id"] == claim["company_id"] and d["kind"] in req["doc_kinds"]),
                   key=lambda d: d["doc_id"])
        if not D:
            return [_null(i, rule, None, exp, "no_document",
                          f"документа вида {kinds} у компании {claim['company_id']} нет")]

    def note(doc_id, used, reason=None):
        cur = doc_notes.get(doc_id)
        if cur is None or (used and not cur[0]):
            doc_notes[doc_id] = [used, None if used else reason]

    E = [d for d in D if _has_inputs(d, req)]
    for d in D:
        if d not in E:
            note(d["doc_id"], False, "missing_field")
    if not E:
        what = "ряд" if rule == "series_change" else ", ".join(req.get("inputs", []))
        return [_null(i, rule, None, exp, "missing_field", f"в документах вида {kinds} нет показателя: {what}")]

    if rule == "pass_through_bound":       # §C.11.1 п.3: без себестоимости и цены единицы документ не годится
        priced = [d for d in E if (d.get("fields") or {}).get("unit_cost_at_period_start") is not None
                  and d["fields"].get("unit_price_at_period_start") is not None]
        for d in E:
            if d not in priced:
                note(d["doc_id"], False, "cost_share_in_price_missing")
        if not priced:
            return [_null(i, rule, None, exp, "cost_share_in_price_missing",
                          "нужна калькуляция: себестоимость единицы и цена единицы из документа")]
        E = priced

    P = [d for d in E if _period_ok(d, claim, rule)]
    for d in E:
        if d not in P:
            note(d["doc_id"], False, "period_mismatch")
    if not P:
        shown = "; ".join(f"{d['doc_id']}: {d['period']['from']}…{d['period']['to']}" if d.get("period")
                          else f"{d['doc_id']}: без периода" for d in E)
        verb = "не покрывает период" if rule == "series_change" else "не совпадает с периодом"
        return [_null(i, rule, None, exp, "period_mismatch",
                      f"период документа ({shown}) {verb} утверждения {period_txt}")]

    checks = []
    for d in P:
        integ = integrity[d["doc_id"]]
        if not _same_geo(d["geography"], claim["geography"]):           # §C.11.2 п.5
            note(d["doc_id"], False, "geography_mismatch")
            checks.append(_null(i, rule, d, exp, "geography_mismatch",
                                f"документ относится к ({_geo_text(d['geography'])}), утверждение — к "
                                f"({_geo_text(claim['geography'])})"))
            continue
        if integ["integrity"] != "ok":
            note(d["doc_id"], False, "document_defective")
            checks.append(_null(i, rule, d, exp, "document_defective",
                                f"документ {d['doc_id']} не прошёл проверку целостности: {', '.join(integ['defects'])}"))
            continue
        if d["kind"] == "supply_contract" and claim["type"] == "supply_volume":    # §C.12.2 п.2
            note(d["doc_id"], False, "contract_terms_only")
            checks.append(_null(i, rule, d, exp, "contract_terms_only",
                                "договор подтверждает условия, а не факт поставки"))
            continue
        ch = RULES[rule](i, claim, req, d, exp)
        note(d["doc_id"], ch["passed"] is not None, None if ch["passed"] is not None else ch["null_reason"])
        checks.append(ch)
    return checks


F5_MAP = {  # §C.4.5 п.3 (РД-1): ответ F5 -> (passed, null_reason)
    "supported_within_limits": (True, None),
    "refuted": (False, None),
    "non_identifiable": (None, "f5_non_identifiable"),
    "depends_on_reading": (None, "f5_depends_on_reading"),
}


def _engine_number(x) -> Decimal:
    """Число из ответа F5 -> Decimal через его текстовую запись (без арифметики вне Decimal)."""
    return x if isinstance(x, Decimal) else Decimal(repr(x))


def _f5_form(claim: dict) -> dict | None:
    """§C.4.5 п.2: утверждение -> форма F5; None — условие не выражается в F5."""
    m = claim["metric"]
    op, v, t = m["operator"], _d(m["value"]), _d(m["tolerance"])
    if op == ">=" and v >= 0:
        direction, qualifier = "up", "at_least"
    elif op == "<=" and v <= 0:
        direction, qualifier = "down", "at_least"
    elif op == "=":
        direction, qualifier = ("up" if v > 0 else "down" if v < 0 else "same"), "about"
    else:
        return None
    return {"product": m["product"], "period_a": m["period"]["to"], "period_b": m["period"]["from"],
            "direction": direction, "qualifier": qualifier, "unit": "percent",
            "magnitude": _num_text(abs(v) * _HUNDRED), "tolerance": _num_text(t * _HUNDRED)}


def _market_context(case: dict, claim: dict, i: int, exp: dict) -> dict:
    """§C.4.5 с РД-5 (§C.11.2): только market_price_change и только при совпадении geography утверждения и ряда."""
    rule = "market_context"
    mc = case.get("market_context")
    if claim["type"] != "market_price_change" or not mc:
        return _null(i, rule, None, exp, "aggregate_series_not_disclosing",
                     "агрегированный ряд не раскрывает этот показатель")
    if not _same_geo(claim["geography"], mc["geography"]):
        return _null(i, rule, None, exp, "geography_mismatch",
                     f"агрегированный ряд ({_geo_text(mc['geography'])}) не раскрывает показатель для "
                     f"утверждения ({_geo_text(claim['geography'])})")
    form = _f5_form(claim)
    if form is None:
        return _null(i, rule, None, exp, "f5_inexpressible", "условие утверждения не выражается в форме F5")
    from . import claims_live
    try:
        res = claims_live.check(form)
    except Exception as exc:  # noqa: BLE001 — сбой F5 не превращается в вердикт
        res = {"status": "error", "refusal_reason": f"{type(exc).__name__}: {exc}"}
    verdict = res.get("verdict") or {}
    f5 = {"form": form, "status": res.get("status"), "verdict_status": verdict.get("status"),
          "verdict_id": verdict.get("id"), "verdict_label_ru": verdict.get("label_ru"),
          "refusal_reason": res.get("refusal_reason")}
    if res.get("status") == "checked" and verdict.get("status") in F5_MAP:
        passed, reason = F5_MAP[verdict["status"]]
    elif res.get("status") == "checked":
        passed, reason = None, "f5_non_identifiable"
    elif res.get("status") == "refused":
        passed, reason = None, "f5_refused"
    else:
        passed, reason = None, "f5_error"
    computed = None
    rec = res.get("recomputed") or {}
    if passed is not None and rec.get("value") is not None and rec.get("unit") in ("процент", "percent", "%"):
        x = _engine_number(rec["value"]) / _HUNDRED
        computed = {"value": _out(x), "unit": "ratio", "formula": f"F5 {verdict.get('id')}: {rec['value']} % / 100"}
    if passed is None:
        ch = _null(i, rule, None, exp, reason,
                   "сверка с рынком (F5) не дала определённого результата"
                   + (f": {verdict.get('label_ru')}" if verdict.get("label_ru") else "")
                   + (f": {res.get('refusal_reason')}" if res.get("refusal_reason") else ""))
    else:
        where = "в пределах" if passed else "вне пределов"
        shown = f"изменение средней цены по рынку {_pct(computed['value'])}, " if computed else ""
        ch = _check(i, rule, None, exp, computed=computed, passed=passed,
                    reason_ru=f"{shown}{where} заявленного ({_expected_text(exp)}); ответ F5: {verdict.get('label_ru')}",
                    reason_uz=f"F5 javobi: {verdict.get('label_uz') or verdict.get('status')}")
    ch["f5"] = f5
    return ch


# ---------------------------------------------------------------- статус (§C.5 с §C.12.1)

def _status(claim: dict, checks: list[dict], docs: dict, statement: dict) -> tuple[str, list[str]]:
    """-> (статус, status_reasons)."""
    if any(ch["passed"] is False for ch in checks):
        return "contradicted", []
    n = len(claim["required_evidence"])
    per_req: dict[int, list[dict]] = {}
    for ch in checks:
        per_req.setdefault(ch["requirement_index"], []).append(ch)
    ok = [i for i in sorted(per_req) if all(ch["passed"] is True for ch in per_req[i])]
    nodoc = [i for i in sorted(per_req) if len(per_req[i]) == 1 and per_req[i][0]["null_reason"] == "no_document"]
    if len(ok) == n:
        cand = "supported"
    elif n >= 2 and len(ok) >= 1 and len(ok) + len(nodoc) == n:
        cand = "partially_supported"
    else:
        return "insufficient_data", []
    true_docs = [docs[ch["doc"]["doc_id"]] for i in ok for ch in per_req[i] if ch["doc"] is not None]
    if claim["type"] in SOURCE_FILTERED:
        foreign = [d for d in true_docs if d["issuer"]["type"] != "self"]
        if not foreign:
            return "insufficient_data", ["issuer_self_only"]
        # §C.12.1: независимое подтверждение — не позже заявления; если все независимые позже — не выше partially.
        if all(d["date"] > statement["date"] for d in foreign):
            return "partially_supported", ["independent_confirmation_after_statement"]
    for i in ok:                                 # фильтр даты §C.5
        ds = [docs[ch["doc"]["doc_id"]] for ch in per_req[i] if ch["doc"] is not None]
        if ds and all(d["date"] > statement["date"] for d in ds):
            return "insufficient_data", ["only_post_statement_documents"]
    return cand, []


# ---------------------------------------------------------------- тексты missing (§C.6.2)

def _missing_for(claim: dict, req: dict, ch: dict, integrity: dict) -> dict | None:
    reason = ch["null_reason"]
    per = claim["metric"]["period"]
    period = f"{per['from']}…{per['to']}"
    kinds = ", ".join(req["doc_kinds"]) or "—"
    inputs = ", ".join(req.get("inputs", [])) or ("ряд" if req["rule"] == "series_change" else "—")
    m = claim["metric"]
    table = {
        "no_document": (f"документ вида {kinds} с показателем {inputs} за {period}",
                        "без него эту часть утверждения нечем сверить"),
        "missing_field": (f"документ вида {kinds} с показателем {inputs} за {period}",
                          "без него эту часть утверждения нечем сверить"),
        "period_mismatch": (f"тот же показатель за период утверждения {period}", "показатель за другой период — другое число"),
        "wrong_company": (f"документ компании {claim['company_id']}",
                          "документ другой компании не относится к этому утверждению"),
        "share_basis_not_unit_cost": ("доли статей от себестоимости единицы на начало периода",
                                      "при другой базе долей расчёт вклада неверен"),
        "scope_partial_not_checked": ("—", "утверждение о частичном объяснении этим правилом не проверяется"),
        "series_point_missing": (f"строки ряда за {per['from']} и {per['to']}", "изменение считается по названным месяцам"),
        "quantity_missing": (f"количество по каждой строке за {per['from']} и {per['to']}",
                             "цена считается как средняя, взвешенная по количеству"),
        "division_by_zero": (f"ненулевое количество за {per['from']}", "изменение от нуля не определено"),
        "aggregate_series_not_disclosing": (f"данные по показателю {m['name']} ({_geo_text(claim['geography'])})",
                                            "агрегированный ряд не раскрывает этот показатель"),
        "cost_share_in_price_missing": (f"калькуляция: себестоимость единицы и цена единицы за {per['from']}",
                                        "без доли себестоимости в цене вклад статей в цену не определён; "
                                        "доля 1,0 по умолчанию не подставляется"),
        "geography_mismatch": (f"данные по показателю {m['name']} ({_geo_text(claim['geography'])})",
                               "документ или ряд относится к другой географии"),
        "contract_terms_only": (f"накладные или акт поставки за {period}",
                                "договор подтверждает условия, а не факт поставки"),
    }
    if reason == "document_defective":
        doc_id = ch["doc"]["doc_id"]
        return {"what_ru": f"исправленный или полный документ {doc_id}",
                "why_ru": f"документ не прошёл проверку целостности: {', '.join(integrity[doc_id]['defects'])}"}
    if reason and reason.startswith("f5_"):
        return {"what_ru": f"рыночные данные за {per['from']} и {per['to']} по товару {m.get('product', '—')}",
                "why_ru": "сверка с рынком не дала определённого результата"}
    if reason in table:
        what, why = table[reason]
        return {"what_ru": what, "why_ru": why}
    if reason:
        return {"what_ru": f"проверка правилом {req['rule']}", "why_ru": "правило не дало результата"}
    return None


# ---------------------------------------------------------------- выход по утверждению (§C.6)

def _provenance_block(loaded: dict, params: dict) -> dict:
    case = loaded["case"]
    rel = loaded.get("case_path")
    if rel:
        prov = _provenance.provenance({"case": rel}, params)
    else:
        from . import CORE_TAG, VERSION
        prov = {"mvp_version": VERSION, "core_tag": CORE_TAG,
                "inputs": {"case": {"path": None, "sha256": loaded.get("file_sha256")}}, "params": params}
    prov.update({"ev_version": EV_VERSION, "rules_version": RULES_VERSION, "case_sha256": loaded["case_sha256"],
                 "docs_sha256": {d["doc_id"]: sha256_canonical(d) for d in case["documents"]}})
    return prov


def _claim_result(loaded: dict, claim: dict) -> dict:
    case = loaded["case"]
    docs = {d["doc_id"]: d for d in case["documents"]}
    statement = next(s for s in case["statements"] if s["statement_id"] == claim["statement_id"])
    integrity = {d["doc_id"]: doc_integrity(d, case["check_date"]) for d in case["documents"]}

    checks: list[dict] = []
    doc_notes: dict[str, list] = {}
    for i, req in enumerate(claim["required_evidence"]):
        checks.extend(_run_requirement(case, claim, i, req, integrity, doc_notes))

    status, reasons = _status(claim, checks, docs, statement)

    contradictions, inconsistent = [], []
    per_req: dict[int, list[dict]] = {}
    for ch in checks:
        per_req.setdefault(ch["requirement_index"], []).append(ch)
        if ch["passed"] is False:
            contradictions.append({"requirement_index": ch["requirement_index"], "claim_field": "metric.value",
                                   "stated": _d(claim["metric"]["value"]),
                                   "computed": ch["computed"]["value"] if ch["computed"] else None,
                                   "docs": [ch["doc"]["doc_id"]] if ch["doc"] else [],
                                   "source": "market_f5" if ch["rule"] == "market_context" else "document"})
    for i in sorted(per_req):
        t = [ch["doc"]["doc_id"] for ch in per_req[i] if ch["passed"] is True and ch["doc"]]
        f = [ch["doc"]["doc_id"] for ch in per_req[i] if ch["passed"] is False and ch["doc"]]
        if t and f:
            inconsistent.append({"requirement_index": i, "docs_true": t, "docs_false": f})

    missing, seen = [], set()

    def add_missing(item):
        key = (item["what_ru"], item["why_ru"])
        if key not in seen:
            seen.add(key)
            missing.append(item)

    for ch in checks:
        if ch["passed"] is None:
            item = _missing_for(claim, claim["required_evidence"][ch["requirement_index"]], ch, integrity)
            if item:
                add_missing(item)
    rules = {r["rule"] for r in claim["required_evidence"]}
    if "pass_through_bound" in rules:
        add_missing({"what_ru": "структура остальных затрат за тот же период",
                     "why_ru": "без неё нельзя оценить, объясняют ли рост другие статьи"})
    if "issuer_self_only" in reasons:
        add_missing({"what_ru": "документ контрагента или независимый документ",
                     "why_ru": "нужен документ контрагента или независимый"})
    if "only_post_statement_documents" in reasons:
        # текст §C.5 содержит «не подтвержд…», запрещённое при insufficient_data (§C.8.3); смысл тот же.
        add_missing({"what_ru": "документ, выпущенный не позже даты заявления",
                     "why_ru": "документ, выпущенный после заявления, сам по себе заявление не подкрепляет"})
    if "independent_confirmation_after_statement" in reasons:
        add_missing({"what_ru": "документ контрагента или независимый документ, выпущенный не позже даты заявления",
                     "why_ru": "подтверждение выпущено после заявления"})
    if status in ("partially_supported", "insufficient_data") and not missing:
        add_missing({"what_ru": "документы, по которым утверждение можно сверить",
                     "why_ru": "проверки не дали определённого результата"})

    # блок documents: все документы D (по всем записям), в порядке doc_id
    documents = []
    for doc_id in sorted(doc_notes):
        d, integ = docs[doc_id], integrity[doc_id]
        used, why = doc_notes[doc_id]
        documents.append({"doc_id": doc_id, "kind": d["kind"], "integrity": integ["integrity"],
                          "defects": list(integ["defects"]), "defect_details": integ["defect_details"],
                          "sum_check": integ["sum_check"], "used": bool(used),
                          "not_used_reason": None if used else why, "issuer": dict(d["issuer"]),
                          "geography": dict(d["geography"]),
                          "issued_after_statement": d["date"] > statement["date"]})

    notes_ru, notes_uz = [], []
    for e in documents:
        if e["issued_after_statement"]:
            notes_ru.append(NOTE_AFTER_STATEMENT.format(doc_id=e["doc_id"], date=docs[e["doc_id"]]["date"]))
            notes_uz.append(NOTE_AFTER_STATEMENT_UZ.format(doc_id=e["doc_id"], date=docs[e["doc_id"]]["date"]))
    decided = [docs[ch["doc"]["doc_id"]] for ch in checks if ch["passed"] is not None and ch["doc"]]
    if decided and all(d["issuer"]["type"] == "self" for d in decided):
        if status == "supported":
            notes_ru.append(NOTE_SELF_SUPPORTED)
            notes_uz.append(NOTE_SELF_SUPPORTED_UZ)
        elif status == "contradicted":
            notes_ru.append(NOTE_SELF_CONTRADICTED)
            notes_uz.append(NOTE_SELF_CONTRADICTED_UZ)
    if "independent_confirmation_after_statement" in reasons:
        notes_ru.append(NOTE_INDEPENDENT_AFTER)
        notes_uz.append(NOTE_INDEPENDENT_AFTER_UZ)

    scope_ru, scope_uz = [NOTE_BASE], [NOTE_BASE_UZ]
    if "pass_through_bound" in rules:
        scope_ru.append(NOTE_PASS_THROUGH)
        scope_uz.append(NOTE_PASS_THROUGH_UZ)
    if "market_context" in rules:
        scope_ru.append(NOTE_MARKET)
        scope_uz.append(NOTE_MARKET_UZ)
    if claim["type"] in ("supply_volume", "demand_change"):
        scope_ru.append(NOTE_NUMBER_ONLY)
        scope_uz.append(NOTE_NUMBER_ONLY_UZ)

    labels = STATUS_LABELS_MARKET if claim["type"] == "market_price_change" and status in STATUS_LABELS_MARKET \
        else STATUS_LABELS
    out_checks = []
    for ch in checks:
        c = dict(ch)
        c["expected"] = _out_expected(ch["expected"])
        out_checks.append(c)
    return {
        "claim_id": claim["claim_id"], "company_id": claim["company_id"], "statement_id": claim["statement_id"],
        "type": claim["type"], "geography": dict(claim["geography"]),
        "metric": {"name": claim["metric"]["name"], "unit": "ratio", "period": dict(claim["metric"]["period"]),
                   "operator": claim["metric"]["operator"], "value": _out(claim["metric"]["value"]),
                   "tolerance": _out(claim["metric"]["tolerance"]), **_origin(claim["metric"])},
        "status": status, "status_label_ru": labels[status][0], "status_label_uz": labels[status][1],
        "status_reasons": reasons,
        "checks": out_checks, "documents": documents,
        "contradictions": [{**c, "stated": _out(c["stated"])} for c in contradictions],
        "inconsistent_documents": inconsistent, "missing": missing,
        "notes_ru": notes_ru, "notes_uz": notes_uz,
        "scope_note_ru": " ".join(scope_ru), "scope_note_uz": " ".join(scope_uz), "uz_note": UZ_NOTE,
        "synthetic": case["synthetic"],
        "provenance": _provenance_block(loaded, {"claim_id": claim["claim_id"]}),
    }


def check_claim(case, claim_id: str) -> dict:
    """Проверка одного утверждения (§C.6). case — результат load_case, путь к файлу или объект кейса.
    Ошибка входа — {"status": "refused", ...}; исключений наружу нет."""
    loaded = _as_loaded(case)
    if loaded["status"] != "loaded":
        return {**loaded, "claim_id": claim_id}
    claim = next((c for c in loaded["case"]["claims"] if c["claim_id"] == claim_id), None)
    if claim is None:
        return {"status": "refused", "claim_id": claim_id, "refusal_code": "unknown_claim",
                "refusal_reason": f"утверждения «{claim_id}» в кейсе нет", "errors": []}
    try:
        with localcontext(_CTX):
            return _claim_result(loaded, claim)
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "claim_id": claim_id, "refusal_code": "internal",
                "refusal_reason": f"внутренняя ошибка EV: {type(exc).__name__}: {exc}", "errors": []}


# ---------------------------------------------------------------- сводка по кейсу (§C.7)

STATUSES = ("supported", "partially_supported", "contradicted", "insufficient_data")
COMPANY_RULE_RU = ("Итог по компании (правило ag01, в контракте v0.2.1 не задано): есть contradicted — contradicted; "
                   "все supported — supported; все insufficient_data — insufficient_data; иначе partially_supported.")


def _company_status(statuses: list[str]) -> str:
    if "contradicted" in statuses:
        return "contradicted"
    if statuses and all(s == "supported" for s in statuses):
        return "supported"
    if all(s == "insufficient_data" for s in statuses):
        return "insufficient_data"
    return "partially_supported"


def _observations(case: dict) -> list[dict]:
    """§C.7.2: уведомления о ценах ≥ 2 компаний — таблица без оценки близости."""
    notices = sorted((d for d in case["documents"] if d["kind"] == "price_notice"),
                     key=lambda d: (d["company_id"], d["effective_date"], d["doc_id"]))
    if len({d["company_id"] for d in notices}) < 2:
        return []
    rows = []
    for d in notices:
        before, after = _d(d["price_before"]), _d(d["price_after"])
        rows.append({"company_id": d["company_id"], "doc_id": d["doc_id"], "effective_date": d["effective_date"],
                     "change": _out(after / before - _ONE) if before > 0 else None})
    return [{"kind": "price_notices", "rows": rows, "text_ru": NOTE_OBSERVATION, "text_uz": NOTE_OBSERVATION_UZ}]


def check_case(case) -> dict:
    """Сводка по кейсу (§C.7): результаты всех утверждений, счётчики, итог по компаниям, дефектные документы.
    В дело F7 и журнал не регистрируется. Ошибка входа — {"status": "refused", ...}."""
    loaded = _as_loaded(case)
    if loaded["status"] != "loaded":
        return loaded
    c = loaded["case"]
    try:
        with localcontext(_CTX):
            results = [_claim_result(loaded, cl) for cl in c["claims"]]
            integrity = {d["doc_id"]: doc_integrity(d, c["check_date"]) for d in c["documents"]}
            observations = _observations(c)
            prov = _provenance_block(loaded, {})
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "refusal_code": "internal",
                "refusal_reason": f"внутренняя ошибка EV: {type(exc).__name__}: {exc}", "errors": []}
    counts = {s: sum(1 for r in results if r["status"] == s) for s in STATUSES}
    companies = []
    for comp in c["companies"]:
        own = [r for r in results if r["company_id"] == comp["company_id"]]
        if not own:
            continue
        st = _company_status([r["status"] for r in own])
        companies.append({"company_id": comp["company_id"], "name_ru": comp["name_ru"], "synthetic": comp["synthetic"],
                          "status": st, "status_label_ru": STATUS_LABELS[st][0], "status_label_uz": STATUS_LABELS[st][1],
                          "claims": [{"claim_id": r["claim_id"], "status": r["status"]} for r in own]})
    missing, seen = [], set()
    for r in results:
        for m in r["missing"]:
            key = (m["what_ru"], m["why_ru"])
            if key not in seen:
                seen.add(key)
                missing.append(m)
    scope_ru, scope_uz = NOTE_BASE, NOTE_BASE_UZ
    if observations:
        scope_ru, scope_uz = f"{scope_ru} {NOTE_OBSERVATION}", f"{scope_uz} {NOTE_OBSERVATION_UZ}"
    return {
        "status": "checked", "case_id": c["case_id"], "check_date": c["check_date"], "synthetic": c["synthetic"],
        "synthetic_note_ru": c.get("synthetic_note_ru"),
        "counts": counts, "companies": companies, "company_rule_ru": COMPANY_RULE_RU, "results": results,
        "defective_documents": [{"doc_id": k, "defects": v["defects"]} for k, v in sorted(integrity.items())
                                if v["defects"]],
        "missing": missing, "observations": observations,
        "scope_note_ru": scope_ru, "scope_note_uz": scope_uz, "uz_note": UZ_NOTE, "provenance": prov,
    }
