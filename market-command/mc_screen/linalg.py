"""Метод наименьших квадратов малой размерности на стандартной библиотеке.

Матрица регрессии задаётся столбцами. Столбцы нормируются к единичной длине, затем раскладываются
ортогонализацией Грама–Шмидта с повторным проходом (X̃ = Q·R). Нормальные уравнения не используются:
у них число обусловленности возводится в квадрат.

Мера коллинеарности столбца j (SPEC, раздел 5.3): tau_j — длина той части нормированного столбца j,
которая ортогональна линейной оболочке остальных столбцов; tau_j = 1 / sqrt([(X̃ᵀX̃)⁻¹]_jj).
Матрица считается вырожденной, если min_j tau_j < COLLINEAR_TOL.
"""
from __future__ import annotations

import math
import operator

COLLINEAR_TOL = 1e-6      # порог tau (SPEC 5.3)
_PIVOT_FLOOR = 1e-10      # ниже этого столбец считается линейной комбинацией предыдущих без дальнейших вычислений

try:                      # Python 3.12+: сумма произведений с повышенной точностью, реализована в C
    dot = math.sumprod
except AttributeError:    # pragma: no cover - старые версии интерпретатора
    def dot(a, b):
        return sum(map(operator.mul, a, b))


class CollinearError(ValueError):
    """Столбцы матрицы регрессии линейно зависимы в пределах допуска."""


class Design:
    """Разложение матрицы регрессии, заданной столбцами одинаковой длины."""

    def __init__(self, columns: list[list[float]]):
        if not columns:
            raise ValueError("матрица регрессии без столбцов")
        self.p = len(columns)
        self.n = len(columns[0])
        if any(len(c) != self.n for c in columns):
            raise ValueError("столбцы разной длины")
        if self.n < self.p:
            raise CollinearError("строк меньше, чем параметров")
        self.columns = columns
        self.scales = [math.sqrt(dot(c, c)) for c in columns]
        if min(self.scales) == 0.0:
            raise CollinearError("нулевой столбец")
        self.q: list[list[float]] = []
        self.r = [[0.0] * self.p for _ in range(self.p)]   # верхняя треугольная, r[i][j] при i <= j
        for j, (col, s) in enumerate(zip(columns, self.scales)):
            v = [x / s for x in col]
            for _ in range(2):                              # повторный проход убирает потерю ортогональности
                for i, qi in enumerate(self.q):
                    h = dot(qi, v)
                    self.r[i][j] += h
                    v = [a - h * b for a, b in zip(v, qi)]
            norm = math.sqrt(dot(v, v))
            if norm < _PIVOT_FLOOR:
                raise CollinearError(f"столбец {j} линейно зависит от предыдущих")
            self.r[j][j] = norm
            self.q.append([x / norm for x in v])
        self.tau = self._tolerances()
        self.min_tau = min(self.tau)
        if self.min_tau < COLLINEAR_TOL:
            raise CollinearError(f"min tau = {self.min_tau:.3e} < {COLLINEAR_TOL:.0e}")

    # --- треугольные системы -------------------------------------------------------------------
    def _solve_upper(self, b: list[float]) -> list[float]:
        """R·x = b."""
        x = [0.0] * self.p
        for i in range(self.p - 1, -1, -1):
            row = self.r[i]
            x[i] = (b[i] - sum(row[k] * x[k] for k in range(i + 1, self.p))) / row[i]
        return x

    def _solve_lower_transposed(self, b: list[float]) -> list[float]:
        """Rᵀ·x = b."""
        x = [0.0] * self.p
        for i in range(self.p):
            x[i] = (b[i] - sum(self.r[k][i] * x[k] for k in range(i))) / self.r[i][i]
        return x

    def _tolerances(self) -> list[float]:
        inv_cols = []
        for i in range(self.p):
            e = [0.0] * self.p
            e[i] = 1.0
            inv_cols.append(self._solve_upper(e))           # i-й столбец R⁻¹
        return [1.0 / math.sqrt(sum(inv_cols[i][j] ** 2 for i in range(self.p))) for j in range(self.p)]

    # --- оценки ----------------------------------------------------------------------------------
    def project(self, y: list[float]) -> list[float]:
        """Координаты y в ортонормированном базисе столбцов: Qᵀy."""
        return [dot(qi, y) for qi in self.q]

    def solve(self, y: list[float]) -> list[float]:
        """Коэффициенты МНК в исходном масштабе столбцов."""
        if len(y) != self.n:
            raise ValueError("длина отклика не совпадает с числом строк")
        scaled = self._solve_upper(self.project(y))
        return [b / s for b, s in zip(scaled, self.scales)]

    def fitted(self, beta: list[float]) -> list[float]:
        out = [0.0] * self.n
        for b, col in zip(beta, self.columns):
            out = [o + b * x for o, x in zip(out, col)]
        return out

    def functional(self, c: list[float]) -> tuple[list[float], float]:
        """Для линейной комбинации cᵀβ возвращает (g, v): cᵀβ̂ = g·(Qᵀy), v = cᵀ(XᵀX)⁻¹c = g·g."""
        if len(c) != self.p:
            raise ValueError("длина вектора комбинации не совпадает с числом параметров")
        g = self._solve_lower_transposed([ci / s for ci, s in zip(c, self.scales)])
        return g, dot(g, g)
