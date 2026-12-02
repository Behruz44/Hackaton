"""Командный интерфейс BLINDSPOT: вход потока W5 -> выход с расчётами, предпосылками и вердиктом.

    python -m mc_blindspot.run <вход.json> <выход.json> [--protocol-check <файл>] [--prior <прежний выход>]
                               [--alpha <уровень>] [--family-size <число>]
                               [--as-of <время UTC>] [--issued-at <время UTC>] [--root <каталог>]

Без --protocol-check предпосылки протокола получают not_checked и определённый вердикт не выдаётся.
С файлом проверки уровень alpha и размер семейства берутся из зафиксированного в протоколе; --alpha,
отличный от зафиксированного, отклоняется. Размер семейства — наибольшее из: число утверждений во входе,
family_size протокола, --family-size. Если файлы протокола, названные в файле проверки, лежат под --root,
проверка выполняется заново и сравнивается с предъявленной: расхождение — ошибка входа.

Повторная проверка после отказа — новая выборка той же совокупности по новому протоколу — запускается с
--prior <выход прежнего прогона>. Она входит в то же семейство: сумма уровней alpha / family_size всех
проверок не должна превышать alpha, размер семейства при необходимости увеличивается. Если прежние
прогоны израсходовали уровень целиком или уровень alpha нового прогона другой, вердикт не выдаётся вовсе
(правило S2 контрактов): код возврата 2, выход не записывается. Выход повторной проверки содержит
записи прежних прогонов; новый вердикт заменяет прежний (поле supersedes). Без --prior проверка считается
первой, и это записывается как заявленная предпосылка prior_runs_counted_in_family.

Код возврата: 0 — выход записан и проходит валидатор; 2 — вход вне области применения или не разбирается,
выход не записан; 3 — построенный выход не прошёл валидатор, выход не записан.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .protocol import ProtocolFormatError, write_json
from .verdict import InputError, OutputError, build_output, verdicts
from .verify_protocol import ROOT, build_check, rel


def reproduce_check(check, root: Path) -> bool:
    """Заново получает файл проверки из файлов протокола, названных в нём, и сравнивает.

    True — файлы на месте и проверка совпала. False — файлов нет, сравнить не с чем: вердикт получит
    об этом ограничение. Расхождение — ошибка входа: файл проверки устарел или подменён.
    """
    inputs = check.get("inputs") if isinstance(check, dict) else None
    try:
        paths = [Path(root) / inputs[name]["path"] for name in ("frame", "log", "results")]
    except (TypeError, KeyError):
        return False
    if not all(p.is_file() for p in paths):
        return False
    try:
        fresh = build_check(*paths, root=Path(root))
    except ProtocolFormatError as exc:
        raise InputError(f"файлы протокола, названные в файле проверки, не разбираются: {exc}") from exc
    if fresh != check:
        raise InputError("файл проверки протокола не воспроизводится по файлам протокола, названным в нём: "
                         "он устарел или изменён; повторите python -m mc_blindspot.verify_protocol")
    return True


def compare_with_prior_protocol(check, prior, root: Path) -> None:
    """Повторный прогон обязан быть новой выборкой из того же списка: то же зерно означало бы дополнение
    уже просмотренной выборки, другой список — другую совокупность.

    Сверка делается по файлам проверки протокола прежних прогонов, если они лежат под корнем; пути берутся
    из evidence_ref предпосылок прежних вердиктов. Чего нет под корнем, то не сверяется.
    """
    if not isinstance(check, dict) or not isinstance(prior, dict):
        return
    refs = {p.get("evidence_ref") for r in prior.get("records", []) if isinstance(r, dict) and r.get("type") == "verdict"
            for p in r.get("error_control", {}).get("preconditions", [])
            if p.get("evidence_ref") and str(p["evidence_ref"]).endswith(".json")}
    for ref in sorted(refs):
        path = Path(root) / ref
        if not path.is_file():
            continue
        try:
            earlier = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(earlier, dict) or earlier.get("content_hash") == check.get("content_hash"):
            continue
        seed, frame = (earlier.get("draw") or {}).get("seed_sha256"), (earlier.get("frame") or {}).get("frame_hash")
        if seed is not None and seed == (check.get("draw") or {}).get("seed_sha256"):
            raise InputError(f"повторный прогон использует то же зерно, что и прежний ({ref}): это дополнение уже "
                             "просмотренной выборки, а нужна новая выборка по новому зерну")
        if frame is not None and frame != (check.get("frame") or {}).get("frame_hash"):
            raise InputError(f"список записей повторного прогона не совпадает со списком прежнего ({ref}): "
                             "повторная проверка относится к той же совокупности")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_blindspot.run", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--protocol-check", help="файл проверки протокола (python -m mc_blindspot.verify_protocol)")
    ap.add_argument("--prior", help="выход прежнего прогона того же семейства (повторная проверка после отказа)")
    ap.add_argument("--alpha", type=float)
    ap.add_argument("--family-size", type=int)
    ap.add_argument("--as-of", help="время расчётов; по умолчанию время доступности последнего наблюдения")
    ap.add_argument("--issued-at", help="время выдачи вердикта; по умолчанию равно --as-of")
    ap.add_argument("--root", default=str(ROOT), help="корень, относительно которого записывается evidence_ref")
    args = ap.parse_args(argv)
    try:
        try:
            input_doc = json.loads(Path(args.input).read_text(encoding="utf-8"))
            check = (json.loads(Path(args.protocol_check).read_text(encoding="utf-8"))
                     if args.protocol_check else None)
            prior = json.loads(Path(args.prior).read_text(encoding="utf-8")) if args.prior else None
        except (OSError, ValueError) as exc:
            raise InputError(f"файл не читается как JSON: {exc}") from exc
        ref = rel(args.protocol_check, Path(args.root)) if args.protocol_check else None
        reproduced = reproduce_check(check, Path(args.root)) if check is not None else False
        compare_with_prior_protocol(check, prior, Path(args.root))
        doc = build_output(input_doc, protocol_check=check, protocol_check_ref=ref, alpha=args.alpha,
                           family_size=args.family_size, as_of=args.as_of, issued_at=args.issued_at,
                           protocol_check_reproduced=reproduced, prior=prior,
                           prior_ref=rel(args.prior, Path(args.root)) if args.prior else None)
    except InputError as exc:
        print(f"ошибка входа: {exc}", file=sys.stderr)
        return 2
    except OutputError as exc:
        for issue in exc.issues:
            print(issue, file=sys.stderr)
        print("выход не записан: не прошёл валидатор контрактов", file=sys.stderr)
        return 3
    write_json(Path(args.output), doc)
    for v in verdicts(doc):
        pre = ", ".join(f"{p['name']}={p['status']}" for p in v["error_control"]["preconditions"])
        print(f"{v['subject']['id']}: {v['status']} ({pre})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
