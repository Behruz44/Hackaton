"""W7, T-W7-4, шаг 2: настоящие вызовы функций -> case_file.build -> мой разбор HTML и сверка с ожиданиями expect4.py.

Проверяемый код импортируется только здесь, в момент вызова. sha256 ожиданий сверяются по манифесту перед прогоном.
Разбор HTML — свой (html.parser, собственное дерево); case_file используется только как вызываемая функция.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from fractions import Fraction
from html.parser import HTMLParser
from pathlib import Path


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
L = _sib("w7lib")
X = _sib("expect4")
X3 = _sib("expect3")
RESULTS4 = L.EVID / "results4.json"


def pub(mod, fn):
    return getattr(importlib.import_module(f"mc_mvp.{mod}"), fn)


def load(name):
    return json.loads((X.EXP4 / name).read_text(encoding="utf-8"))


def verify_manifest():
    man = load("manifest.json")
    bad = [f for f, h in man["files"].items() if L.sha256_file(X.EXP4 / f) != h]
    if bad or man["raw_sha256"] != L.sha256_file(L.RAW):
        raise SystemExit(f"ожидания или сырой файл изменились: {bad}")


# ---------------------------------------------------------------- свой разбор HTML
class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.kids = tag, dict(attrs), parent, []

    def text(self):
        return "".join(k if isinstance(k, str) else k.text() for k in self.kids)

    def walk(self):
        yield self
        for k in self.kids:
            if isinstance(k, Node):
                yield from k.walk()

    def find(self, tag, cls=None):
        return [n for n in self.walk() if n.tag == tag and (cls is None or cls in (n.attrs.get("class") or "").split())]


class Tree(HTMLParser):
    VOID = {"meta", "br", "hr", "img", "link", "input", "base"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", [], None)
        self.cur = self.root
        self.errors = []

    def handle_starttag(self, tag, attrs):
        n = Node(tag, [(k, v if v is not None else "") for k, v in attrs], self.cur)
        self.cur.kids.append(n)
        if tag not in self.VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.kids.append(Node(tag, [(k, v if v is not None else "") for k, v in attrs], self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is None:
            self.errors.append(f"лишний закрывающий тег {tag}")
            return
        self.cur = n.parent

    def handle_data(self, data):
        self.cur.kids.append(data)


def parse_html(text):
    t = Tree()
    t.feed(text)
    t.close()
    return t.root, t.errors


def rows_of(table):
    out = []
    for tr in table.find("tr"):
        out.append([c.text() for c in tr.kids if isinstance(c, Node) and c.tag in ("td", "th")])
    return out


def cells_of(table):
    out = []
    for tr in table.find("tr"):
        out.append([c for c in tr.kids if isinstance(c, Node) and c.tag in ("td", "th")])
    return out


# ---------------------------------------------------------------- мои хеши и форматы
def canon_hash(x):
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def jr(x):
    return json.loads(json.dumps(x, ensure_ascii=False))


def get_path(obj, path):
    cur = obj
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return None, False
        cur = cur[p]
    return cur, True


def shown(v):
    if isinstance(v, bool):
        return "да" if v else "нет"
    if isinstance(v, float):
        return format(v, ".10g")
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    return str(v)


def my_step_hash(result):
    if isinstance(result.get("content_hash"), str):
        return result["content_hash"]
    v = result.get("verdict")
    if isinstance(v, dict) and isinstance(v.get("content_hash"), str):
        return v["content_hash"]
    return canon_hash(result)


def block(name):
    return {"function": name, "checks": [], "mismatches": []}


def add(b, name, ok, n, detail=None):
    b["checks"].append({"check": name, "pass": bool(ok), "n": n, **({"detail": detail} if detail is not None else {})})


def mism(b, check, example):
    b["mismatches"].append({"check": check, **example})


# ---------------------------------------------------------------- сессии
def make_sessions(exp):
    cat = pub("catalog", "pairs")()
    ids = {p["id"]: (p["input_id"], p["output_id"]) for p in cat}
    f3, f4 = pub("screening_live", "run"), pub("investigate", "run")
    parse, check = pub("claims_text", "parse"), pub("claims_live", "check")
    plan, bcheck = pub("blindspot_live", "plan"), pub("blindspot_live", "check")
    note = pub("econ", "note")
    H = exp["hostile"]
    out = {}
    for s in exp["sessions"]:
        steps, last_parse = [], None
        for c in s["calls"]:
            fn, a = c["fn"], c["args"]
            if fn == "screening_live.run":
                if a.get("raw"):
                    req = {"input_id": a["raw"][0], "output_id": a["raw"][1], "start": a["raw"][2], "end": a["raw"][3]}
                else:
                    i_id, o_id = ids[a["pair"]]
                    req = {"input_id": i_id, "output_id": o_id, "start": a["start"], "end": a["end"]}
                steps.append({"fn": fn, "request": req, "result": f3(**req)})
            elif fn == "investigate.run":
                pid = H[a["pair_id_hostile"]] if "pair_id_hostile" in a else a["pair_id"]
                req = {"pair_id": pid, "start": a["start"], "end": a["end"], "available": a["available"]}
                if "values" in a:
                    req["values"] = a["values"]
                res = f4(pid, a["start"], a["end"], a["available"], **({"values": a["values"]} if "values" in a else {}))
                steps.append({"fn": fn, "request": req, "result": res})
            elif fn == "claims_text.parse":
                text = (H[a["text_hostile"]] + " подорожал более чем на 10% в октябре 2026 года к сентябрю 2026 года.") if "text_hostile" in a else a["text"]
                last_parse = parse(text, a["lang"])
                steps.append({"fn": fn, "request": {"text": text, "lang": a["lang"]}, "result": last_parse})
            elif fn == "claims_live.check":
                fields = (last_parse or {}).get("fields") or {}
                steps.append({"fn": fn, "request": fields, "result": check(fields)})
            elif fn == "blindspot_live.plan":
                steps.append({"fn": fn, "request": a, "result": plan(a)})
            elif fn == "blindspot_live.check":
                steps.append({"fn": fn, "request": a, "result": bcheck(a)})
            elif fn == "econ.note":
                pid = H[a["pair_id_hostile"]] if "pair_id_hostile" in a else a["pair_id"]
                steps.append({"fn": fn, "request": {"pair_id": pid, "lang": a["lang"]}, "result": note(pid, a["lang"])})
            elif fn == "handmade":
                lims = [H[i] for i in a["limits_hostile"]]
                result = {"status": H[a["result_status_hostile"]], "limits": lims, "notice": H[1], "pair_id": H[3], "lang": H[5]}
                if a["fn"] == "investigate.run":
                    result["summary"] = {"changes": {H[0]: {"value": 1.5, "proxy": True}, "msr_retail_price": {"value": -0.25, "proxy": False}},
                                         "stop_condition": H[2], "alive_hypotheses": 3, "data_basis": H[6]}
                    result["window"] = {"start": H[0], "end": H[10]}
                    result["verdict"] = {"status": H[5], "limits": [H[9]]}
                    result["provenance"] = {"mvp_version": H[0], "core_tag": H[1], "inputs": {H[2]: {"path": H[3], "sha256": H[4]}}, "params": {H[7]: H[8]}}
                steps.append({"fn": a["fn"], "request": {H[a["request_hostile_key"]]: H[0], "x": [H[13], H[11], H[12], 1, 2.5]}, "result": result})
        out[s["id"]] = steps
    return out


# ---------------------------------------------------------------- проверки одной сессии
ALLOWED_TAGS = {"html", "head", "meta", "title", "style", "body", "header", "h1", "p", "main", "div", "h2", "table", "tr", "th", "td", "a", "span",
                "section", "h3", "code", "pre", "b", "ul", "li"}
ALLOWED_ATTRS = {"class", "id", "href", "lang", "charset", "name", "content"}


def check_session(b, sid, session, html, bundle, cnt):
    def tick(key, ok, n=1):
        cnt.setdefault(key, [0, 0])
        cnt[key][0] += n
        cnt[key][1] += n if ok else 0

    def bad(key, ex):
        mism(b, key, {"session": sid, **ex})

    ok_all = bundle["status"] == "ok" and bundle.get("step_count") == len(session)
    tick("R1_status", ok_all)
    if not ok_all:
        bad("R1_status", {"status": bundle["status"], "reason": bundle.get("refusal_reason")})
        return
    root, errs = parse_html(html)
    tick("html_wellformed", not errs)
    if errs:
        bad("html_wellformed", {"errors": errs[:3]})
    # R2 bundle hashes
    body = {k: v for k, v in bundle.items() if k != "bundle_sha256"}
    tick("R2_bundle_sha", canon_hash(body) == bundle["bundle_sha256"])
    if canon_hash(body) != bundle["bundle_sha256"]:
        bad("R2_bundle_sha", {"mine": canon_hash(body), "bundle": bundle["bundle_sha256"]})
    sess_sha = canon_hash([{"fn": s["fn"], "request": jr(s["request"]), "result_sha256": canon_hash(jr(s["result"]))} for s in session])
    tick("R2_session_sha", sess_sha == bundle["session_sha256"])
    if sess_sha != bundle["session_sha256"]:
        bad("R2_session_sha", {"mine": sess_sha, "bundle": bundle["session_sha256"]})
    # шапка и подвал
    texts = [n.text() for n in root.walk() if n.tag in ("p",)]
    tops = [t for t in texts if t.startswith("bundle sha256: ")]
    foot = [t for t in texts if t.startswith("Числа на экране")]
    ok_hdr = len(tops) == 1 and tops[0].split(": ", 1)[1] == bundle["bundle_sha256"] and len(foot) == 1 and bundle["bundle_sha256"] in foot[0]
    tick("R4_header_footer_sha", ok_hdr)
    if not ok_hdr:
        bad("R4_header_footer_sha", {"header": tops, "footer": foot[:1]})
    notices = [n.text() for n in root.find("div", "notice")]
    ok_n = len(notices) == 2 and all(t == X_NOTICE for t in notices)
    tick("R12_notice", ok_n)
    if not ok_n:
        bad("R12_notice", {"notices": notices})
    # таблица шагов
    tables = root.find("table")
    steps_tbl = next((t for t in tables if rows_of(t) and rows_of(t)[0][:2] == ["№", "Функция"]), None)
    sections = root.find("section", "step")
    tick("R4_sections", steps_tbl is not None and len(sections) == len(session))
    if steps_tbl is None or len(sections) != len(session):
        bad("R4_sections", {"sections": len(sections), "expected": len(session)})
        return
    rows = rows_of(steps_tbl)[1:]
    for i, (st, s) in enumerate(zip(bundle["steps"], session)):
        res, req = jr(s["result"]), jr(s["request"])
        tag = {"session": sid, "step": i + 1, "fn": s["fn"]}
        # R1 структура
        ok = st["index"] == i + 1 and st["fn"] == s["fn"] and st["request"] == req and st["result"] == res and \
            st["status"] == (res.get("status") if isinstance(res.get("status"), str) else None) and st["result_sha256"] == canon_hash(res)
        tick("R1_step_fields", ok)
        if not ok:
            bad("R1_step_fields", {**tag, "result_equal": st["result"] == res, "request_equal": st["request"] == req,
                                   "sha_equal": st["result_sha256"] == canon_hash(res)})
        # R6 хеш шага
        h = my_step_hash(res)
        has_fn_hash = isinstance(res.get("content_hash"), str) or isinstance(((res.get("verdict") or {}) if isinstance(res.get("verdict"), dict) else {}).get("content_hash"), str)
        tick("R6_step_hash", st["hash"] == h)
        if st["hash"] != h:
            bad("R6_step_hash", {**tag, "mine": h, "bundle": st["hash"], "kind": st["hash_kind"]})
        cnt.setdefault("steps_with_function_hash", [0, 0])
        cnt["steps_with_function_hash"][0] += 1
        cnt["steps_with_function_hash"][1] += has_fn_hash
        # R3 ключевые числа
        kn = st["key_numbers"]
        okk = True
        for k in kn:
            val, found = get_path(res, k["path"][len("result."):]) if k["path"].startswith("result.") and "(" not in k["path"] else (k["value"], True)
            if k["path"].startswith("result.fields.") or k["path"] == "result.unparsed":
                val, found = get_path(res, k["path"][len("result."):])
            if found and val != k["value"]:
                okk = False
                bad("R3_key_value", {**tag, "label": k["label"], "path": k["path"], "bundle": k["value"], "result": val})
            if not found and "(число)" not in k["path"]:
                okk = False
                bad("R3_key_value", {**tag, "label": k["label"], "path": k["path"], "why": "пути нет в результате"})
        tick("R3_key_values", okk, len(kn))
        have = {k["path"] for k in kn}
        miss = []
        for path in exp_ref["key_must"].get(s["fn"], []):
            v, f = get_path(res, path)
            if f and v is not None and "result." + path not in have:
                miss.append(path)
        if s["fn"] == "investigate.run":
            ch, f = get_path(res, "summary.changes")
            for cid, c in (ch.items() if f and isinstance(ch, dict) else []):
                if isinstance(c, dict) and "value" in c and f"result.summary.changes.{cid}.value" not in have:
                    miss.append(f"summary.changes.{cid}.value")
        if s["fn"] == "claims_text.parse" and isinstance(res.get("fields"), dict):
            for fld in res["fields"]:
                if f"result.fields.{fld}" not in have:
                    miss.append(f"fields.{fld}")
        tick("R3_must_present", not miss)
        if miss:
            bad("R3_must_present", {**tag, "missing": miss})
        # --- HTML: строка таблицы шагов
        row = rows[i] if i < len(rows) else None
        okr = row is not None and row[0] == str(i + 1) and row[3] == st["hash"] and row[2] == (st["status"] if st["status"] is not None else "нет статуса") and row[1] == st["title"]
        tick("R4_steps_row", okr)
        if not okr:
            bad("R4_steps_row", {**tag, "row": row, "expected": [str(i + 1), st["title"], st["status"], st["hash"]]})
        sec = sections[i]
        pres = sec.find("pre")
        if pres:
            ptxt = pres[0].text()
            try:
                okq = json.loads(ptxt) == req
            except ValueError:
                full = json.dumps(req, ensure_ascii=False, sort_keys=True, indent=1)
                okq = full.startswith(ptxt) and len(full) > len(ptxt)
            tick("R4_request_pre", okq)
            if not okq:
                bad("R4_request_pre", {**tag, "pre": ptxt[:200]})
        else:
            tick("R4_request_pre", False)
            bad("R4_request_pre", {**tag, "why": "нет блока запроса"})
        tbls = sec.find("table")
        ktbl = next((t for t in tbls if rows_of(t) and rows_of(t)[0][:1] == ["что"]), None)
        if kn:
            okt = ktbl is not None
            if okt:
                krows = rows_of(ktbl)[1:]
                okt = len(krows) == len(kn)
                for kr, k in zip(krows, kn):
                    v = k["value"]
                    good = kr[0] == k["label"] and kr[1] == shown(v) and kr[2] == k["path"]
                    if isinstance(v, float) and math.isfinite(v):
                        try:
                            good = good and abs(float(kr[1]) - v) <= 5e-10 * abs(v) + 1e-300
                        except ValueError:
                            good = False
                    if not good:
                        okt = False
                        bad("R5_shown_number", {**tag, "row": kr, "expected": [k["label"], shown(v), k["path"]]})
            tick("R5_key_table", okt, len(kn))
            if not okt and ktbl is None:
                bad("R5_key_table", {**tag, "why": "нет таблицы ключевых чисел"})
        else:
            tick("R5_key_table", ktbl is None)
        # хеш в code после «Хеш»
        hp = [p for p in sec.find("p") if p.text().startswith("Хеш (")]
        hc = hp[0].find("code")[0].text() if hp and hp[0].find("code") else None
        tick("R6_html_hash", hc == h)
        if hc != h:
            bad("R6_html_hash", {**tag, "html": hc, "mine": h})
        # R7 происхождение
        prov = res.get("provenance")
        if isinstance(prov, dict) and isinstance(prov.get("inputs"), dict):
            itbl = next((t for t in tbls if rows_of(t) and rows_of(t)[0][:1] == ["вход"]), None)
            okp = itbl is not None
            if okp:
                got = {r[0]: (r[1], r[2]) for r in rows_of(itbl)[1:]}
                for name, v in prov["inputs"].items():
                    p_, s_ = (v.get("path"), v.get("sha256")) if isinstance(v, dict) else (None, v)
                    if got.get(name) != (p_ if p_ is not None else "", s_ if s_ is not None else ""):
                        okp = False
                        bad("R7_provenance_html", {**tag, "input": name, "html": got.get(name), "result": [p_, s_]})
                    # sha256 файла на диске
                    if isinstance(p_, str) and (L.REPO / p_).is_file() and not p_.startswith("/"):
                        cnt.setdefault("R7_disk_sha", [0, 0])
                        cnt["R7_disk_sha"][0] += 1
                        ok_d = L.sha256_file(L.REPO / p_) == s_
                        cnt["R7_disk_sha"][1] += ok_d
                        if not ok_d:
                            bad("R7_disk_sha", {**tag, "path": p_, "listed": s_, "disk": L.sha256_file(L.REPO / p_)})
            else:
                bad("R7_provenance_html", {**tag, "why": "нет таблицы входов"})
            tick("R7_provenance_html", okp, len(prov["inputs"]))
            ver = [r for t in tbls for r in rows_of(t)[1:] if r[:1] == ["версия mc_mvp"]]
            tick("R7_versions", bool(ver) and ver[0][1] == str(prov.get("mvp_version")))
        # ограничения
        lim = []
        for src in (res.get("limits"), (res.get("verdict") or {}).get("limits") if isinstance(res.get("verdict"), dict) else None,
                    res.get("confidence_notes") if s["fn"] == "claims_text.parse" else None):
            if isinstance(src, list):
                lim += [x for x in src if isinstance(x, str)]
        for kk in ("notice", "disclaimer", "refute_note_ru", "boundary_ru"):
            if isinstance(res.get(kk), str):
                lim.append(res[kk])
        lis = [li.text() for ul in sec.find("ul") for li in ul.find("li")]
        okl = all(x in lis for x in lim) and all(x in st["limits"] for x in lim)
        tick("R12_limits_kept", okl)
        if not okl:
            bad("R12_limits_kept", {**tag, "missing": [x for x in lim if x not in lis][:3]})


X_NOTICE = "Не правовая квалификация; сигнал — не доказательство нарушения."
exp_ref = None


def structure_checks(b, sid, html, session_text, cnt):
    root, _ = parse_html(html)
    bad_tags = sorted({n.tag for n in root.walk() if n.tag not in ALLOWED_TAGS and n.tag != "#root"})
    bad_attrs = sorted({(n.tag, k) for n in root.walk() for k in n.attrs if k not in ALLOWED_ATTRS or k.startswith("on")})
    ext = []
    for n in root.walk():
        for k in ("href", "src", "action", "data", "srcset", "xlink:href"):
            v = n.attrs.get(k)
            if v is not None and not v.startswith("#"):
                ext.append((n.tag, k, v[:60]))
    css = " ".join(n.text() for n in root.find("style"))
    css_bad = bool(re.search(r"url\(|@import|https?:|//", css))
    for key, ok, detail in (("R8_tags", not bad_tags, bad_tags), ("R8_attrs", not bad_attrs, bad_attrs), ("R8_no_external_refs", not ext and not css_bad, ext)):
        cnt.setdefault(key, [0, 0])
        cnt[key][0] += 1
        cnt[key][1] += ok
        if not ok:
            mism(b, key, {"session": sid, "detail": str(detail)[:300]})
    # запрещённые слова: только из текста сессии или предупреждения
    low = " ".join(n.text() for n in root.walk() if n.tag in ("p", "td", "li", "pre", "h3", "th", "code", "h1", "h2", "div", "span")).replace(X_NOTICE, "").lower()
    base = session_text.lower()
    words = ["сговор", "картел", "нарушени", "монопольно высок", "виновн", "незаконн", "противоправн"]
    stray = [w for w in words if w in low and w not in base and w not in X_NOTICE.lower() and w not in "не оцениваются"]
    # собственные тексты модуля (scope_note, disclaimer) могут содержать слова только в отрицании: разберём их отдельно
    cnt.setdefault("R12_no_added_accusation", [0, 0])
    cnt["R12_no_added_accusation"][0] += 1
    cnt["R12_no_added_accusation"][1] += not stray
    if stray:
        mism(b, "R12_no_added_accusation", {"session": sid, "words": stray})


def hostile_checks(b, exp, html, bundle, cnt):
    root, _ = parse_html(html)
    alltext = root.text()
    miss = []
    for s in exp["hostile"]:
        if s not in alltext and json.dumps(s, ensure_ascii=False)[1:-1] not in alltext:   # управляющие символы JSON записывает как \\uXXXX
            miss.append(s)
    cnt.setdefault("R9_hostile_text_present", [0, 0])
    cnt["R9_hostile_text_present"][0] += len(exp["hostile"])
    cnt["R9_hostile_text_present"][1] += len(exp["hostile"]) - len(miss)
    if miss:
        mism(b, "R9_hostile_text_present", {"missing": [m.encode("unicode_escape").decode() for m in miss]})
    cnt.setdefault("R9_no_raw_script", [0, 0])
    cnt["R9_no_raw_script"][0] += 1
    low = html.lower()
    ok = "<script" not in low and "<img" not in low and "<svg" not in low and "<iframe" not in low
    cnt["R9_no_raw_script"][1] += ok
    if not ok:
        mism(b, "R9_no_raw_script", {"why": "в HTML есть сырой тег"})


def run_all(b, exp):
    global exp_ref
    exp_ref = exp
    build = pub("case_file", "build")
    sessions = make_sessions(exp)
    cnt, recorded = {}, {"sessions": {}}
    built = {}
    for sid, session in sessions.items():
        html, bundle = build(session)
        built[sid] = (html, bundle)
        recorded["sessions"][sid] = {"steps": len(session), "functions": [s["fn"] for s in session], "html_bytes": len(html.encode()),
                                     "bundle_sha256": bundle.get("bundle_sha256"), "status": bundle["status"],
                                     "result_statuses": [s["result"].get("status") for s in session]}
        for st in bundle.get("steps", []):
            hk = recorded.setdefault("hash_kinds", {}).setdefault(st["fn"], {})
            hk[st["hash_kind"]] = hk.get(st["hash_kind"], 0) + 1
        check_session(b, sid, session, html, bundle, cnt)
        structure_checks(b, sid, html, json.dumps(session, ensure_ascii=False, default=str), cnt)
        if sid == "D_hostile":
            hostile_checks(b, exp, html, bundle, cnt)
    # R13 сквозное: F4 против сырого файла
    _, data, _ = L.load_raw()
    pairs = {p["id"]: p for p in X3.pairs_all()}
    c13 = [0, 0]
    for sid in ("A_demo", "B_other"):
        session = sessions[sid]
        html, bundle = built[sid]
        root, _ = parse_html(html)
        sections = root.find("section", "step")
        for i, s in enumerate(session):
            if s["fn"] != "investigate.run" or s["result"].get("status") != "ok":
                continue
            r = s["request"]
            e = X3.expected_window(data, pairs[r["pair_id"]], r["start"], r["end"])
            ktbl = next(t for t in sections[i].find("table") if rows_of(t)[0][:1] == ["что"])
            kr = {x[0]: x for x in rows_of(ktbl)[1:]}
            for kind, mid in (("price", "msr_retail_price"), ("input", "msr_upstream_cost")):
                lab = next((k for k in kr if k.startswith(f"изменение {mid}")), None)
                if "values" in r and kind == "input":
                    c13[0] += 1
                    c13[1] += lab is not None and kr[lab][1] == format(float(Fraction(str(r["values"]["cost"][1])) / Fraction(str(r["values"]["cost"][0])) * 100 - 100), ".10g")
                    continue
                want = format(float(e[kind]["pct"]), ".10g")
                c13[0] += 1
                ok = lab is not None and kr[lab][1] == want and bundle["steps"][i]["result"]["summary"]["changes"][mid]["value"] == float(e[kind]["pct"])
                c13[1] += ok
                if not ok:
                    mism(b, "R13_end_to_end_raw", {"session": sid, "step": i + 1, "measurement": mid, "html": lab and kr[lab][1], "raw_recomputed": want})
    cnt["R13_end_to_end_raw"] = c13

    # R10 детерминизм
    det = {"same_process": True, "jsonified": True, "key_order": True, "subprocess": True, "sensitivity": True, "order": True}
    nd = 0
    for sid, session in sessions.items():
        html, bundle = built[sid]
        h2, b2 = build(session)
        nd += 1
        if not (h2 == html and json.dumps(b2, sort_keys=True) == json.dumps(bundle, sort_keys=True)):
            det["same_process"] = False
            mism(b, "R10_same_process", {"session": sid})
        sj = json.loads(json.dumps(session, ensure_ascii=False))
        h3, b3 = build(sj)
        if b3["bundle_sha256"] != bundle["bundle_sha256"] or h3 != html:
            det["jsonified"] = False
            mism(b, "R10_json_copy", {"session": sid, "a": bundle["bundle_sha256"], "b": b3["bundle_sha256"], "html_equal": h3 == html})

        def rev(x):
            if isinstance(x, dict):
                return {k: rev(x[k]) for k in reversed(list(x))}
            if isinstance(x, list):
                return [rev(v) for v in x]
            return x
        h4, b4 = build(rev(sj))
        if b4["bundle_sha256"] != bundle["bundle_sha256"] or h4 != html:
            det["key_order"] = False
            mism(b, "R10_key_order", {"session": sid, "a": bundle["bundle_sha256"], "b": b4["bundle_sha256"], "html_equal": h4 == html})
        # отдельный процесс с другим PYTHONHASHSEED
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(sj, f, ensure_ascii=False)
        code = ("import json,sys; sys.path.insert(0, %r); from mc_mvp import case_file; "
                "h,b = case_file.build(json.load(open(sys.argv[1], encoding='utf-8'))); print(b['bundle_sha256'])" % str(Path(sys.modules['mc_mvp'].__file__).parents[1]))
        outs = set()
        for seed in ("0", "12345"):
            r = subprocess.run([sys.executable, "-I", "-c", code, f.name], capture_output=True, text=True, env=dict(os.environ, PYTHONHASHSEED=seed))
            outs.add(r.stdout.strip())
        os.unlink(f.name)
        if outs != {bundle["bundle_sha256"]}:
            det["subprocess"] = False
            mism(b, "R10_subprocess", {"session": sid, "bundle": bundle["bundle_sha256"], "other": sorted(outs)})
        # чувствительность: последний знак первого числа float
        if sid == "A_demo":
            mod = copy.deepcopy(sj)
            done = False

            def bump(x):
                nonlocal done
                if done:
                    return x
                if isinstance(x, dict):
                    for k in list(x):
                        x[k] = bump(x[k])
                    return x
                if isinstance(x, list):
                    return [bump(v) for v in x]
                if isinstance(x, float) and x != 0:
                    done = True
                    return math.nextafter(x, math.inf)
                return x
            mod[1]["result"] = bump(mod[1]["result"])
            _, b5 = build(mod)
            if b5["bundle_sha256"] == bundle["bundle_sha256"]:
                det["sensitivity"] = False
                mism(b, "R10_sensitivity", {"why": "изменение числа на последний знак не меняет bundle_sha256"})
            _, b6 = build(list(reversed(sj)))
            if b6["session_sha256"] == bundle["session_sha256"]:
                det["order"] = False
                mism(b, "R10_order", {"why": "перестановка шагов не меняет session_sha256"})
    for k, ok in det.items():
        add(b, {"same_process": "R10: повторная сборка той же сессии: html и bundle побайтно те же", "jsonified": "R10: сессия после JSON-копии: тот же bundle_sha256 и html",
                "key_order": "R10: обратный порядок ключей: тот же bundle_sha256 и html", "subprocess": "R10: отдельный процесс, два значения PYTHONHASHSEED: тот же bundle_sha256",
                "sensitivity": "R10: число на последний знак float другое -> другой bundle_sha256", "order": "R10: перестановка шагов -> другой session_sha256"}[k], ok, nd if k != "sensitivity" and k != "order" else 1)

    NAMES = {
        "R1_status": "R1: сессия собрана (status ok, step_count = числу шагов)", "html_wellformed": "HTML разбирается без лишних закрывающих тегов",
        "R1_step_fields": "R1: шаг: fn, request, result (глубокое равенство), статус, result_sha256 = мой sha256 результата",
        "R2_bundle_sha": "R2: bundle_sha256 = мой sha256 bundle без этого поля", "R2_session_sha": "R2: session_sha256 = мой sha256 списка {fn, request, result_sha256}",
        "R3_key_values": "R3: каждое ключевое число в bundle = полю результата по своему пути", "R3_must_present": "R3: обязательные поля результата есть среди ключевых чисел (включая все изменения F4 и поля разбора F5)",
        "R4_header_footer_sha": "R4: bundle_sha256 в шапке и подвале HTML = bundle", "R4_sections": "R4: число разделов шагов и таблица шагов", "R4_steps_row": "R4: строка таблицы шагов: номер, название, статус, хеш",
        "R4_request_pre": "R4: запрос в HTML (JSON в pre) = запрос шага", "R5_key_table": "R5: таблица ключевых чисел в HTML: подпись, значение (10 значащих цифр), путь; отличие от полного значения не более 5e-10",
        "R6_step_hash": "R6: хеш шага в bundle = content_hash/verdict.content_hash результата, иначе мой sha256", "R6_html_hash": "R6: хеш шага в HTML = тот же",
        "R7_provenance_html": "R7: пути и sha256 входов в HTML = provenance результата", "R7_versions": "R7: версия mc_mvp в HTML = provenance результата",
        "R7_disk_sha": "R7: sha256 входов-файлов в provenance = sha256 файлов на диске (мой подсчёт)", "R8_tags": "R8: в HTML только допустимые теги (нет script, img, iframe, svg, link, form)",
        "R8_attrs": "R8: только допустимые атрибуты (нет on*, src)", "R8_no_external_refs": "R8: нет внешних ссылок и url()/@import", "R9_hostile_text_present": "R9: все враждебные строки есть в тексте дела как текст",
        "R9_no_raw_script": "R9: в HTML нет сырых тегов script, img, svg, iframe", "R12_notice": "R12: предупреждение сверху и снизу",
        "R12_limits_kept": "R12: ограничения результатов шагов сохранены в деле", "R12_no_added_accusation": "R12: слов о нарушении или сговоре нет, кроме текста самой сессии и предупреждения",
        "R13_end_to_end_raw": "R13: изменение цены товара и входа в деле (bundle и HTML) = мой пересчёт из сырого файла"}
    for k, (n, p) in cnt.items():
        if k in NAMES:
            add(b, NAMES[k], p == n, n)
    other = {k: v for k, v in cnt.items() if k not in NAMES}
    recorded["counters_other"] = other
    return built, sessions, recorded


def run_bad(b, exp):
    build = pub("case_file", "build")
    ok_step = {"fn": "econ.note", "request": {"pair_id": "x", "lang": "ru"}, "result": {"status": "ok", "pair_id": "x"}}
    cases = {
        "empty_list": [], "not_list_str": "abc", "not_list_none": None, "not_list_dict": {"fn": 1},
        "step_not_dict": [ok_step, 5], "unknown_fn": [{"fn": "no.such", "request": {}, "result": {}}], "fn_none": [{"request": {}, "result": {}}],
        "fn_not_str": [{"fn": ["econ.note"], "request": {}, "result": {}}], "request_not_dict": [{"fn": "econ.note", "request": [], "result": {}}],
        "result_not_dict": [{"fn": "econ.note", "request": {}, "result": "x"}], "result_missing": [{"fn": "econ.note", "request": {}}],
        "nan_in_result": [{"fn": "econ.note", "request": {}, "result": {"x": float("nan")}}], "inf_in_request": [{"fn": "econ.note", "request": {"x": float("inf")}, "result": {}}],
        "bytes_in_result": [{"fn": "econ.note", "request": {}, "result": {"x": b"abc"}}], "object_in_result": [{"fn": "econ.note", "request": {}, "result": {"x": object()}}],
        "over_100_steps": [ok_step] * 101, "exactly_100_steps": [ok_step] * 100,
        "huge_result_25MB": [{"fn": "econ.note", "request": {}, "result": {"x": "a" * 25_000_000}}],
        "tuple_and_set_values": [{"fn": "econ.note", "request": {"t": (1, 2), "s": {3, 1, 2}}, "result": {"status": "ok", "u": (1, "a")}}],
        "int_keys": [{"fn": "econ.note", "request": {1: "a", 2: {3: "b"}}, "result": {"status": "ok"}}],
    }
    n = ok = 0
    notes = []
    for spec in exp["bad_sessions"]:
        sess = cases[spec["id"]]
        try:
            html, bundle = build(sess)
            exc = None
        except Exception as e:  # noqa: BLE001
            html = bundle = None
            exc = f"{type(e).__name__}: {e}"
        n += 1
        if bundle is None:
            good = False
        elif spec["kind"] == "refused":
            good = bundle["status"] == "refused" and html == "" and bool(bundle.get("refusal_reason")) and ("step" not in spec or bundle.get("step_index") == spec["step"])
        else:
            good = bundle["status"] == "ok" and html.startswith("<!DOCTYPE html>") and bundle["step_count"] == len(sess)
            if good and spec["id"] == "tuple_and_set_values":
                st = bundle["steps"][0]
                good = st["request"] == {"t": [1, 2], "s": [1, 2, 3]} and st["result"]["u"] == [1, "a"]
            if good and spec["id"] == "int_keys":
                good = bundle["steps"][0]["request"] == {"1": "a", "2": {"3": "b"}}
        ok += good
        notes.append({"case": spec["id"], "expected": spec["kind"], "got": None if bundle is None else bundle["status"], "reason": None if bundle is None else bundle.get("refusal_reason"),
                      "step_index": None if bundle is None else bundle.get("step_index"), "exception": exc})
        if not good:
            mism(b, "R11_refusals", notes[-1])
    add(b, "R11: плохие сессии: refused с причиной, пустой html и номером шага; допустимые (100 шагов, кортежи, множества, числовые ключи) собираются; исключений нет", ok == n, n)
    return notes


def d10_recheck():
    inv = pub("investigate", "run")
    r = inv("bread_flour1", "2024-03", "2025-03", ["volume", "margin"], values={"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]})
    ent = r.get("entered")
    return {"status": r["status"], "refusal_kind": r["refusal_kind"], "entered_field": ent,
            "has_numbers": isinstance(ent, dict) and any(isinstance(v, (list, dict)) for v in ent.values()) if ent else False,
            "keys": sorted(r.keys())}


def main():
    verify_manifest()
    exp = load("f7.json")
    b = block("F7 case_file.build")
    built, sessions, rec = run_all(b, exp)
    rec["bad_sessions"] = run_bad(b, exp)
    rec["d10"] = d10_recheck()
    b["verdict"] = "PASS" if all(c["pass"] for c in b["checks"]) else "FAIL"
    b["recorded"] = rec
    prod = {"mc_mvp_version": importlib.import_module("mc_mvp").VERSION, "case_file_sha256": L.sha256_file(Path(sys.modules["mc_mvp.case_file"].__file__)),
            "git_head": subprocess.run(["git", "rev-parse", "HEAD"], cwd=L.REPO, capture_output=True, text=True).stdout.strip()}
    RESULTS4.write_text(json.dumps({"product": prod, "block": b}, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print("F7", b["verdict"], sum(c["pass"] for c in b["checks"]), "/", len(b["checks"]), "несовпадений:", len(b["mismatches"]))


if __name__ == "__main__":
    main()
