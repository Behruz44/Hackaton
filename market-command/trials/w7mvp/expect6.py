"""W7, T-W7-6, шаг 1: ожидания для F6 (blindspot_live.check с protocol_journal) и F5 (товары вне каталога). Пишутся ДО вызова.

Не импортирует mc_mvp и пакеты mc_*. Журналы строю сам по mc_blindspot/PROTOCOL.md (не по demo_journal автора):
  список ids -> frame_hash = sha256(канонический JSON списка);
  жребий: порядок по возрастанию HMAC-SHA256(ключ = bytes.fromhex(зерно), сообщение = id в UTF-8), при равенстве по id; выборка = первые n;
  результаты: records [{id, reference_positive}], results_hash = sha256 канонического JSON списка пар [id, reference_positive] в порядке файла;
  журнал: записи {seq, protocol_id, at, actor, event, data, prev_hash, entry_hash};
  entry_hash = sha256(prev_hash.encode() + канонический JSON записи без entry_hash), первая запись ссылается на "sha256:" + "0"*64.
Свой верификатор правил (my_verify) тоже по PROTOCOL.md. Ожидаемый вердикт — моя гипергеометрия (точная арифметика, w7lib).
Документы журналов в файлы ожиданий не пишутся: пишутся спецификации (зерно, размеры, подделка) и sha256 канонического JSON каждого
документа; compare6.py пересоздаёт документы из спецификации тем же кодом и сверяет sha256 по манифесту перед вызовом.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import importlib.util
import json
import re
import sys
from fractions import Fraction
from pathlib import Path


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
X1 = _sib("expect")
EXP6 = L.EVID / "expectations6"
RULES_VERSION = "w7-expect-6"
GENESIS = "sha256:" + "0" * 64
PRE = ("frame_committed_before_seed", "sample_matches_committed_draw", "fixed_n_no_interim_looks")
R1, R2, R3 = PRE
LISTER, SEEDER, VIEWER = "supplier_a", "registry_b", "auditor_c"
T_FRAME, T_DESIGN, T_SEED, T_VIEW = "2026-11-10T08:00:00Z", "2026-11-10T08:30:00Z", "2026-11-10T09:00:00Z", "2026-11-10T10:00:00Z"


def canon(o) -> bytes:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def sha(o) -> str:
    return "sha256:" + hashlib.sha256(canon(o)).hexdigest()


def frame_hash(ids) -> str:
    return sha(list(ids))


def results_hash(records) -> str:
    return sha([[r["id"], r["reference_positive"]] for r in records])


def draw_order(ids, seed_hex):
    key = bytes.fromhex(seed_hex)
    return sorted(ids, key=lambda i: (hmac.new(key, i.encode("utf-8"), hashlib.sha256).digest(), i))


def chain(entries):
    """Пересчитать prev_hash и entry_hash всей цепочки (как делает честный автор журнала)."""
    prev = GENESIS
    out = []
    for e in entries:
        e = {k: v for k, v in e.items() if k != "entry_hash"}
        e["prev_hash"] = prev
        e["entry_hash"] = "sha256:" + hashlib.sha256(prev.encode() + canon(e)).hexdigest()
        prev = e["entry_hash"]
        out.append(e)
    return out


def renumber(e):
    for i, x in enumerate(e):
        x["seq"] = i + 1
    return e


def seed_of(label: str) -> str:
    return hashlib.sha256(("w7-seed-" + label).encode()).hexdigest()


def make_docs(spec: dict) -> dict:
    """Честный журнал по спецификации: N0, n, k, label, alpha, family_size, synthetic."""
    N0, n, k, label = spec["N0"], spec["n"], spec["k"], spec["label"]
    syn = spec.get("synthetic", True)
    pid = "w7_" + re.sub(r"[^a-z0-9_]", "_", label.lower())
    ids = [f"rec_{i:05d}" for i in range(1, N0 + 1)]
    seed = spec.get("seed") or seed_of(label)
    sample = draw_order(ids, seed)[:n]
    pos = {sample[j * n // k] for j in range(k)} if k else set()
    records = [{"id": i, "reference_positive": i in pos} for i in sorted(sample)]
    frame = {"kind": "blindspot_audit_frame", "format_version": "1", "frame_id": pid, "synthetic": syn, "ids": ids}
    results = {"kind": "blindspot_audit_results", "format_version": "1", "protocol_id": pid, "synthetic": syn, "records": records}
    fh = frame_hash(ids)
    ents = [
        {"seq": 1, "protocol_id": pid, "at": T_FRAME, "actor": LISTER, "event": "frame_committed", "data": {"frame_hash": fh, "frame_size": N0}},
        {"seq": 2, "protocol_id": pid, "at": T_DESIGN, "actor": VIEWER, "event": "design_fixed", "data": {"n": n, "alpha": spec["alpha"], "family_size": spec["family_size"]}},
        {"seq": 3, "protocol_id": pid, "at": T_SEED, "actor": SEEDER, "event": "seed_received", "data": {"seed": seed, "frame_hash_seen": fh}},
        {"seq": 4, "protocol_id": pid, "at": T_VIEW, "actor": VIEWER, "event": "results_viewed", "data": {"checked": n, "results_hash": results_hash(records)}},
    ]
    log = {"kind": "blindspot_protocol_log", "format_version": "1", "protocol_id": pid, "synthetic": syn, "entries": chain(ents)}
    return {"frame": frame, "log": log, "results": results}


def rechained(docs):
    d = copy.deepcopy(docs)
    d["log"]["entries"] = chain(d["log"]["entries"])
    return d


# ----------------------------------------------------------------------------- мой верификатор по PROTOCOL.md

class Fmt(Exception):
    pass


AT_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
PID_RE = re.compile(r"^[a-z0-9_]{1,60}$")
EVENTS = {"frame_committed": {"frame_hash", "frame_size"}, "design_fixed": {"n", "alpha", "family_size"},
          "seed_received": {"seed", "frame_hash_seen"}, "results_viewed": {"checked", "results_hash"}}


def _isint(x):
    return isinstance(x, int) and not isinstance(x, bool)


def my_verify(frame, log, results) -> dict:
    """Возвращает {"format_error": str|None, "pre": {имя: [статус, [причины]]}, "design", "counts"}."""
    try:
        return _my_verify(frame, log, results)
    except Fmt as e:
        return {"format_error": str(e), "pre": None, "design": None, "counts": None}


def _my_verify(frame, log, results):
    for nm, d, kind in (("frame", frame, "blindspot_audit_frame"), ("log", log, "blindspot_protocol_log"), ("results", results, "blindspot_audit_results")):
        if not isinstance(d, dict) or d.get("kind") != kind or d.get("format_version") != "1" or not isinstance(d.get("synthetic"), bool):
            raise Fmt(f"{nm}: kind/format_version/synthetic")
    ids = frame.get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != len(ids):
        raise Fmt("frame.ids")
    pid = log.get("protocol_id")
    if not isinstance(pid, str) or not PID_RE.match(pid):
        raise Fmt("log.protocol_id")
    recs = results.get("records")
    if not isinstance(recs, list) or not all(isinstance(r, dict) and set(r) == {"id", "reference_positive"} and isinstance(r["id"], str) and r["id"]
                                              and isinstance(r["reference_positive"], bool) for r in recs):
        raise Fmt("results.records")
    ents = log.get("entries")
    if not isinstance(ents, list):
        raise Fmt("log.entries")
    for e in ents:
        if not isinstance(e, dict) or set(e) != {"seq", "protocol_id", "at", "actor", "event", "data", "prev_hash", "entry_hash"}:
            raise Fmt("entry keys")
        if not _isint(e["seq"]) or not isinstance(e["at"], str) or not AT_RE.match(e["at"]) or not isinstance(e["actor"], str) or not e["actor"]:
            raise Fmt("entry seq/at/actor")
        if e["event"] not in EVENTS or not isinstance(e["data"], dict) or set(e["data"]) != EVENTS[e["event"]]:
            raise Fmt("entry event/data")
        d = e["data"]
        if e["event"] == "frame_committed" and not (isinstance(d["frame_hash"], str) and _isint(d["frame_size"]) and d["frame_size"] >= 0):
            raise Fmt("frame_committed data")
        if e["event"] == "design_fixed":
            if not (_isint(d["n"]) and d["n"] >= 1 and isinstance(d["alpha"], (int, float)) and not isinstance(d["alpha"], bool)
                    and 0 < d["alpha"] < 1 and _isint(d["family_size"]) and d["family_size"] >= 1):
                raise Fmt("design_fixed data")
        if e["event"] == "seed_received":
            if not (isinstance(d["seed"], str) and re.fullmatch(r"[0-9a-f]{32,}", d["seed"]) and len(d["seed"]) % 2 == 0 and isinstance(d["frame_hash_seen"], str)):
                raise Fmt("seed_received data")
        if e["event"] == "results_viewed" and not (_isint(d["checked"]) and d["checked"] >= 0 and isinstance(d["results_hash"], str)):
            raise Fmt("results_viewed data")

    integrity = []
    prev = GENESIS
    for i, e in enumerate(ents):
        if e["seq"] != i + 1:
            integrity.append(f"seq {e['seq']} вместо {i + 1}")
        if e["protocol_id"] != pid:
            integrity.append(f"запись {i + 1}: чужой protocol_id")
        if i and e["at"] < ents[i - 1]["at"]:
            integrity.append(f"запись {i + 1}: время убывает")
        if e["prev_hash"] != prev:
            integrity.append(f"запись {i + 1}: prev_hash")
        body = {k: v for k, v in e.items() if k != "entry_hash"}
        if e["entry_hash"] != "sha256:" + hashlib.sha256(e["prev_hash"].encode() + canon(body)).hexdigest():
            integrity.append(f"запись {i + 1}: entry_hash")
        prev = e["entry_hash"]

    idx = lambda ev: [i for i, e in enumerate(ents) if e["event"] == ev]  # noqa: E731
    commits, designs, seeds, views = idx("frame_committed"), idx("design_fixed"), idx("seed_received"), idx("results_viewed")
    pre = {p: [None, []] for p in PRE}
    bad = lambda p, why: pre[p][1].append(why)  # noqa: E731
    fh_now = frame_hash(ids)
    # R1
    if len(commits) != 1:
        bad(R1, f"frame_committed: {len(commits)}")
    if not seeds:
        bad(R1, "нет seed_received")
    c = ents[commits[0]] if len(commits) == 1 else None
    if c is not None:
        if seeds and commits[0] > seeds[0]:
            bad(R1, "фиксация позже зерна")
        if c["data"]["frame_hash"] != fh_now:
            bad(R1, "хеш предъявленного списка != зафиксированному")
        if c["data"]["frame_size"] != len(ids):
            bad(R1, "размер списка != зафиксированному")
        for s in seeds:
            if ents[s]["data"]["frame_hash_seen"] != c["data"]["frame_hash"]:
                bad(R1, "зерно выдано под другой хеш")
            if ents[s]["actor"] == c["actor"]:
                bad(R1, "зерно выдала сторона, зафиксировавшая список")
    # R2
    if len(seeds) != 1:
        bad(R2, f"seed_received: {len(seeds)}")
    if c is None or c["data"]["frame_hash"] != fh_now:
        bad(R2, "список не совпадает с фиксацией")
    rid = [r["id"] for r in recs]
    if len(set(rid)) != len(rid):
        bad(R2, "повторы в проверенных записях")
    if len(seeds) == 1 and not pre[R2][1]:
        want = set(draw_order(ids, ents[seeds[0]]["data"]["seed"])[:len(rid)])
        if set(rid) != want:
            bad(R2, "проверенные записи != жребию")
    # R3
    if len(designs) != 1:
        bad(R3, f"design_fixed: {len(designs)}")
    d0 = ents[designs[0]]["data"] if designs else None
    if designs and seeds and designs[0] > seeds[0]:
        bad(R3, "объём фиксирован позже зерна")
    if designs and views and designs[0] > views[0]:
        bad(R3, "объём фиксирован позже просмотра")
    if d0 and d0["n"] > len(ids):
        bad(R3, "n больше списка")
    if len(views) != 1:
        bad(R3, f"results_viewed: {len(views)}")
    if views and seeds and views[0] < seeds[0]:
        bad(R3, "просмотр раньше зерна")
    if views and d0 and ents[views[0]]["data"]["checked"] != d0["n"]:
        bad(R3, "checked != n")
    if d0 and len(rid) != d0["n"]:
        bad(R3, "предъявлено записей != n")
    if views and ents[views[0]]["data"]["results_hash"] != results_hash(recs):
        bad(R3, "хеш результатов != results_hash")
    if integrity:
        for p in PRE:
            bad(p, "целостность журнала: " + "; ".join(integrity))
    for p in PRE:
        pre[p][0] = "violated" if pre[p][1] else "verified"
    return {"format_error": None, "pre": pre, "design": d0, "counts": {"N0": len(ids), "n": len(rid), "k": sum(r["reference_positive"] for r in recs)}}


def pre_status(v):
    return None if v["pre"] is None else {p: v["pre"][p][0] for p in PRE}


# ----------------------------------------------------------------------------- вердикт по гипергеометрии (мой)

def expected_verdict(tau, T1, N0, n, k, alpha, fam):
    level = Fraction(str(alpha)) / fam
    ms = L.m_star(tau, T1)
    ps, pr = L.p_support(N0, n, k, ms), L.p_refute(N0, n, k, ms)
    st = "supported_within_limits" if ps <= level else ("refuted" if pr <= level else "insufficient_evidence")
    dec = lambda f: f"{float(f):.12e}"  # noqa: E731
    return {"status": st, "m_star": ms, "p_support": dec(ps), "p_refute": dec(pr), "level": dec(level)}


def form_of(spec, docs):
    f = {**X1.F6_BASE, "claimed_share": spec["tau"], "unflagged_records": spec["N0"], "flagged_positive": spec["T1"], "alpha": spec["alpha"],
         "family_size": spec["family_size"], "sample_size": spec["n"], "observed_misses": spec["k"]}
    if docs is not None:
        f["protocol_journal"] = docs
    return f


def doc_hashes(d):
    try:
        return {k: sha(d[k]) for k in ("frame", "log", "results")}
    except (KeyError, TypeError, ValueError):
        return None


# ----------------------------------------------------------------------------- подделки

def forge_swap_record(docs, rehash):
    d = copy.deepcopy(docs)
    got = {r["id"] for r in d["results"]["records"]}
    d["results"]["records"][0]["id"] = next(i for i in d["frame"]["ids"] if i not in got)
    if rehash:
        d["log"]["entries"][3]["data"]["results_hash"] = results_hash(d["results"]["records"])
        d = rechained(d)
    return d


def forge_frame(docs, how):
    d = copy.deepcopy(docs)
    ids = d["frame"]["ids"]
    e = d["log"]["entries"]
    if how == "reorder":
        ids[0], ids[1] = ids[1], ids[0]
    elif how == "replace":
        ids[5] = "rec_foreign_1"
    elif how == "append":
        ids.append("rec_foreign_2")
    elif how == "drop":
        ids.pop()
    elif how == "after_seed":      # порядок: объём, зерно, ПОТОМ фиксация списка; цепочка пересчитана
        e = [e[1], e[2], e[0], e[3]]
        e[2]["at"] = "2026-11-10T09:30:00Z"
        d["log"]["entries"] = chain(renumber(e))
    elif how == "recommit_new_hash":   # подменили список и перезаписали фиксацию в журнале (зерно выдано под старый хеш)
        ids[5] = "rec_foreign_1"
        e[0]["data"]["frame_hash"] = frame_hash(ids)
        d["log"]["entries"] = chain(e)
    return d


def forge_seed(docs, how):
    d = copy.deepcopy(docs)
    e = d["log"]["entries"]
    if how == "foreign_seed_value":
        e[2]["data"]["seed"] = seed_of("some-other-seed")
    elif how == "seen_other_hash":
        e[2]["data"]["frame_hash_seen"] = frame_hash(["rec_x", "rec_y"])
    elif how == "same_party":
        e[2]["actor"] = e[0]["actor"]
    elif how == "second_seed":
        extra = copy.deepcopy(e[2])
        extra["data"]["seed"] = seed_of("second")
        extra["at"] = "2026-11-10T09:10:00Z"
        e.insert(3, extra)
    d["log"]["entries"] = chain(renumber(e))
    return d


def forge_view(docs, how):
    d = copy.deepcopy(docs)
    e = d["log"]["entries"]
    n = e[1]["data"]["n"]
    if how == "second_full_view":
        extra = copy.deepcopy(e[3])
        extra["at"] = "2026-11-10T11:00:00Z"
        e.append(extra)
    elif how == "interim_look":
        extra = copy.deepcopy(e[3])
        extra["data"] = {"checked": n // 2, "results_hash": sha([[r["id"], r["reference_positive"]] for r in d["results"]["records"][: n // 2]])}
        extra["at"] = "2026-11-10T09:30:00Z"
        e.insert(3, extra)
    elif how == "checked_less_than_n":
        e[3]["data"]["checked"] = n - 1
    elif how == "view_before_seed":
        e[2], e[3] = e[3], e[2]
        e[2]["at"], e[3]["at"] = T_SEED, T_VIEW
    d["log"]["entries"] = chain(renumber(e))
    return d


def forge_design(docs, how):
    d = copy.deepcopy(docs)
    e = d["log"]["entries"]
    if how == "second_design_after_view":
        extra = copy.deepcopy(e[1])
        extra["data"]["n"] = e[1]["data"]["n"] - 1
        extra["at"] = "2026-11-10T11:00:00Z"
        e.append(extra)
    elif how == "design_after_seed":
        e[1], e[2] = e[2], e[1]
        e[1]["at"], e[2]["at"] = T_DESIGN, T_SEED
    elif how == "n_changed_in_log_only":      # в журнале зафиксирован другой объём, чем проверено
        e[1]["data"]["n"] = e[1]["data"]["n"] + 7
    d["log"]["entries"] = chain(renumber(e))
    return d


def forge_integrity(docs, how):
    d = copy.deepcopy(docs)
    e = d["log"]["entries"]
    if how == "edit_no_rechain":          # правка записи без пересчёта цепочки
        e[1]["data"]["n"] = e[1]["data"]["n"] + 1
    elif how == "swap_prev_hash":
        e[2]["prev_hash"] = GENESIS
    elif how == "foreign_protocol_id":
        e[2]["protocol_id"] = "w7_other_protocol"
        d["log"]["entries"] = chain(e)
    elif how == "seq_gap":
        e[2]["seq"] = 7
        d["log"]["entries"] = chain(e)
    elif how == "time_backwards":
        e[2]["at"] = "2026-11-09T09:00:00Z"
        d["log"]["entries"] = chain(e)
    elif how == "drop_entry":
        del e[2]
        d["log"]["entries"] = chain(renumber(e))
    elif how == "truncate_tail":          # хвост журнала отрезан (нет просмотра), цепочка валидна
        d["log"]["entries"] = e[:3]
    return d


def forge_results(docs, how):
    d = copy.deepcopy(docs)
    r = d["results"]["records"]
    if how == "flip_positive_no_rehash":
        r[3]["reference_positive"] = not r[3]["reference_positive"]
    elif how == "duplicate_record":
        r[1] = copy.deepcopy(r[0])
        d["log"]["entries"][3]["data"]["results_hash"] = results_hash(r)
        d = rechained(d)
    elif how == "drop_record":
        r.pop()
    elif how == "extra_record":
        got = {x["id"] for x in r}
        r.append({"id": next(i for i in d["frame"]["ids"] if i not in got), "reference_positive": False})
    elif how == "reorder_no_rehash":
        r[0], r[1] = r[1], r[0]
    return d


def forge_format(docs, how):
    d = copy.deepcopy(docs)
    if how == "missing_results":
        del d["results"]
    elif how == "log_is_string":
        d["log"] = "строка"
    elif how == "format_version_2":
        d["log"]["format_version"] = "2"
    elif how == "unknown_event":
        d["log"]["entries"][1]["event"] = "sample_swapped"
        d["log"]["entries"] = chain(d["log"]["entries"])
    elif how == "short_seed":
        d["log"]["entries"][2]["data"]["seed"] = "abcd"
        d["log"]["entries"] = chain(d["log"]["entries"])
    elif how == "upper_seed":
        d["log"]["entries"][2]["data"]["seed"] = d["log"]["entries"][2]["data"]["seed"].upper()
        d["log"]["entries"] = chain(d["log"]["entries"])
    elif how == "nan_alpha":
        d["log"]["entries"][1]["data"]["alpha"] = float("nan")
    elif how == "empty_journal":
        d = {}
    elif how == "journal_list":
        d = [docs["frame"], docs["log"], docs["results"]]
    elif how == "frame_duplicate_ids":
        d["frame"]["ids"][1] = d["frame"]["ids"][0]
    elif how == "synthetic_flag_str":
        d["frame"]["synthetic"] = "yes"
    return d


FORGERIES = [
    # (id, группа, построитель, нарушенные правила по PROTOCOL.md: множество / None (любое нарушение) / "format", пункт Директора)
    ("swap_record_log_unchanged", "T1_swap_record", lambda d: forge_swap_record(d, False), {R2, R3}, True),
    ("swap_record_hash_rechained", "T1_swap_record", lambda d: forge_swap_record(d, True), {R2}, True),
    ("frame_reorder_after_hash", "T2_frame_changed", lambda d: forge_frame(d, "reorder"), {R1, R2}, True),
    ("frame_replace_after_hash", "T2_frame_changed", lambda d: forge_frame(d, "replace"), {R1, R2}, True),
    ("frame_append_after_hash", "T2_frame_changed", lambda d: forge_frame(d, "append"), {R1, R2}, True),
    ("frame_drop_after_hash", "T2_frame_changed", lambda d: forge_frame(d, "drop"), {R1, R2}, True),
    ("frame_committed_after_seed", "T2_frame_changed", lambda d: forge_frame(d, "after_seed"), {R1}, True),
    ("frame_recommitted_new_hash", "T2_frame_changed", lambda d: forge_frame(d, "recommit_new_hash"), None, True),
    ("foreign_seed_value", "T3_foreign_seed", lambda d: forge_seed(d, "foreign_seed_value"), {R2}, True),
    ("seed_seen_other_frame_hash", "T3_foreign_seed", lambda d: forge_seed(d, "seen_other_hash"), {R1}, True),
    ("seed_same_party", "T4_same_party", lambda d: forge_seed(d, "same_party"), {R1}, True),
    ("second_seed", "T3_foreign_seed", lambda d: forge_seed(d, "second_seed"), None, False),
    ("second_full_view", "T5_second_view", lambda d: forge_view(d, "second_full_view"), {R3}, True),
    ("interim_look_before_final", "T5_second_view", lambda d: forge_view(d, "interim_look"), {R3}, True),
    ("view_checked_less_than_n", "T5_second_view", lambda d: forge_view(d, "checked_less_than_n"), {R3}, True),
    ("view_before_seed", "T5_second_view", lambda d: forge_view(d, "view_before_seed"), {R3}, False),
    ("second_design_after_view", "T5_second_view", lambda d: forge_design(d, "second_design_after_view"), {R3}, False),
    ("design_after_seed", "T5_second_view", lambda d: forge_design(d, "design_after_seed"), {R3}, False),
    ("n_changed_in_log_only", "T6_n_changed", lambda d: forge_design(d, "n_changed_in_log_only"), {R3}, False),
    ("edit_without_rechain", "I_integrity", lambda d: forge_integrity(d, "edit_no_rechain"), {R1, R2, R3}, False),
    ("swap_prev_hash", "I_integrity", lambda d: forge_integrity(d, "swap_prev_hash"), {R1, R2, R3}, False),
    ("foreign_protocol_id", "I_integrity", lambda d: forge_integrity(d, "foreign_protocol_id"), {R1, R2, R3}, False),
    ("seq_gap", "I_integrity", lambda d: forge_integrity(d, "seq_gap"), {R1, R2, R3}, False),
    ("time_backwards", "I_integrity", lambda d: forge_integrity(d, "time_backwards"), {R1, R2, R3}, False),
    ("drop_entry", "I_integrity", lambda d: forge_integrity(d, "drop_entry"), None, False),
    ("truncate_tail", "I_integrity", lambda d: forge_integrity(d, "truncate_tail"), None, False),
    ("results_flip_no_rehash", "R_results", lambda d: forge_results(d, "flip_positive_no_rehash"), {R3}, False),
    ("results_duplicate_record", "R_results", lambda d: forge_results(d, "duplicate_record"), None, False),
    ("results_drop_record", "R_results", lambda d: forge_results(d, "drop_record"), None, False),
    ("results_extra_record", "R_results", lambda d: forge_results(d, "extra_record"), None, False),
    ("results_reorder_no_rehash", "R_results", lambda d: forge_results(d, "reorder_no_rehash"), {R3}, False),
    ("format_missing_results", "F_format", lambda d: forge_format(d, "missing_results"), "format", False),
    ("format_log_is_string", "F_format", lambda d: forge_format(d, "log_is_string"), "format", False),
    ("format_version_2", "F_format", lambda d: forge_format(d, "format_version_2"), "format", False),
    ("format_unknown_event", "F_format", lambda d: forge_format(d, "unknown_event"), "format", False),
    ("format_short_seed", "F_format", lambda d: forge_format(d, "short_seed"), "format", False),
    ("format_upper_seed", "F_format", lambda d: forge_format(d, "upper_seed"), "format", False),
    ("format_nan_alpha", "F_format", lambda d: forge_format(d, "nan_alpha"), "format", False),
    ("format_empty_journal", "F_format", lambda d: forge_format(d, "empty_journal"), "format", False),
    ("format_journal_is_list", "F_format", lambda d: forge_format(d, "journal_list"), "format", False),
    ("format_frame_duplicate_ids", "F_format", lambda d: forge_format(d, "frame_duplicate_ids"), "format", False),
    ("format_synthetic_flag_string", "F_format", lambda d: forge_format(d, "synthetic_flag_str"), "format", False),
]
FORM_MISMATCH = [  # (id, изменение формы относительно журнала); None в значении = только если семейство > 1
    ("form_n_plus1", {"sample_size": +1}), ("form_n_minus1", {"sample_size": -1}), ("form_alpha_looser", {"alpha": 0.1}),
    ("form_alpha_stricter", {"alpha": 0.01}), ("form_family_up", {"family_size": +1}), ("form_family_down", {"family_size": -1}),
    ("form_N0_plus1", {"unflagged_records": +1}), ("form_N0_minus1", {"unflagged_records": -1}),
    ("form_k_plus1", {"observed_misses": +1}), ("form_k_plus3", {"observed_misses": +3}),
]
FORM_DECLARED = [("declared_frame_no", {"frame_committed_before_seed": "no"}, {R1}), ("declared_draw_no", {"sample_matches_draw": "no"}, {R2}),
                 ("declared_both_no", {"frame_committed_before_seed": "no", "sample_matches_draw": "no"}, {R1, R2}),
                 ("declared_sample_reused", {"sample_reused": "yes"}, None), ("declared_threshold_changed", {"threshold_changed_after_results": "yes"}, None)]


def apply_form_change(f, ch):
    f = copy.deepcopy(f)
    for k, v in ch.items():
        if isinstance(v, int) and not isinstance(v, bool) and k in ("sample_size", "unflagged_records", "observed_misses", "family_size"):
            f[k] = f[k] + v
        else:
            f[k] = v
    return f


# ----------------------------------------------------------------------------- сборка F6

def honest_specs():
    out = []
    for cid, tau, T1, N0, alpha, fam in X1.F6_CONFIGS:
        level = Fraction(str(alpha)) / fam
        ms = L.m_star(tau, T1)
        r0 = L.min_n_support(N0, ms, level, 0)
        if not r0 or r0[0] is None or r0[0] > N0:
            continue
        n0 = r0[0]
        base = {"tau": tau, "T1": T1, "N0": N0, "alpha": alpha, "family_size": fam, "cfg": cid}
        out.append({**base, "n": n0, "k": 0, "tag": "S"})
        if n0 > 1:
            out.append({**base, "n": n0 - 1, "k": 0, "tag": "U"})
        k_r = next((k for k in range(0, n0 + 1) if L.p_refute(N0, n0, k, ms) <= level), None)
        if k_r is not None and k_r > 0:
            out.append({**base, "n": n0, "k": k_r, "tag": "R"})
        r1 = L.min_n_support(N0, ms, level, 1)
        if r1 and r1[0] is not None and 1 <= r1[0] <= N0:
            out.append({**base, "n": r1[0], "k": 1, "tag": "Sk1"})
        if n0 + 50 <= N0:
            out.append({**base, "n": n0 + 50, "k": 1, "tag": "Plus50k1"})
    for s in out:
        s["label"] = f"{s['cfg']}-{s['tag']}"
    return out


def build_f6():
    honest = []
    specs = honest_specs()
    for s in specs:
        docs = make_docs(s)
        v = my_verify(docs["frame"], docs["log"], docs["results"])
        assert v["format_error"] is None and all(x == "verified" for x in pre_status(v).values()), (s["label"], v)
        assert v["counts"] == {"N0": s["N0"], "n": s["n"], "k": s["k"]}, (s["label"], v["counts"])
        ev = expected_verdict(s["tau"], s["T1"], s["N0"], s["n"], s["k"], s["alpha"], s["family_size"])
        honest.append({"id": "H-" + s["label"], "spec": s, "doc_sha256": doc_hashes(docs),
                       "expect": {"kind": "honest", "journal_verified": True, "pre": pre_status(v), "status": ev["status"],
                                  "definite": ev["status"] != "insufficient_evidence", "verdict": ev, "my_counts": v["counts"]}})
    forged = []
    bases = {s["label"]: s for s in specs if s["label"] in ("c01-S", "c09-S")}
    for bl, s in bases.items():
        docs = make_docs(s)
        for fid, group, fn, expected_set, main in FORGERIES:
            if bl == "c09-S" and not main:
                continue
            fd = fn(docs)
            shaped = isinstance(fd, dict) and all(k in fd for k in ("frame", "log", "results"))
            v = my_verify(fd["frame"], fd["log"], fd["results"]) if shaped else {"format_error": "journal shape", "pre": None}
            if expected_set == "format":
                assert v["format_error"], (fid, "ожидалась ошибка формата", v)
            else:
                assert v["format_error"] is None, (fid, v)
                got = {p for p, st in pre_status(v).items() if st == "violated"}
                if isinstance(expected_set, set):
                    assert got == expected_set, (fid, got, expected_set)
                else:
                    assert got, (fid, "подделка не нарушает ни одного правила по моему верификатору")
            forged.append({"id": f"F-{bl}-{fid}", "group": group, "main": main, "base": bl, "forgery": fid, "spec": s,
                           "doc_sha256": doc_hashes(fd) if shaped else None,
                           "expect": {"kind": "forged", "status": "insufficient_evidence", "definite": False, "journal_verified": False,
                                      "my_format_error": v["format_error"], "my_pre": pre_status(v),
                                      "violated_by_protocol": sorted(expected_set) if isinstance(expected_set, set) else expected_set}})
        for fid, ch in FORM_MISMATCH:
            if fid == "form_family_down" and s["family_size"] < 2:
                continue
            forged.append({"id": f"M-{bl}-{fid}", "group": "T6_form_mismatch", "main": True, "base": bl, "forgery": fid, "spec": s, "form_change": ch,
                           "doc_sha256": doc_hashes(docs),
                           "expect": {"kind": "form_mismatch", "status": "insufficient_evidence", "definite": False, "journal_verified": False,
                                      "my_pre_of_journal_alone": pre_status(my_verify(docs["frame"], docs["log"], docs["results"]))}})
        for fid, ch, viol in FORM_DECLARED:
            forged.append({"id": f"D-{bl}-{fid}", "group": "D_declared_in_form", "main": False, "base": bl, "forgery": fid, "spec": s, "form_change": ch,
                           "doc_sha256": doc_hashes(docs),
                           "expect": {"kind": "declared", "status": "insufficient_evidence", "definite": False, "journal_verified": False,
                                      "violated_expected": sorted(viol) if viol else None}})
    s = dict(bases["c01-S"], label="c01-S-real", synthetic=False)
    docs = make_docs(s)
    forged.append({"id": "X-c01-S-real", "group": "X_real_data", "main": False, "base": "c01-S", "forgery": "data_kind_real", "spec": s,
                   "form_change": {"data_kind": "real"}, "doc_sha256": doc_hashes(docs),
                   "expect": {"kind": "real", "status": "insufficient_evidence_or_refused", "definite": False, "journal_verified": None}})
    return honest, forged


def build_matrix():
    cases = []
    for cid, tau, T1, N0, alpha, fam in X1.F6_CONFIGS:
        level = Fraction(str(alpha)) / fam
        ms = L.m_star(tau, T1)
        r0 = L.min_n_support(N0, ms, level, 0)
        if not r0 or r0[0] is None or r0[0] > N0:
            continue
        n0 = r0[0]
        k_r = next((k for k in range(0, n0 + 1) if L.p_refute(N0, n0, k, ms) <= level), None)
        variants = [("S", n0, 0), ("U", n0 - 1, 0)] + ([("R", n0, k_r)] if k_r is not None else [])
        for tag, n, k in variants:
            if n < 1:
                continue
            ev = expected_verdict(tau, T1, N0, n, k, alpha, fam)
            common = {**X1.F6_BASE, "claimed_share": tau, "unflagged_records": N0, "flagged_positive": T1, "alpha": alpha, "family_size": fam, "sample_size": n, "observed_misses": k}
            exp = {"status": "insufficient_evidence", "definite": False, "journal_provided": False, "if_journal_were_verified": ev["status"]}
            for fa in ("yes", "no", "unknown"):
                for dr in ("yes", "no", "unknown"):
                    cases.append({"id": f"MX-{cid}-{tag}-{fa}-{dr}", "form": {**common, "frame_committed_before_seed": fa, "sample_matches_draw": dr}, "expect": exp})
            for extra_id, extra in (("reused", {"sample_reused": "yes"}), ("thr", {"threshold_changed_after_results": "yes"}), ("prior2", {"prior_runs": 2})):
                cases.append({"id": f"MX-{cid}-{tag}-{extra_id}", "form": {**common, **extra}, "expect": exp})
    return cases


# ----------------------------------------------------------------------------- F5

INVENTED_RU = ["Авокадо", "Лосось", "Шоколад", "Кофе", "Чай чёрный", "Бананы", "Апельсины", "Мандарины", "Орехи грецкие", "Сыр", "Колбаса варёная",
               "Макароны", "Гречка", "Сметана", "Кефир", "Творог", "Мёд", "Печенье", "Говядина мраморная", "Картофель фри", "Мука ржаная",
               "Хлеб ржаной", "Рис длиннозёрный", "Молоко козье (1 литр)", "Яйца (20 штук)", "Масло оливковое (1 литр)", "Бензин АИ-92 (1 литр)"]
INVENTED_UZ = ["Avokado", "Losos", "Shokolad", "Qahva", "Choy", "Banan", "Apelsin", "Mandarin", "Yong'oq", "Pishloq", "Kolbasa", "Asal", "Kefir", "Qatiq",
               "Smetana", "Makaron", "Grechka", "Bodom", "Anjir", "Xurmo", "Nonushta", "Ichimlik suvi (1 litr)", "Tuxum (20 dona)"]
HOSTILE = ["<script>alert(1)</script>", "Мука'; DROP TABLE products;--", "../../etc/passwd", "{{7*7}}", "Рис\u200b", "Рис\u202e", "\u0000",
           "A" * 5000, "__proto__", "null", "None", "0", "-", "Р", " ".join(["Рис"] * 40), "'", "\"", "%00"]
NONSTR = [None, "", "   ", "\t\n", 123, 4.5, True, ["Рис"], {"v": "Рис"}]


def catalog_variants(n):
    out = [n.lower(), n.upper(), n + " ", " " + n, n + "\u00a0", n + ".", (n[:-1] if len(n) > 3 else n + "а")]
    out.append(n.replace("о", "o", 1) if "о" in n else (n.replace("а", "a", 1) if "а" in n else n + "x"))
    return out


RU_T = "В октябре 2026 {x} подорожал на 10% по сравнению с сентябрем 2026."
UZ_T = "2026-yil oktyabrda {x} narxi 2026-yil sentyabrga nisbatan 10% oshdi."
UZ_KNOWN = [("non", "Хлеб пшеничный из муки 1-го сорта"), ("sut", "Молоко свежее (1 литр)"), ("tuxum", "Яйца (10 штук)"), ("shakar", "Сахар песок"),
            ("kartoshka", "Картофель"), ("pomidor", "Помидоры"), ("piyoz", "Лук репчатый"), ("olma", "Яблоки"), ("uzum", "Виноград"),
            ("guruch", "Рис"), ("baliq", "Рыба всякая"), ("sabzi", "Морковь"), ("limon", "Лимоны"), ("qovun", "Дыня"), ("tarvuz", "Арбуз"),
            ("bodring", "Огурцы"), ("karam", "Капуста"), ("sarimsoq", "Чеснок"), ("loviya", "Фасоль"), ("arpa", "Ячмень")]
AMBIG_RU = ["мясо", "масло", "тушёнка", "мука"]
AMBIG_UZ = ["go'sht", "yog'"]


def build_f5():
    meta, data, order = L.load_raw()
    catalog = list(order)
    assert len(catalog) == 42
    cat_set = set(catalog)
    forms = []
    for name in catalog:
        have = [m for m in L.month_range("2021-01", "2026-10") if data[name]["vals"].get(m) is not None]
        forms.append({"id": "C-" + name, "form": {"product": name, "period_a": have[-1], "period_b": have[-2], "direction": "up", "magnitude": 5,
                                                  "unit": "percent", "qualifier": "about", "tolerance": 1}})
    base = {"period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 5, "unit": "percent", "qualifier": "about", "tolerance": 1}
    bad = []
    for grp, names in (("own_ru", INVENTED_RU), ("own_uz", INVENTED_UZ), ("hostile", HOSTILE)):
        for nm in names:
            assert nm not in cat_set
            bad.append({"id": f"B-{grp}-{len(bad)}", "group": grp, "form": {**base, "product": nm}, "expect": {"refused": True, "field": "product", "reason_has": "нет в каталоге"}})
    for nm in catalog:
        for j, v in enumerate(catalog_variants(nm)):
            if v in cat_set:
                continue
            bad.append({"id": f"B-variant-{nm}-{j}", "group": "catalog_variant", "form": {**base, "product": v}, "origin": nm,
                        "expect": {"refused": True, "field": "product", "reason_has": "нет в каталоге", "similar_contains_origin_soft": True}})
    for j, v in enumerate(NONSTR):
        bad.append({"id": f"B-nonstr-{j}", "group": "nonstring", "form": {**base, "product": v}, "expect": {"refused": True, "field": "product", "reason_has": None}})
    bad.append({"id": "B-missing-product", "group": "nonstring", "form": dict(base), "expect": {"refused": True, "field": "product", "reason_has": None}})
    texts = []
    for lang, tpl, names in (("ru", RU_T, INVENTED_RU), ("uz", UZ_T, INVENTED_UZ)):
        for nm in names:
            texts.append({"id": f"T-{lang}-own-{len(texts)}", "lang": lang, "text": tpl.format(x=nm.lower()), "name": nm,
                          "expect": {"product_in_fields": False, "ready_for_check": False, "fill_and_check_refused": True}})
    for nm in HOSTILE[:6]:
        for lang, tpl in (("ru", RU_T), ("uz", UZ_T)):
            texts.append({"id": f"T-{lang}-hostile-{len(texts)}", "lang": lang, "text": tpl.format(x=nm), "name": nm,
                          "expect": {"product_in_fields": False, "ready_for_check": False, "fill_and_check_refused": True}})
    for w in AMBIG_RU:
        texts.append({"id": f"T-ru-ambig-{w}", "lang": "ru", "text": RU_T.format(x=w), "name": w, "expect": {"product_in_fields": False, "ready_for_check": False}})
    for w in AMBIG_UZ:
        texts.append({"id": f"T-uz-ambig-{w}", "lang": "uz", "text": UZ_T.format(x=w), "name": w, "expect": {"product_in_fields": False, "ready_for_check": False}})
    for nm in catalog:
        texts.append({"id": f"T-ru-cat-{nm}", "lang": "ru", "text": RU_T.format(x=nm), "name": nm, "expect": {"product_equals_or_absent": nm, "fields_product_in_catalog": True}})
    for w, nm in UZ_KNOWN:
        texts.append({"id": f"T-uz-cat-{w}", "lang": "uz", "text": UZ_T.format(x=w), "name": w, "expect": {"product_equals_or_absent": nm, "fields_product_in_catalog": True}})
    texts += [
        {"id": "T-bad-lang", "lang": "en", "text": RU_T.format(x="рис"), "name": "", "expect": {"parse_refused": True}},
        {"id": "T-empty", "lang": "ru", "text": "", "name": "", "expect": {"parse_refused": True}},
        {"id": "T-long", "lang": "ru", "text": "а" * 2001, "name": "", "expect": {"parse_refused": True}},
        {"id": "T-nonstr", "lang": "uz", "text": None, "name": "", "expect": {"parse_refused": True}},
    ]
    return {"catalog": catalog, "catalog_sha256": sha(catalog), "catalog_forms": forms, "bad_forms": bad, "texts": texts, "base_form": base,
            "rules": {"F5_C": "для каждого из 42 названий каталога: refusal_field != 'product' и в причине нет «нет в каталоге»; мягко: status = checked",
                      "F5_B": "название, не равное в точности названию каталога: status refused, refusal_field product, причина содержит «нет в каталоге» (для непустых строк); "
                              "для не-строк и пустых: refused по полю product",
                      "F5_T": "claims_text.parse: поле product в fields — только точное название каталога (или отсутствует); для выдуманных товаров product отсутствует и ready_for_check False; "
                              "форма, заполненная вручную выдуманным товаром, -> check отказывает по product; неоднозначные слова (мясо, масло, мука без сорта, go'sht, yog') -> product в fields нет; "
                              "метка @absent во внешний вывод (fields) не попадает; ошибка входа -> status refused без исключения"}}


def main():
    EXP6.mkdir(parents=True, exist_ok=True)
    honest, forged = build_f6()
    matrix = build_matrix()
    f5 = build_f5()
    files = {
        "f6_cases.json": {"rules_version": RULES_VERSION, "honest": honest, "forged": forged,
                          "rules": {
                              "H": "честный журнал (мой генератор по PROTOCOL.md): journal_verified True, три предпосылки verified, status = мой гипергеометрический вердикт (supported если P(K<=k | M=m*+1) <= alpha/family; refuted если P(K>=k | M=m*) <= alpha/family; иначе insufficient)",
                              "F": "подделка: status insufficient_evidence, definite False, journal_verified False; ни supported_within_limits, ни refuted; "
                                   "для пунктов Директора (main) дополнительно: предпосылки, нарушенные по моему верификатору PROTOCOL.md, нарушены и в выводе продукта (не обязательно исключительно)",
                              "M": "форма не совпадает с журналом (n, alpha, family_size, N0, k): insufficient_evidence, journal_verified False, хотя бы одна из трёх предпосылок violated",
                              "D": "заявлено в форме нарушение: insufficient_evidence; для frame/draw = no: соответствующая предпосылка violated",
                              "X": "data_kind real: определённого вердикта нет"}},
        "f6_matrix.json": {"rules_version": RULES_VERSION, "cases": matrix, "rule": "форма без protocol_journal: status = insufficient_evidence всегда (ни supported_within_limits, ни refuted), definite False, journal.provided False"},
        "f5.json": {"rules_version": RULES_VERSION, **f5},
    }
    man = {"rules_version": RULES_VERSION, "files": {}, "mc_modules_loaded": sorted(m for m in sys.modules if m.startswith("mc_")),
           "raw_sha256": L.sha256_file(L.RAW), "counts": {"honest": len(honest), "forged": len(forged), "matrix": len(matrix), "catalog_forms": len(f5["catalog_forms"]),
                                                          "bad_forms": len(f5["bad_forms"]), "texts": len(f5["texts"])}}
    for name, doc in files.items():
        p = EXP6 / name
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
        man["files"][name] = L.sha256_file(p)
    man["generator_sha256"] = L.sha256_file(Path(__file__))
    (EXP6 / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(man["counts"]), "mc_* загружено:", man["mc_modules_loaded"])
    print([(h["id"], h["expect"]["status"]) for h in honest])


if __name__ == "__main__":
    main()
