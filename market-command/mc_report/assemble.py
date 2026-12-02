"""Сборщик пакета: объединяет передачи потоков и пишет журнал исследования.

    python -m mc_report.assemble <файл или каталог передач>... -o <bundle.json> [--stop-condition <условие>]

Код возврата: 0 — пакет записан и проходит валидатор; 1 — сборка невозможна (причины в stderr, файл не
пишется); 2 — ошибка в аргументах.

Слияние
  M1. Запись с одним id, одним content_hash и одним содержимым в нескольких передачах — одна запись пакета.
  M2. Разные записи с одним id — ошибка: названы обе передачи и расходящиеся поля.
  M3. case берётся из передач, которые его прикладывают (W3); разные case — ошибка; без case пакет не собирается.
  M4. Условие остановки берётся из передач (поле stop_condition) или из параметра; расхождение — ошибка.
      Сборщик условие не выводит: его сверяет с записями валидатор (E_STOP).
  M5. Записи пакета упорядочены по типу и идентификатору: результат не зависит от порядка аргументов.
  M6. Каждая передача до слияния проходит валидатор; собранный пакет проходит его перед записью.

Журнал
  Сборщик — единственный писатель журнала. Текущее время не используется: время каждой записи журнала
  выводится из меток времени записей, поэтому повторная сборка даёт побайтно тот же файл.

  J1. question_opened        case.created_at.
  J2. hypothesis_added       case.created_at. В записи гипотезы метки времени нет; гипотезы перечислены в
                             case.questions[].answers, значит объявлены не позже создания case.
  J3. claim_stated           claim.stated_at; утверждения одного автора с одним временем — одна запись.
  J4. observation_added      observation.retrieved_at; результаты одного измерения — отдельная запись.
  J5. measurement_executed   наибольшее retrieved_at наблюдений-результатов, но не раньше case.created_at.
  J6. measurement_selected   в записи измерения метки времени выбора нет. Принята верхняя граница: наименьшее
                             retrieved_at результатов, но не раньше case.created_at; запись стоит перед
                             выполнением. Для выбранного, но не выполненного измерения — время последнего
                             события записей.
  J7. hypothesis_eliminated  наибольшее из: retrieved_at исключающих наблюдений, as_of расчёта исхода
                             измерения по переменной следствия, время выполнения этого измерения,
                             case.created_at.
  J8. verdict_issued / verdict_revised   verdict.issued_at; пересмотр стоит после пересматриваемого вердикта.
  J9. stopped                время последней записи журнала; всегда последняя запись.

  При равном времени порядок действий: question_opened, hypothesis_added, claim_stated,
  measurement_selected, measurement_executed, observation_added, hypothesis_eliminated, verdict_issued,
  verdict_revised, выбор невыполненного измерения, stopped.

  Сборка отклоняется, если причинно согласованный журнал построить нельзя:
  C1. вердикт пересматривает вердикт, выданный позже него, или пересмотры образуют цикл;
  C2. вердикт выдан раньше, чем получено (retrieved_at) наблюдение из его основания;
  C3. вердикт по вопросу выдан раньше создания case.

  Действие error_corrected сборщик не пишет: в передаче потока нет записи, из которой оно следует
  (см. protocol/change_requests/).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from mc_contracts.hashing import GENESIS, entry_hash
from mc_contracts.validate import validate

STOP_CONDITIONS = ("protocol_complete", "budget_exhausted", "noise_limited", "data_unavailable",
                   "non_identifiable", "model_rejected", "proxy_limited")
TYPE_ORDER = ("observation", "calculation", "evidence", "hypothesis", "measurement", "claim", "verdict")
ACTOR = {"kind": "system", "name": "mc_report.assemble"}
PARAMETER = "параметр сборки"

# порядок действий при равном времени
(R_QUESTION, R_HYPOTHESIS, R_CLAIM, R_SELECTED, R_EXECUTED, R_OBSERVATION, R_ELIMINATED, R_ISSUED,
 R_REVISED, R_PENDING, R_STOP) = range(11)

AUTHOR_KIND = {"system": "система", "analyst": "аналитик", "external": "внешний источник"}


class AssemblyError(Exception):
    """Сборка невозможна; problems — список причин, по одной на строку."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = list(problems)


def dumps(doc: dict) -> str:
    """Единственное представление пакета на диске: от него зависит побайтная воспроизводимость."""
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


# ---------- входы ----------

def collect_inputs(paths: list[str], output: str | None = None) -> tuple[list[tuple[str, dict]], list[str]]:
    """Читает передачи. Возвращает [(метка источника, документ)] и заметки о пропущенных файлах."""
    problems, notes, found = [], [], []
    seen: set[Path] = set()
    skip = Path(output).resolve() if output else None
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            files, explicit = sorted(q for q in p.rglob("*.json") if q.is_file()), False
        elif p.is_file():
            files, explicit = [p], True
        else:
            problems.append(f"{raw}: нет такого файла или каталога")
            continue
        for f in files:
            key = f.resolve()
            if key in seen:
                continue
            seen.add(key)
            label = f.as_posix()
            if key == skip:
                notes.append(f"{label}: пропущен, это выходной файл сборки")
                continue
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                problems.append(f"{label}: не читается как JSON ({type(exc).__name__})")
                continue
            if not (isinstance(doc, dict) and "stream" in doc):
                if explicit:
                    problems.append(f"{label}: не передача потока (нет поля stream)")
                else:
                    notes.append(f"{label}: пропущен, не передача потока")
                continue
            found.append((label, doc))
    if problems:
        raise AssemblyError(problems)
    return sorted(found, key=lambda x: x[0]), notes


# ---------- слияние ----------

def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def merge(inputs: list[tuple[str, dict]], stop_condition: str | None = None) -> tuple[dict, list[dict], str | None, str]:
    """Объединяет передачи. Возвращает (case, записи, условие остановки, источник условия)."""
    if not inputs:
        raise AssemblyError(["нет ни одной передачи потока"])
    problems: list[str] = []
    for label, doc in inputs:
        try:
            problems += [f"{label}: {issue}" for issue in validate(doc)]
        except Exception as exc:  # например, NaN в числе: валидатор не может посчитать хеш
            problems.append(f"{label}: валидатор не смог разобрать передачу ({type(exc).__name__}: {exc})")
    if problems:
        raise AssemblyError(["передача не проходит валидатор:", *problems])

    versions = sorted({doc["schema_version"] for _, doc in inputs})
    merged: dict[str, dict] = {}
    origin: dict[str, str] = {}
    for label, doc in inputs:
        for r in doc["records"]:
            rid = r["id"]
            if rid not in merged:
                merged[rid], origin[rid] = r, label
                continue
            old = merged[rid]
            if old == r:
                continue
            fields = sorted(k for k in set(old) | set(r) if old.get(k) != r.get(k))
            same_hash = " при одинаковом content_hash" if old.get("content_hash") == r.get("content_hash") else ""
            problems.append(f"конфликт записей с одним id {rid}{same_hash}: {origin[rid]} и {label} "
                            f"расходятся в полях {fields}")

    cases = [(label, doc["case"]) for label, doc in inputs if doc.get("case") is not None]
    case = None
    if not cases:
        problems.append("ни одна передача не содержит case: его прикладывает поток W3")
    else:
        first_label, case = cases[0]
        for label, other in cases[1:]:
            if _canonical(other) != _canonical(case):
                fields = sorted(k for k in set(case) | set(other) if case.get(k) != other.get(k))
                problems.append(f"разные case в передачах {first_label} и {label}: расходятся поля {fields}")

    declared: dict[str, list[str]] = {}
    for label, doc in inputs:
        if doc.get("stop_condition") is not None:
            declared.setdefault(doc["stop_condition"], []).append(f"передача потока {doc['stream'].upper()}")
    if stop_condition is not None:
        if stop_condition not in STOP_CONDITIONS:
            problems.append(f"неизвестное условие остановки {stop_condition}; допустимые: {list(STOP_CONDITIONS)}")
        declared.setdefault(stop_condition, []).append(PARAMETER)
    stop, stop_origin = None, ""
    if len(declared) > 1:
        detail = "; ".join(f"{cond} — {', '.join(sorted(set(src)))}" for cond, src in sorted(declared.items()))
        problems.append(f"условие остановки заявлено по-разному: {detail}")
    elif declared:
        stop, sources = next(iter(declared.items()))
        stop_origin = ", ".join(sorted(set(sources)))

    if problems:
        raise AssemblyError(problems)
    records = sorted(merged.values(), key=lambda r: (TYPE_ORDER.index(r["type"]), r["id"]))
    return {"schema_version": versions[0], "case": case}, records, stop, stop_origin


# ---------- журнал ----------

def _closure(recs: dict[str, dict], ids) -> set[str]:
    """Наблюдения, на которые записи опираются через входы расчётов и состав доказательств."""
    out: set[str] = set()
    stack, done = list(ids), set()
    while stack:
        rid = stack.pop()
        if rid in done:
            continue
        done.add(rid)
        r = recs.get(rid)
        if r is None:
            continue
        if r["type"] == "observation":
            out.add(rid)
        elif r["type"] == "calculation":
            stack += r["inputs"]
        elif r["type"] == "evidence":
            stack += r["items"]
    return out


def _verdict_basis(recs: dict[str, dict], v: dict) -> set[str]:
    ids = list(v["calculation_ids"]) + list(v["evidence_ids"])
    if v["subject"]["type"] == "claim":
        cl = recs.get(v["subject"]["id"])
        if cl is not None and cl["type"] == "claim":
            ids += cl["evidence_ids"] + ([cl["calculation_id"]] if cl["calculation_id"] else [])
    return _closure(recs, ids)


def _listed(ids) -> str:
    return ", ".join(ids)


def build_journal(case: dict, records: list[dict], stop_condition: str | None = None,
                  stop_origin: str = PARAMETER) -> list[dict]:
    """Строит журнал по правилам J1–J9 и связывает записи цепочкой хешей."""
    recs = {r["id"]: r for r in records}
    of = lambda t: [r for r in records if r["type"] == t]  # noqa: E731
    created = case["created_at"]
    problems: list[str] = []
    events: list[dict] = []

    def event(at, rank, key, action, refs, reason, stop=None):
        events.append({"at": at, "rank": rank, "key": key, "action": action, "refs": list(refs),
                       "reason": reason, "stop_condition": stop})

    def observation(oid):
        r = recs.get(oid)
        return r if r is not None and r["type"] == "observation" else None

    # J1
    for n, q in enumerate(case["questions"]):
        event(created, R_QUESTION, (n, q["id"]), "question_opened", [q["id"]],
              "открыт исследовательский вопрос; время — создание case")

    # J2: порядок гипотез — как в ответах вопросов, остальные по идентификатору
    hyps = of("hypothesis")
    hyp_order: list[str] = []
    for q in case["questions"]:
        for a in q["answers"]:
            for hid in a["hypothesis_ids"]:
                if hid in recs and recs[hid]["type"] == "hypothesis" and hid not in hyp_order:
                    hyp_order.append(hid)
    hyp_order += sorted(h["id"] for h in hyps if h["id"] not in hyp_order)
    if hyps:
        event(created, R_HYPOTHESIS, (0, ""), "hypothesis_added", hyp_order,
              "объявлены конкурирующие объяснения; в записях гипотез нет метки времени, принято время создания case")

    # J3
    groups: dict[tuple, list[str]] = {}
    for c in of("claim"):
        groups.setdefault((c["stated_at"], c["stated_by"]["kind"], c["stated_by"]["name"]), []).append(c["id"])
    for (at, kind, name), ids in sorted(groups.items()):
        event(at, R_CLAIM, (0, f"{kind}/{name}"), "claim_stated", sorted(ids),
              f"зарегистрировано утверждение; автор: {AUTHOR_KIND[kind]} «{name}»; время — stated_at утверждения")

    # J5, J6: измерения
    msrs = sorted(of("measurement"), key=lambda m: m["id"])
    owner: dict[str, str] = {}       # наблюдение-результат -> измерение
    selected_at: dict[str, str] = {}
    executed_at: dict[str, str] = {}
    pending: list[dict] = []         # выбраны, но время выводится только после остальных событий
    early: set[str] = set()          # первый результат получен раньше создания case
    before_case: set[str] = set()    # все результаты получены раньше создания case
    for m in msrs:
        if m["status"] not in ("selected", "executed"):
            continue
        times = []
        if m["status"] == "executed":
            for oid in m["result_observation_ids"]:
                o = observation(oid)
                if o is not None:
                    owner.setdefault(oid, m["id"])
                    times.append(o["retrieved_at"])
        if times:
            selected_at[m["id"]] = max(created, min(times))
            executed_at[m["id"]] = max(created, max(times))
            if min(times) < created:
                early.add(m["id"])
            if max(times) < created:
                before_case.add(m["id"])
        else:
            pending.append(m)

    def selection_reason(m, bound):
        sb = m["selection_basis"]
        if sb is None:
            return f"обоснование выбора в записи измерения отсутствует; {bound}"
        text = f"правило {sb['rule']}: {sb['reason']}"
        if sb["alternatives"]:
            text += f"; отвергнутые альтернативы: {_listed(sb['alternatives'])}"
        return f"{text}; {bound}"

    for m in msrs:
        mid = m["id"]
        if mid in selected_at:
            bound = ("в записи измерения нет метки времени выбора: принята верхняя граница — получение первого результата"
                     if mid not in early else
                     "в записи измерения нет метки времени выбора, результаты получены раньше создания case: "
                     "принято время создания case")
            when = ("время — наибольшее retrieved_at результатов" if mid not in before_case else
                    "результаты получены раньше создания case: принято время создания case")
            event(selected_at[mid], R_SELECTED, (0, mid), "measurement_selected", [mid], selection_reason(m, bound))
            event(executed_at[mid], R_EXECUTED, (0, mid), "measurement_executed", [mid],
                  f"получены результаты измерения: наблюдения {_listed(m['result_observation_ids'])}; {when}")

    # J4
    groups = {}
    for o in of("observation"):
        mid = owner.get(o["id"], "")
        source = "" if mid else o["source"]["name"]
        groups.setdefault((o["retrieved_at"], mid, source), []).append(o)
    for (at, mid, source), obs in sorted(groups.items(), key=lambda kv: kv[0]):
        if mid:
            order = [oid for oid in recs[mid]["result_observation_ids"] if oid in {o["id"] for o in obs}]
            refs = list(dict.fromkeys(order))
            reason = f"результаты измерения {mid}; время — retrieved_at наблюдений"
        else:
            refs = sorted(o["id"] for o in obs)
            variables = sorted({o["variable"] for o in obs})
            reason = (f"добавлены наблюдения; переменные: {_listed(variables)}; источник: {source}; "
                      "время — retrieved_at наблюдений")
        event(at, R_OBSERVATION, (1 if mid else 0, mid or source), "observation_added", refs, reason)

    # J7
    groups = {}
    for hid in hyp_order:
        h = recs[hid]
        if h["state"] != "eliminated":
            continue
        el = h["eliminated_by"]
        if el is None:
            groups.setdefault((created, "исключение без указания наблюдения и следствия", (), ()), []).append(hid)
            continue
        times = [created]
        times += [o["retrieved_at"] for o in map(observation, el["observation_ids"]) if o is not None]
        calcs = []
        idx = el["implication_index"]
        if idx is None:   # контракты 0.3.0: исключено совместными исходами — берутся измерения всех переменных гипотезы
            variables = {imp["variable"] for imp in h["implications"]}
        elif idx < len(h["implications"]):
            variables = {h["implications"][idx]["variable"]}
        else:
            variables = set()
        for m in msrs:
            if m["status"] != "executed" or m["variable"] not in variables or m["outcome"] is None:
                continue
            c = recs.get(m["outcome"]["calculation_id"])
            if c is None or c["type"] != "calculation":
                continue
            closure = _closure(recs, [c["id"]])
            if (set(el["observation_ids"]) <= closure) if idx is not None else (set(el["observation_ids"]) & closure):
                calcs.append(c["id"])
                times.append(c["as_of"])
                if m["id"] in executed_at:
                    times.append(executed_at[m["id"]])
        key = (max(times), el["reason"], tuple(el["observation_ids"]), tuple(calcs))
        groups.setdefault(key, []).append(hid)
    for (at, why, obs_ids, calcs), ids in sorted(groups.items(), key=lambda kv: kv[0]):
        detail = f"; наблюдения: {_listed(obs_ids)}" if obs_ids else ""
        detail += f"; время — расчёт исхода {_listed(calcs)}" if calcs else "; время — получение исключающих наблюдений"
        event(at, R_ELIMINATED, (0, ids[0]), "hypothesis_eliminated", ids, f"{why}{detail}")

    # J8 и проверки C1–C3
    verdicts = {v["id"]: v for v in of("verdict")}

    def depth(v):
        n, cur, visited = 0, v, {v["id"]}
        while cur["supersedes"] in verdicts:
            cur = verdicts[cur["supersedes"]]
            if cur["id"] in visited:
                problems.append(f"C1: пересмотры вердиктов образуют цикл, в нём участвует {v['id']}")
                return n
            visited.add(cur["id"])
            n += 1
        return n

    for v in verdicts.values():
        vid, subject = v["id"], v["subject"]["id"]
        basis = _verdict_basis(recs, v)
        late = sorted(o for o in basis if recs[o]["retrieved_at"] > v["issued_at"])
        if late:
            problems.append(f"C2: вердикт {vid} выдан в {v['issued_at']}, раньше чем получены наблюдения "
                            f"его основания {late}")
        if v["subject"]["type"] == "question" and v["issued_at"] < created:
            problems.append(f"C3: вердикт {vid} по вопросу выдан в {v['issued_at']}, раньше создания case {created}")
        outcome = f"статус {v['status']}" + (f", ответ {v['answer']}" if v["answer"] is not None else "")
        old = verdicts.get(v["supersedes"]) if v["supersedes"] else None
        if v["supersedes"] is None:
            event(v["issued_at"], R_ISSUED, (0, vid), "verdict_issued", [vid],
                  f"вердикт по {subject}: {outcome}; время — issued_at вердикта")
            continue
        if old is not None and old["issued_at"] > v["issued_at"]:
            problems.append(f"C1: вердикт {vid} ({v['issued_at']}) пересматривает вердикт {old['id']}, "
                            f"выданный позже ({old['issued_at']})")
        fresh = sorted(basis - _verdict_basis(recs, old)) if old is not None else []
        news = f"новые наблюдения в основании: {_listed(fresh)}" if fresh else "новых наблюдений в основании нет"
        event(v["issued_at"], R_REVISED, (depth(v), vid), "verdict_revised", [vid],
              f"пересмотр вердикта {v['supersedes']} по {subject}: {outcome}; {news}; время — issued_at вердикта")

    if problems:
        raise AssemblyError(["причинно согласованный журнал построить нельзя:", *problems])

    events.sort(key=lambda e: (e["at"], e["rank"], e["key"]))
    last = events[-1]["at"]
    tail = []
    for m in pending:
        note = ("в записи измерения нет метки времени выбора и нет результатов: "
                "принято время последнего события записей")
        tail.append({"at": last, "rank": R_PENDING, "key": (0, m["id"]), "action": "measurement_selected",
                     "refs": [m["id"]], "reason": selection_reason(m, note), "stop_condition": None})
        if m["status"] == "executed":  # выполнено без наблюдений-результатов: валидатор отклонит (E_MSR_STATE)
            tail.append({"at": last, "rank": R_PENDING, "key": (1, m["id"]), "action": "measurement_executed",
                         "refs": [m["id"]], "reason": "измерение помечено выполненным, наблюдений-результатов нет",
                         "stop_condition": None})
    if stop_condition is not None:
        tail.append({"at": last, "rank": R_STOP, "key": (0, ""), "action": "stopped",
                     "refs": [q["id"] for q in case["questions"]],
                     "reason": f"условие остановки {stop_condition} заявлено: {stop_origin}; "
                               "валидатор сверяет его с выводимым из записей",
                     "stop_condition": stop_condition})
    events += tail

    journal, prev = [], GENESIS
    for seq, e in enumerate(events, 1):
        j = {"id": f"jrn_{seq:04d}", "seq": seq, "at": e["at"], "actor": dict(ACTOR), "action": e["action"],
             "refs": e["refs"], "reason": e["reason"], "stop_condition": e["stop_condition"], "prev_hash": prev}
        j["entry_hash"] = entry_hash(j)
        prev = j["entry_hash"]
        journal.append(j)
    return journal


# ---------- сборка ----------

def assemble_docs(inputs: list[tuple[str, dict]], stop_condition: str | None = None) -> dict:
    """Собирает пакет из уже прочитанных передач [(метка, документ)]. Бросает AssemblyError."""
    head, records, stop, origin = merge(sorted(inputs, key=lambda x: x[0]), stop_condition)
    journal = build_journal(head["case"], records, stop, origin)
    bundle = {"schema_version": head["schema_version"], "case": head["case"], "records": records, "journal": journal}
    issues = validate(bundle)
    if issues:
        raise AssemblyError(["собранный пакет не проходит валидатор:", *map(str, issues)])
    return bundle


def assemble(paths: list[str], stop_condition: str | None = None, output: str | None = None) -> tuple[dict, list[str]]:
    """Собирает пакет из файлов и каталогов передач. Возвращает (пакет, заметки)."""
    inputs, notes = collect_inputs(paths, output)
    bundle = assemble_docs(inputs, stop_condition)
    if not any(j["action"] == "stopped" for j in bundle["journal"]):
        notes.append("условие остановки не заявлено ни передачей, ни параметром: запись stopped не создана")
    return bundle, notes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_report.assemble",
                                 description="Собирает передачи потоков в пакет с журналом.")
    ap.add_argument("paths", nargs="+", metavar="передача", help="файл передачи или каталог с передачами")
    ap.add_argument("-o", "--output", required=True, metavar="bundle.json")
    ap.add_argument("--stop-condition", choices=STOP_CONDITIONS, default=None,
                    help="условие остановки, если его нет в передаче W3")
    a = ap.parse_args(argv)
    try:
        bundle, notes = assemble(a.paths, a.stop_condition, a.output)
    except AssemblyError as exc:
        for line in exc.problems:
            print(line, file=sys.stderr)
        print("СБОРКА ОТКЛОНЕНА: пакет не записан", file=sys.stderr)
        return 1
    for note in notes:
        print(f"заметка: {note}", file=sys.stderr)
    data = dumps(bundle).encode("utf-8")
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    stop = next((j["stop_condition"] for j in bundle["journal"] if j["action"] == "stopped"), None)
    print(f"OK {out.as_posix()}: записей {len(bundle['records'])}, записей журнала {len(bundle['journal'])}, "
          f"условие остановки {stop}, sha256 {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
