"""Сборка всех выходов набора siat.stat.uz из снимка одной командой, без сети.

    python -m mc_data.build_siat --dataset 1329                    # снимок от 25.11.2026: параметры записаны в коде
    python -m mc_data.build_siat --dataset 1327 --raw <путь> --url <адрес> \
        --license-file <файл условий> --retrieved-at <время UTC>   # новый набор: файл копируется в data/raw/
    python -m mc_data.build_siat --dataset <N> --check             # пересобрать во временный каталог и сравнить побайтно

Шаги: манифест снимка -> адаптер (плоский файл, журнал) -> проверка адаптера -> конвертер (наблюдения) ->
аудит -> индекс -> вход скрининга по объявленным парам -> манифест сборки (параметры, sha256 выходов, подпись индекса).

Непросмотренные наборы. Для набора, который оставлен как данные для независимой проверки скрининга
(mc_data/siat_datasets.py, price_analysis = "after_freeze"), сборка делает только проверки формата, полноты и
хеша и готовит вход скрининга: аудит идёт в режиме полноты, индекс не считается. Динамика цен считается только
с явным флагом --price-analysis, который ставят после заморозки процедуры скрининга.

Текущее время не используется: время получения файла — параметр. Повторная сборка даёт те же байты.
Сырой файл в репозиторий не попадает (.gitignore): в его метаданных есть контактные данные должностного лица.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import tempfile
from pathlib import Path

from . import audit, convert, export_pairs, index, snapshot
from .adapters import check as adapter_check
from .adapters import siat_sdmx
from .common import DataError, dump_json, is_ts, read_bytes, run, sha256_file, write_output
from .siat_datasets import DATASETS, SOURCE_URL_PATTERN

TOOL = "mc_data.build_siat"
ROOT = Path(__file__).resolve().parent.parent
PAIRS = "mc_model/real_pairs.json"
HANDOFF_DIR = "handoffs/w1"
EVIDENCE_DIR = "evidence/w1"


def manifest_path(dataset: str) -> str:
    return f"{EVIDENCE_DIR}/build_siat_{dataset}.json"


def output_paths(params: dict) -> dict[str, str]:
    """Имя выхода -> путь относительно корня. Состав зависит от того, считается ли динамика цен и заданы ли пары."""
    n, handoffs = params["dataset"], params["handoff_dir"]
    snapshot_name = Path(params["snapshot_dir"]).name
    out = {
        "manifest": f"{params['snapshot_dir']}/manifest.json",
        "tidy": f"data/tidy/{snapshot_name}.csv",
        "journal": f"{EVIDENCE_DIR}/adapter_journal_{n}.json",
        "observations": f"{handoffs}/siat_{n}_observations.json",
        "audit_json": f"{EVIDENCE_DIR}/data_audit_{n}.json",
        "audit_md": f"{EVIDENCE_DIR}/data_audit_{n}.md",
    }
    if params["price_analysis"]:
        out.update(index=f"{handoffs}/siat_{n}_index.json", index_csv=f"{EVIDENCE_DIR}/index_{n}.csv",
                   index_report=f"{EVIDENCE_DIR}/index_{n}_report.json")
    if params["pairs"]:
        out.update(screen_input=f"{handoffs}/screen_input_{n}.json",
                   screen_input_report=f"{EVIDENCE_DIR}/screen_input_{n}_report.json")
    return out


def _step(steps: list, name: str, main, *args, summary=None) -> None:
    """Шаг сборки. summary — функция, дающая итог шага из его выхода, когда вывод шага зависит от прежнего состояния."""
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        code = main([str(a) for a in args])
    said = sink.getvalue().strip()
    if code != 0:
        raise DataError("D_BUILD", f"шаг «{name}» завершился кодом {code}: {said}")
    steps.append({"step": name, "status": "done", "summary": summary() if summary else said})
    print(f"  {name}: {said}")


def build(params: dict, *, root: Path, out_root: Path) -> dict[str, Path]:
    """Собирает выходы набора под out_root (раскладка как в репозитории). Исходные файлы читаются из root."""
    raw = root / params["snapshot_dir"] / params["raw_file"]
    if not raw.is_file():
        raise DataError("D_BUILD", f"{params['snapshot_dir']}/{params['raw_file']}: сырого файла нет; как его получить — "
                                   "data/raw/README.md")
    raw_sha256 = sha256_file(raw)
    known = [s["sha256"] for s in DATASETS.get(params["dataset"], {}).get("known_snapshots", [])]
    rel = output_paths(params)
    paths = {name: out_root / path for name, path in rel.items()}
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    declared, snapshot_dir = root / params["declared"], root / params["snapshot_dir"]
    synthetic = ["--synthetic"] if params["synthetic"] else []
    steps: list[dict] = []

    _step(steps, "снимок", snapshot.main, snapshot_dir, "--source-name", params["source_name"], "--url", params["url"],
          "--license-file", root / params["license_file"], "--retrieved-at", params["retrieved_at"],
          "-o", paths["manifest"], *synthetic,
          # вывод шага различается для нового и уже существующего манифеста; в манифест сборки идёт его содержание
          summary=lambda: "манифест снимка: файлов {files}; получено {at}".format(
              files=len(json.loads(paths["manifest"].read_text(encoding="utf-8"))["files"]), at=params["retrieved_at"]))
    _step(steps, "адаптер", siat_sdmx.main, raw, "--region", params["region"], "--variable", params["variable"],
          "-o", paths["tidy"], "--journal", paths["journal"])
    _step(steps, "проверка адаптера", adapter_check.main, paths["tidy"], paths["journal"])
    _step(steps, "конвертер", convert.main, paths["tidy"], "--manifest", paths["manifest"], "--snapshot-dir", snapshot_dir,
          "--availability", "retrieved_at", "-o", paths["observations"], *synthetic)
    _step(steps, "аудит", audit.main, paths["tidy"], "--journal", paths["journal"], "--declared", declared,
          "-o", paths["audit_json"], "--md", paths["audit_md"],
          *([] if params["price_analysis"] else ["--completeness-only"]))
    label = None
    if params["price_analysis"]:
        _step(steps, "индекс", index.main, paths["observations"], "--declared", declared, "--products", paths["journal"],
              "-o", paths["index"], "--csv", paths["index_csv"], "--report", paths["index_report"])
        label = json.loads(paths["index_report"].read_text(encoding="utf-8"))["label"]
    else:
        steps.append({"step": "индекс", "status": "skipped",
                      "summary": "динамика цен набора не считается до заморозки процедуры скрининга (флаг --price-analysis не задан)"})
        print(f"  индекс: пропущен — {steps[-1]['summary']}")
    viewed = None
    if params["pairs"]:
        flag = ([] if params["viewed_before_declaration"] is None else
                ["--viewed-before-declaration", "yes" if params["viewed_before_declaration"] else "no"])
        _step(steps, "вход скрининга", export_pairs.main, "--observations", paths["observations"],
              "--pairs", root / params["pairs"], "-o", paths["screen_input"], "--report", paths["screen_input_report"], *flag)
        viewed = json.loads(paths["screen_input"].read_text(encoding="utf-8"))["source"]["viewed_before_declaration"]

    manifest = {
        "tool": TOOL,
        "dataset": params["dataset"],
        "parameters": params,
        "raw": {"file": params["raw_file"], "bytes": raw.stat().st_size, "sha256": raw_sha256,
                "in_repository": False, "matches_known_snapshot": raw_sha256 in known if known else None},
        "steps": steps,
        "index_label": label,
        "viewed_before_declaration": viewed,
        "outputs": {name: {"path": rel[name], "bytes": path.stat().st_size, "sha256": sha256_file(path)}
                    for name, path in paths.items()},
    }
    target = out_root / manifest_path(params["dataset"])
    target.parent.mkdir(parents=True, exist_ok=True)
    write_output(target, dump_json(manifest))
    return {**paths, "build_manifest": target}


def _inside(root: Path, path: Path, what: str) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        raise DataError("D_BUILD", f"{what} {path.name} должен лежать внутри репозитория") from None


def resolve_params(a, root: Path) -> dict:
    """Параметры сборки: из командной строки, иначе из записанного манифеста сборки, иначе из записи набора."""
    entry = DATASETS.get(a.dataset)
    if entry is None:
        raise DataError("D_USAGE", f"--dataset: набор {a.dataset!r} не описан в mc_data/siat_datasets.py; "
                                   f"описаны {sorted(DATASETS)}")
    saved = root / manifest_path(a.dataset)
    viewed = None if a.viewed_before_declaration is None else a.viewed_before_declaration == "yes"
    explicit = any(v is not None for v in (a.raw, a.url, a.license_file, a.retrieved_at))
    if not explicit and saved.is_file():
        params = json.loads(read_bytes(saved, "D_BUILD").decode("utf-8"))["parameters"]
        if a.price_analysis:
            params["price_analysis"] = True
        if viewed is not None:
            params["viewed_before_declaration"] = viewed
        return params
    default = entry["default_snapshot"]
    if not explicit and default is None:
        raise DataError("D_USAGE", f"для набора {a.dataset} нет записанного снимка: нужны --raw, --url, --license-file "
                                   f"и --retrieved-at (адрес по образцу {SOURCE_URL_PATTERN.format(dataset=a.dataset)} "
                                   "указывается, только если файл действительно получен с него)")
    if explicit:
        missing = [flag for flag, v in (("--raw", a.raw), ("--url", a.url), ("--license-file", a.license_file),
                                        ("--retrieved-at", a.retrieved_at)) if v is None]
        if missing:
            raise DataError("D_USAGE", f"вместе с параметрами снимка нужны также {', '.join(missing)}")
        if not is_ts(a.retrieved_at):
            raise DataError("D_USAGE", "--retrieved-at: ожидается время UTC вида 2026-11-26T10:00:00Z")
        snapshot_dir = f"data/raw/siat_{a.dataset}_{a.retrieved_at[:10].replace('-', '')}"
        url, license_file, retrieved_at = a.url, _inside(root, Path(a.license_file), "файл условий"), a.retrieved_at
    else:
        snapshot_dir, url = default["snapshot_dir"], default["url"]
        license_file, retrieved_at = default["license_file"], default["retrieved_at"]
    declared = json.loads(read_bytes(root / entry["declared"], "D_BUILD").decode("utf-8"))
    return {
        "dataset": a.dataset, "source_name": entry["source_name"],
        "snapshot_dir": snapshot_dir, "raw_file": f"sdmx_data_{a.dataset}.json",
        "url": url, "license_file": license_file, "retrieved_at": retrieved_at,
        "declared": entry["declared"], "variable": declared["variable"], "region": declared["region"],
        "pairs": PAIRS, "viewed_before_declaration": viewed,
        "price_analysis": entry["price_analysis"] == "allowed" or bool(a.price_analysis),
        "synthetic": False, "handoff_dir": HANDOFF_DIR,
    }


def place_raw(a, params: dict, root: Path) -> None:
    """Кладёт сырой файл в каталог снимка (копия байт в байт) и сверяет его с известными снимками набора."""
    target = root / params["snapshot_dir"] / params["raw_file"]
    if a.raw is not None:
        source = Path(a.raw)
        data = read_bytes(source, "D_BUILD")
        if target.exists() and target.read_bytes() != data:
            raise DataError("D_BUILD", f"{params['snapshot_dir']}/{params['raw_file']} уже существует с другим содержимым: "
                                       "новая выгрузка кладётся в каталог с другой датой получения")
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    if not target.is_file():
        return                                           # об отсутствии файла скажет сборка
    known = [s["sha256"] for s in DATASETS[params["dataset"]]["known_snapshots"]]
    actual = sha256_file(target)
    if known and actual not in known and not a.new_snapshot:
        raise DataError("D_BUILD", f"{params['raw_file']}: sha256 {actual} не совпадает с известными снимками набора "
                                   f"{known}. Если это новая выгрузка, повторите с --new-snapshot и сверьте её со старой "
                                   "командой python -m mc_data.verify_raw")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m {TOOL}", allow_abbrev=False,
                                 description="Сборка выходов набора siat.stat.uz из снимка.")
    ap.add_argument("--dataset", required=True, help="номер набора: " + ", ".join(sorted(DATASETS)))
    ap.add_argument("--raw", help="сырой файл выгрузки; копируется в каталог снимка data/raw/siat_<N>_<дата>/")
    ap.add_argument("--url", help="адрес, с которого файл действительно получен")
    ap.add_argument("--license-file", help="файл с условиями использования и способом получения (внутри репозитория)")
    ap.add_argument("--retrieved-at", help="время получения UTC, например 2026-11-26T10:00:00Z")
    ap.add_argument("--new-snapshot", action="store_true", help="sha256 файла не из списка известных: это новая выгрузка")
    ap.add_argument("--price-analysis", action="store_true",
                    help="считать индекс и динамику цен по набору, оставленному непросмотренным (только после заморозки "
                         "процедуры скрининга)")
    ap.add_argument("--viewed-before-declaration", choices=("yes", "no"),
                    help="были ли ряды набора просмотрены до объявления процедуры скрининга; нужно, если для набора "
                         "это не записано в mc_data/siat_datasets.py")
    ap.add_argument("--check", action="store_true",
                    help="собрать во временный каталог и сравнить побайтно с файлами репозитория; ничего не менять")
    a = ap.parse_args(argv)

    params = resolve_params(a, ROOT)
    if not a.check:
        place_raw(a, params, ROOT)
        paths = build(params, root=ROOT, out_root=ROOT)
        for name, path in paths.items():
            print(f"{name}: {path.relative_to(ROOT).as_posix()}; байт {path.stat().st_size}; {sha256_file(path)}")
        return 0

    with tempfile.TemporaryDirectory(prefix="mc_data_build_") as tmp:
        paths = build(params, root=ROOT, out_root=Path(tmp))
        differing = []
        for name, path in paths.items():
            rel = path.relative_to(tmp).as_posix()
            committed = ROOT / rel
            same = committed.is_file() and committed.read_bytes() == path.read_bytes()
            print(f"{'совпадает ' if same else 'ОТЛИЧАЕТСЯ'}  {rel}")
            if not same:
                differing.append(rel)
    if differing:
        print(f"файлов, не совпавших с повторной сборкой: {len(differing)} из {len(paths)}")
        return 1
    print(f"все {len(paths)} файлов совпали с повторной сборкой")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
