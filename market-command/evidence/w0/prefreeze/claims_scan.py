"""W0, предзаморозочный аудит: решения владельца 1 (Q40) и 2 (Q44) в текстах и выходах продукта.

    cd <корень репозитория>
    python evidence/w0/prefreeze/claims_scan.py --out evidence/w0/prefreeze/claims_scan.json

Q40: ищутся заявления о достаточности (и необходимости) данных — «хватило бы», «без которых не решается»,
«изменят ответ» и их узбекские соответствия — и, для сравнения, разрешённая формулировка «может/могут дать».
Q44: (а) по всем реальным выходам ядра — нет ли определённого вердикта (resolved_within_limits);
(б) подписан ли показатель издержек как заместитель в записях реальных дел; (в) тексты, где цена входа
называется издержками без пометки. Поиск по шаблонам ловит только записанные шаблоны: это список мест, а не
доказательство отсутствия других формулировок.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

SCOPE = ("mc_demo", "mc_report", "mc_core/engine.py", "docs", "demo", "README.md", "mc_contracts/README.md",
         "mc_model/README.md", "handoffs", "evidence/w6/report_real", "evidence/w6/report_fixture", "evidence/w6/screens")
SKIP = ("/tests/", "__pycache__")
EXT = (".py", ".md", ".html", ".json", ".txt")

Q40 = [
    (r"[Чч]его хватило бы", "violates", "подпись списка M* или what_would_suffice как достаточного: по D5 набор «может дать» ответ, "
                                        "а не «хватит» (решение 1)"),
    (r"yetarli bo'lardi", "violates", "узбекская подпись «что было бы достаточно» — то же"),
    (r"без которых вопрос не решается", "violates", "заявление необходимости каждого измерения списка M*: по D6 член M* входит "
                                                    "хотя бы в один минимальный достаточный набор, но не обязательно необходим"),
    (r"ularsiz savol hal bo'lmaydigan", "violates", "узбекское соответствие — то же"),
    (r"без него нельзя ответить", "violates", "заголовок основания в проекте запроса сведений: заявление необходимости измерения"),
    (r"usiz javob berib bo'lmaydi", "violates", "узбекское соответствие — то же"),
    (r"изменят ответ", "violates", "презентация: «какие именно данные изменят ответ» — заявление достаточности"),
    (r"минимальный\s+достаточный набор|минимальн\w+ достаточн\w+ набор", "term",
     "термин контракта D5/D6 в тексте вердикта ядра; по-русски читается как «достаточно», определение — «существует исход»"),
    (r"может дать|могут дать|может определиться|может его дать|могут помочь|может помочь", "complies",
     "разрешённая форма: данные могут дать ответ"),
]
Q44_TEXT = [
    (r"Сигналы переноса издержек|сигналы переноса издержек", "label",
     "название экрана скрининга: вход скрининга — цена входа в магазинах (заместитель), а в названии — «издержки»"),
    (r"издержки, новый период|издержки, базовый период", "label",
     "роли входов функции pass_through называют вход «издержками»; pass_through есть только в синтетическом пакете"),
    (r"поведение продавцов изменилось|поведение изменилось", "context", "упоминание ответа «изменилось»: проверить, не вывод ли это на реальных данных"),
]


def tracked() -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.splitlines()
    return [f for f in out if f.startswith(SCOPE) and f.endswith(EXT) and not any(s in f for s in SKIP)]


def scan(files: list[str], rules: list) -> list[dict]:
    hits = []
    for rel in files:
        try:
            lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(lines, 1):
            comment = rel.endswith(".py") and line.lstrip().startswith("#")
            for pat, cls, why in rules:
                for m in re.finditer(pat, line):
                    if comment:
                        cls_here = "comment_only"
                    else:
                        cls_here = cls
                    s = max(0, m.start() - 90)
                    hits.append({"file": rel, "line": i, "class": cls_here, "pattern": pat,
                                 "text": line[s:m.end() + 90].strip(), "assessment": why})
    return hits


def real_outputs() -> dict:
    """Q44 (а), (б): все реальные выходы ядра в репозитории."""
    res = {"files": [], "determinate": [], "proxy_checks": []}
    for rel in sorted(str(p.relative_to(ROOT)) for p in (ROOT / "handoffs/w3").glob("real_*.json")):
        doc = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        for r in doc["records"]:
            if r["type"] == "verdict" and r["subject"]["type"] == "question":
                res["files"].append({"file": rel, "status": r["status"], "answer": r["answer"], "data_basis": r["data_basis"],
                                     "proxy_limit_in_limits": any("заместител" in x for x in r["limits"])})
                if r["status"] == "resolved_within_limits":
                    res["determinate"].append({"file": rel, "answer": r["answer"]})
            if r["type"] == "measurement" and r["variable"] == "upstream_cost":
                res["proxy_checks"].append({"file": rel, "measurement": r["id"], "indicator": r.get("indicator"),
                                            "description_says_proxy": "заместител" in r["description"]})
    rw = json.loads((ROOT / "evidence/integration/real_windows.json").read_text(encoding="utf-8"))
    res["integration_real_windows"] = {"file": "evidence/integration/real_windows.json", "windows": len(rw["rows"]),
                                       "by_status": rw["by_status"],
                                       "determinate": sum(r["status"] == "resolved_within_limits" for r in rw["rows"])}
    w3 = json.loads((ROOT / "evidence/w3/real_windows_0_3_0.json").read_text(encoding="utf-8"))
    res["w3_real_windows_two_modes"] = {"file": "evidence/w3/real_windows_0_3_0.json", "resolved_in_rules_mode": w3["resolved_in_rules_mode"],
                                        "distribution_counterfactual": w3["distribution"]["counterfactual"],
                                        "counterfactual_note": w3["modes"]["counterfactual"]}
    pairs = json.loads((ROOT / "mc_model/real_pairs.json").read_text(encoding="utf-8"))
    res["real_pairs_declares_proxy"] = {"file": "mc_model/real_pairs.json", "indicators": pairs.get("indicators"),
                                        "builder": "mc_model/real_case.py переносит indicators в запись измерения (rec['indicator'])"}
    br = json.loads((ROOT / "handoffs/w6/bundle_real.json").read_text(encoding="utf-8"))
    res["bundle_real_verdicts"] = [{"id": r["id"], "status": r["status"], "answer": r["answer"], "data_basis": r["data_basis"]}
                                   for r in br["records"] if r["type"] == "verdict"]
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    files = tracked()
    q40 = scan(files, Q40)
    q44 = scan(files, Q44_TEXT)
    out = {"tool": "evidence/w0/prefreeze/claims_scan.py", "method": __doc__.split("\n\n", 1)[1].strip(),
           "files_scanned": len(files), "scope": SCOPE,
           "q40": {"rules": [{"pattern": p, "class": c, "assessment": w} for p, c, w in Q40],
                   "counts": {c: sum(h["class"] == c for h in q40) for c in ("violates", "term", "complies", "comment_only")}, "hits": q40},
           "q44": {"real_outputs": real_outputs(),
                   "text_rules": [{"pattern": p, "class": c, "assessment": w} for p, c, w in Q44_TEXT],
                   "text_hits": q44}}
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("файлов", len(files), "Q40", out["q40"]["counts"])
    for h in q40:
        if h["class"] == "violates":
            print("  Q40", h["file"], h["line"], h["text"][:110])
    r = out["q44"]["real_outputs"]
    print("Q44 определённых: handoffs", len(r["determinate"]), "окна", r["integration_real_windows"]["determinate"],
          "режим правил", r["w3_real_windows_two_modes"]["resolved_in_rules_mode"])
    print("заместитель:", r["proxy_checks"], r["real_pairs_declares_proxy"]["indicators"])
    from collections import Counter
    print("Q44 тексты", Counter((h["class"], h["file"]) for h in q44).most_common(30))
    return 0


if __name__ == "__main__":
    sys.exit(main())
