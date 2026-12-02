"""W7, T-W7-5, добавка: F3 под новым правилом семьи (ожидания expectations5/f3_new.json) и перепроверка D12, D13 после T-FIX-1.
Проверяемый код импортируется только здесь, в момент вызова. sha256 ожиданий сверяются по манифесту."""
from __future__ import annotations

import importlib
import importlib.util
import json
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


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
L = _sib("w7lib")
X = _sib("expect5")
C5 = _sib("compare5")
C4 = _sib("compare4")
RESULTS5D = L.EVID / "results5d.json"


def pub(mod, fn):
    return getattr(importlib.import_module(f"mc_mvp.{mod}"), fn)


def holm(ps):
    return C5.holm_frac(ps)


def close(a, b, tol=1.5e-9):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


def run_f3_new():
    exp = json.loads((X.EXP5 / "f3_new.json").read_text(encoding="utf-8"))
    b = C5.block("F3 новое правило семьи")
    c = C5.Counter(b)
    run, run_all = pub("screening_live", "run"), pub("screening_live", "run_all")
    cat = {p["id"]: (p["input_id"], p["output_id"]) for p in pub("catalog", "pairs")()}
    alpha = exp["config"]["alpha"]
    by_key = {}
    for r in exp["runs"]:
        i_id, o_id = cat[r["pair_id"]]
        out = run(i_id, o_id, r["start"], r["end"])
        by_key[(r["pair_id"], r["start"], r["end"])] = out
        tag = {"pair": r["pair_id"], "start": r["start"], "end": r["end"], "family": r["family"]}
        prm = (out.get("provenance") or {}).get("params") or {}
        c.t("f_hash", prm.get("core_input_sha256") == r["input_sha256"], {**tag, "mine": r["input_sha256"], "product": prm.get("core_input_sha256")})
        h = out.get("holm") or {}
        ids = [m["pair_id"] for m in h.get("members", [])]
        c.t("f_family", ids == r["family_ids"] and h.get("family_size") == r["family_size"], {**tag, "mine": r["family_ids"], "product": ids, "size": h.get("family_size")})
        st, e = out.get("statistics") or {}, r["stats"]
        c.t("f_counts", (st.get("n_months_used"), st.get("n_input_up"), st.get("n_input_down")) == (e["n_used"], e["n_input_up"], e["n_input_down"]),
            {**tag, "mine": [e["n_used"], e["n_input_up"], e["n_input_down"]], "product": [st.get("n_months_used"), st.get("n_input_up"), st.get("n_input_down")]})
        reasons = ((out.get("refusal_reason") or {}).get("reasons")) or []
        c.t("f_insufficient", (out.get("status") == "refused") == bool(e["reasons"]) and (not e["reasons"] or sorted(reasons) == sorted(e["reasons"])),
            {**tag, "mine": e["reasons"], "status": out.get("status"), "reasons": reasons})
        members = h.get("members", [])
        ps = [m["p_value"] for m in members]
        adj = holm([None if p is None else Fraction(repr(p)) for p in ps])
        ok = len(members) == len(adj) and all((m["p_adjusted"] is None) == (a is None) and (a is None or close(m["p_adjusted"], a)) for m, a in zip(members, adj))
        c.t("f_holm", ok, {**tag, "p": ps, "p_adj": [m["p_adjusted"] for m in members], "mine": [None if a is None else float(a) for a in adj]})
        if members:
            pos = r["family_ids"].index(r["pair_id"])
            sel = members[pos]
            c.t("f_selected_row", out.get("p_value") == sel["p_value"] and out.get("p_adjusted") == sel["p_adjusted"], {**tag, "p": out.get("p_value"), "member": sel})
            if sel["p_adjusted"] is not None and out.get("status") in ("signal", "no_signal"):
                c.t("f_status", out["status"] == ("signal" if sel["p_adjusted"] <= alpha else "no_signal"), {**tag, "status": out["status"], "p_adj": sel["p_adjusted"]})
    # обзор run_all
    for (s, e) in [tuple(w) for w in exp["windows"]]:
        ov = run_all(s, e)
        tag = {"window": [s, e]}
        c.t("o_status", ov.get("status") == "ok", {**tag, "status": ov.get("status"), "reason": ov.get("refusal_reason")})
        if ov.get("status") != "ok":
            continue
        rows = {r["pair_id"]: r for r in ov["rows"]}
        c.t("o_rows", len(rows) == exp["table_size"] == len(ov["rows"]), {**tag, "rows": len(ov["rows"]), "mine": exp["table_size"]})
        fam_doc = {f["id"]: f for f in ov["families"]}
        c.t("o_families", fam_doc.get("w9_declared", {}).get("members") == exp["declared_ids"] and fam_doc.get("econ_declared", {}).get("members") == exp["econ_ids"]
            and fam_doc["w9_declared"]["size"] == 7 and fam_doc["econ_declared"]["size"] == 10, {**tag, "families": {k: [v["size"], v["members"]] for k, v in fam_doc.items()}})
        mine = {r["pair_id"]: r for r in exp["runs"] if (r["start"], r["end"]) == (s, e)}
        ph = (ov["provenance"] or {}).get("params", {}).get("core_input_sha256", {})
        fam_hash = {}
        for r in mine.values():
            fam_hash[r["family"]] = r["input_sha256"]
        c.t("o_family_hashes", ph == {k: v for k, v in fam_hash.items()}, {**tag, "mine": fam_hash, "product": ph})
        ps_all, ids_order = [], []
        for pid, r in mine.items():
            row = rows.get(pid)
            if row is None:
                c.t("o_row_present", False, {**tag, "pair": pid})
                continue
            e_ = r["stats"]
            c.t("o_row_counts", (row["n_months_used"], row["n_input_up"], row["n_input_down"]) == (e_["n_used"], e_["n_input_up"], e_["n_input_down"]),
                {**tag, "pair": pid, "mine": [e_["n_used"], e_["n_input_up"], e_["n_input_down"]], "row": [row["n_months_used"], row["n_input_up"], row["n_input_down"]]})
            c.t("o_row_family", row["family"] == r["family"] and row["family_size"] == r["family_size"], {**tag, "pair": pid, "mine": [r["family"], r["family_size"]], "row": [row["family"], row["family_size"]]})
            c.t("o_row_refused", (row["status"] == "refused") == bool(e_["reasons"]), {**tag, "pair": pid, "mine": e_["reasons"], "status": row["status"]})
            single = by_key[(pid, s, e)]
            c.t("o_p_equals_single_run", row["p_value"] == single.get("p_value") and row["p_holm"] == single.get("p_adjusted"),
                {**tag, "pair": pid, "row": [row["p_value"], row["p_holm"]], "single": [single.get("p_value"), single.get("p_adjusted")]})
        # Холм по всем 17: m = 17, пары без p занимают место
        order = list(rows)
        tab = [None if rows[p]["p_value"] is None else Fraction(repr(rows[p]["p_value"])) for p in order]
        adj = holm(tab)
        okt = ov["table_wide"]["size"] == exp["table_size"]
        for p, a in zip(order, adj):
            v = rows[p]["p_holm_table"]
            okt = okt and ((v is None) == (a is None)) and (a is None or close(v, a))
        c.t("o_table_holm", okt, {**tag, "size": ov["table_wide"]["size"], "product": [rows[p]["p_holm_table"] for p in order], "mine": [None if a is None else float(a) for a in adj]})
    c.flush({"f_hash": "F3: вход ядра (core_input_sha256) = мой sha256 входа для семьи по новому правилу", "f_family": "F3: состав и размер семьи (7 для объявленных, 10 для пар экономиста)",
             "f_counts": "F3: пригодные месяцы, рост и падение цены входа = мой пересчёт", "f_insufficient": "F3: нехватка данных: отказ и причины = мои",
             "f_holm": "F3: p с поправкой Холма у всех членов семьи = моя арифметика (m включает пары без p)", "f_selected_row": "F3: p и p с поправкой выбранной пары = её строка в семье",
             "f_status": "F3: статус = signal, если p с поправкой <= 0.05, иначе no_signal",
             "o_status": "run_all: ответ ok", "o_rows": "run_all: 17 строк", "o_families": "run_all: семьи 7 и 10 (состав и порядок)", "o_family_hashes": "run_all: вход ядра по семьям = мой sha256",
             "o_row_counts": "run_all: счётчики месяцев строки = мой пересчёт", "o_row_family": "run_all: семья и её размер у строки", "o_row_refused": "run_all: refused тогда и только тогда, когда данных не хватает (по моему подсчёту)",
             "o_p_equals_single_run": "run_all: p и p с Холмом строки = результат run() по этой паре (SPEC 8.2)", "o_table_holm": "run_all: p_holm_table = Холм по всем 17 (m = 17, пары без p занимают место)",
             "o_row_present": "run_all: строка пары есть"})
    b["verdict"] = "PASS" if all(x["pass"] for x in b["checks"]) else "FAIL"
    return b


def d12_d13():
    build = pub("case_file", "build")
    inv = pub("investigate", "run")
    out = {}
    cases = {"fn_list": [{"fn": ["econ.note"], "request": {}, "result": {}}], "fn_dict": [{"fn": {"a": 1}, "request": {}, "result": {}}],
             "fn_list_in_second_step": [{"fn": "econ.note", "request": {}, "result": {"status": "ok"}}, {"fn": ["x"], "request": {}, "result": {}}]}
    d12 = []
    for name, sess in cases.items():
        try:
            html, bundle = build(sess)
            ok = bundle["status"] == "refused" and html == "" and bool(bundle.get("refusal_reason")) and bundle.get("step_index") == (1 if name.endswith("second_step") else 0)
            d12.append({"case": name, "ok": ok, "status": bundle["status"], "step_index": bundle.get("step_index"), "reason": bundle.get("refusal_reason")})
        except Exception as exc:  # noqa: BLE001
            d12.append({"case": name, "ok": False, "exception": f"{type(exc).__name__}: {exc}"})
    out["D12"] = d12
    r = inv("no_such_pair", "2021-10", "2022-10", [])
    obs = ((r.get("provenance") or {}).get("inputs") or {}).get("observations")
    disk = L.sha256_file(L.REPO / obs["path"]) if isinstance(obs, dict) and isinstance(obs.get("path"), str) and (L.REPO / obs["path"]).is_file() else None
    html, bundle = build([{"fn": "investigate.run", "request": {"pair_id": "no_such_pair"}, "result": r}])
    root, _ = C4.parse_html(html)
    cells = []
    for t in root.find("table"):
        for row in C4.rows_of(t):
            if row and row[0] == "observations":
                cells.append(row)
    out["D13"] = {"provenance_observations": obs, "disk_sha256": disk, "html_row": cells, "literal_R7_sha_equals_disk": isinstance(obs, dict) and obs.get("sha256") == disk,
                  "explicit_not_read_marker_in_provenance": isinstance(obs, dict) and any(isinstance(v, str) and "не чита" in v for v in obs.values()),
                  "explicit_not_read_marker_in_html": any("не чита" in " ".join(x) for x in cells)}
    return out


def main():
    C5.verify_manifest()
    b = run_f3_new()
    d = d12_d13()
    RESULTS5D.write_text(json.dumps({"F3_new": b, "recheck": d}, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print("F3_new", b["verdict"], sum(c["pass"] for c in b["checks"]), "/", len(b["checks"]), "несовпадений:", len(b["mismatches"]))
    print("D12", [x["ok"] for x in d["D12"]], "D13", json.dumps(d["D13"], ensure_ascii=False)[:600])


if __name__ == "__main__":
    main()
