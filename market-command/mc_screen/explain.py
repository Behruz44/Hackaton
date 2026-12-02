"""Объяснение сигнала: вклад по лагам, эпизоды, текст, ограничения, нужные данные (SPEC, разделы 10–12).

Тексты не называют результат нарушением, сговором или доказательством: сигнал — повод для исследования.
"""
from __future__ import annotations

import math

from .model import Fit
from .prep import Series

LIMIT_PROXY = ("Цена входа — заместитель издержек: это цена сырья из того же набора данных, а не закупочная цена "
               "производителя товара; фактические издержки производителя неизвестны.")
LIMIT_NOMINAL = ("Цены номинальные: поправка на общую инфляцию не делалась, общий рост цен может выглядеть как "
                 "неполный перенос снижения.")
LIMIT_AVERAGE = ("Используются усреднённые ряды (в наборе статистики — средние цены по стране): различия между "
                 "регионами, продавцами и форматами торговли не видны.")
LIMIT_NOT_PROOF = ("Сигнал не доказывает нарушение и не является юридическим выводом; это повод для исследования.")
LIMIT_OTHER_EXPLANATIONS = (
    "У асимметрии переноса есть объяснения без нарушения: запасы, купленные по прежней цене; договорные цены "
    "поставки; издержки смены цен (издержки меню); изменение иных статей себестоимости (энергия, труд, аренда, "
    "логистика, налоги).")
LIMIT_METHOD = ("p-значение опирается на допущения метода (линейная модель с лагами 0..K, стационарные остатки "
                "с короткой зависимостью); при нарушении допущений доля ложных сигналов меняется.")
LIMIT_VIEWED = ("Данные были просмотрены до объявления процедуры: результат — применение метода, а не его "
                "независимая проверка.")
LIMIT_FEW_DECLINES = ("Оценки переноса снижения опираются на небольшое число месяцев снижения цены входа (их число — "
                      "поле n_input_down): несколько эпизодов могут заметно изменить оценку.")
LIMIT_SPEED = ("Тест видит суммарный перенос за месяц изменения и K следующих, а не скорость: асимметрия скорости "
               "внутри K месяцев (снижение переносится позже, но в той же сумме) не обнаруживается; перенос позже K "
               "месяцев не учитывается.")
LIMIT_ERRORS_IN_VARIABLES = ("Цена входа измеряет издержки с ошибкой: ошибка в регрессоре смещает оценки переноса "
                             "(обычно к нулю) и может менять оценку асимметрии.")
LIMIT_OWN_TRIALS = ("На собственных испытаниях автора метода доля ложных сигналов в части симметричных миров выше "
                    "объявленного уровня (до 46 из 500 при уровне 0,05; в семействе из 7 пар — до 47 из 500 запусков "
                    "хотя бы с одним ложным сигналом); независимая оценка — у W2.")
MANDATORY_LIMITS = (LIMIT_PROXY, LIMIT_NOMINAL, LIMIT_AVERAGE, LIMIT_NOT_PROOF, LIMIT_OTHER_EXPLANATIONS, LIMIT_METHOD,
                    LIMIT_FEW_DECLINES, LIMIT_SPEED, LIMIT_ERRORS_IN_VARIABLES)

NEEDED_DATA = (
    "Закупочные (оптовые, договорные) цены входа у производителей товара по месяцам.",
    "Структура себестоимости товара: доля входа, энергия, труд, аренда, логистика, налоги.",
    "Запасы сырья и готового товара, сроки поставки и условия договоров.",
    "Цены и объёмы продаж по регионам и по отдельным продавцам.",
    "Индекс потребительских цен за те же месяцы для пересчёта в реальные цены.",
)

REASON_TEXT = {
    "too_few_rows": "мало пригодных месяцев",
    "too_few_input_up": "мало месяцев с ростом цены входа",
    "too_few_input_down": "мало месяцев со снижением цены входа",
    "collinear_design": "изменения цены входа не позволяют разделить лаги (столбцы регрессии линейно зависимы)",
}


def limits(viewed_before_declaration: bool, status: str) -> list[str]:
    return [*MANDATORY_LIMITS, *([LIMIT_OWN_TRIALS] if status == "signal" else []),
            *([LIMIT_VIEWED] if viewed_before_declaration else [])]


def needed_data(status: str, min_data: dict) -> list[str]:
    extra = []
    if status == "insufficient_data":
        extra.append(
            f"Более длинный ряд без пропусков: не менее {min_data['rows']} пригодных месяцев, из них не менее "
            f"{min_data['input_up']} с ростом и {min_data['input_down']} со снижением цены входа.")
    return [*extra, *NEEDED_DATA]


def by_lag(f: Fit, lag_k: int) -> list[dict]:
    out, cum_up, cum_down = [], 0.0, 0.0
    for k in range(lag_k + 1):
        up, down = f.beta[1 + k], f.beta[2 + lag_k + k]
        cum_up += up
        cum_down += down
        out.append({"lag": k, "b_up": up, "b_down": down, "difference": up - down,
                    "cumulative_up": cum_up, "cumulative_down": cum_down,
                    "cumulative_asymmetry": cum_up - cum_down})
    return out


def episodes(s: Series, f: Fit, dead_zone: float, min_gap: float) -> tuple[list[dict], int]:
    """Месяцы снижения цены входа, после которых изменение цены товара за окно выше подгонки симметричной модели.

    Возвращает (все эпизоды по убыванию недостающего снижения, число оценённых месяцев снижения).
    """
    position = {t: i for i, t in enumerate(s.rows)}
    found, evaluated = [], 0
    for t in s.rows:
        if not s.dc[t] < -dead_zone:
            continue
        window = [position.get(t + j) for j in range(s.lag_k + 1)]
        if any(i is None for i in window):
            continue
        evaluated += 1
        actual = math.fsum(s.dp[t + j] for j in range(s.lag_k + 1))
        predicted = math.fsum(f.fitted_sym[i] for i in window)
        gap = actual - predicted
        if gap > min_gap:
            found.append({"month": s.months[t], "window_end": s.months[t + s.lag_k], "input_change": s.dc[t],
                          "output_change_actual": actual, "output_change_symmetric_window": predicted,
                          "response_to_this_decline_symmetric": math.fsum(f.beta_sym[1:]) * s.dc[t],
                          "shortfall": gap})
    found.sort(key=lambda e: (-e["shortfall"], e["month"]))
    return found, evaluated


# ---------- текст ----------

def _num(x: float, digits: int = 2, sign: bool = False) -> str:
    return f"{x:{'+' if sign else ''}.{digits}f}".replace(".", ",")


def _p(x: float) -> str:
    return f"{x:.4f}".replace(".", ",")


def _pct(log_change: float) -> str:
    return _num((math.exp(log_change) - 1.0) * 100.0, 1, sign=True) + "%"


def _head(pair: dict) -> str:
    return f"«{pair['output_name']} ← {pair['input_name']}»"


def _viewed(viewed: bool) -> str:
    return " Данные были просмотрены до объявления процедуры: это применение метода, а не его проверка." if viewed else ""


def text_insufficient(pair: dict, reasons: list[str], counts: dict, min_data: dict, viewed: bool) -> str:
    why = "; ".join(REASON_TEXT[r] for r in reasons)
    return (f"Данных недостаточно, тест не выполнялся. {_head(pair)}: {why}. Пригодных месяцев {counts['n']} "
            f"(нужно не менее {min_data['rows']}), с ростом цены входа {counts['up']} (нужно {min_data['input_up']}), "
            f"со снижением {counts['down']} (нужно {min_data['input_down']}). "
            f"Это не означает ни наличия, ни отсутствия асимметрии переноса." + _viewed(viewed))


def text_tested(pair: dict, status: str, s: Series, f: Fit, counts: dict, p_value: float, p_adjusted: float,
                family_size: int, alpha: float, lags: list[dict], shown: list[dict], total_episodes: int,
                evaluated: int, viewed: bool, min_gap: float) -> str:
    span = s.lag_k + 1
    passthrough = (f"рост цены входа на 1% сопровождался изменением цены товара на {_num(f.cpt_up, sign=True)}% "
                   f"за {span} мес. (месяц изменения и {s.lag_k} следующих), снижение на 1% — изменением на "
                   f"{_num(-f.cpt_down, sign=True)}%")
    test = (f"p = {_p(p_value)}, с поправкой Холма на {family_size} пар p = {_p(p_adjusted)}, "
            f"уровень {_num(alpha)}")
    period = f"по {counts['n']} месяцам ({s.months[s.rows[0]]} – {s.months[s.rows[-1]]})"
    if status == "no_signal":
        return (f"Сигнала нет. {_head(pair)}: {period} {passthrough}. Оценка асимметрии A = {_num(f.asymmetry, 3, True)} "
                f"не отличается от симметричного переноса на объявленном уровне: {test}. Это не доказывает, что "
                f"перенос симметричен: при {counts['down']} месяцах снижения цены входа умеренная асимметрия может "
                f"остаться незамеченной." + _viewed(viewed))
    top = max(lags, key=lambda r: (r["difference"], -r["lag"]))
    parts = [
        f"Сигнал для исследования, не доказательство нарушения. {_head(pair)}: {period} {passthrough}.",
        f"Асимметрия A = {_num(f.asymmetry, 3, True)}. Если бы перенос был симметричным, такая или большая "
        f"асимметрия возникала бы случайно с оценённой вероятностью {test}.",
        f"Наибольшая разница между переносом роста и снижения — на лаге {top['lag']} мес. "
        f"({_num(top['difference'], 3, True)}).",
        f"Месяцев снижения цены входа, после которых изменение цены товара за {span} мес. оказалось выше "
        f"подгонки симметричной модели за то же окно более чем на {_num(min_gap * 100, 1)} п.п. (в единицах ln): "
        f"{total_episodes} из {evaluated} оценённых.",
    ]
    if shown:
        e = shown[0]
        parts.append(f"Крупнейший эпизод — {e['month']}: вход {_pct(e['input_change'])}; изменение цены товара за "
                     f"{e['month']} – {e['window_end']}: факт {_pct(e['output_change_actual'])}, подгонка симметричной "
                     f"модели за это окно {_pct(e['output_change_symmetric_window'])} (в подгонке учтены все изменения "
                     f"цены входа в окне и постоянный сдвиг, а не только это снижение); отклик симметричной модели "
                     f"только на это снижение — {_pct(e['response_to_this_decline_symmetric'])}.")
    parts.append("Асимметрия может объясняться без нарушения — см. ограничения и список нужных данных.")
    parts.append(LIMIT_OWN_TRIALS)
    return " ".join(parts) + _viewed(viewed)
