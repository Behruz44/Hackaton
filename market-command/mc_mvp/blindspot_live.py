"""F6 «Проверка заявления о детекторе»: форма специалиста -> замороженный BLINDSPOT (mc_blindspot).

Модуль только собирает вход потока W5 из полей формы и вызывает замороженный код:
    mc_blindspot.verdict.build_output  — вердикт, граница, предпосылки гарантии;
    mc_blindspot.verdict.registry      — функции реестра расчётов (порог m*, нужный объём).
Логика проверки здесь не повторяется.

Предпосылки гарантии (список зафиксирован до зерна, выборка равна жребию по зерну, объём и уровень заданы
заранее, один просмотр) форма только заявляет; заявленное не проверено, и определённого вердикта на нём нет.
Определённый вердикт возможен только при приложенном журнале протокола (поле protocol_journal: список записей,
журнал событий, проверенные записи в формате mc_blindspot/PROTOCOL.md): модуль сам пересчитывает его замороженным
mc_blindspot.protocol.verify (хеш списка до зерна, жребий HMAC-SHA256 по зерну, объём и alpha, один просмотр) и
сверяет объём, alpha, размер семейства и числа N0, n, k с формой. Любое расхождение, поддельный или неразбираемый
журнал, заявленное нарушение — вердикта нет. Ответ «да» в полях frame_committed_before_seed и sample_matches_draw
предпосылки не подтверждает. Что журнал не доказывает, записано в ограничениях результата.

Интерфейс (словарь на входе, словарь на выходе; ошибка пользователя — status = "refused" с причиной):
    fields()            -> list[dict]  описание полей формы, подсказки RU/UZ
    check(claim)        -> dict        вердикт, граница, предпосылки, происхождение
    required_n(claim)   -> dict        объём проверки, при котором заявление можно подтвердить
    examples()          -> list[dict]  примеры заявлений с известным вердиктом
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from fractions import Fraction

from mc_blindspot.protocol import FORMAT_VERSION, CHECK_KIND, NOT_COVERED, PRECONDITIONS
from mc_blindspot import protocol as _protocol
from mc_blindspot.verify_protocol import check_documents
from mc_blindspot.verdict import (InputError, OutputError, build_output, registry, verdicts)
from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.hashing import canonical, content_hash, sha256_hex

from . import CORE_TAG, VERSION
from .provenance import provenance

UZ_NOTE_RU = "узбекские тексты: официальная орфография (латиница), не вычитано носителем"
UZ_NOTE = "Oʻzbekcha matnlar rasmiy imloda yozilgan; ona tili egasi tomonidan tekshirilmagan"

CHECK_REF = "form:protocol_journal"
JOURNAL_PARTS = ("frame", "log", "results")
YES, NO, UNKNOWN = "yes", "no", "unknown"
DATA_KINDS = ("synthetic", "real")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_TEXT = 200
MAX_COUNT = 10**9

PROVENANCE_INPUTS = {
    "blindspot_verdict": "mc_blindspot/verdict.py",
    "blindspot_protocol": "mc_blindspot/protocol.py",
    "contracts_calc": "mc_contracts/calc.py",
    "core_freeze": "protocol/freeze/core_freeze_1_0.json",
}

# ---------- описание формы ----------

_F = []


def _field(name, kind, required, label_ru, label_uz, hint_ru, hint_uz, **extra):
    _F.append({"name": name, "type": kind, "required": required, "label_ru": label_ru, "label_uz": label_uz,
               "hint_ru": hint_ru, "hint_uz": hint_uz, "uz_status": UZ_NOTE_RU, **extra})


_field("claimed_share", "number", True,
       "Заявленная доля пропусков детектора (не больше)", "Detektor eʼlon qilgan oʻtkazib yuborish ulushi (koʻpi bilan)",
       "Число строго между 0 и 1: 0.2 значит «не более 20%». Доля пропусков = пропущено / (пропущено + найдено детектором).",
       "0 va 1 orasidagi son: 0.2 — «20% dan oshmaydi». Oʻtkazib yuborish ulushi = oʻtkazib yuborilgan / (oʻtkazib yuborilgan + detektor topgan).",
       min=0, max=1, exclusive=True)
_field("unflagged_records", "integer", True,
       "Размер неотобранного сегмента, записей", "Detektor belgilamagan yozuvlar soni",
       "Сколько записей детектор не отметил. Выборка берётся из них; список фиксируется до выдачи зерна.",
       "Detektor belgilamagan yozuvlar soni. Tanlanma shulardan olinadi; roʻyxat urugʻ berilguncha qayd etiladi.",
       min=1, max=MAX_COUNT)
_field("flagged_positive", "integer", True,
       "Найдено детектором и подтверждено эталоном, записей", "Detektor belgilagan va etalon tasdiqlagan yozuvlar soni",
       "Сплошная эталонная проверка отмеченных детектором записей; не меньше 1.",
       "Detektor belgilagan yozuvlarning etalon bilan yaxlit tekshiruvi; kamida 1.",
       min=1, max=MAX_COUNT)
_field("sample_size", "integer", True,
       "Объём проверки, записей в выборке", "Tekshiruv hajmi (tanlanmadagi yozuvlar soni)",
       "Объём фиксируется до зерна и до результатов; не больше размера неотобранного сегмента.",
       "Hajm urugʻdan va natijalardan oldin belgilanadi; belgilanmagan segment hajmidan oshmaydi.",
       min=0, max=MAX_COUNT)
_field("observed_misses", "integer", True,
       "Наблюдённые пропуски в выборке, записей", "Tanlanmada kuzatilgan oʻtkazib yuborishlar (yozuvlar soni)",
       "Сколько записей выборки эталон признал положительными, хотя детектор их не отметил; не больше объёма проверки.",
       "Tanlanmadagi nechta yozuvni etalon ijobiy deb topdi, ammo detektor belgilamagan edi; tekshiruv hajmidan oshmaydi.",
       min=0, max=MAX_COUNT)
_field("alpha", "number", False,
       "Уровень значимости alpha", "Ahamiyatlilik darajasi alpha",
       "Задаётся до зерна. По умолчанию 0.05. Делится на размер семейства проверок.",
       "Urugʻ berilguncha belgilanadi. Odatda 0.05. Tekshiruvlar oilasi hajmiga boʻlinadi.",
       default=0.05, min=0, max=1, exclusive=True)
_field("family_size", "integer", False,
       "Размер семейства проверок", "Tekshiruvlar oilasi hajmi",
       "Сколько проверок этого заявления на этой совокупности объявлено заранее (первая и допустимые повторные). По умолчанию 1.",
       "Shu jamlanmada shu daʼvo boʻyicha oldindan eʼlon qilingan tekshiruvlar soni (birinchi va ruxsat etilgan takroriy). Odatda 1.",
       default=1, min=1, max=1000)
_field("prior_runs", "integer", False,
       "Сколько проверок этого заявления уже проведено до этой", "Bu tekshiruvdan oldin oʻtkazilgan tekshiruvlar soni",
       "0 для первой проверки. Если уже проведённых проверок не меньше размера семейства, определённого вердикта нет.",
       "Birinchi tekshiruv uchun 0. Oʻtkazilgan tekshiruvlar soni oila hajmidan kam boʻlmasa, aniq xulosa chiqarilmaydi.",
       default=0, min=0, max=1000)
_field("planned_misses", "integer", False,
       "Допустимое число пропусков в выборке для расчёта объёма (планирование)", "Hajmni hisoblash uchun tanlanmadagi ruxsat etilgan oʻtkazib yuborishlar soni (rejalashtirish)",
       "Используется в required_n и plan: сколько пропусков в выборке всё ещё должно позволять подтвердить заявление. По умолчанию 0; check это поле не использует.",
       "required_n va plan da ishlatiladi: tanlanmada nechta oʻtkazib yuborish boʻlsa ham daʼvoni tasdiqlash mumkin boʻlsin. Odatda 0; check bu maydondan foydalanmaydi.",
       default=0, min=0, max=MAX_COUNT)
_field("sample_reused", "boolean", False,
       "Выборка использована повторно", "Tanlanma qayta ishlatilgan",
       "Да, если эта же выборка (или её часть) уже просматривалась, дополнялась или шла в другую проверку. Тогда вердикта нет.",
       "Agar shu tanlanma (yoki uning bir qismi) avval koʻrilgan, toʻldirilgan yoki boshqa tekshiruvda ishlatilgan boʻlsa — ha. U holda xulosa yoʻq.",
       default=False)
_field("threshold_changed_after_results", "boolean", False,
       "Порог, объём или уровень изменены после просмотра результатов",
       "Chegara, hajm yoki daraja natijalar koʻrilgandan keyin oʻzgartirilgan",
       "Да, если заявленная доля, объём проверки или alpha менялись после того, как результаты были просмотрены. Тогда вердикта нет.",
       "Agar eʼlon qilingan ulush, tekshiruv hajmi yoki alpha natijalar koʻrilgandan keyin oʻzgargan boʻlsa — ha. U holda xulosa yoʻq.",
       default=False)
_field("frame_committed_before_seed", "choice", False,
       "Список записей зафиксирован до выдачи зерна", "Yozuvlar roʻyxati urugʻ berilguncha qayd etilgan",
       "yes — да; no — нет; unknown — не знаю. Заявление не проверяется и определённого вердикта не даёт: его даёт только журнал протокола (поле protocol_journal). Ответ no лишает вердикта и при журнале.",
       "yes — ha; no — yoʻq; unknown — bilmayman. Daʼvo tekshirilmaydi va aniq xulosa bermaydi: uni faqat protokol jurnali (protocol_journal maydoni) beradi. no javobi jurnal bilan ham xulosani yoʻqqa chiqaradi.",
       default=UNKNOWN, choices=[YES, NO, UNKNOWN])
_field("sample_matches_draw", "choice", False,
       "Проверенные записи совпадают с жребием по зерну", "Tekshirilgan yozuvlar urugʻ boʻyicha qurʻaga mos",
       "yes — да; no — нет; unknown — не знаю. Заявление не проверяется и определённого вердикта не даёт: его даёт только журнал протокола (поле protocol_journal). Ответ no лишает вердикта и при журнале.",
       "yes — ha; no — yoʻq; unknown — bilmayman. Daʼvo tekshirilmaydi va aniq xulosa bermaydi: uni faqat protokol jurnali (protocol_journal maydoni) beradi. no javobi jurnal bilan ham xulosani yoʻqqa chiqaradi.",
       default=UNKNOWN, choices=[YES, NO, UNKNOWN])
_field("protocol_journal", "journal", False,
       "Журнал протокола выборки", "Tanlanma protokoli jurnali",
       "Словарь {frame, log, results}: список записей, журнал событий и проверенные записи в формате mc_blindspot/PROTOCOL.md. "
       "Без журнала определённого вердикта нет: предпосылки только заявлены. Модуль пересчитывает журнал сам; "
       "объём, alpha и размер семейства в журнале должны совпасть с формой.",
       "{frame, log, results} lugʻati: yozuvlar roʻyxati, hodisalar jurnali va tekshirilgan yozuvlar (mc_blindspot/PROTOCOL.md formati). "
       "Jurnalsiz aniq xulosa yoʻq: shartlar faqat eʼlon qilingan. Modul jurnalni oʻzi qayta hisoblaydi; "
       "jurnaldagi hajm, alpha va oila hajmi shakldagiga mos kelishi kerak.",
       parts=list(JOURNAL_PARTS))
_field("data_kind", "choice", True,
       "Вид данных", "Maʼlumotlar turi",
       "synthetic — демонстрационные; real — реальные. Ядро 1.0 принимает только synthetic: для real вердикт не выдаётся.",
       "synthetic — namunaviy; real — haqiqiy. Yadro 1.0 faqat synthetic qabul qiladi: real uchun xulosa berilmaydi.",
       choices=list(DATA_KINDS))
_field("product", "text", True,
       "Товар", "Mahsulot", "Короткое название товара или сегмента.", "Mahsulot yoki segmentning qisqa nomi.", max_len=MAX_TEXT)
_field("region", "text", True,
       "Регион", "Hudud", "Короткое название региона.", "Hududning qisqa nomi.", max_len=MAX_TEXT)
_field("period_start", "date", True,
       "Начало периода записей", "Yozuvlar davrining boshi", "Дата ГГГГ-ММ-ДД.", "Sana: YYYY-MM-DD.", format="YYYY-MM-DD")
_field("period_end", "date", True,
       "Конец периода записей", "Yozuvlar davrining oxiri", "Дата ГГГГ-ММ-ДД, не раньше начала.",
       "Sana: YYYY-MM-DD, boshidan oldin emas.", format="YYYY-MM-DD")
_field("population", "text", True,
       "Описание совокупности", "Jamlanma tavsifi",
       "Словами: какие записи входят в список. Соответствие описания списку система не проверяет.",
       "Soʻzlar bilan: roʻyxatga qaysi yozuvlar kiradi. Tavsifning roʻyxatga mosligini tizim tekshirmaydi.", max_len=MAX_TEXT)
_field("stated_by", "text", True,
       "Кто заявил", "Kim eʼlon qilgan", "Поставщик системы или специалист; заявление внешнее, не самой системы.",
       "Tizim yetkazib beruvchisi yoki mutaxassis; daʼvo tashqi, tizimning oʻzidan emas.", max_len=MAX_TEXT)
_field("checked_at", "timestamp", False,
       "Время проверки (UTC)", "Tekshiruv vaqti (UTC)", "ГГГГ-ММ-ДДTчч:мм:ссZ. По умолчанию — текущее время.",
       "YYYY-MM-DDThh:mm:ssZ. Odatda — joriy vaqt.", format="YYYY-MM-DDThh:mm:ssZ")
_field("stated_at", "timestamp", False,
       "Время заявления (UTC)", "Daʼvo vaqti (UTC)", "Не позже времени проверки. По умолчанию равно времени проверки.",
       "Tekshiruv vaqtidan keyin emas. Odatda tekshiruv vaqtiga teng.", format="YYYY-MM-DDThh:mm:ssZ")

FIELD_NAMES = tuple(f["name"] for f in _F)
_BY_NAME = {f["name"]: f for f in _F}
CHECK_REQUIRED = tuple(f["name"] for f in _F if f["required"])
# Поля, нужные для расчёта объёма (до проверки наблюдений нет); остальные поля формы принимаются и игнорируются.
PLAN_REQUIRED = ("claimed_share", "unflagged_records", "flagged_positive")


def fields() -> list[dict]:
    """Описание полей формы: имя, тип, границы, подсказки RU/UZ (узбекский не вычитан носителем)."""
    return [dict(f) for f in _F]


# ---------- проверка формы ----------

class _Refuse(Exception):
    pass


def _int(v, name, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int):
        raise _Refuse(f"{name}: ожидается целое число")
    if not lo <= v <= hi:
        raise _Refuse(f"{name}: допустимо от {lo} до {hi}, получено {v}")
    return v


def _num(v, name):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        raise _Refuse(f"{name}: ожидается число")
    if not 0 < v < 1:
        raise _Refuse(f"{name}: допустимо строго между 0 и 1, получено {v}")
    return float(v)


def _text(v, name):
    if not isinstance(v, str) or not v.strip():
        raise _Refuse(f"{name}: ожидается непустой текст")
    if len(v) > MAX_TEXT or any(ord(c) < 32 for c in v):
        raise _Refuse(f"{name}: не длиннее {MAX_TEXT} знаков, без управляющих символов")
    return v.strip()


def _date(v, name):
    if not isinstance(v, str) or not DATE_RE.match(v):
        raise _Refuse(f"{name}: ожидается дата ГГГГ-ММ-ДД")
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise _Refuse(f"{name}: такой даты нет") from None
    return v


def _ts(v, name):
    if not isinstance(v, str) or not TS_RE.match(v):
        raise _Refuse(f"{name}: ожидается время UTC вида ГГГГ-ММ-ДДTчч:мм:ссZ")
    try:
        datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise _Refuse(f"{name}: такого времени нет") from None
    return v


def _journal_form(v, name):
    if not isinstance(v, dict):
        raise _Refuse(f"{name}: ожидается словарь с ключами {', '.join(JOURNAL_PARTS)}")
    extra = sorted(set(v) - set(JOURNAL_PARTS))
    absent = [k for k in JOURNAL_PARTS if k not in v]
    if extra or absent:
        raise _Refuse(f"{name}: нужны ровно ключи {', '.join(JOURNAL_PARTS)}"
                      + (f"; нет: {', '.join(absent)}" if absent else "") + (f"; лишние: {', '.join(map(str, extra))}" if extra else ""))
    for k in JOURNAL_PARTS:
        if not isinstance(v[k], dict):
            raise _Refuse(f"{name}.{k}: ожидается документ протокола (словарь JSON)")
    return v


def _parse(claim, required, optional_known=()) -> dict:
    """Строгий разбор: неизвестные поля, пропуски и неверные типы — отказ с причиной."""
    if not isinstance(claim, dict):
        raise _Refuse("заявление должно быть словарём полей формы")
    unknown = sorted(set(claim) - set(FIELD_NAMES))
    if unknown:
        raise _Refuse("неизвестные поля формы: " + ", ".join(map(str, unknown)))
    missing = [n for n in required if n not in claim]
    if missing:
        raise _Refuse("не заполнены обязательные поля: " + ", ".join(missing))
    out = {}
    for name in FIELD_NAMES:
        spec = _BY_NAME[name]
        if name not in claim:
            if "default" in spec:
                out[name] = spec["default"]
            continue
        v, kind = claim[name], spec["type"]
        if kind == "integer":
            out[name] = _int(v, name, spec["min"], spec["max"])
        elif kind == "number":
            out[name] = _num(v, name)
        elif kind == "boolean":
            if not isinstance(v, bool):
                raise _Refuse(f"{name}: ожидается true или false")
            out[name] = v
        elif kind == "choice":
            if v not in spec["choices"]:
                raise _Refuse(f"{name}: допустимо одно из {', '.join(spec['choices'])}")
            out[name] = v
        elif kind == "journal":
            out[name] = _journal_form(v, name)
        elif kind == "text":
            out[name] = _text(v, name)
        elif kind == "date":
            out[name] = _date(v, name)
        else:
            out[name] = _ts(v, name)
    return out


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _refused(reason: str, claim) -> dict:
    return {"status": "refused", "definite": False, "refusal_reason": reason,
            "provenance": _provenance(claim if isinstance(claim, dict) else {})}


def _provenance(params: dict) -> dict:
    try:
        return provenance(PROVENANCE_INPUTS, {"claim": params})
    except (TypeError, ValueError):
        return provenance(PROVENANCE_INPUTS, {"claim": repr(params)[:500]})


# ---------- устройство проверки -> файл проверки протокола ----------

def device_problems(v: dict) -> list[dict]:
    """Заявленные нарушения и неподтверждённые правила устройства проверки.

    kind = violated: заявлено нарушение; unconfirmed: ответ «не знаю». Любое из них отнимает гарантию.
    """
    found = []
    for name, rule in (("frame_committed_before_seed", "frame_committed_before_seed"),
                       ("sample_matches_draw", "sample_matches_committed_draw")):
        if v[name] == NO:
            found.append({"rule": rule, "kind": "violated", "reason": f"заявлено: {name} = no"})
        elif v[name] == UNKNOWN:
            found.append({"rule": rule, "kind": "unconfirmed", "reason": f"{name} не подтверждено (ответ «не знаю»)"})
    fixed = "fixed_n_no_interim_looks"
    if v["sample_reused"]:
        found.append({"rule": fixed, "kind": "violated",
                      "reason": "выборка использована повторно: дополнение или повторный просмотр — промежуточный просмотр"})
    if v["threshold_changed_after_results"]:
        found.append({"rule": fixed, "kind": "violated",
                      "reason": "порог, объём или уровень изменены после просмотра результатов"})
    if v["prior_runs"] >= v["family_size"]:
        found.append({"rule": fixed, "kind": "violated",
                      "reason": f"проведено проверок {v['prior_runs']}, размер семейства {v['family_size']}: "
                                "эта проверка в семейство не входит, уровень alpha уже израсходован"})
    return found


def _journal_check(journal: dict, v: dict, problems: list[dict]) -> dict:
    """Пересчёт журнала протокола замороженным mc_blindspot.protocol.verify и сверка с формой.

    Возвращает {"provided", "verified", "check", "format_error", "mismatches", "preconditions", ...}.
    verified = все три предпосылки verified после сверки с формой и заявленных нарушений. Файл проверки
    (check) строится только по документам журнала; сверка с формой только добавляет причины violated.
    """
    block = {"provided": True, "verified": False, "check": None, "format_error": None, "mismatches": [],
             "preconditions": [], "frame_hash": None, "results_hash": None, "log_head_hash": None,
             "check_content_hash": None, "documents_sha256": {}}
    try:
        docs = {k: journal[k] for k in JOURNAL_PARTS}
        sha = {k: "sha256:" + sha256_hex(canonical(docs[k])) for k in JOURNAL_PARTS}
        block["documents_sha256"] = sha
        inputs = {k: {"path": f"form:protocol_journal/{k}", "file_sha256": sha[k]} for k in JOURNAL_PARTS}
        check = check_documents(docs["frame"], docs["log"], docs["results"], inputs)
    except (_protocol.ProtocolFormatError, ValueError, TypeError, KeyError, AttributeError, IndexError,
            RecursionError) as exc:
        block["format_error"] = f"журнал не разбирается и не проверен: {exc}"
        return block

    extra: dict[str, list[str]] = {name: [] for name in PRECONDITIONS}
    design = check["design"]
    if design is not None:
        for key, form_key in (("n", "sample_size"), ("alpha", "alpha"), ("family_size", "family_size")):
            if design[key] != v[form_key]:
                msg = f"{form_key} в форме {v[form_key]}, в журнале (design_fixed) {design[key]}"
                block["mismatches"].append(msg)
                extra["fixed_n_no_interim_looks"].append("форма не совпадает с зафиксированным до зерна: " + msg)
    for key, form_key in (("N0", "unflagged_records"), ("n", "sample_size"), ("k", "observed_misses")):
        if check["counts"][key] != v[form_key]:
            msg = f"{form_key} в форме {v[form_key]}, в журнале {check['counts'][key]}"
            block["mismatches"].append(msg)
            extra["sample_matches_committed_draw"].append("форма не совпадает с проверенным журналом: " + msg)
    for p in problems:
        if p["kind"] == "violated":
            extra[p["rule"]].append("заявлено в форме: " + p["reason"])
    for pre in check["preconditions"]:
        more = extra[pre["name"]]
        if more:
            pre["status"] = "violated"
            pre["reasons"] = list(pre["reasons"]) + more
    check["all_verified"] = all(p["status"] == "verified" for p in check["preconditions"])
    check.pop("content_hash", None)
    check["content_hash"] = content_hash(check)
    block.update(
        check=check, verified=check["all_verified"], frame_hash=check["frame"]["frame_hash"],
        results_hash=check["results"]["results_hash"], log_head_hash=check["log"]["head_hash"],
        check_content_hash=check["content_hash"],
        preconditions=[{"name": p["name"], "status": p["status"], "reasons": list(p["reasons"])}
                       for p in check["preconditions"]])
    return block


# ---------- вход потока W5 из формы ----------

def _seal(rec: dict) -> dict:
    rec["content_hash"] = content_hash(rec)
    return rec


def _observation(oid, variable, value, v, at):
    locator = f"form/{oid}"
    return _seal({
        "type": "observation", "id": oid, "variable": variable,
        "entity": {"product": v["product"], "region": v["region"]},
        "value": value, "category": None, "unit": "записей",
        "observed_period": {"start": v["period_start"], "end": v["period_end"]},
        "source": {"name": "mvp_form", "ref": locator, "license": None},
        "published_at": None, "retrieved_at": at, "available_at": at, "availability_basis": "retrieved_at",
        "declared_lag_days": None, "revision": 0, "supersedes": None, "method": "audit_sample",
        "raw_ref": {"sha256": "sha256:" + sha256_hex(f"{locator}={value}".encode("utf-8")), "locator": locator},
        "uncertainty": None, "epistemic_status": "observed", "synthetic": v["data_kind"] == "synthetic",
    })


def _input_doc(v: dict, checked_at: str, stated_at: str) -> dict:
    ids = (("obs_audit_frame_n0", "unflagged_records", "unflagged_records"),
           ("obs_flagged_positive_t1", "flagged_reference_positive", "flagged_positive"),
           ("obs_audit_sample_n", "audit_sample_size", "sample_size"),
           ("obs_audit_positive_k", "audit_reference_positive", "observed_misses"))
    recs = [_observation(i, var, v[key], v, checked_at) for i, var, key in ids]
    tau = v["claimed_share"]
    recs.append(_seal({
        "type": "claim", "id": "clm_detector_fnr",
        "text": f"Доля пропусков детектора не превышает {tau}.",
        "claim_type": "detector_performance", "quantitative": True,
        "formal": {"metric": "fnr", "population": v["population"], "unit": "доля", "operator": "le",
                   "value": tau, "interval": None, "tolerance": 0.0},
        "calculation_id": None, "evidence_ids": [], "hypothesis_ids": [], "epistemic_status": "unverified",
        "stated_by": {"kind": "external", "name": v["stated_by"]}, "stated_at": stated_at, "readings": [],
    }))
    return {"schema_version": SCHEMA_VERSION, "stream": "w5", "direction": "in",
            "note": "вход BLINDSPOT из формы MVP (F6): заявление о детекторе и результаты аудита", "records": recs}


# ---------- check ----------

WORDING = {
    "supported_within_limits": "Заявление подтверждено в пределах указанных границ и предпосылок: число пропусков "
                               "в неотобранном сегменте не выше порога на уровне alpha / размер семейства.",
    "refuted": "Заявление опровергнуто в пределах указанных границ и предпосылок: наблюдённое число пропусков "
               "несовместимо с порогом на уровне alpha / размер семейства.",
    "insufficient_evidence": "Определённого вердикта нет: данных проверки недостаточно или не выполнены предпосылки гарантии.",
}


def _numbers(out_doc: dict, verdict: dict) -> dict:
    calcs = {r["id"]: r["output"]["value"] for r in out_doc["records"] if r["type"] == "calculation"}
    pick = {}
    for name in ("m_star", "m_upper", "support_pvalue", "refute_pvalue", "required_n", "unflagged_share_upper"):
        cid = next((c for c in verdict["calculation_ids"] if c == f"calc_{name}" or c.startswith(f"calc_{name}_")), None)
        pick[name] = {"calculation_id": cid, "value": calcs.get(cid)}
    return pick


REAL_BOUNDARY = ("ядро 1.0 даёт вердикт только на синтетических данных; для реальных — план выборки "
                 "(функция plan): вердикт по реальным данным не выдаётся")


def check(claim: dict) -> dict:
    """Проверка заявления о детекторе. Возвращает вердикт замороженного BLINDSPOT и сопровождение.

    status: supported_within_limits | refuted | insufficient_evidence | refused. refused — ошибка формы или вход
    вне области ядра (например, реальные данные); вердикт тогда не строится, причина в refusal_reason.
    """
    try:
        v = _parse(claim, CHECK_REQUIRED)
        if v["data_kind"] != "synthetic":
            return _refused(REAL_BOUNDARY, claim)
        n, k, N0 = v["sample_size"], v["observed_misses"], v["unflagged_records"]
        if not k <= n <= N0:
            raise _Refuse(f"требуется observed_misses <= sample_size <= unflagged_records, получено {k}, {n}, {N0}")
        if v["period_end"] < v["period_start"]:
            raise _Refuse("period_end раньше period_start")
        checked_at = v.get("checked_at") or _now()
        stated_at = v.get("stated_at") or checked_at
        if stated_at > checked_at:
            raise _Refuse("stated_at позже checked_at")
    except _Refuse as exc:
        return _refused(str(exc), claim)

    problems = device_problems(v)
    if v.get("protocol_journal") is None:
        journal = {"provided": False, "verified": False, "check": None, "format_error": None, "mismatches": [],
                   "preconditions": [], "documents_sha256": {}}
    else:
        journal = _journal_check(v["protocol_journal"], v, problems)
    check_doc = journal["check"]
    use_alpha = None if check_doc is not None and check_doc["design"] is not None else v["alpha"]
    try:
        out = build_output(_input_doc(v, checked_at, stated_at), protocol_check=check_doc,
                           protocol_check_ref=CHECK_REF if check_doc is not None else None,
                           alpha=use_alpha, family_size=v["family_size"], protocol_check_reproduced=check_doc is not None,
                           as_of=checked_at, issued_at=checked_at)
    except InputError as exc:
        return _refused(f"ядро BLINDSPOT отклонило вход: {exc}", claim)
    except OutputError as exc:
        return _refused(f"выход ядра не прошёл валидатор контрактов: {exc}", claim)

    verdict = verdicts(out)[0]
    ec = verdict["error_control"]
    status = verdict["status"]
    journal_verified = bool(journal["verified"])
    if status in DEFINITE and not journal_verified:      # страховка: ядро без проверенного файла проверки так не отвечает
        return _refused("внутренняя проверка: определённый вердикт без проверенного журнала протокола не выдаётся", claim)
    limits = list(verdict["limits"]) + _journal_limits(journal, journal_verified, problems)
    limits.append("сигнал — не доказательство нарушения; результат — число случаев и граница, не заключение о правоте сторон")
    insufficient = _insufficient_reason(status, journal, problems)
    pre_out = []
    for p in ec["preconditions"]:
        basis = ("journal_recomputed" if p["evidence_ref"] == CHECK_REF
                 else "not_checked" if p["status"] == "not_checked" else "declared")
        pre_out.append({**p, "basis": basis})
    return {
        "status": status, "definite": status in DEFINITE,
        "refusal_reason": None, "wording_ru": WORDING[status],
        "insufficient_reason": insufficient,
        "claimed_share": v["claimed_share"],
        "numbers": _numbers(out, verdict),
        "design": {"alpha": ec["alpha"], "family_size": ec["family_size"],
                   "level_per_check": ec["alpha"] / ec["family_size"], "sample_size": n, "observed_misses": k,
                   "unflagged_records": N0, "flagged_positive": v["flagged_positive"], "prior_runs": v["prior_runs"]},
        "preconditions": pre_out,
        "preconditions_declared_not_verified": not journal["provided"],
        "journal_verified": journal_verified,
        "journal": {k2: journal[k2] for k2 in ("provided", "verified", "format_error", "mismatches", "preconditions",
                                               "frame_hash", "results_hash", "log_head_hash", "check_content_hash",
                                               "documents_sha256") if k2 in journal},
        "how_to_verify": None if journal_verified else list(HOW_TO_VERIFY),
        "device_problems": problems,
        "what_would_suffice": verdict["what_would_suffice"],
        "limits": limits, "assumptions": list(verdict["assumptions"]),
        "verdict": verdict, "handoff": out,
        "not_a_legal_finding": verdict["not_a_legal_finding"],
        "provenance": _provenance(_params(v)),
    }


DEFINITE = ("supported_within_limits", "refuted")

HOW_TO_VERIFY = [
    "Зафиксировать список записей (неотобранный сегмент) хешем до выдачи зерна: python -m mc_blindspot.protocol commit.",
    "До зерна записать в журнал объём, alpha и размер семейства (событие design_fixed); зерно выдаёт другая сторона.",
    "Проверить ровно первые n записей жребия HMAC-SHA256(зерно, идентификатор), посмотреть результаты один раз.",
    "Приложить список, журнал и проверенные записи в поле protocol_journal {frame, log, results}: модуль пересчитает их сам.",
]


def _params(v: dict) -> dict:
    """Параметры для происхождения: журнал заменяется хешами его документов (сам он велик и пересчитывается)."""
    params = {k2: v[k2] for k2 in sorted(v) if k2 != "protocol_journal"}
    if v.get("protocol_journal") is not None:
        try:
            params["protocol_journal_sha256"] = {k2: "sha256:" + sha256_hex(canonical(v["protocol_journal"][k2]))
                                                 for k2 in JOURNAL_PARTS}
        except (TypeError, ValueError):
            params["protocol_journal_sha256"] = None
    return params


def _journal_limits(journal: dict, verified: bool, problems: list[dict]) -> list[str]:
    out = []
    if not journal["provided"]:
        out.append("предпосылки протокола (список зафиксирован до зерна, выборка равна жребию, объём заранее, один "
                   "просмотр) только заявлены в форме и не проверены: журнал протокола не приложен, "
                   "определённого вердикта нет")
        out += [f"заявлено в форме: {p['reason']}" for p in problems]
    elif journal["format_error"]:
        out.append(journal["format_error"] + "; предпосылки не проверены, определённого вердикта нет")
    elif verified:
        out.append("предпосылки протокола пересчитаны модулем по приложенному журналу (mc_blindspot.protocol.verify) и "
                   "совпали с формой; роли сторон — строки журнала, независимость стороны, выдавшей зерно, и "
                   "невозможность пересборки журнала его автором не устанавливаются")
        out.append("число найденных детектором записей T1, размер сегмента в реальности и безошибочность эталонной "
                   "процедуры журналом не подтверждаются: заявлены")
    else:
        bad = [f"{p['name']}: {'; '.join(p['reasons'])}" for p in journal["preconditions"] if p["status"] != "verified"]
        out.append("журнал приложен, но предпосылки им не подтверждены: " + " | ".join(bad)
                   + "; определённого вердикта нет")
    return out


def _insufficient_reason(status: str, journal: dict, problems: list[dict]) -> str | None:
    if status in DEFINITE:
        return None
    if not journal["provided"]:
        return ("предпосылки заявлены в форме, не проверены: журнал протокола не приложен. Для определённого вердикта "
                "приложите журнал (поле protocol_journal) — модуль проверит его пересчётом")
    if journal["format_error"]:
        return journal["format_error"]
    if not journal["verified"]:
        return "журнал не подтвердил предпосылки протокола: " + "; ".join(
            f"{p['name']} — {p['status']}" for p in journal["preconditions"] if p["status"] != "verified")
    return "предпосылки подтверждены журналом, но данных выборки недостаточно для поддержки или опровержения на заданном уровне"


# ---------- required_n ----------

def required_n(claim: dict) -> dict:
    """Какой объём проверки нужен, чтобы заявление можно было подтвердить.

    Минимальный объём простой случайной выборки без возвращения, при котором не более planned_misses
    пропусков в выборке (по умолчанию 0) поддерживают «число пропусков в неотобранном сегменте не выше порога»
    на уровне alpha / размер семейства. Расчёт — функции реестра ядра. Это объём для планирования, а не
    гарантия вердикта: при большем числе пропусков в выборке нужен больший объём.
    """
    try:
        v = _parse(claim, PLAN_REQUIRED)
        planned = v["planned_misses"]
    except _Refuse as exc:
        return _refused(str(exc), claim)
    if v["prior_runs"] >= v["family_size"]:
        return _refused(f"проведено проверок {v['prior_runs']}, размер семейства {v['family_size']}: уровень семейства "
                        "израсходован, новое семейство и его уровень — решение владельца", claim)
    level = v["alpha"] / v["family_size"]
    try:
        m_star = registry("fnr_threshold_count", [v["flagged_positive"]], {"tau": v["claimed_share"]})
        n_min = registry("hypergeom_min_n_support", [v["unflagged_records"], m_star], {"alpha": level, "k": planned})
    except calc.CalcError as exc:
        return _refused(f"расчёт нужного объёма невыполним: {exc}", claim)
    N0 = v["unflagged_records"]
    out = {
        "status": "ok", "refusal_reason": None, "required_n": n_min, "planned_misses": planned,
        "m_star": m_star, "level_per_check": level, "unflagged_records": N0,
        "share_of_segment": float(Fraction(n_min, N0)),
        "meaning_ru": f"При {planned} пропусках в выборке из {n_min} записей заявление можно подтвердить на уровне "
                      f"{level:g}; при большем числе пропусков нужен больший объём. Это объём для планирования, "
                      "а не обещание вердикта.",
        "limits": ["объём считается для простой случайной выборки без возвращения из зафиксированного списка",
                   "гарантия действует при выполненных предпосылках протокола и безошибочной эталонной процедуре"],
        "provenance": _provenance(_params(v) | {"planned_misses": planned}),
    }
    if "sample_size" in v:
        out["sample_size"] = v["sample_size"]
        out["sufficient_now"] = v["sample_size"] >= n_min
    return out


# ---------- примеры ----------

_BASE = {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "alpha": 0.05,
         "family_size": 2, "data_kind": "synthetic", "product": "товар X (синтетика)", "region": "region_a",
         "period_start": "2026-10-01", "period_end": "2026-10-31",
         "population": "записи региона A за октябрь 2026 (синтетика)", "stated_by": "вымышленный поставщик детектора",
         "frame_committed_before_seed": YES, "sample_matches_draw": YES,
         "checked_at": "2026-11-29T09:00:00Z", "stated_at": "2026-11-12T08:00:00Z"}


DEMO_SEED = sha256_hex(b"mvp-f6-demo-seed")[:32]            # 16 байт, шестнадцатеричная строка


def demo_journal(sample_size: int, observed_misses: int, unflagged_records: int = 9500, alpha: float = 0.05,
                 family_size: int = 1, protocol_id: str = "mvp_form_demo") -> dict:
    """Синтетический журнал протокола по правилам mc_blindspot/PROTOCOL.md: для примеров и тестов.

    Список из unflagged_records записей фиксируется до зерна, объём и alpha — до зерна, зерно выдаёт другая сторона,
    проверяются первые sample_size записей жребия, первые observed_misses из них положительные, один просмотр.
    Журнал демонстрационный: все стороны — строки, порождены одним генератором (см. ограничения результата).
    """
    ids = [f"rec_{i:06d}" for i in range(1, unflagged_records + 1)]
    frame = _protocol.new_frame("mvp_form_demo_frame", ids, synthetic=True)
    log = _protocol.new_log(protocol_id, synthetic=True)
    _protocol.append_event(log, "2026-11-10T08:00:00Z", "frame_owner (синтетика)", "frame_committed",
                           {"frame_hash": _protocol.frame_hash(ids), "frame_size": len(ids)})
    _protocol.append_event(log, "2026-11-10T08:10:00Z", "auditor (синтетика)", "design_fixed",
                           {"n": sample_size, "alpha": alpha, "family_size": family_size})
    _protocol.append_event(log, "2026-11-10T09:00:00Z", "seed_provider (синтетика)", "seed_received",
                           {"seed": DEMO_SEED, "frame_hash_seen": _protocol.frame_hash(ids)})
    sample = _protocol.draw(ids, DEMO_SEED, sample_size)
    records = [{"id": rid, "reference_positive": i < observed_misses} for i, rid in enumerate(sample)]
    results = _protocol.new_results(protocol_id, records, synthetic=True)
    _protocol.append_event(log, "2026-11-12T12:00:00Z", "auditor (синтетика)", "results_viewed",
                           {"checked": len(records), "results_hash": _protocol.results_hash(records)})
    return {"frame": frame, "log": log, "results": results}


def load_journal(frame_path, log_path, results_path) -> dict:
    """Читает три файла протокола (JSON) в значение поля protocol_journal."""
    import json
    from pathlib import Path
    return {k: json.loads(Path(pth).read_text(encoding="utf-8"))
            for k, pth in zip(JOURNAL_PARTS, (frame_path, log_path, results_path))}


def examples() -> list[dict]:
    """Три заявления для формы с известным вердиктом ядра (проверяются тестом).

    claim — поля формы без журнала: на нём вердикт всегда insufficient_evidence (предпосылки только заявлены,
    expected_status_declared_only). journal_demo — параметры demo_journal; с этим журналом (example_claim) вердикт
    равен expected_status.
    """
    rows = [
        ("supported", "Подтверждено по журналу: вторая проверка семейства из двух, 1255 записей, пропусков нет",
         "Jurnal boʻyicha tasdiqlangan: ikki tekshiruvdan iborat oilaning ikkinchisi, 1255 yozuv, oʻtkazib yuborish yoʻq",
         {"sample_size": 1255, "observed_misses": 0, "prior_runs": 1}, "supported_within_limits"),
        ("refuted", "Опровергнуто по журналу: первая проверка, 1255 записей, 12 пропусков при пороге 25 на весь сегмент",
         "Jurnal boʻyicha rad etilgan: birinchi tekshiruv, 1255 yozuv, butun segment uchun chegara 25 boʻlganda 12 ta oʻtkazib yuborish",
         {"sample_size": 1255, "observed_misses": 12, "prior_runs": 0}, "refuted"),
        ("no_verdict", "Нет определённого вердикта: те же числа, что в первом примере, но выборка использована повторно",
         "Aniq xulosa yoʻq: birinchi misoldagi sonlar, ammo tanlanma qayta ishlatilgan",
         {"sample_size": 1255, "observed_misses": 0, "prior_runs": 1, "sample_reused": True}, "insufficient_evidence"),
    ]
    out = []
    for i, ru, uz, c, st in rows:
        claim = {**_BASE, **c}
        out.append({"id": i, "title_ru": ru, "title_uz": uz, "uz_status": UZ_NOTE_RU, "claim": claim,
                    "journal_demo": {"sample_size": claim["sample_size"], "observed_misses": claim["observed_misses"],
                                     "unflagged_records": claim["unflagged_records"], "alpha": claim["alpha"],
                                     "family_size": claim["family_size"]},
                    "expected_status": st, "expected_status_declared_only": "insufficient_evidence"})
    return out


def example_claim(example: dict) -> dict:
    """Заявление примера вместе с демонстрационным журналом (поле protocol_journal)."""
    return {**example["claim"], "protocol_journal": demo_journal(**example["journal_demo"])}


# ---------- plan: реальные данные, без вердикта ----------

SELECTION_PROTOCOL = [
    "Список дел (неотобранный сегмент) составляется и фиксируется хешем до жребия; изменение списка после зерна "
    "лишает выборку силы.",
    "Уровень alpha, размер семейства проверок и объём выборки фиксируются до зерна и до просмотра результатов.",
    "Зерно выдаёт сторона, не готовившая список; выборка — первые n дел по возрастанию HMAC-SHA256(зерно, идентификатор).",
    "Эталонная проверка всех n дел, один просмотр результатов. Повторное использование или дополнение выборки "
    "запрещены: это промежуточный просмотр.",
    "Повторная проверка допустима только в рамках семейства, объявленного заранее (family_size), с новой выборкой по новому зерну.",
]


def plan(claim: dict) -> dict:
    """План выборки для реальных данных (data_kind = real). Вердикт не выдаётся ни при каких входах.

    Возвращает нужный объём (как required_n), порог m* числа пропусков в неотобранном сегменте, число пропусков
    в выборке, начиная с которого заявление опровергается при выбранном объёме, и протокол отбора.
    Наблюдённые пропуски (observed_misses), если переданы, не используются.
    """
    base = required_n({k: x for k, x in claim.items() if k != "data_kind"} if isinstance(claim, dict) else claim)
    if base["status"] == "refused":
        return base
    if claim.get("data_kind") != "real":
        return _refused("plan предназначен для data_kind = real; для synthetic используйте check", claim)
    n_used = claim.get("sample_size", base["required_n"])
    N0, m_star, level = base["unflagged_records"], base["m_star"], base["level_per_check"]
    if n_used > N0:
        return _refused("sample_size больше размера неотобранного сегмента", claim)

    def refuted(k):
        return registry("hypergeom_refute_pvalue", [N0, n_used, k, m_star], {}) <= level
    k_ref = None
    if refuted(n_used):
        lo, hi = 0, n_used
        while lo < hi:
            mid = (lo + hi) // 2
            if refuted(mid):
                hi = mid
            else:
                lo = mid + 1
        k_ref = lo
    return {
        "status": "plan", "definite": False, "verdict": None, "refusal_reason": None,
        "boundary_ru": REAL_BOUNDARY,
        "required_n": base["required_n"], "planned_misses": base["planned_misses"], "m_star": m_star,
        "level_per_check": level, "unflagged_records": N0, "share_of_segment": base["share_of_segment"],
        "sample_size_used": n_used,
        "refute_at_misses": k_ref,
        "refute_note_ru": (f"При объёме {n_used} заявление опровергается, если в выборке {k_ref} пропусков и больше"
                           if k_ref is not None else
                           f"При объёме {n_used} опровержение недостижимо ни при каком числе пропусков в выборке")
                          + f" (порог в сегменте: не более {m_star} пропусков; уровень {level:g}). Это план, не вердикт.",
        "selection_protocol": list(SELECTION_PROTOCOL), "family_size": claim.get("family_size", 1),
        "limits": base["limits"] + [REAL_BOUNDARY,
                                    "сигнал — не доказательство нарушения; на реальных данных с заместителем издержек "
                                    "категорического вывода о поведении продавцов нет"],
        "provenance": _provenance(_params({k: x for k, x in sorted(claim.items()) if k in FIELD_NAMES})),
    }
