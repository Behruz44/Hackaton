"""W7, T-W7-7b: запускается питоном ПАКЕТА (его .venv) внутри `unshare -n`, из каталога market-command: вызывает функции пакета по готовым формам."""
import importlib
import json
import sys


def summ(r):
    if not isinstance(r, dict):
        return None
    v = r.get("verdict")
    j = r.get("journal") or {}
    return {"status": r.get("status"), "definite": r.get("definite"), "journal_verified": r.get("journal_verified"),
            "pre": {p["name"]: p["status"] for p in (r.get("preconditions") or []) if isinstance(p, dict)},
            "verdict_status": v.get("status") if isinstance(v, dict) else None, "journal_provided": j.get("provided"),
            "refusal_field": r.get("refusal_field"), "refusal_reason": r.get("refusal_reason")}


def main():
    cases = json.load(open(sys.argv[1], encoding="utf-8"))
    mc = importlib.import_module("mc_mvp")
    bl = importlib.import_module("mc_mvp.blindspot_live")
    cl = importlib.import_module("mc_mvp.claims_live")
    out = {"version": mc.VERSION, "has_protocol_journal": "protocol_journal" in getattr(bl, "FIELD_NAMES", ()) or "protocol_journal" in open(bl.__file__, encoding="utf-8").read(), "f6": {}, "f5": {}}
    for cid, form in cases["f6"].items():
        try:
            out["f6"][cid] = summ(bl.check(form))
        except Exception as e:  # noqa: BLE001
            out["f6"][cid] = {"exception": f"{type(e).__name__}: {str(e)[:200]}"}
    for cid, form in cases["f5"].items():
        try:
            out["f5"][cid] = summ(cl.check(form))
        except Exception as e:  # noqa: BLE001
            out["f5"][cid] = {"exception": f"{type(e).__name__}: {str(e)[:200]}"}
    json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)


main()
