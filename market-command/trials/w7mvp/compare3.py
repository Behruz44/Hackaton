"""W7, T-W7-3, шаг 2: прогон investigate.run и страницы /view/workbench?w.fn=inv, сверка с ожиданиями expect3.py.

Проверяемый код импортируется только здесь, в момент вызова. F4 пока в ветке mvp/product: если в рабочей копии нет
mc_mvp/investigate.py, ветка извлекается `git archive` во временный каталог (read-only, коммит записывается в результат).
sha256 ожиданий сверяются по манифесту перед прогоном. Сервер страницы запускается и останавливается этим скриптом.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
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
X = _sib("expect3")
RESULTS3 = L.EVID / "results3.json"
PRODUCT_REF = "mvp/product"


def sh(args, cwd=None):
    return subprocess.run(args, cwd=cwd or L.REPO, capture_output=True, text=True, check=False)


def product_root():
    """Корень кода с F4: рабочая копия, если там есть investigate.py; иначе дерево слияния integration + mvp/product
    (git merge-tree, ветки и рабочая копия не меняются). W7_PRODUCT_MODE=pure — только ветка mvp/product без слияния."""
    if (L.REPO / "mc_mvp/investigate.py").exists():
        return L.REPO, sh(["git", "rev-parse", "HEAD"]).stdout.strip(), "рабочая копия"
    head = sh(["git", "rev-parse", PRODUCT_REF]).stdout.strip()
    integ = sh(["git", "rev-parse", "integration"]).stdout.strip()
    if os.environ.get("W7_PRODUCT_MODE") == "pure":
        tree, label = head, f"git archive {PRODUCT_REF} (без слияния)"
    else:
        r = sh(["git", "merge-tree", "--write-tree", "integration", PRODUCT_REF])
        if r.returncode != 0:
            raise SystemExit("слияние integration + mvp/product с конфликтами: " + r.stdout[:300])
        tree, label = r.stdout.split()[0], f"git merge-tree integration({integ[:7]}) + {PRODUCT_REF}({head[:7]})"
    dest = Path(tempfile.gettempdir()) / f"w7_product_{tree[:12]}"
    if not (dest / "mc_mvp/investigate.py").exists():
        dest.mkdir(parents=True, exist_ok=True)
        tar = subprocess.run(["git", "archive", tree], cwd=L.REPO, capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(dest)], input=tar, check=True)
    return dest, f"{head}+{integ}" if "pure" not in label and "без слияния" not in label else head, label


def load(name):
    return json.loads((X.EXP3 / name).read_text(encoding="utf-8"))


def verify_manifest():
    man = load("manifest.json")
    bad = [f for f, h in man["files"].items() if L.sha256_file(X.EXP3 / f) != h]
    if bad or man["raw_sha256"] != L.sha256_file(L.RAW):
        raise SystemExit(f"ожидания или сырой файл изменились: {bad}")


def block(name):
    return {"function": name, "checks": [], "mismatches": []}


def add(b, name, ok, n, detail=None):
    b["checks"].append({"check": name, "pass": bool(ok), "n": n, **({"detail": detail} if detail is not None else {})})


def mism(b, check, example):
    b["mismatches"].append({"check": check, **example})


def fnum(d):
    return d["float"]


def run_f4(inv):
    """Ожидания окон -> вызовы функции."""
    exp = load("f4.json")
    b = block("F4")
    DEC = {"msr_retail_price": "price", "msr_upstream_cost": "input"}
    stats = dict(ok=0, refused=0, not_expressible=0)
    c = {k: [0, 0] for k in ("status", "window", "names", "price_change", "price_labels", "input_change", "input_labels", "executed",
                             "proxy", "obs", "plan", "core_hash")}
    rec = {"outcomes_seen": {}, "refused_examples": []}

    def chk(key, ok, ex=None, desc=None):
        c[key][0] += 1
        c[key][1] += bool(ok)
        if not ok:
            mism(b, key, ex or {})

    for w in exp["windows"]:
        r = inv.run(w["pair_id"], w["start"], w["end"], [])
        ex = {"pair": w["pair_id"], "start": w["start"], "end": w["end"], "product_status": r["status"], "refusal_kind": r["refusal_kind"],
              "refusal_reason": r["refusal_reason"]}
        chk("status", r["status"] == "ok", ex)
        if r["status"] != "ok":
            stats["refused" if r["refusal_kind"] != "not_expressible" else "not_expressible"] += 1
            continue
        stats["ok"] += 1
        win = r["window"]
        chk("window", win["start"] == w["start"] and win["end"] == w["end"] and win["months"] == w["months"] and
            win["declared_rule"] == (w["months"] == 12),
            {**ex, "expected_months": w["months"], "window": {k: win[k] for k in ("start", "end", "months", "declared_rule")}})
        chk("names", r["pair"]["product"] == w["product"] and r["pair"]["input"] == w["input"],
            {**ex, "expected": [w["product"], w["input"]], "got": [r["pair"]["product"], r["pair"]["input"]]})
        ch = r["summary"]["changes"]
        chk("executed", set(r["summary"]["executed"]) >= {"msr_retail_price", "msr_upstream_cost"},
            {**ex, "executed": r["summary"]["executed"]})
        for mid, kind in DEC.items():
            e = w["expected"][kind]
            got = ch.get(mid)
            ok_v = got is not None and got["value"] == fnum(e["pct"])
            chk(f"{kind}_change", ok_v, {**ex, "measurement": mid, "expected": e["pct"], "got": got and got["value"]})
            chk(f"{kind}_labels", got is not None and got["labels"] == e["labels"],
                {**ex, "measurement": mid, "x": fnum(e["pct"]), "expected": e["labels"], "got": got and got["labels"]})
            rec["outcomes_seen"].setdefault("+".join(e["labels"]), 0)
            rec["outcomes_seen"]["+".join(e["labels"])] += 1
        chk("proxy", ch.get("msr_upstream_cost", {}).get("proxy") is True and ch.get("msr_retail_price", {}).get("proxy") is False,
            {**ex, "proxy": {k: v.get("proxy") for k, v in ch.items()}})
        # наблюдения в выходе ядра = сырой файл
        obs = {o["id"]: o for o in r["output"]["records"] if o["type"] == "observation"}
        want = {"obs_retail_price_t0": w["expected"]["price"]["v0"], "obs_retail_price_t1": w["expected"]["price"]["v1"],
                "obs_upstream_cost_t0": w["expected"]["input"]["v0"], "obs_upstream_cost_t1": w["expected"]["input"]["v1"]}
        ok_o = all(i in obs and Fraction(str(obs[i]["value"])) == Fraction(v) for i, v in want.items())
        for i, tag in (("obs_retail_price_t0", w["start"]), ("obs_retail_price_t1", w["end"]), ("obs_upstream_cost_t0", w["start"]),
                       ("obs_upstream_cost_t1", w["end"])):
            if i in obs:
                p = obs[i]["observed_period"]
                ok_o = ok_o and p["start"] == tag + "-01" and p["end"][:7] == tag
            else:
                ok_o = False
        chk("obs", ok_o, {**ex, "want": want, "got": {i: obs[i]["value"] for i in want if i in obs}})
        # план: арифметика стоимости
        plan = r["plan"]
        spent = Fraction(sum(X.COST[m] for m in r["summary"]["executed"]))
        okp = plan["spent"] == spent and plan["budget"] == 7 and plan["remaining"] == 7 - spent
        for s in plan["sets"]:
            miss = sum(X.COST[i["measurement"]] for i in s["items"] if not i["marked_available"])
            okp = okp and s["cost_to_obtain"] == miss and s["within_remaining_budget"] == (miss <= 7 - spent) and \
                all(i["marked_available"] is False for i in s["items"])    # available = [] -> ничего не отмечено
        chk("plan", okp, {**ex, "plan_spent": plan["spent"], "expected_spent": float(spent)})
        chk("core_hash", isinstance(r["core_input_sha256"], str) and len(r["core_input_sha256"]) == 64, ex)
    for k, (n, p) in c.items():
        if n:
            add(b, {"status": "статус ok на полном окне при available = []", "window": "окно, длина, declared_rule (= 12 месяцев)",
                    "names": "название товара и входа = объявленные", "price_change": "изменение цены товара = мой пересчёт (точное равенство float)",
                    "price_labels": "исход цены товара = множество по объявленному правилу", "input_change": "изменение цены входа = мой пересчёт (точное равенство float)",
                    "input_labels": "исход цены входа = множество по объявленному правилу", "executed": "выполнены оба открытых измерения",
                    "proxy": "цена входа помечена показателем-заместителем, цена товара — нет", "obs": "наблюдения t0/t1 в выходе ядра = сырой файл (значение, месяц)",
                    "plan": "арифметика плана: потрачено, остаток, стоимость набора, учёт бюджета", "core_hash": "sha256 входа ядра выдан"}[k], p == n, n)
    rec["stats"] = stats

    # ---- введённые числа
    ce = [0, 0]
    ent_rows = []
    for e in exp["entered"]:
        r = inv.run(e["pair_id"], e["start"], e["end"], e["available"], values={k: list(v) for k, v in e["values"].items()})
        row = {"name": e["name"], "status": r["status"], "refusal_kind": r["refusal_kind"]}
        ok = r["status"] == "ok"
        if ok:
            ch = r["summary"]["changes"]
            for k, exv in e["expected"].items():
                got = ch.get(exv["measurement"])
                good = got is not None and got["value"] == fnum(exv["x"]) and got["labels"] == exv["labels"] and \
                    (k != "cost" or got["proxy"] is False)
                row[k] = {"expected": [fnum(exv["x"]), exv["labels"]], "got": got and [got["value"], got["labels"], got["proxy"]]}
                ok = ok and good
            ok = ok and r["entered"] == sorted(e["values"])
        elif r["refusal_kind"] == "not_expressible":
            row["note"] = "ядро отказало как не выразимое: числа сверить не с чем"
        ce[0] += 1
        ce[1] += ok
        if not ok:
            mism(b, "entered", {**row, "case": e["name"], "values": e["values"], "refusal_reason": r["refusal_reason"]})
        ent_rows.append(row)
    add(b, "введённые числа: изменение и исход измерения = мой пересчёт (процент для объёма и издержек; разность долей для маржи, порог 0.005, шум 0)", ce[0] == ce[1], ce[0])
    rec["entered"] = ent_rows

    # ---- отметки без чисел: вход ядра не меняется, отметки в плане
    base = next(w for w in exp["windows"] if w["pair_id"] == "bread_flour1" and w["months"] == 12)
    hashes, marks_ok, rows = set(), True, []
    for m in exp["marks"]:
        r = inv.run(base["pair_id"], base["start"], base["end"], m["available"])
        hashes.add(r["core_input_sha256"])
        ok = r["status"] == "ok" and r["available"] == sorted(m["available"])
        if ok:
            for s in r["plan"]["sets"]:
                for i in s["items"]:
                    ok = ok and i["marked_available"] == (i["data"] in m["available"])
                miss = sum(X.COST[i["measurement"]] for i in s["items"] if not i["marked_available"])
                ok = ok and s["cost_to_obtain"] == miss and s["all_marked_available"] == all(i["marked_available"] for i in s["items"])
        marks_ok = marks_ok and ok
        rows.append({"available": m["available"], "ok": ok, "sets": r["plan"] and len(r["plan"]["sets"])})
        if not ok:
            mism(b, "marks", {"available": m["available"], "status": r["status"], "reason": r["refusal_reason"]})
    add(b, "отметки без чисел: вход ядра не меняется (один sha256), метки в плане и стоимость недостающего = моя арифметика", marks_ok and len(hashes) == 1, len(exp["marks"]),
        {"distinct_core_input_hashes": len(hashes)})
    rec["marks"] = rows

    # ---- отказы
    n_ref = [0, 0]
    for rf in exp["refusals"]:
        args = rf["args"]
        try:
            r = inv.run(*args, values=rf.get("values")) if "values" in rf else inv.run(*args)
            exc = None
        except Exception as e:  # noqa: BLE001
            r, exc = None, f"{type(e).__name__}: {e}"
        ok = r is not None and r["status"] == "refused" and r["refusal_kind"] == rf["kind"] and r["output"] is None and r["refusal_reason"]
        n_ref[0] += 1
        n_ref[1] += bool(ok)
        if not ok:
            mism(b, "refusal", {"case": rf["name"], "args": args, "values": rf.get("values"), "expected_kind": rf["kind"],
                                "got_status": r and r["status"], "got_kind": r and r["refusal_kind"], "got_reason": r and r["refusal_reason"], "exception": exc})
        elif len(rec["refused_examples"]) < 40:
            rec["refused_examples"].append({"case": rf["name"], "kind": r["refusal_kind"], "reason": r["refusal_reason"]})
    add(b, "отказы: status = refused с ожидаемым видом отказа, причина названа, output пуст, исключений нет", n_ref[0] == n_ref[1], n_ref[0])

    # ---- повтор
    w = exp["windows"][0]
    a = json.dumps(inv.run(w["pair_id"], w["start"], w["end"], []), sort_keys=True, ensure_ascii=False)
    a2 = json.dumps(inv.run(w["pair_id"], w["start"], w["end"], []), sort_keys=True, ensure_ascii=False)
    add(b, "повторный вызов даёт тот же ответ побайтно", a == a2, 2)
    b["verdict"] = "PASS" if all(x["pass"] for x in b["checks"]) else "FAIL"
    b["recorded"] = rec
    return b


# ----------------------------------------------------------------------------- страница

def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


NUM_RE = re.compile(r'class="num"\s+data-src="([^"]+)"[^>]*>([^<]*)<')


def parse_shown(text):
    t = text.replace("≈", "").replace("−", "-").replace(" ", "").replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        f = Fraction(t)
    except ValueError:
        return None, None
    dec = len(t.split(".")[1]) if "." in t else 0
    return f, dec


def close_to_shown(shown, dec, true):
    return abs(shown - Fraction(true)) <= Fraction(1, 2 * 10 ** dec) + Fraction(1, 10 ** 12)


def get_page(port, q):
    url = f"http://127.0.0.1:{port}/view/workbench?{q}"
    try:
        with urllib.request.urlopen(url, timeout=120) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def resolve(doc, path):
    x = doc
    for part in path.split("."):
        x = x[int(part)] if isinstance(x, list) else x[part]
    return x


def run_page(inv, root):
    exp = load("f4.json")
    b = block("page")
    port = free_port()
    env = dict(os.environ, PYTHONPATH=str(root))
    srv = subprocess.Popen([sys.executable, "-m", "mc_demo.serve", "--port", str(port), "--no-journal", "--quiet"], cwd=str(root), env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rows, mism_n = [], 0
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3).read(10)
                break
            except Exception:  # noqa: BLE001
                time.sleep(1)
        else:
            raise SystemExit("сервер не поднялся")
        cases = [dict(p) for p in exp["page"]]
        for p in cases:
            q = f"w.fn=inv&w.pair={p['pair_id']}&w.len={p['len']}&w.end={p['end']}"
            status, html = get_page(port, q)
            if status != 200:
                rows.append({"pair": p["pair_id"], "len": p["len"], "end": p["end"], "http": status, "numbers_on_page": 0, "checked": 1,
                             "bad": [{"src": "json:http", "why": f"страница вернула {status}: {html[:200]}"}]})
                mism_n += 1
                continue
            r = inv.run(p["pair_id"], p["start"], p["end"], [])
            doc = {k: v for k, v in r.items() if k != "output"}
            nums = NUM_RE.findall(html)
            byid = {}
            for src, shown in nums:
                byid.setdefault(src, []).append(shown)
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
            row = {"pair": p["pair_id"], "len": p["len"], "end": p["end"], "http": status, "numbers_on_page": len(nums), "checked": 0, "bad": []}
            # 1. числа с путём в результате функции
            for src, shown in nums:
                if src.startswith("json:wbinv:"):
                    path = src[len("json:wbinv:"):]
                    try:
                        val = resolve(doc, path)
                    except (KeyError, IndexError, ValueError, TypeError):
                        row["bad"].append({"src": src, "shown": shown, "why": "пути нет в результате функции"})
                        continue
                    f, dec = parse_shown(shown)
                    row["checked"] += 1
                    if f is None or isinstance(val, bool) or not close_to_shown(f, dec, val):
                        row["bad"].append({"src": src, "shown": shown, "function_value": val})
            # 2. наблюдения и изменения: страница = мой пересчёт из сырого файла
            wants = {}
            for kind, mid in (("price", "retail_price"), ("input", "upstream_cost")):
                e = p["expected"][kind]
                wants[f"obs_{mid}_t0"] = Fraction(e["v0"])
                wants[f"obs_{mid}_t1"] = Fraction(e["v1"])
                wants[f"calc_{mid}_change"] = Fraction(e["pct"]["fraction"])
            for src, want in wants.items():
                got = byid.get(src)
                row["checked"] += 1
                if not got:
                    row["bad"].append({"src": src, "why": "числа нет на странице"})
                    continue
                f, dec = parse_shown(got[0])
                if f is None or not close_to_shown(f, dec, want):
                    row["bad"].append({"src": src, "shown": got[0], "expected": float(want)})
            # 3. исходы (подписи)
            for kind, mid in (("price", "retail_price"), ("input", "upstream_cost")):
                m = re.search(rf"calc_\s*{mid.split('_')[0]}_\s*{mid.split('_')[1]}_\s*change\s+\S+\s+((?:(?:up|flat|down)\s*,?\s*)+)", text)
                got = sorted(re.findall(r"up|flat|down", m.group(1))) if m else None
                row["checked"] += 1
                if got != sorted(p["expected"][kind]["labels"]):
                    row["bad"].append({"labels_of": mid, "shown": got, "expected": p["expected"][kind]["labels"]})
            rows.append(row)
            mism_n += len(row["bad"])
        # введённое число: страница = функция = мой пересчёт
        s0, e0 = cases[0]["start"], cases[0]["end"]
        pid, ln = cases[0]["pair_id"], cases[0]["len"]
        q = f"w.fn=inv&w.pair={pid}&w.len={ln}&w.end={e0}&w.volume=1&w.volume0=1200&w.volume1=1100"
        status, html = get_page(port, q)
        nums = dict((s, t) for s, t in NUM_RE.findall(html))
        want = Fraction(1100 - 1200, 1200) * 100
        got = nums.get("calc_sales_volume_change")
        f, dec = parse_shown(got) if got else (None, None)
        ok_v = got is not None and f is not None and close_to_shown(f, dec, want)
        extra = {"case": "введён объём 1200 -> 1100", "http": status, "shown": got, "expected": float(want), "ok": ok_v}
        # одно число из двух: страница не передаёт числа ядру
        q2 = f"w.fn=inv&w.pair={pid}&w.len={ln}&w.end={e0}&w.volume=1&w.volume0=1200"
        status2, html2 = get_page(port, q2)
        n2 = dict((s, t) for s, t in NUM_RE.findall(html2))
        extra2 = {"case": "одно число из двух", "http": status2, "volume_change_shown": n2.get("calc_sales_volume_change"),
                  "ok": status2 == 200 and "calc_sales_volume_change" not in n2}
        # число без отметки: страница отказывает запросу (400)
        try:
            st3, _ = get_page(port, f"w.fn=inv&w.pair={pid}&w.len={ln}&w.end={e0}&w.volume0=1200&w.volume1=1100")
        except urllib.error.HTTPError as e:
            st3 = e.code
        extra3 = {"case": "числа без отметки", "http": st3, "ok": st3 == 400}
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=15)
        except subprocess.TimeoutExpired:
            srv.kill()
            srv.wait()
    add(b, "страница = функция = мой пересчёт: числа с источником json:wbinv:* равны значению в результате функции (до показанных знаков)",
        all(not r["bad"] or all("src" not in x or not x["src"].startswith("json:") for x in r["bad"]) for r in rows), sum(r["checked"] for r in rows))
    add(b, "страница = мой пересчёт из сырого файла: значения наблюдений, изменения цены товара и входа (до показанных знаков)",
        all(not any(x.get("src", "").startswith(("obs_", "calc_")) for x in r["bad"]) for r in rows), len(rows) * 6)
    add(b, "страница: подписи исхода = множество по объявленному правилу", all(not any("labels_of" in x for x in r["bad"]) for r in rows), len(rows) * 2)
    add(b, "страница: введённое число (объём 1200 -> 1100) показано как мой пересчёт", ok_v, 1)
    add(b, "страница: одно число из двух не доходит до ядра (изменения объёма нет)", extra2["ok"], 1)
    add(b, "страница: числа без отметки — отказ запроса 400", extra3["ok"], 1)
    for r in rows:
        for x in r["bad"]:
            mism(b, "page", {"window": [r["pair"], r["len"], r["end"]], **x})
    b["verdict"] = "PASS" if all(x["pass"] for x in b["checks"]) else "FAIL"
    b["recorded"] = {"windows": rows, "entered": extra, "one_of_two": extra2, "no_mark": extra3,
                     "server": "python -m mc_demo.serve --port <свободный> --no-journal --quiet; остановлен скриптом"}
    return b


def main():
    verify_manifest()
    root, head, how = product_root()
    sys.path.insert(0, str(root))
    inv = importlib.import_module("mc_mvp.investigate")
    out = {"product": {"root_how": how, "git_ref": PRODUCT_REF, "commit": head, "investigate_sha256": L.sha256_file(root / "mc_mvp/investigate.py"),
                       "workbench_sha256": L.sha256_file(root / "mc_demo/workbench.py")},
           "blocks": {}}
    out["blocks"]["F4"] = run_f4(inv)
    out["blocks"]["page"] = run_page(inv, root)
    for k, b in out["blocks"].items():
        print(k, b["verdict"], sum(c["pass"] for c in b["checks"]), "/", len(b["checks"]), "несовпадений:", len(b["mismatches"]))
    RESULTS3.write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
