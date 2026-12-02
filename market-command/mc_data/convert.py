"""Конвертер: строки плоского файла -> записи observation в передаче потока W1 (направление out).

    python -m mc_data.convert <плоский файл> --manifest <manifest.json> \
        --availability {published_at|declared_lag|retrieved_at} [--declared-lag-days N] \
        [--snapshot-dir <каталог>] [--method <метод>] [--synthetic] -o <observations.json>

Одна строка -> одно наблюдение, в порядке строк. Перед конвертацией файлы снимка сверяются с манифестом;
при расхождении выход не создаётся. Каждое наблюдение несёт raw_ref: sha256 исходного файла из манифеста
и указатель «<исходный файл>#<указатель адаптера>».

Основание доступности задаётся явно и к строкам применяется без подмены:
  published_at  у каждой строки должна быть дата публикации; иначе отказ;
  declared_lag  обязателен --declared-lag-days: объявленный источником лаг в днях после конца периода;
  retrieved_at  значение считается доступным с момента получения снимка.
Если известна только дата (дата публикации без времени, срок по лагу), момент берётся как верхняя
граница: конец этих суток UTC, но не позже времени получения снимка. Строка, для которой правило даёт
противоречие (значение «доступно» раньше конца периода или позже получения снимка), — отказ, а не
молчаливая смена основания.

synthetic=true ставится только флагом --synthetic. Снимок, помеченный синтетическим, без флага не
конвертируется; с флагом выход нельзя записать в каталог handoffs.
"""
from __future__ import annotations

import argparse
from datetime import timedelta
from pathlib import Path

from mc_contracts import SCHEMA_VERSION   # версия схемы передачи — та, которую проверяет установленный валидатор
from mc_contracts.hashing import canonical, content_hash, sha256_hex
from mc_contracts.validate import validate

from .common import DataError, dump_json, read_bytes, run, sha256_bytes, to_date, write_output
from .snapshot import load_manifest, require_intact
from .tidy import Row, limited, read_tidy, require_unique_keys

RULES = ("published_at", "declared_lag", "retrieved_at")
REAL_METHODS = ("published_statistic", "administrative_record", "audit_sample", "request_response", "manual_entry")
SYNTHETIC_METHOD = "synthetic_generator"
END_OF_DAY = "T23:59:59Z"
MAX_LAG_DAYS = 3650


def observation_id(key: tuple[str, str, str, str, str], revision: int) -> str:
    """Идентификатор точки ряда и номера ревизии: одинаков для любого снимка, предыдущая ревизия вычислима."""
    return f"obs_{sha256_hex(canonical(list(key)))[:40]}_r{revision}"


def day_upper_bound(day: str, retrieved_at: str) -> str | None:
    """Верхняя граница момента, для которого известны только сутки UTC.

    Конец суток, но не позже времени получения снимка: в момент получения значение уже было в источнике.
    None — снимок получен раньше начала этих суток, то есть дата противоречит снимку.
    """
    if retrieved_at[:10] < day:
        return None
    return min(day + END_OF_DAY, retrieved_at)


def availability(row: Row, rule: str, lag_days: int | None, retrieved_at: str) -> tuple[dict, list[str]]:
    """Поля доступности наблюдения и перечень причин, по которым правило к строке неприменимо."""
    problems: list[str] = []
    published = None
    if row.published_at is not None:
        if "T" in row.published_at:
            published = row.published_at
            if retrieved_at < published:
                problems.append(f"время публикации {published} позже получения снимка {retrieved_at}")
        else:
            published = day_upper_bound(row.published_at, retrieved_at)
            if published is None:
                problems.append(f"дата публикации {row.published_at} позже получения снимка {retrieved_at}")

    available = None
    if rule == "published_at":
        if row.published_at is None:
            problems.append("у строки нет даты публикации: основание published_at неприменимо")
        else:
            available = published
    elif rule == "declared_lag":
        due = (to_date(row.period_end) + timedelta(days=lag_days)).isoformat()
        available = day_upper_bound(due, retrieved_at)
        if available is None:
            problems.append(f"по объявленному лагу значение доступно с {due}, а снимок получен {retrieved_at}: "
                            "объявленный лаг противоречит снимку")
        elif published is not None and published[:10] > due:
            problems.append(f"дата публикации строки {published[:10]} позже срока по объявленному лагу {due}")
    else:
        available = retrieved_at

    if available is not None and available[:10] < row.period_end:
        problems.append(f"значение доступно {available}, раньше конца периода {row.period_end}")
    fields = {
        "published_at": published,
        "retrieved_at": retrieved_at,
        "available_at": available,
        "availability_basis": rule,
        "declared_lag_days": lag_days if rule == "declared_lag" else None,
    }
    return fields, problems


class Context:
    """Проверенный снимок: манифест, хеши файлов, пометка синтетики."""

    def __init__(self, manifest_path: Path, snapshot_dir: Path | None):
        self.manifest_name = manifest_path.name
        self.manifest_sha256 = sha256_bytes(read_bytes(manifest_path, "D_MANIFEST"))
        self.manifest = load_manifest(manifest_path)
        require_intact(self.manifest, snapshot_dir if snapshot_dir is not None else manifest_path.parent)
        self.hashes = {f["path"]: f["sha256"] for f in self.manifest["files"]}
        self.retrieved_at = self.manifest["retrieved_at"]
        lic = self.manifest["license"]
        self.source = {
            "name": self.manifest["source"]["name"],
            "ref": self.manifest["source"]["url"],
            # Полный текст условий хранится в манифесте; в наблюдении — имя файла и хеш текста.
            "license": f"{lic['file']} {lic['sha256']}",
        }


def resolve_marking(ctx: Context, synthetic: bool, method: str | None) -> str:
    """Проверяет пометку синтетики и возвращает метод получения наблюдений."""
    if ctx.manifest["synthetic"] and not synthetic:
        raise DataError("D_SYNTHETIC", f"{ctx.manifest_name}: снимок помечен синтетическим; "
                                       "конвертация возможна только с явным флагом --synthetic")
    if synthetic:
        if method not in (None, SYNTHETIC_METHOD):
            raise DataError("D_USAGE", "--method не сочетается с --synthetic: метод синтетики — synthetic_generator")
        return SYNTHETIC_METHOD
    return method or "published_statistic"


def refuse_synthetic_handoff(out: Path, synthetic: bool) -> None:
    if synthetic and "handoffs" in out.resolve().parts:
        raise DataError("D_SYNTHETIC", f"{out.name}: синтетика не записывается в каталог handoffs")


def build_observation(row: Row, ctx: Context, avail: dict, *, method: str, synthetic: bool,
                      revision: int = 0, supersedes: str | None = None) -> dict:
    rec = {
        "type": "observation",
        "id": observation_id(row.key, revision),
        "variable": row.variable,
        "entity": {"product": row.product, "region": row.region},
        "value": row.value,
        "category": None,
        "unit": row.unit,
        "observed_period": {"start": row.period_start, "end": row.period_end},
        "source": dict(ctx.source),
        **avail,
        "revision": revision,
        "supersedes": supersedes,
        "method": method,
        "raw_ref": {"sha256": ctx.hashes[row.source_file], "locator": f"{row.source_file}#{row.source_locator}"},
        "uncertainty": None,
        "epistemic_status": "observed",
        "synthetic": synthetic,
    }
    rec["content_hash"] = content_hash(rec)
    return rec


def build_records(rows: list[Row], ctx: Context, tidy_name: str, *, rule: str, lag_days: int | None,
                  method: str, synthetic: bool, revisions: dict | None = None) -> list[dict]:
    """Наблюдения по строкам. revisions: ключ точки ряда -> (номер ревизии, идентификатор замещаемого)."""
    missing = sorted({r.source_file for r in rows} - set(ctx.hashes))
    if missing:
        raise DataError("D_RAW_REF", [f"{tidy_name}: исходного файла {m} нет в манифесте {ctx.manifest_name}"
                                      for m in missing])
    records, problems = [], []
    for row in rows:
        fields, why = availability(row, rule, lag_days, ctx.retrieved_at)
        if why:
            problems += [f"{tidy_name}: строка {row.line}: {w}" for w in why]
            continue
        revision, supersedes = (revisions or {}).get(row.key, (0, None))
        records.append(build_observation(row, ctx, fields, method=method, synthetic=synthetic,
                                         revision=revision, supersedes=supersedes))
    if problems:
        raise DataError("D_AVAIL", limited(problems))
    return records


def handoff(records: list[dict], note: str) -> dict:
    doc = {"schema_version": SCHEMA_VERSION, "stream": "w1", "direction": "out", "note": note, "records": records}
    issues = validate(doc)
    if issues:
        raise DataError("D_CONTRACT", limited([str(i) for i in issues]))
    return doc


def check_rule(rule: str, lag_days: int | None) -> None:
    if rule == "declared_lag" and lag_days is None:
        raise DataError("D_USAGE", "--availability declared_lag требует --declared-lag-days: "
                                   "объявленный источником лаг в днях")
    if rule != "declared_lag" and lag_days is not None:
        raise DataError("D_USAGE", f"--declared-lag-days задан, но основание {rule} его не использует")
    if lag_days is not None and not 0 <= lag_days <= MAX_LAG_DAYS:
        raise DataError("D_USAGE", f"--declared-lag-days: нужно целое число от 0 до {MAX_LAG_DAYS}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_data.convert", allow_abbrev=False,
                                 description="Строки плоского файла -> записи observation передачи W1.")
    ap.add_argument("tidy", help="плоский файл (mc_data/TIDY.md)")
    ap.add_argument("--manifest", required=True, help="манифест снимка, из которого получен плоский файл")
    ap.add_argument("--availability", required=True, choices=RULES, help="основание доступности")
    ap.add_argument("--declared-lag-days", type=int, help="объявленный источником лаг публикации, дней")
    ap.add_argument("--snapshot-dir", help="каталог снимка (по умолчанию каталог манифеста)")
    ap.add_argument("--method", choices=REAL_METHODS, help="метод получения (по умолчанию published_statistic)")
    ap.add_argument("--synthetic", action="store_true", help="входные данные — синтетика; пометить synthetic=true")
    ap.add_argument("-o", "--out", required=True, help="выходной файл передачи")
    a = ap.parse_args(argv)

    check_rule(a.availability, a.declared_lag_days)
    out = Path(a.out)
    refuse_synthetic_handoff(out, a.synthetic)
    tidy_path = Path(a.tidy)
    rows = read_tidy(tidy_path)
    require_unique_keys(rows, tidy_path.name)
    ctx = Context(Path(a.manifest), Path(a.snapshot_dir) if a.snapshot_dir else None)
    method = resolve_marking(ctx, a.synthetic, a.method)
    records = build_records(rows, ctx, tidy_path.name, rule=a.availability, lag_days=a.declared_lag_days,
                            method=method, synthetic=a.synthetic)
    basis = a.availability + (f" ({a.declared_lag_days} дн.)" if a.availability == "declared_lag" else "")
    note = (f"mc_data.convert: наблюдений {len(records)}; основание доступности {basis}; "
            f"плоский файл {sha256_bytes(read_bytes(tidy_path, 'D_TIDY'))}; манифест {ctx.manifest_sha256}")
    doc = handoff(records, note)
    write_output(out, dump_json(doc))
    print(f"записано наблюдений: {len(records)}; файл: {out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
