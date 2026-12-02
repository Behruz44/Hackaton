"""python -m mc_verify.delivery evidence/w7/<файл>_delivery.json

Обновляет в файле поставки хеши кода и выходных файлов и сведения о пересчёте W2 (пути — относительно
корня рабочего каталога). Абсолютные пути машины в файлы доказательств не пишутся.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _sha(rel):
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def refresh(path):
    p = ROOT / path if not Path(path).is_absolute() else Path(path)
    d = json.loads(p.read_text(encoding="utf-8"))
    if "code_files_sha256" in d:
        d["code_files_sha256"] = {str(x.relative_to(ROOT)): _sha(x.relative_to(ROOT)) for x in sorted((ROOT / "mc_verify").rglob("*.py"))}
    if "output_files_sha256" in d:
        d["output_files_sha256"] = {f: _sha(f) for f in d["output_files_sha256"] if (ROOT / f).exists()}
    ev = ROOT / "evidence" / "w7" / "eval_recalc.json"
    for c in d.get("checked", []):
        if c.get("command") == "python -m mc_verify.eval_recalc" and ev.exists():
            e = json.loads(ev.read_text(encoding="utf-8"))
            c["inputs_sha256"], c["summary"] = e["inputs"], e["summary"]
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    for a in sys.argv[1:]:
        refresh(a)
