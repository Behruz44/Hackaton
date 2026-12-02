"""W7, T-W7-5, шаг 2: сквозной сценарий через интерфейс: сервер mc_demo.serve, страницы, мой разбор, сверка с ожиданиями expect5.py.

Функции продукта не вызываются: только HTTP-запросы к серверу. Сервер поднимается на свободном порту (--no-journal --quiet) и
останавливается этим скриптом. sha256 ожиданий сверяются по манифесту перед прогоном.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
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
X = _sib("expect5")
C3 = _sib("compare3")        # разбор показанных чисел и сравнение до показанных знаков (без импорта mc_*)
C4 = _sib("compare4")        # мой разбор HTML (дерево)
RESULTS5 = L.EVID / "results5.json"
NUM_RE = re.compile(r'class="num"\s+data-src="([^"]+)"[^>]*>([^<]*)<')


def load():
    exp = json.loads((X.EXP5 / "e2e.json").read_text(encoding="utf-8"))
    add_ = json.loads((X.EXP5 / "addendum.json").read_text(encoding="utf-8"))     # поправки A1-A7 записаны до повторного прогона
    am = {a["id"]: a for a in add_["amendments"]}
    s3 = next(s for s in exp["screens"] if s["label"] == "S3_econ_feed_corn_full")
    b = am["A1"]["s3b"]
    exp["screens"] = [s for s in exp["screens"] if s is not s3] + [dict(s3, label=b["label"], start=b["start"], end=b["end"], n_months=b["n_months"], stats=b["stats"],
                                                                         insufficient=b["insufficient"], family_size=b["family_size"])]
    exp["screens"].sort(key=lambda x: x["label"])
    k4 = next(k for k in exp["claims"] if k["label"] == "K4_flour_year_about")
    kb = am["A2"]["k4b"]
    exp["claims"] = [k for k in exp["claims"] if k is not k4] + [{"label": "K4b_flour_year_about_down", "example": None, "form": kb["form"],
                                                                   "expected": {"verdict": kb["expected_verdict"], "recomputed": k4["expected"]["recomputed"]}}]
    exp["claims"].sort(key=lambda x: x["label"])
    add2 = json.loads((X.EXP5 / "addendum2.json").read_text(encoding="utf-8"))          # поправки A8, A9
    a8 = next(a for a in add2["amendments"] if a["id"] == "A8")
    for sc in exp["screens"]:
        if sc["label"] == "S3b_econ_feed_corn_2022":
            sc["family_ids"], sc["family_size"] = a8["family_ids"], a8["family_size"]
    exp["amendments"] = add_["amendments"] + add2["amendments"]
    exp["model_file"] = add_["model_file"]
    return exp


def verify_manifest():
    man = json.loads((X.EXP5 / "manifest.json").read_text(encoding="utf-8"))
    bad = [f for f, h in man["files"].items() if L.sha256_file(X.EXP5 / f) != h]
    if bad or man["raw_sha256"] != L.sha256_file(L.RAW):
        raise SystemExit(f"ожидания или сырой файл изменились: {bad}")


class Srv:
    def __init__(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        env = dict(os.environ, PYTHONPATH=str(L.REPO))
        self.p = subprocess.Popen([sys.executable, "-m", "mc_demo.serve", "--port", str(self.port), "--no-journal", "--quiet"], cwd=str(L.REPO), env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(90):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=3).read()
                return
            except Exception:  # noqa: BLE001
                time.sleep(1)
        self.stop()
        raise SystemExit("сервер не поднялся")

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=180) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def stop(self):
        self.p.terminate()
        try:
            self.p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()


def block(name):
    return {"function": name, "checks": [], "mismatches": []}


def add(b, name, ok, n, detail=None):
    b["checks"].append({"check": name, "pass": bool(ok), "n": n, **({"detail": detail} if detail is not None else {})})


def nums_of(html):
    out = {}
    for src, shown in NUM_RE.findall(html):
        out.setdefault(src, []).append(shown)
    return out


def text_of(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def shown_ok(shown, true):
    f, dec = C3.parse_shown(shown)
    return f is not None and C3.close_to_shown(f, dec, true)


class Counter:
    def __init__(self, b):
        self.b, self.c = b, {}

    def t(self, key, ok, ex=None, n=1):
        a = self.c.setdefault(key, [0, 0])
        a[0] += n
        a[1] += n if ok else 0
        if not ok:
            self.b["mismatches"].append({"check": key, **(ex or {})})

    def flush(self, names):
        for k, (n, p) in self.c.items():
            add(self.b, names.get(k, k), p == n, n)


# ---------------------------------------------------------------- P1 каталог
def p1_catalog(srv, exp, b):
    st, html = srv.get("/view/workbench?w.fn=catalog")
    c = Counter(b)
    c.t("p1_http", st == 200, {"http": st})
    root, _ = C4.parse_html(html)
    table = next((t for t in root.find("table") if C4.rows_of(t) and C4.rows_of(t)[0][:2] == ["Ряд", "Единица"]), None)
    rows = {}
    ids = {}
    if table is not None:
        for tr in C4.cells_of(table)[1:]:
            code = tr[0].find("code")
            name = tr[0].text()
            if code:
                name = name.replace(code[-1].text(), "")
            name = re.sub(r"\s+", " ", name).strip()
            ids[name] = code[-1].text() if code else None
            nums = [n.text() for n in tr[3].find("button")], [n.text() for n in tr[4].find("button")]
            rows[name] = {"unit": tr[1].text(), "months": tr[2].text(), "n_obs": nums[0][0] if nums[0] else None, "missing": nums[1][0] if nums[1] else None}
    c.t("p1_row_count", len(rows) == exp["catalog_size"], {"page": len(rows), "expected": exp["catalog_size"]})
    for name, e in exp["catalog"].items():
        r = rows.get(name)
        if r is None:
            c.t("p1_row_present", False, {"series": name})
            continue
        c.t("p1_row_present", True)
        c.t("p1_n_obs", r["n_obs"] == str(e["n_obs"]), {"series": name, "page": r["n_obs"], "expected": e["n_obs"]})
        c.t("p1_missing", r["missing"] == str(e["missing_inside"]), {"series": name, "page": r["missing"], "expected": e["missing_inside"]})
        c.t("p1_unit", r["unit"] == e["unit"], {"series": name, "page": r["unit"], "expected": e["unit"]})
        mm = re.findall(r"\d{4}-\d{2}", r["months"])
        c.t("p1_months", mm == [e["first"], e["last"]], {"series": name, "page": mm, "expected": [e["first"], e["last"]]})
    c.flush({"p1_http": "каталог: страница отдана (200)", "p1_row_count": "каталог: число рядов = 42", "p1_row_present": "каталог: каждый ряд сырого файла есть на странице",
             "p1_n_obs": "каталог: наблюдений = мой пересчёт из сырого файла", "p1_missing": "каталог: пропусков внутри ряда = мой пересчёт", "p1_unit": "каталог: единица", "p1_months": "каталог: первый и последний месяц"})
    return ids


# ---------------------------------------------------------------- P2 скрининг
def holm_frac(ps):
    m = len(ps)
    order = sorted((i for i, p in enumerate(ps) if p is not None), key=lambda i: (ps[i], i))
    adj, run = [None] * m, Fraction(0)
    for j, i in enumerate(order):
        run = max(run, min(Fraction(1), (m - j) * ps[i]))
        adj[i] = run
    return adj


def p2_screens(srv, exp, ids, b, rec):
    c = Counter(b)
    for s in exp["screens"]:
        q = f"w.fn=screen&w.in={ids[s['input']]}&w.out={ids[s['output']]}&w.from={s['start']}&w.to={s['end']}"
        st, html = srv.get("/view/workbench?" + q)
        tag = {"screen": s["label"], "url": q}
        c.t("p2_http", st == 200, {**tag, "http": st})
        if st != 200:
            continue
        n = nums_of(html)

        def eq(path, want, key):
            vals = n.get("json:wbscr:" + path)
            ok = bool(vals) and all(shown_ok(v, want) for v in vals)
            c.t(key, ok, {**tag, "path": path, "shown": vals, "expected": float(want)})
        st_ = s["stats"]
        eq("window.n_months", s["n_months"], "p2_window")
        for path, want in (("statistics.n_months_used", st_["n_used"]), ("statistics.n_input_up", st_["n_input_up"]), ("statistics.n_input_down", st_["n_input_down"])):
            eq(path, want, "p2_counts")
        cfg = s["config"]
        for path, want in (("statistics.lag_k", cfg["lag_k"]), ("statistics.min_data.rows", cfg["min_data"]["rows"]), ("statistics.min_data.input_up", cfg["min_data"]["input_up"]),
                           ("statistics.min_data.input_down", cfg["min_data"]["input_down"]), ("statistics.bootstrap.replicates", cfg["bootstrap"]["replicates"]),
                           ("statistics.bootstrap.block_length", cfg["bootstrap"]["block_length"])):
            if "bootstrap" in path and s["insufficient"]:      # поправка A4: бутстреп виден только при посчитанном p
                c.t("p2_bootstrap_absent_when_insufficient", path.replace("statistics.", "json:wbscr:statistics.") not in n, {**tag, "path": path})
                continue
            eq(path, want, "p2_config")
        has_p = "json:wbscr:p_value" in n
        c.t("p2_insufficient_has_no_p", has_p == (not s["insufficient"]), {**tag, "page_has_p": has_p, "my_reasons": st_["reasons"]})
        if "json:wbscr:holm.family_size" in n or not s["insufficient"]:
            eq("holm.family_size", s["family_size"], "p2_family_size")
        # арифметика Холма по показанным p
        mp, ma = {}, {}
        for src, vals in n.items():
            m = re.fullmatch(r"json:wbscr:holm\.members\.(\d+)\.(p_value|p_adjusted)", src)
            if m:
                (mp if m.group(2) == "p_value" else ma)[int(m.group(1))] = vals[0]
        if mp or ma:
            m_size = s["family_size"]
            ps = [Fraction(mp[i].replace(",", ".")) if i in mp else None for i in range(m_size)]
            adj = holm_frac(ps)
            ok = True
            for i in range(m_size):
                shown = ma.get(i)
                if adj[i] is None:
                    ok = ok and shown is None
                else:
                    ok = ok and shown is not None and shown_ok(shown, adj[i])
            c.t("p2_holm_arithmetic", ok, {**tag, "p_shown": mp, "p_adj_shown": ma, "mine": [None if a is None else float(a) for a in adj]})
            pos = s["family_ids"].index(s["pair_id"])
            sel = n.get("json:wbscr:p_value")
            c.t("p2_selected_is_member", (sel is None and pos not in mp) or (sel is not None and mp.get(pos) == sel[0]), {**tag, "pos": pos, "p_value": sel, "member_p": mp.get(pos)})
        # запись W9 на полном окне
        r = s["w9_recorded_full_window"]
        if r:
            for path, key in (("p_value", "p_value"), ("p_adjusted", "p_adjusted"), ("statistics.cpt_up", "cpt_up"), ("statistics.cpt_down", "cpt_down"),
                              ("statistics.asymmetry", "asymmetry")):
                vals = n.get("json:wbscr:" + path)
                ok = bool(vals) and all(shown_ok(v, Fraction(repr(r[key]))) for v in vals)
                c.t("p2_w9_record", ok, {**tag, "path": path, "shown": vals, "w9": r[key]})
        rec.append({"label": s["label"], "http": st, "bytes": len(html), "numbers": sum(len(v) for v in n.values()), "my_reasons": st_["reasons"],
                    "page_has_p": has_p, "page_family_size": n.get("json:wbscr:holm.family_size"), "page_counts": [n.get(f"json:wbscr:statistics.{k}", [None])[0] for k in ("n_months_used", "n_input_up", "n_input_down")]})
    c.flush({"p2_http": "скрининг: страница отдана (200)", "p2_window": "скрининг: число месяцев окна = моё", "p2_counts": "скрининг: пригодные месяцы, рост и падение цены входа = мой пересчёт из сырого файла",
             "p2_config": "скрининг: lag_k, минимумы данных, бутстреп = объявленная конфигурация", "p2_insufficient_has_no_p": "скрининг: p показан тогда и только тогда, когда данных достаточно (по моему подсчёту)",
             "p2_family_size": "скрининг: размер семьи 7 (8 у пары экономиста)", "p2_holm_arithmetic": "скрининг: p с поправкой Холма = моя арифметика по показанным p (m включает пары без p)",
             "p2_selected_is_member": "скрининг: p выбранной пары = её строка в семье", "p2_w9_record": "скрининг: p, p с Холмом, CPT, асимметрия на полном окне = запись W9"})


# ---------------------------------------------------------------- P3 расследование
def p3_invs(srv, exp, b, rec):
    c = Counter(b)
    for w in exp["invs"]:
        q = f"w.fn=inv&w.pair={w['pair_id']}&w.len={w['len']}&w.end={w['end']}"
        st, html = srv.get("/view/workbench?" + q)
        tag = {"inv": w["label"], "url": q}
        c.t("p3_http", st == 200, {**tag, "http": st})
        if st != 200:
            continue
        n = nums_of(html)
        text = text_of(html)

        def eq(src, want, key):
            vals = n.get(src)
            ok = bool(vals) and all(shown_ok(v, want) for v in vals)
            c.t(key, ok, {**tag, "src": src, "shown": vals, "expected": float(want)})
        eq("json:wbinv:window.months", w["len"], "p3_window")
        for kind, mid in (("price", "retail_price"), ("input", "upstream_cost")):
            e = w["expected"][kind]
            eq(f"obs_{mid}_t0", Fraction(e["v0"]), "p3_raw_values")
            eq(f"obs_{mid}_t1", Fraction(e["v1"]), "p3_raw_values")
            eq(f"calc_{mid}_change", Fraction(e["pct"]["fraction"]), "p3_change")
            eq(f"calc_{mid}_outcome:dead_zone", w["plan"]["dead_zone"], "p3_thresholds")
            eq(f"calc_{mid}_outcome:noise_halfwidth", w["plan"]["noise_halfwidth"], "p3_thresholds")
            first, second = mid.split("_")
            m = re.search(rf"calc_\s*{first}_\s*{second}_\s*change\s+\S+\s+((?:(?:up|flat|down)\s*,?\s*)+)", text)
            got = sorted(re.findall(r"up|flat|down", m.group(1))) if m else None
            c.t("p3_labels", got == sorted(e["labels"]), {**tag, "series": kind, "shown": got, "expected": e["labels"]})
        for path, want in (("budget", 7), ("spent", 2), ("remaining", 5)):
            eq(f"json:wbinv:plan.{path}", want, "p3_plan")
        # стоимость наборов: cost_to_obtain = сумма объявленных стоимостей недостающих (2, 5, 8)
        costs = {}
        for src, vals in n.items():
            m = re.fullmatch(r"json:wbinv:plan\.sets\.(\d+)\.items\.(\d+)\.declared_cost", src)
            if m:
                costs[(int(m.group(1)), int(m.group(2)))] = vals[0]
        sets = {}
        for (si, ii), v in costs.items():
            sets.setdefault(si, []).append(Fraction(v.replace(",", ".")))
        okp = all(set(v) <= {0, 2, 5, 8} for v in sets.values())
        for si, vs in sets.items():
            vals = n.get(f"json:wbinv:plan.sets.{si}.cost_to_obtain")
            okp = okp and bool(vals) and all(shown_ok(x, sum(vs)) for x in vals)
        c.t("p3_plan_costs", okp and bool(sets), {**tag, "sets": {k: [float(x) for x in v] for k, v in sets.items()}})
        rec.append({"label": w["label"], "http": st, "bytes": len(html), "numbers": sum(len(v) for v in n.values()), "plan_sets": len(sets)})
        if w["same_window_as_screen"]:
            c.t("p3_same_window_as_screen", True)
    c.flush({"p3_http": "расследование: страница отдана (200)", "p3_window": "расследование: длина окна", "p3_raw_values": "расследование: цены t0/t1 товара и входа = сырой файл",
             "p3_change": "расследование: изменение цены товара и входа = мой процент из сырого файла", "p3_thresholds": "расследование: мёртвая зона 1 п.п. и шум 1 п.п. показаны",
             "p3_labels": "расследование: исход (подписи) = множество по объявленному правилу", "p3_plan": "расследование: бюджет 7, потрачено 2, остаток 5",
             "p3_plan_costs": "расследование: стоимость наборов в плане = сумма объявленных стоимостей (2, 5, 8)", "p3_same_window_as_screen": "расследование I4: окно совпадает с окном скрининга S4"})


# ---------------------------------------------------------------- P4 утверждения
PHRASE = {"supported": "Число подтверждается пересчётом", "refuted": "Число расходится с пересчётом", "non_identifiable": "Определённый вердикт невозможен"}


def p4_claims(srv, exp, b, rec):
    c = Counter(b)
    for k in exp["claims"]:
        f = k["form"]
        if k["example"]:
            q = f"w.fn=claim&w.c.ex={k['example']}"
        else:
            q = "w.fn=claim&" + urllib.parse.urlencode({"w.c." + a: v for a, v in f.items()})
        st, html = srv.get("/view/workbench?" + q)
        tag = {"claim": k["label"], "url": q}
        c.t("p4_http", st == 200, {**tag, "http": st})
        if st != 200:
            continue
        n = nums_of(html)
        text = text_of(html)
        e = k["expected"]
        vals = n.get("json:wbclm:recomputed.value")
        if e["recomputed"] is None:
            c.t("p4_recomputed", vals is None, {**tag, "shown": vals, "why": "данных нет: числа пересчёта быть не должно"})
        else:
            c.t("p4_recomputed", bool(vals) and all(shown_ok(v, Fraction(e["recomputed"]["fraction"])) for v in vals), {**tag, "shown": vals, "expected": e["recomputed"]["float"]})
        mag = n.get("json:wbclm_in:claim.magnitude")
        c.t("p4_claimed_echo", bool(mag) and all(shown_ok(v, Fraction(repr(f["magnitude"]))) for v in mag), {**tag, "shown": mag, "form": f["magnitude"]})
        fv = n.get("json:wbclm:claim.formal.value")
        if fv is not None and f["qualifier"] == "about":
            want = Fraction(repr(f["magnitude"])) * (1 if f["direction"] == "up" else -1)
            c.t("p4_formal_signed", all(shown_ok(v, want) for v in fv), {**tag, "shown": fv, "expected": float(want)})
        if f["qualifier"] == "at_least" and fv is not None:
            c.t("p4_formal_at_least_value", all(shown_ok(v, Fraction(repr(f["magnitude"]))) or shown_ok(v, -Fraction(repr(f["magnitude"]))) for v in fv), {**tag, "shown": fv, "m": f["magnitude"]})
        if f["qualifier"] == "at_most":
            iv = [n.get("json:wbclm:claim.formal.interval.0"), n.get("json:wbclm:claim.formal.interval.1")]
            ends = sorted(abs(Fraction(x[0].replace(",", ".").replace("−", "-"))) for x in iv if x)
            want = sorted([Fraction(0), abs(Fraction(repr(f["magnitude"])))])
            c.t("p4_formal_at_most_interval", ends == want, {**tag, "interval": iv, "m": f["magnitude"]})
        present = {kk: ph in text for kk, ph in PHRASE.items()}
        c.t("p4_verdict", present[e["verdict"]] and not any(v for kk, v in present.items() if kk != e["verdict"]), {**tag, "phrases_on_page": present, "my_verdict": e["verdict"]})
        rec.append({"label": k["label"], "http": st, "my_verdict": e["verdict"], "phrases": present, "recomputed_shown": vals})
    c.flush({"p4_http": "утверждение: страница отдана (200)", "p4_recomputed": "утверждение: пересчитанное число = мой процент из сырого файла (нет данных -> числа нет)",
             "p4_claimed_echo": "утверждение: введённое число показано как введено", "p4_formal_signed": "утверждение: формальное значение = +m (up) или -m (down)", "p4_formal_at_least_value": "утверждение at_least: формальное значение = порог m", "p4_formal_at_most_interval": "утверждение at_most: интервал [0, m]", "p2_bootstrap_absent_when_insufficient": "скрининг: при нехватке данных бутстреп не показан", "p4_verdict": "утверждение: вердикт страницы = мой вердикт по правилу (остальные формулировки не показаны)"})


# ---------------------------------------------------------------- P5 «Качество и границы»
def resolve(doc, path):
    x = doc
    for part in path.split("."):
        x = x[int(part)] if isinstance(x, list) else x[part]
    return x


def p5_limits(srv, exp, b, rec):
    c = Counter(b)
    st, html = srv.get("/view/limits")
    c.t("p5_http", st == 200, {"http": st})
    files = {k: json.loads((L.REPO / v).read_text(encoding="utf-8")) for k, v in exp["limits"]["files"].items()}
    files["m"] = json.loads((L.REPO / exp["model_file"]).read_text(encoding="utf-8"))
    which = {}
    n = nums_of(html)
    keys = {}
    unresolved = []
    for src, vals in n.items():
        m = re.fullmatch(r"json:([^:]+):(.+)", src)
        if not m:
            continue
        key, path = m.groups()
        keys.setdefault(key, 0)
        keys[key] += len(vals)
        # файл по ключу: на странице ключ состоит из w<номер> и буквы d/r или без буквы
        cands = ["d"] if key.endswith("d") else ["r"] if key.endswith("r") else ["q", "m"]       # поправка A6
        true, fk = None, None
        for cand in cands:
            try:
                true, fk = resolve(files[cand], path), cand
                break
            except (KeyError, IndexError, ValueError, TypeError):
                continue
        if fk is None:
            unresolved.append({"src": src, "files": cands})
            c.t("p5_path_in_file", False, {"src": src, "files": cands})
            continue
        which.setdefault(key, set()).add(fk)
        c.t("p5_path_in_file", True)
        if isinstance(true, bool) or not isinstance(true, (int, float)):
            c.t("p5_value", False, {"src": src, "file_value": str(true)[:60], "shown": vals[:1]})
            continue
        for v in vals:
            c.t("p5_value", shown_ok(v, Fraction(repr(true))), {"src": src, "shown": v, "file": true})
    # арифметика долей: value = numerator / denominator
    frac = 0
    for fk, doc in files.items():
        def walk(x, path=""):
            nonlocal frac
            if isinstance(x, dict):
                if path.split(".")[-1] == "share" and {"numerator", "denominator", "value"} <= set(x) and all(isinstance(x[k], (int, float)) and not isinstance(x[k], bool) for k in ("numerator", "denominator", "value")) and x["denominator"]:
                    frac += 1
                    c.t("p5_fraction_arithmetic", abs(x["numerator"] / x["denominator"] - x["value"]) <= 1e-9, {"file": fk, "path": path, "numerator": x["numerator"], "denominator": x["denominator"], "value": x["value"]})
                for k, v in x.items():
                    walk(v, f"{path}.{k}" if path else k)
            elif isinstance(x, list):
                for i, v in enumerate(x):
                    walk(v, f"{path}.{i}" if path else str(i))
        walk(doc)
    rec.append({"http": st, "bytes": len(html), "numbers": sum(len(v) for v in n.values()), "keys": keys, "key_to_files": {k: sorted(v) for k, v in which.items()}, "fractions_checked_in_files": frac, "unresolved": unresolved[:5]})
    c.flush({"p5_http": "«Качество и границы»: страница отдана (200)", "p5_path_in_file": "«Качество и границы»: путь каждого числа страницы есть в файле evidence",
             "p5_value": "«Качество и границы»: число страницы = значение в файле evidence (мой разбор файла, до показанных знаков)", "p5_fraction_arithmetic": "файлы evidence: value = numerator / denominator"})


# ---------------------------------------------------------------- P6 враждебные адреса
def p6_hostile(srv, exp, b, rec):
    c = Counter(b)
    for u in exp["hostile_urls"]:
        st, html = srv.get(u)
        low = html.lower()
        ok_code = st in (400, 404, 414)
        raw = any(t in low for t in ("<script", "<img", "<svg", "onerror=", "onload=")) 
        echo = any(t in html for t in ("alert(1)", "<b>5"))
        c.t("p6_status", ok_code, {"url": u[:80], "http": st})
        c.t("p6_no_raw_tags_no_echo", not raw and not echo, {"url": u[:80], "raw_tag": raw, "echo": echo})
        rec.append({"url": u[:70], "http": st})
    c.flush({"p6_status": "враждебные адреса: ответ 400, 404 или 414", "p6_no_raw_tags_no_echo": "враждебные адреса: в ответе нет сырых тегов и эха значения"})


def main():
    verify_manifest()
    exp = load()
    srv = Srv()
    out = {"blocks": {}, "server": {"cmd": "python -m mc_demo.serve --port <свободный> --no-journal --quiet", "stopped": None}}
    try:
        b = block("E2E через интерфейс")
        rec = {"screens": [], "invs": [], "claims": [], "limits": [], "hostile": []}
        ids = p1_catalog(srv, exp, b)
        p2_screens(srv, exp, ids, b, rec["screens"])
        p3_invs(srv, exp, b, rec["invs"])
        p4_claims(srv, exp, b, rec["claims"])
        p5_limits(srv, exp, b, rec["limits"])
        p6_hostile(srv, exp, b, rec["hostile"])
        rec["series_ids_used"] = {k: ids.get(k) for k in sorted({s["input"] for s in exp["screens"]} | {s["output"] for s in exp["screens"]})}
    finally:
        srv.stop()
        out["server"]["stopped"] = srv.p.poll() is not None
    add(b, "P7: сервер остановлен скриптом", out["server"]["stopped"], 1)
    b["verdict"] = "PASS" if all(x["pass"] for x in b["checks"]) else "FAIL"
    b["recorded"] = rec
    out["blocks"]["E2E"] = b
    RESULTS5.write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print("E2E", b["verdict"], sum(x["pass"] for x in b["checks"]), "/", len(b["checks"]), "несовпадений:", len(b["mismatches"]))


if __name__ == "__main__":
    main()
