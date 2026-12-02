"""F6: проверка заявления о детекторе. Регрессия на поставки W5, нужный объём против точного расчёта,
нарушения устройства проверки, отказы, происхождение, неприкосновенность замороженного ядра."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from fractions import Fraction
from math import comb, floor
from pathlib import Path

import pytest

from mc_mvp import blindspot_live as bl
from mc_mvp import VERSION

ROOT = Path(__file__).resolve().parents[2]
DEFINITE = ("supported_within_limits", "refuted")

BASE = {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "sample_size": 1255,
        "observed_misses": 0, "alpha": 0.05, "family_size": 2, "prior_runs": 1, "data_kind": "synthetic",
        "product": "товар", "region": "регион", "period_start": "2026-10-01", "period_end": "2026-10-31",
        "population": "записи за октябрь", "stated_by": "поставщик",
        "frame_committed_before_seed": "yes", "sample_matches_draw": "yes",
        "checked_at": "2026-11-29T09:00:00Z", "stated_at": "2026-11-12T08:00:00Z"}


def claim(**kw):
    """Форма без журнала: предпосылки только заявлены (в том числе «yes»), вердикт определённым быть не может."""
    return {**BASE, **kw}


_JOURNALS: dict = {}


def jclaim(**kw):
    """Форма с демонстрационным журналом протокола, согласованным с числами формы."""
    form = claim(**kw)
    key = (form["sample_size"], form["observed_misses"], form["unflagged_records"], form["alpha"], form["family_size"])
    if key not in _JOURNALS:
        _JOURNALS[key] = bl.demo_journal(sample_size=key[0], observed_misses=key[1], unflagged_records=key[2],
                                         alpha=key[3], family_size=key[4])
    return {**form, "protocol_journal": copy.deepcopy(_JOURNALS[key])}


# ---------- независимая точная арифметика (Fraction, без реестра ядра) ----------

def _first_n(ok, lo, hi):
    """Наименьший n в [lo, hi] с ok(n) (ok монотонно); независимая от ядра двоичная выборка."""
    step = max(lo, 1)
    while not ok(step) and step < hi:      # верхняя граница удвоением: дальше больших дробей не считаем
        lo, step = step + 1, step * 2
    hi = min(hi, step)
    assert ok(hi)
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


def hyper_cdf(N, M, n, k):
    """P(K <= k), K ~ Hypergeom(N, M, n)."""
    return sum(Fraction(comb(M, j) * comb(N - M, n - j), comb(N, n)) for j in range(0, min(k, M, n) + 1)
               if n - j <= N - M)


def exact_hyper_n(N, m_star, level, k=0):
    """Минимальный n: P(K <= k | M = m*+1) <= level; перебор по n, без бинарного поиска ядра."""
    return _first_n(lambda n: hyper_cdf(N, m_star + 1, n, k) <= Fraction(level), k, N)


def binom_cdf(n, p, k):
    return sum(Fraction(comb(n, j)) * p ** j * (1 - p) ** (n - j) for j in range(0, k + 1))


def exact_binom_n(N, m_star, level, k=0):
    """Минимальный n по точному биномиальному расчёту (выборка с возвращением) при доле p = (m*+1)/N."""
    p = Fraction(m_star + 1, N)
    return _first_n(lambda n: binom_cdf(n, p, k) <= Fraction(level), k, 10 * N)


# ---------- 1. регрессия: записанные поставки W5 ----------

def _form_from_handoff(path: str) -> tuple[dict, dict]:
    doc = json.loads((ROOT / path).read_text(encoding="utf-8"))
    obs = {r["variable"]: r for r in doc["records"] if r["type"] == "observation"}
    live_obs = {}
    for r in doc["records"]:
        if r["type"] == "observation":
            live_obs[r["variable"]] = r          # последний по порядку: наблюдения повторного прогона идут позже
    cl = next(r for r in doc["records"] if r["type"] == "claim")
    verdicts = [r for r in doc["records"] if r["type"] == "verdict"]
    superseded = {v["supersedes"] for v in verdicts if v["supersedes"]}
    live = next(v for v in verdicts if v["id"] not in superseded)
    ec = live["error_control"]
    form = {"claimed_share": cl["formal"]["value"], "unflagged_records": live_obs["unflagged_records"]["value"],
            "flagged_positive": live_obs["flagged_reference_positive"]["value"],
            "sample_size": live_obs["audit_sample_size"]["value"],
            "observed_misses": live_obs["audit_reference_positive"]["value"],
            "alpha": ec["alpha"], "family_size": ec["family_size"], "prior_runs": len(verdicts) - 1,
            "data_kind": "synthetic" if live["data_basis"] == "synthetic" else "real",
            "product": live_obs["unflagged_records"]["entity"]["product"],
            "region": live_obs["unflagged_records"]["entity"]["region"],
            "period_start": live_obs["unflagged_records"]["observed_period"]["start"],
            "period_end": live_obs["unflagged_records"]["observed_period"]["end"],
            "population": cl["formal"]["population"], "stated_by": cl["stated_by"]["name"],
            "frame_committed_before_seed": "yes", "sample_matches_draw": "yes",
            "checked_at": live["issued_at"], "stated_at": cl["stated_at"]}
    return form, {"verdict": live, "calcs": {r["id"]: r["output"]["value"] for r in doc["records"]
                                              if r["type"] == "calculation"}}


def _w5_journal(name):
    d = f"evidence/w5/protocol/{name}/"
    return bl.load_journal(ROOT / (d + "frame.json"), ROOT / (d + "protocol_log.json"), ROOT / (d + "audit_results.json"))


@pytest.mark.parametrize("name, status, prior", [("detector_insufficient", "insufficient_evidence", 0),
                                                 ("detector_supported", "supported_within_limits", 1)])
def test_w5_handoffs_same_verdicts(name, status, prior):
    """Записанные поставки W5, где журнал есть: с настоящим журналом протокола W5 те же вердикты и числа."""
    form, rec = _form_from_handoff(f"handoffs/w5/{name}.json")
    assert form["prior_runs"] == prior
    r = bl.check({**form, "protocol_journal": _w5_journal(name)})
    assert r["journal_verified"] is True and r["journal"]["mismatches"] == []
    assert r["status"] == rec["verdict"]["status"] == status
    assert r["definite"] == (status in DEFINITE)
    # без журнала та же форма вердикта не даёт: предпосылки только заявлены
    assert bl.check(form)["status"] == "insufficient_evidence" and bl.check(form)["definite"] is False
    # те же числа реестра, что записаны в поставке
    suffix = "_r2" if prior else ""
    for key in ("m_star", "m_upper", "support_pvalue", "refute_pvalue", "required_n", "unflagged_share_upper"):
        cid = f"calc_{key}" if key == "m_star" else f"calc_{key}{suffix}"
        assert r["numbers"][key]["value"] == rec["calcs"][cid], key
    ec, old = r["verdict"]["error_control"], rec["verdict"]["error_control"]
    assert (ec["alpha"], ec["family_size"], ec["prespecified"]) == (old["alpha"], old["family_size"], old["prespecified"])
    assert {p["name"]: p["status"] for p in ec["preconditions"] if p["name"] != "prior_runs_counted_in_family"} == \
           {p["name"]: p["status"] for p in old["preconditions"] if p["name"] != "prior_runs_counted_in_family"}


# ---------- 2. нужный объём против точного расчёта ----------

@pytest.mark.parametrize("N0, T1, tau, alpha, fam, k", [
    (9500, 100, 0.2, 0.05, 2, 0), (9500, 100, 0.2, 0.05, 2, 3), (2000, 40, 0.2, 0.05, 1, 0),
    (3000, 90, 0.1, 0.01, 3, 1), (500, 10, 0.3, 0.05, 1, 0)])
def test_required_n_equals_exact_hypergeometric(N0, T1, tau, alpha, fam, k):
    r = bl.required_n({"claimed_share": tau, "unflagged_records": N0, "flagged_positive": T1,
                       "alpha": alpha, "family_size": fam, "planned_misses": k})
    assert r["status"] == "ok"
    m_star = floor(Fraction(tau).limit_denominator(10**6) * T1 / (1 - Fraction(tau).limit_denominator(10**6)))
    assert r["m_star"] == m_star
    level = Fraction(alpha) / fam
    n = exact_hyper_n(N0, m_star, level, k)
    assert r["required_n"] == n
    # минимальность: на n - 1 записей поддержка недостижима, на n достижима
    assert hyper_cdf(N0, m_star + 1, n, k) <= level < hyper_cdf(N0, m_star + 1, n - 1, k)


@pytest.mark.parametrize("k", [0, 2])
def test_required_n_against_exact_binomial(k):
    """Биномиальная модель — выборка с возвращением; выборка без возвращения из конечной совокупности
    информативнее, поэтому нужный объём не больше биномиального и близок к нему при малой доле выборки."""
    N0, T1, tau, alpha = 100000, 100, 0.2, 0.05
    r = bl.required_n({"claimed_share": tau, "unflagged_records": N0, "flagged_positive": T1,
                       "alpha": alpha, "family_size": 1, "planned_misses": k})
    n_hyp, n_bin = r["required_n"], exact_binom_n(N0, r["m_star"], Fraction(alpha), k)
    assert n_hyp <= n_bin
    assert (n_bin - n_hyp) / n_bin <= n_bin / N0      # поправка на конечную совокупность не больше доли выборки


def test_required_n_makes_claim_supportable():
    """Заявление с нужным объёмом и нулём пропусков подтверждается, с объёмом на единицу меньше — нет."""
    r = bl.required_n(claim())
    n = r["required_n"]
    assert bl.check(jclaim(sample_size=n))["status"] == "supported_within_limits"
    assert bl.check(jclaim(sample_size=n - 1))["status"] == "insufficient_evidence"


def test_required_n_refusals_and_flags():
    assert bl.required_n(claim(prior_runs=2))["status"] == "refused"          # семейство исчерпано
    assert bl.required_n({"claimed_share": 0.2})["status"] == "refused"
    assert bl.required_n({"claimed_share": 0.2, "unflagged_records": 10, "flagged_positive": 100})["status"] == "refused"
    assert bl.required_n(claim(planned_misses=-1))["status"] == "refused"
    assert bl.required_n(claim(sample_size=100))["sufficient_now"] is False
    assert bl.required_n(claim(sample_size=2000))["sufficient_now"] is True


# ---------- 3. граница ошибки по известной истине (точная гипергеометрическая модель) ----------

def test_error_control_known_truth():
    """Если пропусков в сегменте на единицу больше порога (заявление ложно), вероятность подтверждения
    не выше alpha / размер семейства: считается точно по всем исходам k через check()."""
    N0, T1, n = 2000, 40, 800
    base = dict(unflagged_records=N0, flagged_positive=T1, sample_size=n, alpha=0.05, family_size=1, prior_runs=0)
    m_star = bl.required_n({**claim(), **base})["m_star"]
    supported_k = [k for k in range(0, 8)
                   if bl.check(jclaim(**base, observed_misses=k))["status"] == "supported_within_limits"]
    assert supported_k, "при n = 800 ноль пропусков должен подтверждать заявление"
    p_wrong = sum(Fraction(comb(m_star + 1, k) * comb(N0 - m_star - 1, n - k), comb(N0, n)) for k in supported_k)
    assert p_wrong <= Fraction(5, 100)
    # заявление верно (M = m*): вероятность опровержения не выше alpha
    refuted_k = [k for k in range(0, min(n, m_star) + 1)
                 if bl.check(jclaim(**base, observed_misses=k))["status"] == "refuted"]
    p_wrong_ref = sum(Fraction(comb(m_star, k) * comb(N0 - m_star, n - k), comb(N0, n)) for k in refuted_k)
    assert p_wrong_ref <= Fraction(5, 100)


# ---------- 4. нарушения устройства проверки -> нет определённого вердикта ----------

VIOLATIONS = [
    {"sample_reused": True},
    {"threshold_changed_after_results": True},
    {"prior_runs": 2},                                   # проверок уже не меньше размера семейства
    {"family_size": 1, "prior_runs": 1},
    {"frame_committed_before_seed": "no"},
    {"sample_matches_draw": "no"},
]


@pytest.mark.parametrize("change", VIOLATIONS)
def test_protocol_violation_no_definite_verdict(change):
    ok = bl.check(jclaim())
    assert ok["status"] == "supported_within_limits" and ok["device_problems"] == []
    r = bl.check(jclaim(**change))
    assert r["status"] == "insufficient_evidence" and r["definite"] is False
    assert r["device_problems"] and any(p["status"] == "violated" for p in r["preconditions"])
    assert r["what_would_suffice"] is not None


def test_violation_also_blocks_refutation():
    r = bl.check(jclaim(observed_misses=12, sample_reused=True))
    assert r["status"] == "insufficient_evidence"
    assert bl.check(jclaim(observed_misses=12))["status"] == "refuted"


# ---------- 5. T-F6-2: определённый вердикт только по проверенному журналу ----------

def _mutations():
    def swap_record(c): c["protocol_journal"]["results"]["records"][0]["id"] = "rec_000001"
    def frame_grows(c): c["protocol_journal"]["frame"]["ids"].append("rec_extra")
    def frame_reordered(c): c["protocol_journal"]["frame"]["ids"].reverse()
    def log_edited(c): c["protocol_journal"]["log"]["entries"][1]["data"]["n"] = 1000
    def seed_changed(c): c["protocol_journal"]["log"]["entries"][2]["data"]["seed"] = "ab" * 16
    def results_hash(c): c["protocol_journal"]["log"]["entries"][3]["data"]["results_hash"] = "sha256:" + "0" * 64
    def second_look(c):
        from mc_blindspot import protocol
        log = c["protocol_journal"]["log"]
        protocol.append_event(log, "2026-11-13T12:00:00Z", "auditor (синтетика)", "results_viewed",
                              {"checked": 1255, "results_hash": log["entries"][-1]["data"]["results_hash"]})
    def same_actor(c):                                    # зерно выдала та же сторона, что зафиксировала список
        from mc_blindspot import protocol
        log = c["protocol_journal"]["log"]
        prev = "sha256:" + "0" * 64
        for e in log["entries"]:
            if e["event"] == "seed_received":
                e["actor"] = log["entries"][0]["actor"]
            e["prev_hash"] = prev
            e["entry_hash"] = protocol.entry_hash(e)
            prev = e["entry_hash"]
    return {"sample_record_replaced": swap_record, "frame_changed_after_commit": frame_grows,
            "frame_reordered": frame_reordered, "log_entry_edited": log_edited, "seed_changed": seed_changed,
            "results_hash_forged": results_hash, "second_look": second_look, "seed_by_frame_owner": same_actor}


@pytest.mark.parametrize("name", sorted(_mutations()))
def test_forged_journal_is_not_verified(name):
    form = jclaim()
    _mutations()[name](form)
    r = bl.check(form)
    assert r["status"] == "insufficient_evidence" and r["definite"] is False and r["journal_verified"] is False
    assert r["insufficient_reason"] and any("журнал" in s for s in r["limits"])
    assert any(p["status"] == "violated" for p in r["journal"]["preconditions"]) or r["journal"]["mismatches"]


@pytest.mark.parametrize("change", [{"sample_size": 1254}, {"alpha": 0.1}, {"family_size": 3}, {"observed_misses": 1},
                                    {"unflagged_records": 9400}])
def test_form_must_match_journal(change):
    """Объём, alpha, размер семейства и числа N0, n, k должны совпасть с зафиксированным в журнале."""
    form = {**jclaim(), **change}
    r = bl.check(form)
    assert r["status"] == "insufficient_evidence" and r["journal_verified"] is False
    assert r["journal"]["mismatches"] or any(p["status"] == "violated" for p in r["journal"]["preconditions"])


@pytest.mark.parametrize("journal", [
    {"frame": {}, "log": {}, "results": {}},
    {"frame": {"kind": "x"}, "log": {"kind": "y"}, "results": {"kind": "z"}},
    {"frame": {"kind": "blindspot_audit_frame", "format_version": "1", "frame_id": "f", "synthetic": True, "ids": [1, 2]},
     "log": {}, "results": {}},
])
def test_unparseable_journal_is_not_verified_and_not_a_crash(journal):
    r = bl.check({**claim(), "protocol_journal": journal})
    assert r["status"] == "insufficient_evidence" and r["definite"] is False
    assert r["journal"]["format_error"] and "не проверен" in r["journal"]["format_error"]


@pytest.mark.parametrize("journal", ["x", 5, [], {"frame": {}}, {"frame": {}, "log": {}, "results": {}, "extra": {}},
                                     {"frame": 1, "log": {}, "results": {}}])
def test_malformed_journal_field_is_refused(journal):
    r = bl.check({**claim(), "protocol_journal": journal})
    assert r["status"] == "refused" and "protocol_journal" in r["refusal_reason"]


def test_declared_answers_never_verify_anything():
    """Матрица: ни при каком сочетании заявленных ответов формы без журнала нет supported/refuted."""
    seen = 0
    for frame in ("yes", "no", "unknown"):
        for matches in ("yes", "no", "unknown"):
            for reused in (False, True):
                for changed in (False, True):
                    for prior, fam in ((0, 1), (1, 2), (2, 2)):
                        for k in (0, 3, 12, 40):
                            r = bl.check(claim(frame_committed_before_seed=frame, sample_matches_draw=matches,
                                               sample_reused=reused, threshold_changed_after_results=changed,
                                               prior_runs=prior, family_size=fam, observed_misses=k))
                            assert r["status"] == "insufficient_evidence" and r["definite"] is False
                            assert r["journal_verified"] is False and r["preconditions_declared_not_verified"] is True
                            assert not any(p["status"] == "verified" for p in r["preconditions"]
                                           if p["name"] in bl.PRECONDITIONS)
                            assert r["verdict"]["status"] == "insufficient_evidence"
                            assert "не проверены" in r["insufficient_reason"] and r["how_to_verify"]
                            seen += 1
    assert seen == 3 * 3 * 2 * 2 * 3 * 4


def test_declared_yes_with_big_sample_and_no_misses_is_still_not_definite():
    """Заявление, на котором раньше выдавалось supported (W2 F6-1), теперь вердикта не даёт."""
    r = bl.check(claim())
    assert r["status"] == "insufficient_evidence"
    assert "заявлены в форме, не проверены" in r["insufficient_reason"]
    assert r["what_would_suffice"] and "проверк" in r["what_would_suffice"]["description"]
    assert r["verdict"]["error_control"]["preconditions"][0]["status"] == "not_checked"


def test_declared_no_does_not_survive_a_good_journal():
    r = bl.check(jclaim(sample_matches_draw="no"))
    assert r["status"] == "insufficient_evidence" and r["journal_verified"] is False
    assert bl.check(jclaim(sample_matches_draw="unknown", frame_committed_before_seed="unknown"))["status"] == \
        "supported_within_limits"                    # «не знаю» перекрыто журналом: предпосылки проверены им


def test_journal_roles_and_limits_are_stated():
    r = bl.check(jclaim())
    assert r["status"] == "supported_within_limits" and r["journal_verified"] is True
    assert r["preconditions_declared_not_verified"] is False and r["how_to_verify"] is None
    assert {p["basis"] for p in r["preconditions"] if p["status"] == "verified"} == {"journal_recomputed"}
    text = " ".join(r["limits"])
    assert "пересчитаны модулем" in text and "T1" in text and "не устанавливаются" in text
    assert r["journal"]["check_content_hash"] and len(r["journal"]["documents_sha256"]) == 3


def test_journal_is_recomputed_not_trusted():
    """Журнал, в котором переписаны и записи, и хеши цепочки, но жребий не от зерна, не проходит."""
    form = jclaim()
    ids = form["protocol_journal"]["frame"]["ids"]
    rid = form["protocol_journal"]["results"]["records"]
    from mc_blindspot import protocol
    other = [i for i in ids if i not in {r["id"] for r in rid}][:len(rid)]
    recs = [{"id": i, "reference_positive": False} for i in other]
    form["protocol_journal"]["results"] = protocol.new_results("mvp_form_demo", recs, synthetic=True)
    log = form["protocol_journal"]["log"]
    log["entries"][3]["data"]["results_hash"] = protocol.results_hash(recs)
    prev = "sha256:" + "0" * 64
    for e in log["entries"]:
        e["prev_hash"] = prev
        e["entry_hash"] = protocol.entry_hash(e)
        prev = e["entry_hash"]
    r = bl.check(form)
    assert r["status"] == "insufficient_evidence" and r["journal_verified"] is False
    assert {p["name"]: p["status"] for p in r["journal"]["preconditions"]}["sample_matches_committed_draw"] == "violated"


def test_check_never_definite_without_verified_journal_random_forms():
    import random
    rng = random.Random(20261129)
    for _ in range(60):
        n0 = rng.randint(500, 3000)
        form = claim(unflagged_records=n0, flagged_positive=rng.randint(20, 200), sample_size=rng.randint(50, n0 // 2),
                     claimed_share=rng.choice([0.05, 0.1, 0.2, 0.3]), family_size=rng.randint(1, 3))
        form["observed_misses"] = rng.randint(0, min(form["sample_size"], 30))
        form["prior_runs"] = rng.randint(0, form["family_size"] - 1)
        r = bl.check(form)
        assert r["status"] in ("insufficient_evidence", "refused") and r.get("definite") is False


# ---------- 6. происхождение, честность формулировок, примеры, подсказки ----------

def test_provenance_and_core_objects():
    r = bl.check(claim())
    p = r["provenance"]
    assert p["core_tag"] == "freeze-core-1.0" and p["mvp_version"].startswith("mvp-")
    assert set(p["inputs"]) == set(bl.PROVENANCE_INPUTS) and all(len(i["sha256"]) == 64 for i in p["inputs"].values())
    assert p["params"]["claim"]["claimed_share"] == 0.2
    assert r["verdict"]["computed_by"]["engine"] == "blindspot" and r["verdict"]["not_a_legal_finding"] is True
    assert r["handoff"]["stream"] == "w5" and r["handoff"]["direction"] == "out"
    assert any("только заявлены в форме и не проверены" in s for s in r["limits"])
    assert r["preconditions_declared_not_verified"] is True
    assert {p["basis"] for p in r["preconditions"] if p["name"] in bl.PRECONDITIONS} == {"not_checked"}
    # то же заявление -> те же числа и тот же статус
    assert bl.check(claim())["numbers"] == r["numbers"]
    assert p["mvp_version"] == VERSION
    # журнал в происхождение попадает хешами документов, не целиком
    pj = bl.check(jclaim())["provenance"]["params"]["claim"]
    assert "protocol_journal" not in pj and set(pj["protocol_journal_sha256"]) == {"frame", "log", "results"}


def test_honest_wording():
    forbidden = ("ошибок нет", "точность", "полностью проверено", "гарантированно")
    for form in (claim(), jclaim(), jclaim(observed_misses=12), claim(sample_reused=True)):
        r = bl.check(form)
        text = json.dumps({k: r[k] for k in ("wording_ru", "limits", "assumptions")}, ensure_ascii=False).lower()
        assert not any(w in text for w in forbidden)
        assert "доказательств" in text                      # «сигнал — не доказательство нарушения»


def test_fields_have_ru_uz_hints():
    fs = bl.fields()
    assert [f["name"] for f in fs] == list(bl.FIELD_NAMES)
    for f in fs:
        assert all(f[k].strip() for k in ("label_ru", "label_uz", "hint_ru", "hint_uz"))
        assert "не вычитано носителем" in f["uz_status"]
    # подсказки не должны содержать кириллицу в узбекском тексте (официальная латиница)
    for f in fs:
        assert not any("а" <= c.lower() <= "я" for c in f["label_uz"] + f["hint_uz"]), f["name"]
    for name in bl.CHECK_REQUIRED:
        assert name in {f["name"] for f in fs}
    # ответ check принимает любые значения по умолчанию из описания
    for f in fs:
        if "default" in f:
            assert bl.check({**claim(), f["name"]: f["default"]})["status"] != "refused"


def test_examples_known_verdicts():
    ex = bl.examples()
    assert len(ex) == 3 and {e["expected_status"] for e in ex} == {"supported_within_limits", "refuted", "insufficient_evidence"}
    assert bl.example_claim(ex[0])["protocol_journal"]["log"]["kind"] == "blindspot_protocol_log"
    for e in ex:
        assert e["title_ru"] and e["title_uz"] and "не вычитано носителем" in e["uz_status"]
        r = bl.check(bl.example_claim(e))                       # с демонстрационным журналом протокола
        assert r["status"] == e["expected_status"], e["id"]
        only_form = bl.check(e["claim"])                        # без журнала: предпосылки только заявлены
        assert only_form["status"] == e["expected_status_declared_only"] == "insufficient_evidence", e["id"]
        assert not any("а" <= c.lower() <= "я" for c in e["title_uz"])
    assert bl.required_n(ex[0]["claim"])["required_n"] == 1255


# ---------- 7. замороженное ядро не тронуто ----------

def test_frozen_core_unchanged():
    out = subprocess.run([sys.executable, "scripts/seal.py", "verify", "core_freeze_1_0"], cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0 and "без изменений" in out.stdout, out.stdout + out.stderr


# ---------- T-BLIND-2: plan для реальных данных, без вердикта ----------

REAL = {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "data_kind": "real",
        "family_size": 2, "alpha": 0.05}
BOUNDARY = "ядро 1.0 даёт вердикт только на синтетических данных; для реальных — план выборки"


def exact_refute_k(N, n, m_star, level):
    """Наименьшее k: P(K >= k | M = m*) <= level; прямой перебор в дробях."""
    for k in range(0, n + 1):
        if 1 - hyper_cdf(N, m_star, n, k - 1) <= Fraction(level):
            return k if k > 0 else 0
    return None


@pytest.mark.parametrize("N0, T1, tau, alpha, fam, planned, n_given", [
    (9500, 100, 0.2, 0.05, 2, 0, None), (9500, 100, 0.2, 0.05, 2, 0, 1255), (9500, 100, 0.2, 0.05, 1, 2, 800),
    (2000, 40, 0.1, 0.05, 1, 0, None), (3000, 90, 0.3, 0.01, 3, 1, 200)])
def test_plan_numbers_match_required_n_and_exact(N0, T1, tau, alpha, fam, planned, n_given):
    form = {"claimed_share": tau, "unflagged_records": N0, "flagged_positive": T1, "alpha": alpha,
            "family_size": fam, "planned_misses": planned, "data_kind": "real"}
    if n_given:
        form["sample_size"] = n_given
    r = bl.plan(form)
    plain = {k: v for k, v in form.items() if k != "data_kind"}
    rn = bl.required_n(plain)
    assert r["status"] == "plan" and r["verdict"] is None and r["definite"] is False
    assert r["required_n"] == rn["required_n"] and r["m_star"] == rn["m_star"]
    level = Fraction(alpha) / fam
    assert r["required_n"] == exact_hyper_n(N0, r["m_star"], level, planned)
    n_used = n_given or r["required_n"]
    assert r["sample_size_used"] == n_used
    assert r["refute_at_misses"] == exact_refute_k(N0, n_used, r["m_star"], level)
    assert BOUNDARY in r["boundary_ru"] and r["selection_protocol"]
    text = " ".join(r["selection_protocol"]).lower()
    assert "до жребия" in text and "повторное использование" in text and "family_size" in text


def test_plan_protocol_text_and_flags():
    r = bl.plan(REAL)
    assert r["family_size"] == 2 and "plan" == r["status"]
    assert r["refute_at_misses"] == 8


@pytest.mark.parametrize("extra", [
    {}, {"observed_misses": 0}, {"observed_misses": 12, "sample_size": 1255}, {"sample_reused": True},
    {"sample_size": 1255, "observed_misses": 0, "prior_runs": 1, "frame_committed_before_seed": "yes",
     "sample_matches_draw": "yes", "product": "x", "region": "y", "period_start": "2026-01-01",
     "period_end": "2026-01-31", "population": "p", "stated_by": "s"},
    {"claimed_share": 0.999}, {"flagged_positive": 1}, {"unflagged_records": 10}, {"sample_size": 99999},
    {"family_size": 0}, {"alpha": 2}, {"planned_misses": 5000}])
def test_real_data_never_gets_verdict(extra):
    form = {**REAL, **extra}
    for fn in (bl.plan, bl.check):
        r = fn(form)
        assert r["status"] not in DEFINITE and r.get("definite") is not True
        assert r.get("verdict") is None and "handoff" not in r
    full = claim(**{k: v for k, v in extra.items() if k in bl.FIELD_NAMES}, data_kind="real")
    r = bl.check(full)
    assert r["status"] == "refused"
    if not {"family_size", "alpha", "planned_misses"} & set(extra):
        assert BOUNDARY in r["refusal_reason"] or "sample_size" in r["refusal_reason"]


def test_plan_refuses_synthetic_and_bad_input():
    assert bl.plan({**REAL, "data_kind": "synthetic"})["status"] == "refused"
    assert bl.plan({**REAL, "bogus": 1})["status"] == "refused"
    assert bl.plan("x")["status"] == "refused"
    assert bl.plan({k: v for k, v in REAL.items() if k != "data_kind"})["status"] == "refused"
    assert bl.plan({**REAL, "prior_runs": 2})["status"] == "refused"


def test_planned_misses_in_fields():
    f = {x["name"]: x for x in bl.fields()}["planned_misses"]
    assert f["default"] == 0 and f["hint_uz"] and "не вычитано носителем" in f["uz_status"]
