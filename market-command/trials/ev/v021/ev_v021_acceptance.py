"""ag04: независимая приёмка EV по контракту v0.2.1 (docs/ev/EV_CONTRACT_v0.2.1.md) и CASE_PACK.

Тесты написаны до кода EV и только по контракту: mc_mvp/evidence.py не открывался. Пока модуля нет, все тесты,
кроме test_ref_* (самопроверка эталонной арифметики), падают на импорте — так и задумано.

Имя файла не начинается с test_, чтобы общий pytest и scripts/ci.py его не собирали. Запуск явным путём из market-command/:

    <python venv> -m pytest -q -p no:cacheprovider --basetemp=<WS>/.tmp/pytest trials/ev/v021/ev_v021_acceptance.py

Вход — только файлы trials/ev/v021/cases/*.json (генератор build_cases.py, проверка --check); временных файлов тест
не создаёт. Вызовы — функции контракта §C.2: load_case(path), check_claim(case, claim_id), check_case(case).
"""
from __future__ import annotations

import importlib
import io
import json
import re
import sys
import tokenize
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]          # market-command/
CASES = "trials/ev/v021/cases"
STATUSES = {"supported", "partially_supported", "contradicted", "insufficient_data"}
EPS = D("0.000001")


# ---------------------------------------------------------------- инфраструктура

@pytest.fixture(autouse=True)
def _cwd(monkeypatch):
    monkeypatch.chdir(ROOT)            # пути кейсов — относительно корня проекта (§C.6.3, журнал §B.9)
    if str(ROOT) not in sys.path:
        monkeypatch.syspath_prepend(str(ROOT))


@pytest.fixture(scope="module")
def ev():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module("mc_mvp.evidence")


def case_path(name: str) -> str:
    return f"{CASES}/{name}.json"


def load(ev, name: str):
    case = ev.load_case(case_path(name))
    if isinstance(case, dict) and case.get("status") == "refused":
        pytest.fail(f"кейс {name} отвергнут при загрузке: {case.get('refusal_reason')!r}")
    return case


def claim(ev, name: str, claim_id: str) -> dict:
    res = ev.check_claim(load(ev, name), claim_id)
    invariants(res)
    return res


def num(x) -> D:
    if isinstance(x, dict):
        x = x.get("value")
    return D(str(x))


def null_reasons(res: dict) -> list:
    return [ch.get("null_reason") for ch in res["checks"] if ch.get("passed") is None]


def computed(res: dict, requirement_index: int = 0) -> D:
    for ch in res["checks"]:
        if ch.get("requirement_index") == requirement_index and ch.get("computed") is not None:
            return num(ch["computed"])
    pytest.fail(f"нет computed у записи {requirement_index}: {res['checks']!r}")


def doc_entry(res: dict, doc_id: str) -> dict:
    for d in res["documents"]:
        if d["doc_id"] == doc_id:
            return d
    pytest.fail(f"документа {doc_id} нет в блоке documents: {[d['doc_id'] for d in res['documents']]}")


def defects_in_case(summary: dict) -> dict:
    return {d["doc_id"]: list(d["defects"]) for d in summary.get("defective_documents", [])}


def texts(obj):
    """Все строки выхода рекурсивно (значения и ключи)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from texts(k)
            yield from texts(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from texts(v)


def dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def invariants(res: dict) -> None:
    """§C.6.1: contradicted ⇔ contradictions ≠ []; partially_supported, insufficient_data ⇒ missing ≠ []."""
    assert res["status"] in STATUSES, res["status"]
    assert (res["status"] == "contradicted") == bool(res["contradictions"]), (res["status"], res["contradictions"])
    if res["status"] in ("partially_supported", "insufficient_data"):
        assert res["missing"], f"{res['claim_id']}: {res['status']} без missing"
    for ch in res["checks"]:
        assert ch["passed"] in (True, False, None)
        if ch["passed"] is None:
            assert ch.get("null_reason"), f"{res['claim_id']}: passed null без null_reason"


# ---------------------------------------------------------------- запрещённые слова (§C.8.3 + задание: «вина»)

ALWAYS = [r"\bнаруш", r"\bсговор", r"\bкартел", r"\bвиновн", r"\bвин(а|ы|е|у|ой)\b", r"\bзлоупотреб", r"\bмошенн",
          r"\bобман", r"\bнезаконн", r"\bпреступ", r"\bлжив", r"\bложь",
          r"\bqoidabuzar", r"\bqonunbuzar", r"\bhuquqbuzar", r"\btil\s*biriktir", r"\bkartel", r"\baybdor",
          r"\bfiribgar", r"\baldov", r"\baldash", r"\byolg'on", r"\bnoqonuniy", r"\bjinoy"]
IF_INSUFFICIENT = [r"\bпротивореч", r"\bрасходит", r"\bне\s+подтвержд", r"\bложн", r"\bопроверг",
                   r"\bzid\b", r"\bmos\s+kelmay", r"\btasdiqlanmad"]


def norm(s: str) -> str:
    s = s.lower()
    for q in "ʻʼ‘’`":
        s = s.replace(q, "'")
    return s


def banned_hits(obj, patterns) -> list:
    hits = []
    for s in texts(obj):
        n = norm(s)
        hits += [(p, s) for p in patterns if re.search(p, n)]
    return hits


# ================================================================ 0. самопроверка эталонов (без модуля EV)

def test_ref_arithmetic_case_pack():
    """Эталоны CASE_PACK, пересчитанные в Decimal; падение здесь — ошибка в тестах, а не в EV."""
    share = [D("0.648"), D("0.12"), D("0.14"), D("0.052"), D("0.04")]
    change = [D("0.125"), D("0.2"), D("0.06"), D("0.05"), D("0")]
    assert sum(share) == 1
    b = sum(s * c for s, c in zip(share, change))
    assert b == D("0.116")
    s_cost = D(5000) / D(5800)
    assert abs(s_cost * b - D("0.1")) < EPS and s_cost * b >= D("0.095")
    assert abs(s_cost * D("0.648") * D("0.125") - D("0.0698275862")) < EPS            # T08 «одна мука»
    assert D(5400) / D(4800) - 1 == D("0.125")                                          # A-C2
    assert D(368) / D(400) - 1 == D("-0.08")                                            # B-C1
    w = (368 * D(5060) + 32 * D(5800)) / 400
    assert w == D("5119.2") and abs(w / 4600 - 1 - D("0.1128695652")) < EPS            # B-C2, T24 взвешенно
    assert abs((D(5060) + D(5800)) / 2 / 4600 - 1 - D("0.1804347826")) < EPS           # невзвешенно — запрещено
    assert abs(D(260) / D(390) - 1 - D("-0.3333333333")) < EPS                         # T20


def test_ref_float_trap_is_real():
    """§C.12.3 п. 4: ловушка float. Пример контракта 0,1 + 0,2 + 0,7 в Python даёт ровно 1.0 (ловушки нет),
    поэтому в кейсе float_trap доли 0,34 + 0,56 + 0,10: сложение float подряд даёт больше 1."""
    acc = 0.0
    for v in (0.1, 0.2, 0.7):
        acc += v
    assert acc == 1.0                                    # пример контракта ничего не ловит — находка, README
    acc = 0.0
    for v in (0.34, 0.56, 0.10):
        acc += v
    assert acc > 1.0
    assert D("0.34") + D("0.56") + D("0.10") == 1


def test_ref_cases_reproducible():
    """Файлы cases/*.json совпадают с генератором (их можно пересоздать и проверить)."""
    sys.path.insert(0, str(ROOT / "trials" / "ev" / "v021"))
    try:
        import build_cases
    finally:
        sys.path.pop(0)
    for name, text in build_cases.build().items():
        assert (ROOT / CASES / f"{name}.json").read_bytes() == text.encode("utf-8"), name


# ================================================================ 1. приёмка A / B / C (CASE_PACK §2–§5)

def test_A_supported(ev):
    a1 = claim(ev, "base", "A-C1")
    assert a1["status"] == "supported", a1
    assert a1["status_reasons"] == []
    assert abs(computed(a1) - D("0.1")) < EPS            # s_cost 5000/5800 × 0,116 = 0,1 (§C.11.1)
    d3 = doc_entry(a1, "A-D3")
    assert d3["integrity"] == "ok" and d3["defects"] == [] and d3["used"] is True
    assert d3["issued_after_statement"] is False
    a2 = claim(ev, "base", "A-C2")
    assert a2["status"] == "supported", a2
    assert abs(computed(a2) - D("0.125")) < EPS
    assert doc_entry(a2, "A-D2")["issuer"]["type"] == "counterparty"


def test_B_contradicted(ev):
    b1 = claim(ev, "base", "B-C1")
    assert b1["status"] == "contradicted", b1
    assert abs(computed(b1) - D("-0.08")) < EPS
    c = b1["contradictions"][0]
    assert c["claim_field"] == "metric.value" and "B-D1" in c["docs"]
    assert num(c["stated"]) == D("-0.30") and abs(num(c["computed"]) - D("-0.08")) < EPS
    assert any("только по документам самой компании" in n for n in b1["notes_ru"]), b1["notes_ru"]
    b2 = claim(ev, "base", "B-C2")
    assert b2["status"] == "supported", b2
    assert abs(computed(b2) - D("0.1128695652")) < EPS


def test_C_insufficient(ev):
    c1 = claim(ev, "base", "C-C1")
    assert c1["status"] == "insufficient_data", c1
    assert null_reasons(c1) == ["period_mismatch"]       # C-D1 за 2026-01…2026-10 не покрывает 2025-10
    c2 = claim(ev, "base", "C-C2")
    assert c2["status"] == "insufficient_data", c2
    assert "geography_mismatch" in null_reasons(c2)       # город «Н» против ряда по стране (§C.11.2)
    for ch in c2["checks"]:                               # F5 по ряду страны не вызывается: ложного «refuted» нет
        f5 = ch.get("f5") or {}
        assert (f5.get("verdict") or {}).get("status") != "refuted"


def test_case_summary(ev):
    s = ev.check_case(load(ev, "base"))
    assert s["counts"] == {"supported": 3, "partially_supported": 0, "contradicted": 1, "insufficient_data": 2}
    assert {r["claim_id"]: r["status"] for r in s["results"]} == {
        "A-C1": "supported", "A-C2": "supported", "B-C1": "contradicted", "B-C2": "supported",
        "C-C1": "insufficient_data", "C-C2": "insufficient_data"}
    assert defects_in_case(s) == {}                       # CASE_PACK §5: дефектных документов нет
    assert any("не доказательство координации" in t for t in texts(s.get("observations", [])))  # N03, §C.7.2


# ================================================================ 2. граничные случаи

def test_share_one_from_total_row_is_insufficient(ev):
    """§C.11.1 п. 3–4: доля 1,0 из строки «итого», документа с себестоимостью и ценой единицы нет."""
    r = claim(ev, "share_total_one", "A-C1")
    assert r["status"] == "insufficient_data", r          # при s_cost = 1 вышло бы 0,116 ≥ 0,095 → ложное supported
    assert "cost_share_in_price_missing" in null_reasons(r)


def test_share_one_no_price_document(ev):
    """§C.11.1 п. 3: калькуляция без цены единицы → s_cost не подставляется."""
    r = claim(ev, "no_price_doc", "A-C1")
    assert r["status"] == "insufficient_data", r
    assert null_reasons(r) == ["cost_share_in_price_missing"]


def test_decimal_share_sum_exactly_one_A(ev):
    """§C.12.3 п. 4: доли A 0,648 + 0,12 + 0,14 + 0,052 + 0,04 = 1 ровно — без дефекта."""
    s = ev.check_case(load(ev, "base"))
    d = defects_in_case(s)
    assert "A-D1" not in d and "A-D3" not in d, d


def test_decimal_share_sum_float_trap(ev):
    """Доли 0,34 + 0,56 + 0,10 = 1 ровно; через float подряд — 1.0000000000000002 и ложный share_sum_exceeds_one."""
    r = claim(ev, "float_trap", "A-C1")
    d3 = doc_entry(r, "A-D3")
    assert "share_sum_exceeds_one" not in d3["defects"] and d3["integrity"] == "ok", d3
    assert r["status"] == "supported", r
    assert abs(computed(r) - D(5000) / D(5800) * D("0.124")) < EPS


def test_decimal_share_sum_over_one_is_defect(ev):
    """Контроль: 1,001 > 1 — дефект без допуска (§C.4.1, §C.12.3 п. 2)."""
    r = claim(ev, "share_sum_over", "A-C1")
    assert "share_sum_exceeds_one" in doc_entry(r, "A-D3")["defects"]
    assert r["status"] == "insufficient_data" and null_reasons(r) == ["document_defective"]


def test_no_float_in_module():
    """§C.12.3 п. 1: float в модуле EV запрещён (имя float в коде, без комментариев и строк)."""
    src = (ROOT / "mc_mvp" / "evidence.py").read_text(encoding="utf-8")
    names = [t for t in tokenize.generate_tokens(io.StringIO(src).readline)
             if t.type == tokenize.NAME and t.string == "float"]
    assert not names, [f"evidence.py:{t.start[0]}" for t in names]


def test_document_after_check_date(ev):
    """§C.4.1 dated_after_check: счета от 2026-11-30 при дате проверки 2026-11-25."""
    r = claim(ev, "after_check", "A-C2")
    d2 = doc_entry(r, "A-D2")
    assert "dated_after_check" in d2["defects"], d2
    assert r["status"] == "insufficient_data" and null_reasons(r) == ["document_defective"]


def test_independent_confirmation_after_statement(ev):
    """§C.12.1 п. 3: все проверки true, независимый документ только после заявления → partially_supported с пометкой."""
    r = claim(ev, "indep_after_statement", "A-C2")
    assert r["status"] == "partially_supported", r
    assert "independent_confirmation_after_statement" in r["status_reasons"]
    assert any("подтверждение выпущено после заявления" in n.lower() for n in r["notes_ru"]), r["notes_ru"]
    assert doc_entry(r, "A-D2")["issued_after_statement"] is True


def test_independent_before_statement_supported(ev):
    """§C.12.1 п. 5: независимый документ до заявления → supported возможен (база: A-D2 от 06.11, заявление 12.11)."""
    r = claim(ev, "base", "A-C2")
    assert r["status"] == "supported" and doc_entry(r, "A-D2")["issued_after_statement"] is False


def test_independent_after_statement_false_is_contradicted(ev):
    """§C.12.1 п. 4: false по документу после заявления — contradicted."""
    r = claim(ev, "indep_after_statement_false", "A-C2")
    assert r["status"] == "contradicted", r


def test_contract_future_period_not_defect(ev):
    """§C.12.2 п. 1: договоры B-D3 (подписан 2025-01-12, действует до 2026-12) и C-D2 — не дефектны."""
    d = defects_in_case(ev.check_case(load(ev, "base")))
    assert "B-D3" not in d and "C-D2" not in d, d


def test_contract_confirms_terms_not_delivery(ev):
    """§C.12.2 п. 1–2: договор подписан до конца периода — не дефект; факт поставки он не подтверждает."""
    r = claim(ev, "contract", "B-C3")
    d4 = doc_entry(r, "B-D4")
    assert "dated_before_period_end" not in d4["defects"] and d4["integrity"] == "ok", d4
    assert null_reasons(r) == ["contract_terms_only"]
    assert r["status"] == "insufficient_data", r


def test_document_geography_mismatch(ev):
    """§C.11.2 п. 5: документ другой geography → null geography_mismatch, не выше insufficient_data."""
    r = claim(ev, "geo_doc", "A-C2")
    assert "geography_mismatch" in null_reasons(r)
    assert r["status"] == "insufficient_data", r


UNWEIGHTED_MARKS = ["5430", "0.1804", "0,1804", "18,04", "18.04", "0.18043", "0,18043"]


def test_weighted_average_18_vs_11_3(ev):
    """§C.4.4, T24: заявлено +18%; взвешенно 11,287% → contradicted. Невзвешенные 5 430 и 18,04% нигде не появляются."""
    case = load(ev, "weighted_18")
    r = ev.check_claim(case, "B-C4")
    invariants(r)
    assert r["status"] == "contradicted", r
    assert abs(computed(r) - D("0.1128695652")) < EPS
    out = dump(r) + dump(ev.check_case(case))
    assert not [m for m in UNWEIGHTED_MARKS if m in out]


def test_weighted_quantity_missing(ev):
    """§C.4.4 п. 2: нет количества у строки месяца → quantity_missing; невзвешенной замены нет."""
    r = claim(ev, "qty_missing", "B-C2")
    assert r["status"] == "insufficient_data" and null_reasons(r) == ["quantity_missing"]
    assert not [m for m in UNWEIGHTED_MARKS if m in dump(r)]


# ================================================================ 3. запрещённые слова

ALL_CASES = ["base", "share_total_one", "no_price_doc", "a_c1_both_docs", "float_trap", "share_sum_over",
             "after_check", "indep_after_statement", "indep_after_statement_false", "contract", "geo_doc",
             "weighted_18", "qty_missing", "quote_trap", "T01", "T07", "T08", "T09", "T10", "T11", "T12", "T13",
             "T14", "T16", "T17", "T18", "T19", "T20", "T21_22", "T23"]


@pytest.mark.parametrize("name", ALL_CASES)
def test_no_banned_words(ev, name):
    """§C.8.3: «нарушение», «сговор», «вина» и весь список — нигде; при insufficient_data — и «противоречит» и т. п."""
    s = ev.check_case(load(ev, name))
    assert not banned_hits(s, ALWAYS)
    for r in s["results"]:
        if r["status"] == "insufficient_data":
            assert not banned_hits(r, IF_INSUFFICIENT), (r["claim_id"], banned_hits(r, IF_INSUFFICIENT))


def test_company_text_not_copied(ev):
    """§C.8 FORK-QUOTE: слова компании с запрещёнными основами в выход не попадают."""
    s = ev.check_case(load(ev, "quote_trap"))
    out = dump(s)
    assert "Никакого" not in out and "сговора нет" not in out
    assert not banned_hits(s, ALWAYS)


# ================================================================ 4. тесты наблюдателя T01–T25, переписанные под v0.2.1
# (вариант, утверждение, статус, ожидаемый null_reason / status_reason / дефект, computed)

T_TABLE = [
    ("T01", "T01", "A-C1", "insufficient_data", {"status_reason": "issuer_self_only"}, D("0.1")),
    ("T02", "base", "A-C2", "supported", {}, D("0.125")),
    ("T03", "base", "B-C1", "contradicted", {}, D("-0.08")),
    ("T04", "base", "B-C2", "supported", {}, D("0.1128695652")),
    ("T05", "base", "C-C1", "insufficient_data", {"null": "period_mismatch"}, None),
    ("T06", "base", "C-C2", "insufficient_data", {"null": "geography_mismatch"}, None),
    ("T07+T25", "T07", "A-C2", "insufficient_data", {"defect": ("A-D2", "dated_before_period_end"),
                                                     "null": "document_defective"}, None),
    ("T08", "T08", "A-C1", "contradicted", {}, D("0.0698275862")),
    ("T09", "T09", "A-C1", "insufficient_data", {"null": "share_basis_not_unit_cost"}, None),
    ("T10", "T10", "A-C1", "insufficient_data", {"defect": ("A-D3", "sum_mismatch"), "null": "document_defective"}, None),
    ("T11", "T11", "A-C1", "supported", {}, D("0.1")),
    ("T12", "T12", "A-C1", "insufficient_data", {"defect": ("A-D3", "incomplete"), "null": "document_defective"}, None),
    ("T13", "T13", "A-C2", "insufficient_data", {"null": "wrong_company"}, None),
    ("T14", "T14", "B-C1", "insufficient_data", {"defect": ("B-D1", "duplicate_row"), "null": "document_defective"}, None),
    ("T16", "T16", "B-C2", "partially_supported", {"null": "no_document"}, D("0.1128695652")),
    ("T17", "T17", "A-C3", "contradicted", {}, D("0.125")),
    ("T18", "T18", "A-C2", "contradicted", {}, D("0.125")),
    ("T19", "T19", "A-C1", "insufficient_data", {"null": "period_mismatch"}, None),
    ("T20", "T20", "B-C1", "insufficient_data", {"status_reason": "issuer_self_only"}, D("-0.3333333333")),
    ("T23", "T23", "A-C1", "insufficient_data", {"defect": ("A-D3", "unit_mismatch"), "null": "document_defective"}, None),
]


@pytest.mark.parametrize("tid,name,cid,status,why,value", T_TABLE, ids=[t[0] for t in T_TABLE])
def test_observer_rewritten(ev, tid, name, cid, status, why, value):
    r = claim(ev, name, cid)
    assert r["status"] == status, (tid, r["status"], r["status_reasons"], r["checks"])
    if "null" in why:
        assert why["null"] in null_reasons(r), (tid, null_reasons(r))
    if "status_reason" in why:
        assert why["status_reason"] in r["status_reasons"], (tid, r["status_reasons"])
    if "defect" in why:
        doc_id, code = why["defect"]
        assert code in doc_entry(r, doc_id)["defects"], (tid, doc_entry(r, doc_id))
    if value is not None:
        assert abs(computed(r) - value) < EPS, (tid, computed(r))


def test_T15_two_requirements_for_pass_through_refused(ev):
    """T15 → по v0.2 у cost_pass_through ровно одна запись required_evidence: кейс отвергается (L8)."""
    case = ev.load_case(case_path("T15"))
    assert isinstance(case, dict) and case.get("status") == "refused", "кейс с двумя записями у cost_pass_through принят"


F5_MAP = {"supported_within_limits": "supported", "refuted": "contradicted",
          "non_identifiable": "insufficient_data", "depends_on_reading": "insufficient_data"}


@pytest.mark.parametrize("cid,v", [("M-C1", "0.019"), ("M-C2", "0.10")], ids=["T21", "T22"])
def test_T21_T22_market_national_follows_f5(ev, cid, v):
    """§C.4.5: статус = перевод вердикта F5 по таблице РД-1; вердикт F5 копируется в checks[].f5."""
    from mc_mvp import claims_live
    f5 = claims_live.check({"product": "Хлеб пшеничный из муки 1-го сорта", "period_a": "2026-10",
                            "period_b": "2025-10", "direction": "up", "magnitude": float(D(v) * 100),
                            "unit": "percent", "qualifier": "about", "tolerance": 0.5})
    assert f5["status"] == "checked"
    expected = F5_MAP[f5["verdict"]["status"]]
    assert expected == {"M-C1": "supported", "M-C2": "contradicted"}[cid]      # эталон наблюдателя T21/T22
    r = claim(ev, "T21_22", cid)
    assert r["status"] == expected, r
    assert r["checks"][0]["f5"]["verdict"]["status"] == f5["verdict"]["status"]


def test_a_c1_without_doc_id_not_contradicted(ev):
    """Неоднозначность (README, Н1): без doc_id отбираются A-D1 (без цены) и A-D3. Контракт допускает supported
    или insufficient_data; contradicted и partially_supported быть не может."""
    r = claim(ev, "a_c1_both_docs", "A-C1")
    assert r["status"] in ("supported", "insufficient_data"), r
    if r["status"] == "insufficient_data":
        assert "cost_share_in_price_missing" in null_reasons(r)


# ================================================================ 5. происхождение и повторяемость (N04–N06)

def test_N04_checks_carry_issuer(ev):
    for r in ev.check_case(load(ev, "base"))["results"]:
        for ch in r["checks"]:
            if ch.get("doc") is not None:
                assert ch["doc"]["issuer"]["type"] in ("self", "counterparty", "independent", "official")


def test_N05_case_hash_ignores_crlf_and_key_order(ev):
    p1 = ev.check_claim(load(ev, "base"), "A-C1")["provenance"]
    p2 = ev.check_claim(load(ev, "base_crlf_reordered"), "A-C1")["provenance"]
    assert p1["case_sha256"] == p2["case_sha256"] and p1["docs_sha256"] == p2["docs_sha256"]
    assert p1["ev_version"] == "ev-0.2" and p1["rules_version"] == "ev-rules/0.2"
    path = p1["inputs"]["case"]["path"]
    assert not Path(path).is_absolute() and ":" not in path, path


def test_N06_repeat_run_identical(ev):
    a = dump(ev.check_case(load(ev, "base")))
    b = dump(ev.check_case(load(ev, "base")))
    assert a == b
