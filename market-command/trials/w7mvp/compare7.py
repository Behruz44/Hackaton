"""W7, T-W7-7: мой сканер пакета (не build_defense_pkg.py) и проверки запущенного пакета по HTTP. Не импортирует mc_*."""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import zipfile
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
X7 = _sib("expect7")
CC = _sib("compare")
ABS = re.compile(r"(?<![\w.:/\\-])/(?:home|root|tmp|Users|mnt|opt|srv|var)/|(?<![A-Za-z])[A-Za-z]:\\\\")
# названия закрытых проектов владельца собраны из частей, чтобы не писать их целиком в коде
_DENY = json.loads((L.REPO / "protocol" / "isolation_denylist.json").read_text(encoding="utf-8"))["entries"]


def _norm(b: bytes) -> bytes:
    return b.lower().replace(b"_", b"-")


def closed_hit(data, entries=None) -> bool:
    """Запрещённые названия по длине, сумме и sha256 (названий в коде нет)."""
    t = _norm(data.encode("utf-8") if isinstance(data, str) else data)
    pre = [0]
    for ch in t:
        pre.append(pre[-1] + ch)
    for e in (_DENY if entries is None else entries):
        n, tg = e["length"], e["sum"]
        for i in range(len(t) - n + 1):
            if pre[i + n] - pre[i] == tg and hashlib.sha256(t[i:i + n]).hexdigest() == e["sha256"]:
                return True
    return False


def closed_selftest() -> bool:
    term = "synthetic" + "_leak" + "-term"
    t = _norm(term.encode())
    ent = [{"length": len(t), "sum": sum(t), "sha256": hashlib.sha256(t).hexdigest()}]
    return closed_hit("x " + term + " y", ent) and closed_hit("SYNTHETIC-LEAK_TERM", ent) and not closed_hit("clean text", ent) and bool(_DENY)
PRIV = re.compile(r"private", re.I)


def ctx(text, m):
    a, b = max(0, m.start() - 40), min(len(text), m.end() + 60)
    t = re.sub(r"\s+", " ", text[a:b])
    return re.sub(r"/(home|root|tmp|Users|mnt|opt|srv|var)/", r"<\1>/", t)    # префикс помечен, чтобы отчёт не содержал абсолютных путей


def token_kinds(text, tokens):
    """Только вид совпавшего значения (число знаков, цифры или буквы, число совпадений); само значение не возвращается."""
    out = []
    low = text.casefold()
    nod = re.sub(r"\D", "", text)
    for t in tokens:
        n = (nod.count(t) if t.isdigit() else low.count(t.casefold()))
        if n:
            out.append({"len": len(t), "digits": t.isdigit(), "matches": n})
    return out


def blobs(label, data, depth=0):
    """Содержимое файла и вложенных архивов (в памяти)."""
    yield label, data
    if depth >= 2:
        return
    try:
        if label.endswith((".whl", ".zip")):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for n in z.namelist():
                    if not n.endswith("/"):
                        yield from blobs(label + "!" + n, z.read(n), depth + 1)
        elif label.endswith(".gz"):
            yield from blobs(label + "!gunzip", gzip.decompress(data), depth + 1)
    except (zipfile.BadZipFile, OSError, EOFError):
        yield label + "!unreadable", b""


def scan_tree(root: Path, raw_sha: str, tokens):
    f = {k: [] for k in ("S1_raw_by_sha256", "S2_raw_by_name", "S3_contact_values", "S4_private", "S5_abs_paths", "S6_closed_projects", "S7_manifest")}
    third = {"private_in_wheels": [], "abs_paths_in_wheels": [], "contact_like_email_or_phone_count": 0}
    nfiles = 0
    manifest_lines = {}
    mf = root / "MANIFEST.sha256"
    if mf.is_file():
        for ln in mf.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.strip():
                h, _, p = ln.partition("  ")
                manifest_lines[p.strip().lstrip("*").removeprefix("./")] = h.strip()
    seen = set()
    for dp, dns, fns in os.walk(root, followlinks=False):
        for nm in dns + fns:
            rel = str((Path(dp) / nm).relative_to(root))
            low = rel.lower()
            if "sdmx_data" in low:
                f["S2_raw_by_name"].append(rel)
            if "private" in low:
                f["S4_private"].append(rel + " (имя)")
            if any(t.casefold() in low for t in tokens if not t.isdigit()):
                f["S3_contact_values"].append(rel + " (имя)")
            if closed_hit(low):
                f["S6_closed_projects"].append(rel + " (имя)")
        for nm in fns:
            p = Path(dp) / nm
            rel = str(p.relative_to(root))
            if p.is_symlink() or not p.is_file():
                continue
            nfiles += 1
            data = p.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            if sha == raw_sha:
                f["S1_raw_by_sha256"].append(rel)
            if rel != "MANIFEST.sha256":
                seen.add(rel)
                if rel not in manifest_lines:
                    f["S7_manifest"].append(rel + " (нет в манифесте)")
                elif manifest_lines[rel] != sha:
                    f["S7_manifest"].append(rel + " (sha256 не совпал)")
            in_wheels = rel.startswith("wheels/")
            for label, b in blobs(rel, data):
                text = b.decode("utf-8", "replace")
                texts = [text]
                if label.endswith(".json"):
                    try:
                        texts.append(json.dumps(json.loads(text), ensure_ascii=False))
                    except ValueError:
                        pass
                hit_tok = 0
                for t in texts:
                    h = CC.scan_text(t, tokens)
                    hit_tok += h["token"]
                    if label == rel or True:
                        third["contact_like_email_or_phone_count"] += h["email"] + h["phone_like"] if in_wheels else 0
                for t in tokens:
                    if not t.isdigit():
                        for enc in ("utf-16le", "cp1251"):
                            try:
                                if t.encode(enc) in b:
                                    hit_tok += 1
                            except UnicodeEncodeError:
                                pass
                if hit_tok:
                    f["S3_contact_values"].append({"file": label, "token_kinds": token_kinds(text, tokens)})
                m = PRIV.search(text)
                if m:
                    (third["private_in_wheels"] if in_wheels else f["S4_private"]).append(label if in_wheels else {"file": label, "ctx": ctx(text, m)})
                m = ABS.search(text)
                if m:
                    (third["abs_paths_in_wheels"] if in_wheels else f["S5_abs_paths"]).append(label if in_wheels else {"file": label, "ctx": ctx(text, m)})
                if closed_hit(text):
                    f["S6_closed_projects"].append(label)
    for rel in manifest_lines:
        if rel not in seen:
            f["S7_manifest"].append(rel + " (в манифесте, файла нет)")
    return {"files": nfiles, "manifest_entries": len(manifest_lines), "findings": f, "counts": {k: len(v) for k, v in f.items()}, "third_party_wheels": {
        "private_in_wheels": len(third["private_in_wheels"]), "private_in_wheels_files": sorted(set(third["private_in_wheels"]))[:20],
        "abs_paths_in_wheels": len(third["abs_paths_in_wheels"]), "abs_paths_in_wheels_files": sorted(set(third["abs_paths_in_wheels"]))[:20]}}
