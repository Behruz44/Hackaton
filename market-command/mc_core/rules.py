"""Правила контрактов 0.3.0 для вопроса: определения D1–D8 раздела «Вывод статуса по вопросу (R1–R7, RP)».

Реализовано по тексту спецификации, кода валидатора автор не видел. Модуль не знает ни о бюджете, ни о
доступности, ни о записях: он отвечает на вопросы «согласована ли гипотеза со свидетельством», «какие наборы
открытых измерений достаточны», «что такое M*» и «какие открытые измерения информативны».

Обозначения спецификации
------------------------
J(h)   совместные исходы гипотезы: множество сочетаний исходов по её переменным V(h) (D1);
E      свидетельство: для переменной выполненного прямого измерения — множество полученных исходов (D2);
       измерение-заместитель свидетельством не является (P1);
C      гипотезы вопроса, согласованные со свидетельством (D3): есть сочетание из J(h), которое по каждой
       измеренной переменной из V(h) попадает в множество её исходов;
O      открытые измерения (D4): невыполненные (любой объявленный исход), шумные (один из полученных исходов),
       заместители (любой объявленный исход);
S      набор открытых измерений достаточен (D5), если при некотором выборе по одному исходу на измерение
       набора гипотезы из C, согласованные с E и этим выбором, существуют и дают один ответ;
M*     объединение всех минимальных по включению достаточных наборов (D6); ответ достижим ⇔ M* не пусто;
A(h,m) исходы открытого измерения m, при которых h остаётся согласованной (D7); m информативно, если для
       двух гипотез из C с разными ответами множества A различны.

Перебор достаточных наборов экспоненциален по числу открытых измерений: 4**n проверок в худшем случае. В
объявленной модели n не больше четырёх. При n больше MAX_OPEN анализ не выполняется (TooManyOpen): молчаливого
упрощения правила нет.
"""
from __future__ import annotations

from itertools import combinations, product

MAX_OPEN = 10
KINDS = ("unexecuted", "noisy", "proxy")


class TooManyOpen(ValueError):
    """Открытых измерений больше MAX_OPEN: достаточные наборы не перебираются."""


def joint_rows(implications: list, joint: dict | None) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """V(h) и J(h) по записи гипотезы (D1). Без joint_implications — произведение множеств predicted.

    Возвращает (переменные, сочетания); сочетания выровнены по порядку переменных.
    Нарушение условий D1 — ValueError с описанием (валидатор на это отвечает кодом E_HYP_STATE).
    """
    variables = tuple(imp["variable"] for imp in implications)
    if len(set(variables)) != len(variables):
        raise ValueError("несколько следствий для одной переменной")
    predicted = {imp["variable"]: list(imp["predicted"]) for imp in implications}
    if joint is None:
        return variables, [tuple(row) for row in product(*(predicted[v] for v in variables))]
    declared_vars = tuple(joint["variables"])
    if set(declared_vars) != set(variables) or len(declared_vars) != len(variables):
        raise ValueError("joint_implications.variables не совпадает с переменными следствий")
    rows = []
    for row in joint["allowed"]:
        if len(row) != len(declared_vars):
            raise ValueError("строка joint_implications.allowed не той длины, что variables")
        by_var = dict(zip(declared_vars, row))
        rows.append(tuple(by_var[v] for v in variables))
    for i, v in enumerate(variables):
        if {row[i] for row in rows} != set(predicted[v]):
            raise ValueError(f"проекция joint_implications.allowed на {v} не равна predicted")
    return variables, rows


def consistent(variables, rows, evidence: dict) -> bool:
    """D3: есть ли сочетание из J(h), попадающее в множество исходов каждой измеренной переменной из V(h)."""
    checks = [(i, evidence[v]) for i, v in enumerate(variables) if v in evidence]
    return any(all(row[i] in allowed for i, allowed in checks) for row in rows)


def cross_pairs(class_sizes) -> int:
    """Число пар гипотез с разными ответами при заданных размерах классов."""
    sizes = list(class_sizes)
    total = sum(sizes)
    return (total * total - sum(n * n for n in sizes)) // 2


class Analysis:
    """Достаточные наборы, M* и информативность для одного состояния цикла.

    hyps      {гипотеза: (переменные V(h), сочетания J(h))} — гипотезы вопроса; исключённые отбрасываются здесь же
    answers   {гипотеза: метка ответа}
    evidence  {переменная: множество исходов} — выполненные прямые измерения, включая шумные
    open_     {измерение: (переменная, возможные исходы P(m), вид)}, вид — "unexecuted", "noisy" или "proxy";
              переменная шумного измерения есть и в evidence (с множеством полученных исходов)
    """

    def __init__(self, hyps: dict, answers: dict, evidence: dict, open_: dict):
        if len(open_) > MAX_OPEN:
            raise TooManyOpen(f"открытых измерений {len(open_)}, перебор достаточных наборов ограничен {MAX_OPEN}")
        self.order = sorted(open_)
        self.outcomes = {m: tuple(open_[m][1]) for m in self.order}
        self.kind = {m: open_[m][2] for m in self.order}
        noisy_vars = {open_[m][0] for m in self.order if open_[m][2] == "noisy"}
        clean = {v: labels for v, labels in evidence.items() if v not in noisy_vars}
        self.answers = answers
        self._full: dict[str, int] = {}
        self._by: dict[str, dict] = {}          # гипотеза -> измерение -> исход -> маска сочетаний
        self._default: dict[str, dict] = {}     # гипотеза -> измерение -> маска, когда измерение не входит в набор
        for h, (variables, rows) in hyps.items():
            index = {v: i for i, v in enumerate(variables)}
            checks = [(index[v], labels) for v, labels in clean.items() if v in index]
            kept = [row for row in rows if all(row[i] in labels for i, labels in checks)]
            full = (1 << len(kept)) - 1
            by, default = {}, {}
            for m in self.order:
                var = open_[m][0]
                if var in index:
                    i = index[var]
                    by[m] = {o: sum(1 << j for j, row in enumerate(kept) if row[i] == o) for o in self.outcomes[m]}
                else:
                    by[m] = dict.fromkeys(self.outcomes[m], full)
                if self.kind[m] == "noisy":                      # вне набора шумное измерение ограничивает полученными исходами
                    mask = 0
                    for o in self.outcomes[m]:
                        mask |= by[m][o]
                    default[m] = mask
                else:
                    default[m] = full
            base = full
            for m in self.order:
                base &= default[m]
            if base:                                             # гипотеза согласована со свидетельством: она в C
                self._full[h], self._by[h], self._default[h] = full, by, default
        self.alive = sorted(self._full)
        self.classes = sorted({answers[h] for h in self.alive})
        self.minimal: list[tuple[str, ...]] = []
        self.conditions: list[tuple[tuple, str]] = []            # ((измерение, исход), ...) -> ответ, по минимальным наборам
        self._search()
        self.m_star = sorted({m for s in self.minimal for m in s})
        self.attainable = bool(self.minimal)
        self.informative = [m for m in self.order if self._informative(m)]

    # ---------- согласованность при выбранных исходах ----------

    def _mask(self, h: str, chosen: dict) -> int:
        """Сочетания гипотезы, согласованные с E и с исходами chosen = {измерение: исход}."""
        mask, by, default = self._full[h], self._by[h], self._default[h]
        for m in self.order:
            mask &= by[m][chosen[m]] if m in chosen else default[m]
            if not mask:
                break
        return mask

    def class_sizes(self, chosen: dict) -> dict:
        """{ответ: число гипотез из C, согласованных с E и исходами chosen}."""
        sizes: dict[str, int] = {}
        for h in self.alive:
            if self._mask(h, chosen):
                sizes[self.answers[h]] = sizes.get(self.answers[h], 0) + 1
        return sizes

    def survivors(self, chosen: dict) -> list[str]:
        return [h for h in self.alive if self._mask(h, chosen)]

    # ---------- достаточные наборы (D5) и M* (D6) ----------

    def _profiles(self, subset: tuple) -> list[tuple[tuple, str]]:
        """Профили набора, при которых согласованные гипотезы существуют и дают один ответ."""
        found = []
        for labels in product(*(self.outcomes[m] for m in subset)):
            sizes = self.class_sizes(dict(zip(subset, labels)))
            if len(sizes) == 1:
                found.append((tuple(zip(subset, labels)), next(iter(sizes))))
        return found

    def _search(self) -> None:
        for size in range(len(self.order) + 1):
            for subset in combinations(self.order, size):
                if any(set(smaller) <= set(subset) for smaller in self.minimal):
                    continue                                     # надмножество достаточного набора не минимально
                profiles = self._profiles(subset)
                if profiles:
                    self.minimal.append(subset)
                    self.conditions.extend(profiles)

    def sufficient(self, subset) -> bool:
        return bool(self._profiles(tuple(sorted(subset))))

    # ---------- информативность (D7) ----------

    def admitted(self, h: str, m: str) -> frozenset:
        """A(h, m): исходы открытого измерения m, при которых гипотеза остаётся согласованной."""
        return frozenset(o for o in self.outcomes[m] if self._mask(h, {m: o}))

    def _informative(self, m: str) -> bool:
        if len(self.classes) < 2:
            return False
        return len({self.admitted(h, m) for h in self.alive}) > 1

    def twins(self) -> tuple[str, str] | None:
        """Первая по идентификаторам пара гипотез с разными ответами, неразличимая никаким сочетанием исходов
        открытых измерений: при любом выборе исходов обе согласованы или обе не согласованы."""
        if not self.order:
            return (self.alive[0], next(h for h in self.alive if self.answers[h] != self.answers[self.alive[0]])) \
                if len(self.classes) > 1 else None
        signature = {}
        for h in self.alive:
            signature[h] = frozenset(labels for labels in product(*(self.outcomes[m] for m in self.order))
                                     if self._mask(h, dict(zip(self.order, labels))))
        for i, a in enumerate(self.alive):
            for b in self.alive[i + 1:]:
                if self.answers[a] != self.answers[b] and signature[a] == signature[b]:
                    return a, b
        return None


def describe(conditions: list, limit: int = 12) -> str:
    """Условия словами: «измерение = исход и измерение = исход → ответ; ...»."""
    shown = ["{} → {}".format(" и ".join(f"{m} = {o}" for m, o in condition), answer)
             for condition, answer in conditions[:limit]]
    tail = "; остальные сочетания не перечислены" if len(conditions) > limit else ""
    return "; ".join(shown) + tail
