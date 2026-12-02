"""Проверка документов скрининга на соответствие интерфейсу protocol/screening/INTERFACE.md (владелец W0).

Проверяется только то, что зафиксировано интерфейсом: состав обязательных полей, статусы, связь статуса с
числовыми полями, отметка «не является правовой оценкой», хеш содержимого. Метод расчёта здесь не проверяется.

    python scripts/screening_format.py <файл.json> [...]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mc_contracts.hashing import content_hash  # noqa: E402

STATUSES = {"signal", "no_signal", "insufficient_data"}
NUMERIC = ("cpt_up", "cpt_down", "asymmetry", "p_value", "p_adjusted")
SIGNAL_FIELDS = ("pair_id", "status", "n_months_used", "n_input_up", "n_input_down", "lag_k", *NUMERIC,
                 "explanation", "limits", "needed_data", "details")
SOURCE_FIELDS = ("name", "ref", "sha256", "viewed_before_declaration")


def is_screening(doc) -> bool:
    return isinstance(doc, dict) and isinstance(doc.get("schema"), str) and doc["schema"].startswith("mc_screen.")


def _next_month(m: str) -> str:
    y, mo = int(m[:4]), int(m[5:7])
    return f"{y + (mo == 12):04d}-{mo % 12 + 1:02d}"


def _source(doc, issues):
    src = doc.get("source")
    if not isinstance(src, dict) or any(k not in src for k in SOURCE_FIELDS):
        issues.append(f"source: обязательны поля {list(SOURCE_FIELDS)}")
    elif not isinstance(src["viewed_before_declaration"], bool):
        issues.append("source.viewed_before_declaration: должно быть true или false")
    if not isinstance(doc.get("synthetic"), bool):
        issues.append("synthetic: должно быть true или false")


def check_input(doc) -> list[str]:
    issues: list[str] = []
    _source(doc, issues)
    pairs = doc.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        return issues + ["pairs: непустой список пар"]
    seen = set()
    for i, p in enumerate(pairs):
        where = f"pairs[{i}]"
        if any(k not in p for k in ("pair_id", "output_name", "input_name", "months", "output_price", "input_price")):
            issues.append(f"{where}: не хватает обязательных полей")
            continue
        if p["pair_id"] in seen:
            issues.append(f"{where}: повтор pair_id {p['pair_id']}")
        seen.add(p["pair_id"])
        months = p["months"]
        if not (len(months) == len(p["output_price"]) == len(p["input_price"])) or not months:
            issues.append(f"{where}: months, output_price и input_price должны быть одной ненулевой длины")
            continue
        if any(_next_month(a) != b for a, b in zip(months, months[1:])):
            issues.append(f"{where}: months должны идти подряд без пропусков в календаре")
        for name in ("output_price", "input_price"):
            if any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0) for v in p[name]):
                issues.append(f"{where}.{name}: цена — положительное число или null")
    return issues


def check_signal(doc) -> list[str]:
    issues: list[str] = []
    _source(doc, issues)
    if doc.get("not_a_legal_finding") is not True:
        issues.append("not_a_legal_finding: должно быть true")
    proc = doc.get("procedure")
    if not isinstance(proc, dict) or any(not proc.get(k) for k in ("name", "version", "config_sha256")):
        issues.append("procedure: обязательны name, version, config_sha256")
    fam = doc.get("family")
    signals = doc.get("signals")
    if not isinstance(signals, list) or not signals:
        return issues + ["signals: непустой список"]
    if not isinstance(fam, dict) or fam.get("method") != "holm" or not isinstance(fam.get("alpha"), (int, float)):
        issues.append("family: обязательны alpha и method = holm")
    elif fam.get("size") != len(signals):
        issues.append(f"family.size = {fam.get('size')}, а пар в документе {len(signals)}: семейство — все пары запуска")
    if not isinstance(doc.get("input_sha256"), str) or not doc["input_sha256"].startswith("sha256:"):
        issues.append("input_sha256: строка вида sha256:…")
    for i, s in enumerate(signals):
        where = f"signals[{i}]({s.get('pair_id')})"
        missing = [k for k in SIGNAL_FIELDS if k not in s]
        if missing:
            issues.append(f"{where}: нет полей {missing}")
            continue
        if s["status"] not in STATUSES:
            issues.append(f"{where}: статус {s['status']!r} вне {sorted(STATUSES)}")
        if s["status"] == "insufficient_data" and any(s[k] is not None for k in NUMERIC):
            issues.append(f"{where}: при insufficient_data числовые поля должны быть null")
        if s["status"] in ("signal", "no_signal") and any(not isinstance(s[k], (int, float)) or isinstance(s[k], bool) for k in NUMERIC):
            issues.append(f"{where}: при статусе {s['status']} числовые поля обязательны")
        if s["status"] == "signal" and isinstance(fam, dict) and isinstance(s["p_adjusted"], (int, float)) \
                and isinstance(fam.get("alpha"), (int, float)) and s["p_adjusted"] > fam["alpha"]:
            issues.append(f"{where}: статус signal при p_adjusted = {s['p_adjusted']} выше уровня семейства {fam['alpha']}")
        if not s["limits"]:
            issues.append(f"{where}: ограничения сигнала не названы")
        if not isinstance(s["explanation"], dict) or any(k not in s["explanation"] for k in ("by_lag", "episodes", "text")):
            issues.append(f"{where}: explanation должно содержать by_lag, episodes, text")
    declared = doc.get("content_hash")
    body = {k: v for k, v in doc.items() if k != "content_hash"}
    if declared != content_hash(body):
        issues.append("content_hash не совпадает с содержимым документа")
    return issues


def check(doc) -> list[str]:
    schema = doc.get("schema")
    if schema == "mc_screen.input/0.1":
        return check_input(doc)
    if schema == "mc_screen.signal/0.1":
        return check_signal(doc)
    return [f"неизвестная схема {schema!r}"]


def main(argv: list[str] | None = None) -> int:
    bad = 0
    for name in (argv if argv is not None else sys.argv[1:]):
        issues = check(json.loads(Path(name).read_text(encoding="utf-8")))
        print(f"{name}: {'OK' if not issues else ''}")
        for i in issues:
            print("  -", i)
        bad += bool(issues)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
