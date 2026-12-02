"""Редакция 0.3.0 правил по тексту mc_contracts/README.md (D1–D8, R1–R7/RP, состояния гипотез, C1, S2).

Реализация независимая: написана по тексту README 0.3.0 до появления валидатора 0.3.0; исходников валидатора нет.
Подмешивается в checker.Checker (класс Rules030Mixin); включается, когда schema_version документа = 0.3.0.
Неоднозначные места помечены «ПРОЧТЕНИЕ (Qnn)» и перечислены в evidence/w7/questions.md.
"""
from __future__ import annotations

import datetime as dt
import itertools
from fractions import Fraction

from . import calc as C

STAT_METHODS = ("exact_binomial", "exact_hypergeometric", "confidence_sequence")
SCOPE_CLAIM_TYPES = ("descriptive_quantity", "threshold", "comparative")


def _d(s):
    return dt.date.fromisoformat(s)


class Rules030Mixin:
    # ------------------------------------------------------------------ D1
    def sign_msrs(self):
        return [m for m in self.msrs.values() if m["resolution"]["type"] == "sign"]

    def is_proxy(self, m):
        return m.get("indicator", "direct") == "proxy"

    def joint_rows(self, h):
        """J(h): список словарей «переменная → исход». ПРОЧТЕНИЕ: при нарушении D1 берётся произведение (ошибка — отдельно)."""
        V = [i["variable"] for i in h["implications"]]
        pred = {i["variable"]: list(i["predicted"]) for i in h["implications"]}
        ji = h.get("joint_implications")
        # README D1: «J(h) = строки allowed» — и при нарушенной проекции (оно — отдельно E_HYP_STATE).
        # Исправлено после сравнения с чёрным ящиком: первое прочтение брало произведение (см. self_review F25).
        # Произведение — только если строки нельзя прочитать (переменные не равны V(h) или длина строки не та).
        if ji and sorted(ji["variables"]) == sorted(V) and all(len(r) == len(ji["variables"]) for r in ji["allowed"]):
            return [dict(zip(ji["variables"], row)) for row in ji["allowed"]]
        return [dict(zip(V, row)) for row in itertools.product(*[pred[v] for v in V])]

    def joint_errors(self, h):
        ji = h.get("joint_implications")
        if not ji:
            return []
        V = [i["variable"] for i in h["implications"]]
        pred = {i["variable"]: set(i["predicted"]) for i in h["implications"]}
        errs = []
        if sorted(ji["variables"]) != sorted(V) or len(set(ji["variables"])) != len(ji["variables"]):
            errs.append(f"joint_implications.variables {ji['variables']} не равны переменным следствий {V}")
            return errs
        for k, row in enumerate(ji["allowed"]):
            if len(row) != len(ji["variables"]):
                errs.append(f"joint_implications.allowed[{k}] длины {len(row)}, нужна {len(ji['variables'])}")
        if errs:
            return errs
        for j, v in enumerate(ji["variables"]):
            proj = {row[j] for row in ji["allowed"]}
            if proj != pred[v]:
                errs.append(f"проекция joint_implications на {v} = {sorted(proj)} не равна predicted {sorted(pred[v])}")
        return errs

    # ------------------------------------------------------------- D2–D3
    def evidence030(self, t, pos):
        """Свидетельство выполненных прямых знаковых измерений: {переменная: множество исходов}."""
        E = {}
        for m in self.sign_msrs():
            if self.is_proxy(m) or not self.executed_at(m, t, pos):
                continue
            L = self.outcome_labels(m)
            if L:
                E[m["variable"]] = set(L)
        return E

    def consistent030(self, h, E):
        rows = self.joint_rows(h)
        return any(all(r[v] in E[v] for v in E if v in r) for r in rows)

    # ------------------------------------------------------------- D4–D8
    def open030(self, t, pos):
        """O: [(m, P(m), вид)]."""
        out = []
        for m in self.sign_msrs():
            ex = self.executed_at(m, t, pos)
            if not ex:
                out.append((m, set(m["resolution"]["outcomes"]), "unexecuted"))
            elif self.is_proxy(m):
                out.append((m, set(m["resolution"]["outcomes"]), "proxy"))
            else:
                L = self.outcome_labels(m) or set()
                if len(L) > 1:
                    out.append((m, set(L), "noisy"))
        return out

    def _alive(self, Cset, E, S, prof):
        E2 = {k: set(v) for k, v in E.items()}
        for (m, _, _), lab in zip(S, prof):
            E2[m["variable"]] = {lab}
        return [h for h in Cset if self.consistent030(self.hyps[h], E2)]

    def sufficient030(self, Cset, ans_of, E, S):
        for prof in itertools.product(*[sorted(P) for _, P, _ in S]):
            alive = self._alive(Cset, E, S, prof)
            if alive and len({ans_of[h] for h in alive}) == 1:
                return True
        return False

    def m_star(self, Cset, ans_of, E, O):
        minimal = []
        for r in range(1, len(O) + 1):
            for S in itertools.combinations(O, r):
                ids = frozenset(m["id"] for m, _, _ in S)
                if any(mm <= ids for mm in minimal):
                    continue  # надмножество минимального — не минимально (монотонность D5)
                if self.sufficient030(Cset, ans_of, E, S):
                    minimal.append(ids)
        return set().union(*minimal) if minimal else set(), [sorted(x) for x in minimal]

    def informative030(self, Cset, ans_of, E, om):
        m, P, _ = om
        A = {h: frozenset(l for l in P if self._alive([h], E, [om], [l])) for h in Cset}
        return any(A[a] != A[b] for a in Cset for b in Cset if ans_of[a] != ans_of[b])

    def derive030(self, qid, t, pos):
        q = self.questions[qid]
        ans_of = {h: a["label"] for a in q["answers"] for h in a["hypothesis_ids"]}
        E = self.evidence030(t, pos)
        Cset = [h for h in ans_of if h in self.hyps and self.consistent030(self.hyps[h], E)]
        if not Cset:
            return dict(rule="R1", status="model_rejected", stop="model_rejected", named=set(), answer=None)
        answers = {ans_of[h] for h in Cset}
        if len(answers) == 1:
            return dict(rule="R2", status="resolved_within_limits", stop="protocol_complete", named=set(), answer=answers.pop())
        O = self.open030(t, pos)
        mstar, minimal = self.m_star(Cset, ans_of, E, O)
        b = self.case["budget"]
        remaining = None if b is None else C.dec(b["amount"]) - self.spent(t, pos)

        def affordable(m):
            if remaining is None:
                return True
            if m["cost"]["unit"] != b["unit"]:
                return False
            return C.dec(m["cost"]["amount"]) <= remaining

        K = [om[0]["id"] for om in O if om[2] == "unexecuted" and om[0]["availability"] == "available_public"
             and affordable(om[0]) and (om[0]["id"] in mstar or self.informative030(Cset, ans_of, E, om))]
        base = dict(answer=None, minimal_sets=minimal, C=sorted(Cset))
        if K:
            return dict(base, rule="R3", status=None, stop=None, named=set(K))
        if not mstar:
            return dict(base, rule="R7", status="non_identifiable", stop="non_identifiable", named=set())
        kinds = {om[0]["id"]: om for om in O}
        ms = [kinds[x] for x in mstar]
        if any(k == "unexecuted" and m["availability"] == "available_public" for m, _, k in ms):
            return dict(base, rule="R4", status="insufficient_evidence", stop="budget_exhausted", named=set(mstar))
        if any(k == "noisy" for _, _, k in ms):
            return dict(base, rule="R5", status="insufficient_evidence", stop="noise_limited", named=set(mstar))
        if any(k == "proxy" for _, _, k in ms):
            return dict(base, rule="RP", status="insufficient_evidence", stop="proxy_limited", named=set(mstar))
        return dict(base, rule="R6", status="non_identifiable", stop="data_unavailable", named=set(mstar))

    # ------------------------------------------------------------ гипотезы
    def _closure(self, m):
        return set(m["result_observation_ids"]) | self.observations_behind([m["outcome"]["calculation_id"]])

    def check_hypotheses030(self):
        sm = self.sign_msrs()
        vars_ = [m["variable"] for m in sm]
        for v in sorted({x for x in vars_ if vars_.count(x) > 1}):
            self.add("E_MSR_STATE", v, f"у знаковых измерений одна переменная {v} (0.3.0: переменные попарно разные)")
        E = self.evidence030(self.INF, None)
        direct = [m for m in sm if not self.is_proxy(m) and self.executed_at(m, self.INF, None) and self.outcome_labels(m)]
        for hid, h in self.hyps.items():
            vs = [i["variable"] for i in h["implications"]]
            dup = sorted({x for x in vs if vs.count(x) > 1})
            if dup:
                self.add("E_HYP_STATE", hid, f"несколько следствий для одной переменной: {dup}")
            for e in self.joint_errors(h):
                self.add("E_HYP_STATE", hid, e)
            excl = not self.consistent030(h, E)
            st, eb = h["state"], h["eliminated_by"]
            if excl and st != "eliminated":
                self.add("E_HYP_STATE", hid, "гипотеза не согласована со свидетельством (D3): должна быть исключена")
            if not excl and st == "eliminated":
                self.add("E_HYP_STATE", hid, "исключение не подтверждается: гипотеза согласована со свидетельством (D3)")
            if st == "eliminated" and not eb:
                self.add("E_HYP_STATE", hid, "гипотеза исключена без eliminated_by")
            if st != "eliminated" and eb:
                self.add("E_HYP_STATE", hid, f"eliminated_by задано при состоянии {st}")
            if not (excl and st == "eliminated" and eb):
                continue
            pred = {i["variable"]: set(i["predicted"]) for i in h["implications"]}
            singles = [m for m in direct if m["variable"] in pred and not (pred[m["variable"]] & self.outcome_labels(m))]
            idx, obs = eb["implication_index"], set(eb["observation_ids"])
            if singles:
                if idx is None:
                    self.add("E_HYP_STATE", hid, "implication_index = null, хотя следствие нарушено в одиночку измерением "
                                                 f"{[m['id'] for m in singles]}")
                elif idx >= len(h["implications"]):
                    self.add("E_HYP_STATE", hid, f"implication_index={idx} вне списка следствий")
                else:
                    v = h["implications"][idx]["variable"]
                    ok = [m for m in singles if m["variable"] == v and obs <= self._closure(m)]
                    if not ok:
                        self.add("E_HYP_STATE", hid, "указанные следствие и наблюдения не образуют нарушения в одиночку")
            else:
                if idx is not None:
                    self.add("E_HYP_STATE", hid, "исключение только совместными исходами: implication_index обязан быть null")
                allowed = set().union(*[self._closure(m) for m in direct if m["variable"] in pred]) if direct else set()
                if not obs <= allowed:
                    self.add("E_HYP_STATE", hid, "observation_ids вне замыканий расчётов исходов выполненных прямых измерений V(h)")

    # ----------------------------------------------------------------- C1
    def check_scope030(self, vid, v, cl):
        if cl["claim_type"] not in SCOPE_CLAIM_TYPES:
            return
        st = v["status"]
        failed = any(a["result"] == "fail" for a in v["axes"].values())
        if not (st == "supported_within_limits" or (st == "refuted" and not failed)):
            return
        sc = (cl["formal"] or {}).get("scope")
        if not sc:
            self.add("E_SCOPE", vid, f"{st} по утверждению {cl['id']} без formal.scope")
            return
        basis = list(v["calculation_ids"]) + list(v["evidence_ids"]) + ([cl["calculation_id"]] if cl["calculation_id"] else []) + list(cl["evidence_ids"])
        obs = [self.obs[o] for o in sorted(self.observations_behind(basis))]
        P = (_d(sc["period"]["start"]), _d(sc["period"]["end"]))
        B = (_d(sc["base_period"]["start"]), _d(sc["base_period"]["end"])) if sc["base_period"] else None

        def inside(o, w):
            return w is not None and _d(o["observed_period"]["start"]) >= w[0] and _d(o["observed_period"]["end"]) <= w[1]

        for o in obs:
            bad = []
            if o["variable"] != sc["variable"]:
                bad.append(f"variable {o['variable']}")
            if o["entity"]["region"] not in sc["regions"]:
                bad.append(f"регион {o['entity']['region']}")
            if sc["product"] is not None and o["entity"]["product"] != sc["product"]:
                bad.append(f"товар {o['entity']['product']}")
            if not (inside(o, P) or inside(o, B)):
                bad.append(f"период {o['observed_period']['start']}…{o['observed_period']['end']}")
            if bad:
                self.add("E_SCOPE", vid, f"наблюдение {o['id']} вне области утверждения: {', '.join(bad)}")

        def covered(region, w):
            # ПРОЧТЕНИЕ (Q46): observed_period включает оба конца; «лежащих в» — целиком внутри окна
            days = set()
            for o in obs:
                if o["entity"]["region"] == region and inside(o, w):
                    d0, d1 = _d(o["observed_period"]["start"]), _d(o["observed_period"]["end"])
                    days.update(d0 + dt.timedelta(k) for k in range((d1 - d0).days + 1))
            need = {w[0] + dt.timedelta(k) for k in range((w[1] - w[0]).days + 1)}
            return need <= days

        for reg in sc["regions"]:
            if not covered(reg, P):
                self.add("E_SCOPE", vid, f"наблюдения региона {reg} не покрывают scope.period {sc['period']['start']}…{sc['period']['end']}")
            if B and not covered(reg, B):
                self.add("E_SCOPE", vid, f"наблюдения региона {reg} не покрывают scope.base_period")

    # ----------------------------------------------------------------- S2
    def check_s2(self):
        by = {}
        for v in self.verdicts.values():
            if v["subject"]["type"] == "claim" and v["error_control"]["method"] in STAT_METHODS:
                by.setdefault(v["subject"]["id"], []).append(v)
        for cid, vs in by.items():
            alphas = {repr(v["error_control"]["alpha"]) for v in vs}
            if len(alphas) > 1:
                self.add("E_VERDICT_RULE", cid, f"S2: у прогонов утверждения разные alpha {sorted(alphas)}")
            s = sum(Fraction(1, v["error_control"]["family_size"]) for v in vs)
            if s > 1:
                self.add("E_VERDICT_RULE", cid, f"S2: сумма 1/family_size по {len(vs)} прогонам = {s} > 1")
