"""Публичный кандидат без приватной истории: один коммит из чистого HEAD integration. Ничего не публикуется.

    python scripts/build_public_candidate.py [--repo <integration>] [--out <каталог кандидата>] [--raw <сырой файл>]

  1. git archive HEAD репозитория integration -> новый git-репозиторий (<корень>/out/public_candidate) с ОДНИМ коммитом:
     без родителей, без remote, автор и сообщение нейтральные, ссылок на приватную историю нет; в сеть ничего не уходит;
  2. скан всех файлов кандидата сканером scripts/build_defense_pkg.py: значения контактных полей сырого файла (имя
     ответственного, телефон по цифрам в любой записи, почта), сам сырой файл по имени и sha256, закрытые пути (private),
     абсолютные пути, шаблоны почты и телефона; сканируются также автор и сообщение коммита кандидата;
  3. отдельно — по ПРИВАТНОЙ истории integration (все ветки): какие коммиты содержат контактные значения сырого файла
     (только короткие хеши, без значений), был ли сырой файл когда-либо закоммичен (по имени и по blob);
  4. evidence/mvp/integration/public_candidate_<head>.json.
Приватная история не публикуется и не изменяется; публикация кандидата — решение владельца.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
ROOT = REPO.parents[1]

spec = importlib.util.spec_from_file_location("build_defense_pkg", HERE / "build_defense_pkg.py")
bdp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bdp)

NEUTRAL = {"GIT_AUTHOR_NAME": "MARKET COMMAND", "GIT_AUTHOR_EMAIL": "noreply@example.invalid",
           "GIT_COMMITTER_NAME": "MARKET COMMAND", "GIT_COMMITTER_EMAIL": "noreply@example.invalid",
           "GIT_AUTHOR_DATE": "2026-11-29T00:00:00+00:00", "GIT_COMMITTER_DATE": "2026-11-29T00:00:00+00:00"}
MESSAGE = "MARKET COMMAND: публичный кандидат (один коммит из чистого дерева)"


def git(repo: Path, *args, env=None, check=True, **kw):
    e = {**os.environ, **(env or {})}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=e, check=check, **kw)


def phone_regex(digits: str) -> str:
    """ERE для номера: те же цифры, между ними до трёх нецифровых символов (пробелы, скобки, дефисы)."""
    return "[^0-9]{0,3}".join(digits)


def raw_contacts(raw: Path | None) -> dict[str, list[str]]:
    if raw is None or not raw.is_file():
        return {}
    out: dict[str, list[str]] = {"phone_digits": [], "email": [], "officer_name": []}
    for e in json.loads(raw.read_text(encoding="utf-8"))[0]["metadata"]:
        n = e.get("name_en")
        for k, v in e.items():
            if not k.startswith("value_") or not isinstance(v, str) or len(v.strip()) < 5:
                continue
            v = v.strip()
            if n == "Phone number :":
                d = re.sub(r"\D", "", v)
                if len(d) >= 9:
                    out["phone_digits"] += [d, d[-9:]]
            elif n == "Email":
                out["email"].append(v)
            elif n == "Responsible officer name":
                out["officer_name"].append(v)
    return {k: sorted(set(v)) for k, v in out.items()}


def history_scan(repo: Path, raw: Path | None) -> dict:
    """Какие коммиты приватной истории (все ветки) содержат контактные значения сырого файла; без значений в отчёте."""
    contacts = raw_contacts(raw)
    commits = git(repo, "rev-list", "--all").stdout.split()
    short = {c: c[:8] for c in commits}
    res: dict = {"commits_total": len(commits), "raw_file_available": bool(contacts), "by_field": {}}
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    for field, values in contacts.items():
        pats = [phone_regex(v) for v in values] if field == "phone_digits" else [re.escape(v) for v in values]
        hits = []
        for c in commits:
            r = subprocess.run(["git", "-C", str(repo), "grep", "-q", "-I", "-E", *sum((["-e", p] for p in pats), []), c],
                               capture_output=True)
            if r.returncode == 0:
                hits.append(short[c])
        res["by_field"][field] = {"commits_containing": len(hits), "short_hashes": hits,
                                  "in_current_head": head[:8] in hits}
    any_hits = sorted({h for f in res["by_field"].values() for h in f["short_hashes"]})
    res["commits_containing_any_contact_field"] = {"count": len(any_hits), "short_hashes": any_hits}
    # сырой файл в истории: по имени пути и по blob
    named = git(repo, "log", "--all", "--format=%h", "--", "data/raw/*/sdmx_data_*.json", "*sdmx_data_*.json").stdout.split()
    by_blob = []
    if raw and raw.is_file():
        blob = git(repo, "hash-object", str(raw)).stdout.strip()
        by_blob = git(repo, "log", "--all", "--format=%h", f"--find-object={blob}").stdout.split()
    res["raw_file_ever_committed"] = {"by_path_commits": sorted(set(named)), "by_blob_commits": sorted(set(by_blob))}
    return res


def main() -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--repo", default=str(ROOT / "ws" / "integration"))
    ap.add_argument("--out", default=str(ROOT / "out" / "public_candidate"))
    ap.add_argument("--raw", default=None)
    a = ap.parse_args()
    repo, out = Path(a.repo), Path(a.out)
    T0 = time.monotonic()
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    raw = Path(a.raw) if a.raw else next(iter((repo / "data/raw").glob("*/sdmx_data_*.json")), None)
    if out.exists():
        if out.name != "public_candidate":
            print("каталог кандидата должен называться public_candidate", file=sys.stderr)
            return 2
        shutil.rmtree(out)
    out.mkdir(parents=True)
    arc = subprocess.Popen(["git", "-C", str(repo), "archive", "--format=tar", "HEAD"], stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(out)], stdin=arc.stdout, check=True)
    arc.stdout.close()
    if arc.wait():
        return 2
    git(out, "init", "-q", "-b", "main")
    git(out, "config", "user.name", "MARKET COMMAND")
    git(out, "config", "user.email", "noreply@example.invalid")
    git(out, "add", "-A")
    git(out, "commit", "-q", "--no-gpg-sign", "-m", MESSAGE, env=NEUTRAL)

    files = sorted(p for p in out.rglob("*") if p.is_file() and ".git" not in p.relative_to(out).parts)
    lines = [f"{bdp.sha256(p)}  ./{p.relative_to(out).as_posix()}" for p in files]
    scanner = bdp.scan(out, lines, raw)
    scanner["selftest"] = bdp.scanner_selftest(raw)
    if not scanner["selftest"]["ok"]:
        scanner["findings"].append({"kind": "scanner_selftest_failed", "file": "-"})
    # метаданные самого коммита тоже сканируются
    meta = git(out, "log", "-1", "--format=%an%n%ae%n%cn%n%ce%n%B").stdout.encode()
    commit_meta_hits = [k for k, rx in (("email", bdp.EMAIL), ("phone", bdp.PHONE), ("abs_path", bdp.ABS_PATH)) if rx.search(meta)
                        and not (k == "email" and bdp.EMAIL_OK.match(rx.search(meta).group(0)))]
    commits = git(out, "rev-list", "--count", "HEAD").stdout.strip()
    parents = git(out, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()
    remotes = git(out, "remote").stdout.split()
    refs = git(out, "for-each-ref", "--format=%(refname)").stdout.split()
    obj_count = git(out, "count-objects", "-v").stdout
    history = history_scan(repo, raw)
    result = {
        "head_of_private_integration": head, "candidate_dir_name": out.name, "candidate_commit": git(out, "rev-parse", "HEAD").stdout.strip(),
        "candidate_history": {"commits": int(commits), "parents_of_commit": len(parents) - 1, "remotes": remotes, "refs": refs,
                              "author_and_message_neutral": not commit_meta_hits, "commit_meta_findings": commit_meta_hits},
        "files": len(files), "files_manifest_sha256": hashlib.sha256("\n".join(lines).encode()).hexdigest(),
        "file_list": [{"path": l.split("  ./", 1)[1], "sha256": l.split("  ./", 1)[0]} for l in lines],
        "scanner": scanner, "private_history_integration": history,
        "network": "не использовалась: git init/commit локально, remote нет, push не выполнялся",
        "note": "кандидат не опубликован; приватная история не изменялась. В отчёте только короткие хеши коммитов, значений контактов нет.",
        "total_seconds": round(time.monotonic() - T0, 2),
    }
    ok = (not scanner["findings"] and int(commits) == 1 and len(parents) == 1 and not remotes and not commit_meta_hits
          and scanner["raw_file_available_for_contact_scan"])
    result["ok"] = ok
    ev = REPO / "evidence/mvp/integration"
    ev.mkdir(parents=True, exist_ok=True)
    (ev / f"public_candidate_{head[:10]}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    anyc = history["commits_containing_any_contact_field"]["count"]
    print(f"public_candidate: {'OK' if ok else 'FAIL'}; head {head[:10]}; файлов {len(files)}; находок {len(scanner['findings'])}; "
          f"коммитов в кандидате {commits}; в приватной истории с контактами {anyc} из {history['commits_total']}; {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
