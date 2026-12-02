"""Вердикт BLINDSPOT по правилу S1 (mc_contracts/README.md).

Три величины не смешиваются:
    M              число пропусков в неотобранном сегменте, записей (calc_m_upper — его верхняя граница);
    M / N0         доля пропусков в неотобранном сегменте (calc_unflagged_share_upper — её верхняя граница);
    M / (M + T1)   доля пропусков детектора. Утверждение «доля пропусков детектора <= tau» равносильно
                   M <= m*, где m* = floor(tau * T1 / (1 - tau)) (calc_m_star); решение принимается по M.

Все числа получены функциями реестра mc_contracts.calc и оформлены записями calculation.
Статус: предпосылки не выполнены -> insufficient_evidence; иначе p поддержки <= alpha / family_size ->
supported_within_limits; иначе p опровержения <= alpha / family_size -> refuted; иначе insufficient_evidence.

Семейство проверок. Каждая проверка утверждения на одной совокупности — отдельный взгляд на данные.
Повторная проверка после отказа (новая выборка по новому протоколу) входит в то же семейство: сумма уровней
alpha / family_size по всем проведённым проверкам не должна превышать alpha (поправка Бонферрони). Прежний
прогон передаётся параметром prior; без него предпосылка prior_runs_counted_in_family остаётся заявленной.

Правило S2 контрактов 0.3.0: у всех вердиктов одного утверждения со статистическим методом одинаковый
alpha, и сумма 1 / family_size по ним не превышает 1. BLINDSPOT проверяет его сам (s2_problems) и при
нарушении вердикт не выдаёт вовсе: если прежние прогоны израсходовали уровень или уровень alpha нового
прогона другой, запуск завершается ошибкой входа. Собственный учёт строже S2: в сумму входят проверки
всех утверждений входа, а не одного.
"""
from __future__ import annotations

from datetime import datetime
from fractions import Fraction
from functools import lru_cache
from math import ceil

from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate

from . import VERSION
from .protocol import CHECK_KIND, FORMAT_VERSION, NOT_COVERED, PRECONDITIONS

DEFAULT_ALPHA = 0.05
DEFINITE = ("supported_within_limits", "refuted")
VARIABLES = {"N0": "unflagged_records", "T1": "flagged_reference_positive",
             "n": "audit_sample_size", "k": "audit_reference_positive"}
NEW_SAMPLE = "msr_audit_new_sample"
PROTOCOL_CHECK = "msr_protocol_check"
# Предпосылка сверх четырёх обязательных по S1: все проверки этого утверждения на этой совокупности учтены в семействе.
FAMILY_COUNTED = "prior_runs_counted_in_family"
STAT_METHODS = ("exact_binomial", "exact_hypergeometric", "confidence_sequence")

SYNTHETIC_LIMIT = "синтетические данные: вердикт относится к фикстуре, а не к реальному рынку"
REFERENCE_ASSUMPTION = ("эталонная процедура проверки безошибочна (reference_procedure_error_free): "
                        "заявлено, протоколом выборки не проверяется")


class InputError(ValueError):
    """Вход вне области применения или не соответствует контракту: вердикт не строится."""


class FamilyRuleError(InputError):
    """Новый вердикт нарушил бы правило S2 (семейство прогонов): вердикт не выдаётся."""


class OutputError(RuntimeError):
    """Построенный выход не прошёл валидатор контрактов: файл не записывается."""

    def __init__(self, issues):
        super().__init__("выход не прошёл валидатор: " + "; ".join(str(i) for i in issues))
        self.issues = list(issues)


# ---------- расчёты: только функции реестра ----------

@lru_cache(maxsize=262144)
def _compute(name: str, inputs: tuple, params: tuple):
    return calc.compute(name, calc.VERSION, list(inputs), dict(params))


def registry(name: str, inputs: list, params: dict | None = None):
    """Значение функции реестра; повторный вызов с теми же входами берётся из кеша."""
    return _compute(name, tuple(inputs), tuple(sorted((params or {}).items())))


def calc_plan(tau: float, level: float) -> list[tuple]:
    """Расчёты одного утверждения: (имя, функция реестра, входы, параметры, единица).

    level = alpha / family_size — уровень на одно утверждение (поправка Бонферрони).
    """
    return [
        ("m_star", "fnr_threshold_count", ["T1"], {"tau": tau}, "записей"),
        ("m_upper", "hypergeom_upper_bound", ["N0", "n", "k"], {"alpha": level}, "записей"),
        ("support_pvalue", "hypergeom_support_pvalue", ["N0", "n", "k", "m_star"], {}, "вероятность"),
        ("refute_pvalue", "hypergeom_refute_pvalue", ["N0", "n", "k", "m_star"], {}, "вероятность"),
        ("required_n", "hypergeom_min_n_support", ["N0", "m_star"], {"alpha": level, "k": 0}, "записей"),
        ("unflagged_share_upper", "ratio", ["m_upper", "N0"], {}, "доля неотобранного сегмента"),
    ]


def stat_status(p_support: float, p_refute: float, alpha: float, family_size: int) -> str:
    """Статус по p-значениям при выполненных предпосылках (правило S1)."""
    level = alpha / family_size
    if p_support <= level:
        return "supported_within_limits"
    if p_refute <= level:
        return "refuted"
    return "insufficient_evidence"


def evaluate(N0: int, T1: int, n: int, k: int, tau: float, alpha: float, family_size: int) -> dict:
    """Все расчёты одного утверждения и статус при выполненных предпосылках."""
    values = {"N0": N0, "T1": T1, "n": n, "k": k}
    try:
        for name, fn, inputs, params, _unit in calc_plan(tau, alpha / family_size):
            values[name] = registry(fn, [values[i] for i in inputs], params)
    except calc.CalcError as exc:
        raise InputError(f"расчёт невыполним, вход вне области применения: {exc}") from exc
    values["stat_status"] = stat_status(values["support_pvalue"], values["refute_pvalue"], alpha, family_size)
    return values


def final_status(stat: str, guarantee_ok: bool) -> str:
    return stat if guarantee_ok else "insufficient_evidence"


# ---------- разбор входа ----------

def _seal(record: dict) -> dict:
    body = {k: v for k, v in record.items() if k != "content_hash"}
    body["content_hash"] = content_hash(body)
    return body


def _ts(value: str, what: str) -> str:
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError) as exc:
        raise InputError(f"{what}: ожидается время UTC вида ГГГГ-ММ-ДДTчч:мм:ссZ") from exc
    return value


def _audit_observations(records: list[dict]) -> dict[str, dict]:
    obs = [r for r in records if r["type"] == "observation"]
    superseded = {r["supersedes"] for r in obs if r["supersedes"]}
    live = [r for r in obs if r["id"] not in superseded]
    picked = {}
    for key, variable in VARIABLES.items():
        found = [r for r in live if r["variable"] == variable]
        if len(found) != 1:
            raise InputError(f"ожидается ровно одно действующее наблюдение {variable}, найдено {len(found)}; "
                             "один запуск проверяет утверждения об одном аудите")
        picked[key] = found[0]
    first = picked["N0"]
    for key, r in picked.items():
        if r["value"] is None or float(r["value"]) != int(r["value"]):
            raise InputError(f"{r['id']}: ожидается целое число записей")
        if r["epistemic_status"] != "observed":
            raise InputError(f"{r['id']}: наблюдение со статусом {r['epistemic_status']} не используется для вердикта")
        if not r["synthetic"]:
            raise InputError(f"{r['id']}: первая поставка BLINDSPOT принимает только синтетические наблюдения; "
                             "как оценивать ось source_authenticity для реальных данных, не решено")
        if r["entity"] != first["entity"] or r["observed_period"] != first["observed_period"]:
            raise InputError(f"{r['id']}: наблюдения аудита относятся к разным объектам или периодам")
    return picked


def _counts(picked: dict[str, dict]) -> dict[str, int]:
    c = {key: int(r["value"]) for key, r in picked.items()}
    if not (0 <= c["k"] <= c["n"] <= c["N0"]) or c["N0"] < 1:
        raise InputError(f"требуется 0 <= k <= n <= N0 и N0 >= 1, получено {c}")
    if c["T1"] < 1:
        raise InputError("требуется T1 >= 1: при T1 = 0 доля пропусков детектора не определена при M = 0")
    return c


def _detector_claims(records: list[dict]) -> list[dict]:
    claims = [r for r in records if r["type"] == "claim" and r["claim_type"] == "detector_performance"]
    if not claims:
        raise InputError("во входе нет утверждений типа detector_performance")
    for c in claims:
        f = c["formal"]
        if not c["quantitative"] or f is None:
            raise InputError(f"{c['id']}: нужна формальная запись утверждения (formal)")
        if f["metric"] != "fnr" or f["operator"] != "le" or f["value"] is None:
            raise InputError(f"{c['id']}: поддерживается только утверждение вида fnr <= tau")
        if f["tolerance"] != 0:
            raise InputError(f"{c['id']}: допуск tolerance должен быть нулевым: порог задаётся значением value")
        if not 0 < f["value"] < 1:
            raise InputError(f"{c['id']}: порог доли пропусков должен лежать в интервале (0, 1)")
        if c["stated_by"]["kind"] == "system":
            raise InputError(f"{c['id']}: утверждение заявлено самой системой; BLINDSPOT проверяет внешнее заявление "
                             "о детекторе, сделанное до расчётов")
    return claims


def read_protocol_check(doc) -> dict:
    """Проверяет форму файла проверки протокола и его content_hash."""
    if not isinstance(doc, dict) or doc.get("kind") != CHECK_KIND or doc.get("format_version") != FORMAT_VERSION:
        raise InputError(f"файл проверки протокола: ожидается kind={CHECK_KIND!r}, format_version={FORMAT_VERSION!r}")
    if doc.get("content_hash") != content_hash(doc):
        raise InputError("файл проверки протокола: content_hash не соответствует содержимому")
    pre = doc.get("preconditions")
    if (not isinstance(pre, list) or [p.get("name") for p in pre] != list(PRECONDITIONS)
            or any(p.get("status") not in ("verified", "violated") for p in pre)):
        raise InputError("файл проверки протокола: ожидаются три предпосылки со статусом verified или violated")
    counts = doc.get("counts")
    if not isinstance(counts, dict) or any(not isinstance(counts.get(key), int) for key in ("N0", "n", "k")):
        raise InputError("файл проверки протокола: нет целых counts.N0, counts.n, counts.k")
    design = doc.get("design")
    if design is not None:
        if not (isinstance(design, dict) and {"n", "alpha", "family_size"} <= set(design)):
            raise InputError("файл проверки протокола: design должен содержать n, alpha, family_size")
        alpha, family = design["alpha"], design["family_size"]
        if (isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not 0 < alpha < 1
                or isinstance(family, bool) or not isinstance(family, int) or family < 1):
            raise InputError("файл проверки протокола: design.alpha должен лежать в (0, 1), design.family_size >= 1")
    return doc


# ---------- правило S2: семейство прогонов ----------

def s2_problems(records: list[dict]) -> list[str]:
    """Нарушения правила S2 в наборе записей: собственная проверка BLINDSPOT, не зависит от валидатора.

    Для каждого утверждения берутся все его вердикты (действующие и пересмотренные) со статистическим
    методом. У них одинаковый alpha, и сумма 1 / family_size по ним не превышает 1. Сумма считается точно.
    """
    by_claim: dict[str, list[dict]] = {}
    for r in records:
        if (r.get("type") == "verdict" and r["subject"]["type"] == "claim"
                and r["error_control"]["method"] in STAT_METHODS):
            by_claim.setdefault(r["subject"]["id"], []).append(r)
    problems = []
    for claim_id, found in sorted(by_claim.items()):
        alphas = sorted({str(v["error_control"]["alpha"]) for v in found})
        if len(alphas) > 1:
            problems.append(f"{claim_id}: у вердиктов утверждения разные уровни alpha: {', '.join(alphas)}")
        total = sum((Fraction(1, v["error_control"]["family_size"]) for v in found), Fraction(0))
        if total > 1:
            parts = " + ".join(f"1/{v['error_control']['family_size']}" for v in found)
            problems.append(f"{claim_id}: сумма 1 / family_size по вердиктам утверждения больше 1: {parts} = {total}")
    return problems


# ---------- построение выхода ----------

def _preconditions(check: dict | None, ref: str | None, counts: dict) -> tuple[list[dict], list[str]]:
    """Предпосылки вердикта и пояснения. Без файла проверки предпосылки протокола — not_checked."""
    notes: list[str] = []
    if check is None:
        pre = [{"name": name, "status": "not_checked", "evidence_ref": None} for name in PRECONDITIONS]
    else:
        status = {p["name"]: p["status"] for p in check["preconditions"]}
        mismatch = [f"{key}: во входе {counts[key]}, в проверке протокола {check['counts'][key]}"
                    for key in ("N0", "n", "k") if counts[key] != check["counts"][key]]
        if mismatch:
            status["sample_matches_committed_draw"] = "violated"
            notes.append("наблюдения входа не совпадают с проверенным протоколом (" + "; ".join(mismatch) + ")")
        pre = [{"name": name, "status": status[name], "evidence_ref": ref} for name in PRECONDITIONS]
    pre.append({"name": NOT_COVERED, "status": "declared", "evidence_ref": None})
    return pre, notes


def _measurement(mid: str, variable: str, description: str, amount, basis: str, rtype: str, outcomes: list) -> dict:
    return _seal({
        "type": "measurement", "id": mid, "variable": variable, "description": description,
        "cost": {"amount": amount, "unit": "записей", "basis": basis},
        "availability": "requires_audit", "legal_note": None,
        "resolution": {"type": rtype, "outcomes": outcomes, "dead_zone": None, "noise_halfwidth": None},
        "discriminates": [], "status": "candidate", "selection_basis": None,
        "result_observation_ids": [], "outcome": None,
    })


def _prior_runs(prior_doc, picked: dict[str, dict], claims: list[dict]) -> dict:
    """Прежние прогоны семейства из предыдущего выхода BLINDSPOT: та же совокупность, те же утверждения."""
    if not isinstance(prior_doc, dict) or prior_doc.get("stream") != "w5" or prior_doc.get("direction") != "out":
        raise InputError("прежний прогон: ожидается выход BLINDSPOT (stream = w5, direction = out)")
    problems = validate(prior_doc)
    if problems:
        raise InputError("прежний прогон не прошёл валидатор контрактов: " + "; ".join(str(i) for i in problems))
    by_id = {r["id"]: r for r in prior_doc["records"]}
    for key in ("N0", "T1"):
        if by_id.get(picked[key]["id"]) != picked[key]:
            raise InputError(f"{picked[key]['id']}: наблюдение не совпадает с прежним прогоном; повторная проверка "
                             "относится к той же совокупности, для другой совокупности прежний прогон не указывается")
    for key in ("n", "k"):
        if picked[key]["id"] in by_id:
            raise InputError(f"{picked[key]['id']}: наблюдение уже есть в прежнем прогоне; повторная проверка "
                             "требует новой выборки с собственными наблюдениями")
    broken = s2_problems(prior_doc["records"])
    if broken:
        raise InputError("прежний прогон нарушает правило S2 (семейство прогонов): " + "; ".join(broken))
    tests = [r for r in prior_doc["records"] if r["type"] == "verdict" and r["subject"]["type"] == "claim"
             and r["error_control"]["method"] in STAT_METHODS]
    superseded = {v["supersedes"] for v in tests if v["supersedes"]}
    live, runs = {}, 0
    for claim in claims:
        chain = [v for v in tests if v["subject"]["id"] == claim["id"]]
        current = [v for v in chain if v["id"] not in superseded]
        if not current:
            raise InputError(f"{claim['id']}: в прежнем прогоне нет вердикта по этому утверждению")
        if current[0]["status"] != "insufficient_evidence":
            raise InputError(f"{claim['id']}: по утверждению уже выдан определённый вердикт ({current[0]['status']}); "
                             "повторная проверка после определённого вердикта не выполняется")
        old = by_id.get(claim["id"])
        if old is None or any(old[f] != claim[f] for f in ("text", "claim_type", "formal", "stated_by", "stated_at")):
            raise InputError(f"{claim['id']}: утверждение не совпадает с проверенным в прежнем прогоне")
        live[claim["id"]] = current[0]
        runs = max(runs, len(chain))
    return {"records": prior_doc["records"], "by_id": by_id, "tests": tests, "live": live, "runs": runs}


def build_output(input_doc: dict, protocol_check: dict | None = None, protocol_check_ref: str | None = None,
                 alpha: float | None = None, family_size: int | None = None,
                 as_of: str | None = None, issued_at: str | None = None,
                 protocol_check_reproduced: bool = False,
                 prior: dict | None = None, prior_ref: str | None = None) -> dict:
    """Строит передачу W5 (direction=out) и проверяет её валидатором контрактов.

    protocol_check — содержимое файла проверки протокола (или None); protocol_check_ref — путь,
    который записывается в evidence_ref предпосылок; protocol_check_reproduced — файл проверки
    заново получен из файлов протокола и совпал (это делает python -m mc_blindspot.run).
    prior — выход прежнего прогона того же семейства (повторная проверка после отказа); prior_ref — путь
    к нему. Выход повторной проверки содержит записи прежних прогонов, а новый вердикт ссылается на
    прежний полем supersedes. Если новый вердикт нарушил бы правило S2 (другой alpha либо уровень семейства
    уже израсходован), выход не строится: InputError.
    """
    if not isinstance(input_doc, dict) or "stream" not in input_doc:
        raise InputError("вход должен быть передачей потока (handoff)")
    problems = validate(input_doc)
    if problems:
        raise InputError("вход не прошёл валидатор контрактов: " + "; ".join(str(i) for i in problems))
    records = input_doc["records"]
    picked = _audit_observations(records)
    counts = _counts(picked)
    claims = _detector_claims(records)
    obs_id = {key: r["id"] for key, r in picked.items()}
    if prior is not None and not prior_ref:
        raise InputError("для прежнего прогона нужен путь к его выходу")
    history = _prior_runs(prior, picked, claims) if prior is not None else None
    run = history["runs"] + 1 if history else 1
    run_suffix = "" if run == 1 else f"_r{run}"

    check = read_protocol_check(protocol_check) if protocol_check is not None else None
    if check is not None and not protocol_check_ref:
        raise InputError("для файла проверки протокола нужен путь, который записывается в evidence_ref")
    design = check["design"] if check is not None else None
    if design is not None:
        if alpha is not None and alpha != design["alpha"]:
            raise InputError(f"уровень alpha={alpha} не совпадает с зафиксированным в протоколе {design['alpha']}")
        alpha_used, family_design = design["alpha"], design["family_size"]
    else:
        alpha_used, family_design = (DEFAULT_ALPHA if alpha is None else alpha), 1
    if isinstance(alpha_used, bool) or not isinstance(alpha_used, (int, float)) or not 0 < alpha_used < 1:
        raise InputError("alpha должен быть числом в интервале (0, 1)")
    if family_size is not None and (isinstance(family_size, bool) or not isinstance(family_size, int) or family_size < 1):
        raise InputError("family_size должен быть целым не меньше 1")

    # Семейство (правило S2 и поправка Бонферрони по всем проверкам): одинаковый alpha, сумма уровней всех
    # проверок — прежних и нынешних — не превышает alpha. Если это невозможно, вердикт не выдаётся вовсе.
    tests_before = history["tests"] if history else []
    other = sorted({str(v["error_control"]["alpha"]) for v in tests_before if v["error_control"]["alpha"] != alpha_used})
    if other:
        raise FamilyRuleError(f"правило S2: уровень alpha этого прогона ({alpha_used}) отличается от уровня прежних "
                         f"прогонов семейства ({', '.join(other)}); вердикт не выдаётся. Уровень семейства задаётся "
                         "один раз, до первого зерна")
    spent = sum((Fraction(1, v["error_control"]["family_size"]) for v in tests_before), Fraction(0))
    if history is not None and spent >= 1:
        parts = " + ".join(f"1/{v['error_control']['family_size']}" for v in tests_before)
        raise FamilyRuleError(f"правило S2: прежние проверки израсходовали уровень семейства целиком ({parts} = {spent}); "
                         "ещё один вердикт превысил бы объявленный alpha, поэтому вердикт не выдаётся. Повторная "
                         "проверка допустима, только если она входила в семейство, объявленное до первого зерна; "
                         "новое семейство и его уровень — решение владельца")
    family = max(len(claims), family_design, family_size or 1)
    if history is not None:
        family = max(family, ceil(Fraction(len(claims)) / (1 - spent)))
    spent_after = spent + Fraction(len(claims), family)
    can_continue = spent_after < 1
    level = alpha_used / family

    newest = max(r["available_at"] for r in picked.values())
    as_of = _ts(as_of, "as_of") if as_of is not None else newest
    issued_at = _ts(issued_at, "issued_at") if issued_at is not None else as_of
    if as_of < newest or issued_at < as_of:
        raise InputError("требуется: время доступности наблюдений <= as_of <= issued_at")
    if history and any(issued_at < v["issued_at"] for v in history["live"].values()):
        raise InputError("вердикт повторной проверки не может быть выдан раньше вердикта прежнего прогона")

    pre, pre_notes = _preconditions(check, protocol_check_ref, counts)
    by_name = {p["name"]: p for p in pre}
    violated = [name for name in PRECONDITIONS if by_name[name]["status"] == "violated"]
    unchecked = [name for name in PRECONDITIONS if by_name[name]["status"] == "not_checked"]
    guarantee_ok = not violated and not unchecked
    prespecified = check is not None and by_name["fixed_n_no_interim_looks"]["status"] == "verified"
    protocol_violated = check is not None and any(p["status"] == "violated" for p in check["preconditions"])

    first = picked["N0"]
    out_records: list[dict] = []
    if history:
        replaced = {c["id"] for c in claims}
        out_records += [dict(r) for r in history["records"] if not (r["type"] == "claim" and r["id"] in replaced)]
    present = {r["id"] for r in out_records}
    out_records += [dict(picked[key]) for key in ("N0", "T1", "n", "k") if picked[key]["id"] not in present]
    need_protocol_check = False
    statuses = []
    for index, claim in enumerate(claims, 1):
        suffix = ("" if len(claims) == 1 else f"_c{index}") + run_suffix
        tau = claim["formal"]["value"]
        values = evaluate(counts["N0"], counts["T1"], counts["n"], counts["k"], tau, alpha_used, family)
        plan = calc_plan(tau, level)
        calc_id = {name: f"calc_{name}{suffix}" for name, *_ in plan}
        old_verdict = history["live"][claim["id"]] if history else None
        if history:
            # Порог числа пропусков у утверждения один на все прогоны: запись расчёта берётся из прежнего прогона.
            shared = history["by_id"].get(history["by_id"][claim["id"]]["calculation_id"])
            if (shared is None or shared["type"] != "calculation" or shared["function"]["name"] != "fnr_threshold_count"
                    or shared["inputs"] != [obs_id["T1"]] or shared["params"] != {"tau": tau}
                    or shared["output"]["value"] != values["m_star"]):
                raise InputError(f"{claim['id']}: в прежнем прогоне нет расчёта порога числа пропусков для этого утверждения")
            calc_id["m_star"] = shared["id"]
        ref_id = {**obs_id, **calc_id}
        for name, fn, inputs, params, unit in plan:
            if history and name == "m_star":
                continue
            out_records.append(_seal({
                "type": "calculation", "id": calc_id[name], "function": {"name": fn, "version": calc.VERSION},
                "inputs": [ref_id[i] for i in inputs], "params": params, "as_of": as_of,
                "output": {"value": values[name], "unit": unit},
            }))
        ev_id = f"ev_audit{suffix}"
        out_records.append(_seal({
            "type": "evidence", "id": ev_id, "items": [obs_id[key] for key in ("N0", "T1", "n", "k")],
            "coverage": {"product": first["entity"]["product"], "regions": [first["entity"]["region"]],
                         "period": dict(first["observed_period"])},
            "provenance": {"independence_group": "synthetic_audit", "attestation": "none", "attested_by": None},
        }))

        # Предпосылка семейства: первый прогон — заявлено, что прежних проверок не было; повторный — учтён прежний.
        if history is None:
            family_pre = {"name": FAMILY_COUNTED, "status": "declared", "evidence_ref": None}
        else:
            earlier = next((p["evidence_ref"] for p in old_verdict["error_control"]["preconditions"]
                            if p["name"] in PRECONDITIONS and p["evidence_ref"]), None)
            family_pre = {"name": FAMILY_COUNTED, "status": "verified", "evidence_ref": earlier or prior_ref}
        claim_pre = [dict(p) for p in pre] + [family_pre]

        stat = values["stat_status"]
        status = final_status(stat, guarantee_ok)
        statuses.append(status)
        required_n = values["required_n"]
        new_sample_id = f"{NEW_SAMPLE}{suffix}"
        level_text = "alpha / family_size"
        if can_continue:
            next_step = (
                "Нужна новая выборка по новому протоколу — простая случайная без возвращения: новая фиксация списка, "
                "зерно от стороны, не готовившей список, объём до зерна, один просмотр результатов. Это будет "
                f"следующий прогон того же семейства: family_size = {family}, уровень на одну проверку {level_text}. "
                f"Минимальный объём, при котором поддержка возможна (ноль пропусков в выборке): {required_n}; "
                "при k > 0 требуемый объём больше.")
        else:
            next_step = (
                "Заранее объявленное семейство исчерпано: сумма уровней проведённых проверок равна alpha, и ещё "
                "один вердикт по этому утверждению нарушил бы правило S2 — BLINDSPOT его не выдаст. Следующая "
                "проверка на этой совокупности требует решения владельца о новом семействе и уровне; для неё нужна "
                f"новая выборка по новому протоколу объёмом не меньше {required_n} записей (минимум при нынешнем "
                "уровне на одну проверку и нуле пропусков в выборке).")
        next_step += " Дополнять уже просмотренную выборку нельзя: это промежуточный просмотр при фиксированном объёме."
        wws = None
        if violated:
            named = ", ".join(violated)
            where = f"; причины нарушений протокола записаны в {protocol_check_ref}" if protocol_violated else ""
            notes = "".join(f"; {note}" for note in pre_notes)
            sufficiency = ("fail", f"гарантия отозвана: нарушены предпосылки ({named}); статистический вывод по этой "
                                   f"выборке не делается{notes}")
            wws = {
                "description": (f"Гарантия отозвана: нарушены предпосылки ({named}){where}{notes}. Результаты этого "
                                f"прогона для статистического вывода не используются. {next_step}"),
                "measurement_ids": [new_sample_id], "required_n": required_n,
                "required_n_calculation_id": calc_id["required_n"]}
        elif unchecked:
            sufficiency = ("not_assessed", "предпосылки протокола выборки не проверены (" + ", ".join(unchecked)
                           + "); статистический вывод не выдаётся")
            need_protocol_check = True
            wws = {
                "description": (
                    "Предпосылки протокола выборки не проверены (" + ", ".join(unchecked) + "): нужна проверка "
                    "протокола командой python -m mc_blindspot.verify_protocol по зафиксированному списку, журналу "
                    "протокола и проверенным записям. До проверки определённый вердикт не выдаётся."),
                "measurement_ids": [PROTOCOL_CHECK], "required_n": None, "required_n_calculation_id": None}
            if stat == "insufficient_evidence":
                wws["description"] += (f" Кроме того, ни поддержка, ни опровержение не достигаются на уровне "
                                       f"{level_text}. {next_step}")
                wws["measurement_ids"].append(new_sample_id)
                wws["required_n"], wws["required_n_calculation_id"] = required_n, calc_id["required_n"]
        elif stat == "supported_within_limits":
            sufficiency = ("pass", f"p-значение поддержки ({calc_id['support_pvalue']}) не выше уровня {level_text}")
        elif stat == "refuted":
            sufficiency = ("pass", f"p-значение опровержения ({calc_id['refute_pvalue']}) не выше уровня {level_text}")
        else:
            sufficiency = ("fail", f"ни p-значение поддержки ({calc_id['support_pvalue']}), ни p-значение опровержения "
                           f"({calc_id['refute_pvalue']}) не достигают уровня {level_text}; объём выборки — "
                           f"{obs_id['n']}, минимальный объём для поддержки — {calc_id['required_n']}")
            wws = {
                "description": f"Ни поддержка, ни опровержение не достигнуты на уровне {level_text}. {next_step}",
                "measurement_ids": [new_sample_id], "required_n": required_n,
                "required_n_calculation_id": calc_id["required_n"]}

        if wws is not None and new_sample_id in wws["measurement_ids"]:
            out_records.append(_measurement(
                new_sample_id, VARIABLES["k"],
                "Новая простая случайная выборка без возвращения из неотобранного сегмента по новому протоколу: "
                "фиксация списка, зерно от стороны, не готовившей список, объём до зерна, один просмотр результатов. "
                "Не дополнение уже просмотренной выборки.",
                required_n, f"проверки эталонной процедурой; объём — по расчёту {calc_id['required_n']}", "count", []))

        claim_out = dict(claim)
        claim_out["calculation_id"] = calc_id["m_star"]
        if status == "supported_within_limits":
            claim_out["epistemic_status"] = "computed"
        out_records.append(_seal(claim_out))

        assumptions = [
            "простая случайная выборка без возвращения из зафиксированной совокупности (проверяется протоколом "
            "выборки, статусы — в предпосылках)",
            REFERENCE_ASSUMPTION,
            f"число положительных среди отобранных детектором ({obs_id['T1']}) получено сплошной эталонной "
            "проверкой отобранного сегмента и известно точно",
        ]
        limits = [
            SYNTHETIC_LIMIT,
            "гарантия действует только при проверенном протоколе выборки и безошибочной эталонной процедуре",
            "вывод относится к зафиксированной совокупности записей, не к будущим периодам и не к другим сегментам",
            f"решение принято по числу пропусков в неотобранном сегменте (порог {calc_id['m_star']}, верхняя граница "
            f"{calc_id['m_upper']}); доля пропусков в неотобранном сегменте ({calc_id['unflagged_share_upper']}) и доля "
            "пропусков детектора — другие величины; верхняя граница доли пропусков детектора числом не выдаётся: "
            "в реестре расчётов нет такой функции",
            "соответствие текстового описания совокупности в утверждении (formal.population) зафиксированному списку "
            "записей автоматически не проверяется",
        ]
        if history is None:
            assumptions.append(f"это первая проверка утверждения на этой совокупности ({FAMILY_COUNTED}): заявлено, "
                               "не проверяется; прежний прогон, если он был, передаётся параметром --prior")
            limits.append("прежние проверки этого утверждения на этой совокупности не предъявлены; если они были, "
                          "размер семейства занижен и гарантия не действует")
        else:
            limits.append(f"прогон {run} семейства: повторная проверка того же утверждения на той же совокупности "
                          f"после отказа (вердикт {old_verdict['id']}, заменён этим вердиктом); каждый прогон — "
                          "отдельный взгляд на данные, сумма уровней всех проверок семейства не превышает alpha "
                          "(правило S2)")
        if check is not None:
            limits.append("порядок событий и роли сторон взяты из журнала протокола; незаписанный просмотр результатов "
                          "и пересборка журнала его автором протоколом не обнаруживаются")
            if family > family_design:
                limits.append("размер семейства больше заявленного в событии design_fixed протокола: учтены число "
                              "утверждений во входе и прежние прогоны; применённый уровень строже заявленного")
            if not protocol_check_reproduced:
                limits.append("файл проверки протокола принят по его content_hash: повторно по файлам протокола он "
                              "не воспроизводился")
            if check.get("synthetic"):
                limits.append("протокол выборки демонстрационный (синтетика): список, зерно и результаты порождены "
                              "одним генератором, независимость стороны, выдавшей зерно, не подтверждена")
        if family > 1:
            limits.append("поправка Бонферрони: уровень на одну проверку alpha / family_size; в семейство входят все "
                          "утверждения входа и все прогоны по ним на этой совокупности")
        if claim_out["epistemic_status"] != claim["epistemic_status"]:
            assumptions.append("статус утверждения меняет поток, который проверил его расчётом: так сделано в образцах "
                               "выходов потоков, прямого правила в контракте нет")
            limits.append(f"запись утверждения в этой передаче изменена потоком W5, а не поставщиком: добавлен "
                          f"calculation_id, статус {claim['epistemic_status']} заменён на computed по результату проверки")

        out_records.append(_seal({
            "type": "verdict", "id": "vrd_" + claim["id"][len("clm_"):] + run_suffix,
            "subject": {"type": "claim", "id": claim["id"]},
            "status": status, "answer": None,
            "axes": {name: {"result": result, "note": note} for name, (result, note) in {
                "source_authenticity": ("not_applicable", "синтетические данные, внешнего источника нет"),
                "data_quality": ("pass", "целые значения в допустимых диапазонах: 0 <= k <= n <= N0, T1 >= 1; "
                                         "наблюдения относятся к одному объекту и периоду"),
                "formula_correctness": ("pass", "расчёты выполнены функциями реестра и воспроизводятся валидатором"),
                "statistical_sufficiency": sufficiency,
                "coverage_match": ("pass", "охват доказательств совпадает с объектом и периодом наблюдений аудита; "
                                           "описание совокупности в утверждении сверяется человеком"),
                "causal_interpretation": ("not_applicable", "причинный вывод не делается"),
            }.items()},
            "error_control": {
                "method": "exact_hypergeometric", "alpha": alpha_used, "prespecified": prespecified,
                "family_size": family,
                "stopping_rule": f"прогон {run} семейства, family_size = {family}: фиксированный объём "
                                 f"n = {counts['n']}, один просмотр результатов после проверки всех записей выборки; "
                                 "уровень на одну проверку alpha / family_size",
                "preconditions": claim_pre},
            "computed_by": {"engine": "blindspot", "version": VERSION},
            "calculation_ids": [calc_id[name] for name, *_ in plan],
            "evidence_ids": [ev_id],
            "assumptions": assumptions,
            "limits": limits,
            "what_would_suffice": wws, "blocking_reason": None, "measurements_that_would_identify": [],
            "data_basis": "synthetic", "supersedes": old_verdict["id"] if history else None,
            "issued_at": issued_at, "not_a_legal_finding": True,
        }))

    if need_protocol_check and PROTOCOL_CHECK not in present:
        out_records.append(_measurement(
            PROTOCOL_CHECK, "sampling_protocol_check",
            "Проверка протокола выборки: python -m mc_blindspot.verify_protocol по зафиксированному списку, журналу "
            "протокола и проверенным записям.",
            0, "новые проверки эталонной процедурой не требуются", "exact", ["verified", "violated"]))

    ids = [r["id"] for r in out_records]
    if len(set(ids)) != len(ids):
        raise InputError("идентификаторы записей входа или прежнего прогона совпадают с идентификаторами, которые "
                         "создаёт BLINDSPOT")
    if check is None:
        note = "проверка протокола выборки не предъявлена"
    else:
        note = f"проверка протокола выборки: {protocol_check_ref}, content_hash {check['content_hash']}"
    earlier_note = f"; прежний прогон: {prior_ref}" if history else ""
    doc = {"schema_version": SCHEMA_VERSION, "stream": "w5", "direction": "out",
           "note": f"BLINDSPOT {VERSION}: прогон {run} семейства, family_size {family}; расчёты, предпосылки гарантии, "
                   f"вердикт; {note}{earlier_note}",
           "records": out_records}
    issues = validate(doc) or s2_problems(out_records)       # S2 проверяется и собственной реализацией
    if issues:
        raise OutputError(issues)
    # Правило, которое не должно нарушаться ни при каких входах: без проверенных предпосылок определённого вердикта нет.
    assert guarantee_ok or not any(s in DEFINITE for s in statuses)
    return doc


def verdicts(doc: dict) -> list[dict]:
    """Действующие вердикты передачи: те, что не заменены более поздним прогоном."""
    found = [r for r in doc["records"] if r["type"] == "verdict"]
    replaced = {v["supersedes"] for v in found if v["supersedes"]}
    return [v for v in found if v["id"] not in replaced]
