"""F5: утверждение из текста (RU/UZ) -> поля формы claims_live с показом, из какого фрагмента взято каждое поле.

Только правила (регулярные выражения и словари): без сети, без моделей. Результат — подсказка для формы:
специалист видит фрагмент-источник каждого поля и сам подтверждает или исправляет.

Принципы:
- поле заполняется, только если оно названо в тексте прямо или следует из слов-правил (например, «год к году»
  = тот же месяц годом ранее; «не изменилась» = величина 0). Всё остальное остаётся пустым и попадает в `unparsed`;
- неоднозначность (два товара, два направления, два числа, месяц без года, отрицание) не разрешается догадкой:
  поле пустое, причина — в `confidence_notes`;
- точность (`qualifier`) заполняется только при явном маркере («более чем», «не менее», «примерно»); иначе форма
  сама подставит «около»;
- «с <мес> <года> по <мес> <года>», «…dan …gacha», «за год/месяц к <мес> <года>»: два месяца — концы одного изменения;
  период A — конец (текущий), период B — начало (база), чтобы рост считался от начала к концу; вывод сдвигом
  («за год») отмечен в заметках; без года, с открытым концом, в обратном порядке или с чужими месяцами — пусто;
- обязательные поля формы: product, period_a, period_b, direction, magnitude, unit; `unparsed` перечисляет те из
  них, что не разобраны. Регион и допуск не разбираются.

    parse(text, lang) -> {"fields", "spans", "unparsed", "confidence_notes", "lang", "status", "ready_for_check"}
    python -m mc_mvp.claims_text          # пересчитать evidence/mvp/proof/claims_text_eval.json
"""
from __future__ import annotations

import json
import re

from . import CORE_TAG, VERSION
from .provenance import ROOT, sha256_file

REQUIRED = ("product", "period_a", "period_b", "direction", "magnitude", "unit")
CASES_PATH = "evidence/mvp/proof/claims_text_cases.json"
HOLDOUT_PATH = "evidence/mvp/proof/claims_text_holdout.json"
HOLDOUT2_PATH = "evidence/mvp/proof/claims_text_holdout2.json"
EVAL_PATH = "evidence/mvp/proof/claims_text_eval.json"

# ---------- товары: (регулярное выражение, id товара) в порядке приоритета ----------
# id — название товара в каталоге (как в claims_live.fields). Специальные значения: GRADE_FLOUR, GRADE_BREAD.

GRADE_FLOUR, GRADE_BREAD = "@flour", "@bread"
NOT_IN_CATALOG = "@absent"

_RU_PRODUCTS: list[tuple[str, str]] = [
    (r"(?:говяж|свин|баран|куриц|курин)\w*\s+тушенк\w*|тушенк\w*", NOT_IN_CATALOG),
    (r"хлеб\w*(?:\s+пшеничн\w+)?(?:\s+из\s+муки(?:\s+(?:высш\w+|перв\w+|1\s*-?\s*го|2\s*-?\s*го|второго))?(?:\s+сорт\w*)?)?", GRADE_BREAD),
    (r"мук[аиуеой]\w*(?:\s+пшеничн\w+)?(?:\s+(?:высш\w+|перв\w+|1\s*-?\s*го|2\s*-?\s*го|второго))?(?:\s+сорт\w*)?", GRADE_FLOUR),
    (r"масл\w*\s+подсолнечн\w+|подсолнечн\w+\s+масл\w*", "Масло подсолнечное (1 литр)"),
    (r"масл\w*\s+хлопков\w+|хлопков\w+\s+масл\w*", "Масло хлопковое (1 литр)"),
    (r"масл\w*\s+сливочн\w+|сливочн\w+\s+масл\w*", "Масло сливочное"),
    (r"мяс\w*\s+птиц\w+|куриц\w*|курин\w+|курятин\w*|птиц\w+", "Мясо птицы"),
    (r"говядин\w*|говяж\w+", "Говядина"), (r"баранин\w*|бараньего", "Баранина"),
    (r"рыб[аыуео]\w*", "Рыба всякая"), (r"молок\w*", "Молоко свежее (1 литр)"),
    (r"яйц\w*", "Яйца (10 штук)"), (r"сахар\w*", "Сахар песок"),
    (r"крупа\s+манн\w+|манн\w+\s+круп\w+|манк\w+", "Крупа манная"),
    (r"картофел\w*|картошк\w*", "Картофель"), (r"помидор\w*|томат\w*", "Помидоры"), (r"огурц\w*|огурец", "Огурцы"),
    (r"морков\w*", "Морковь"), (r"капуст\w*", "Капуста"), (r"баклажан\w*", "Баклажаны"),
    (r"перец\w*|перц\w*", "Перец болгарский"), (r"чеснок\w*", "Чеснок"), (r"тыкв\w*", "Тыква"),
    (r"лук\w*", "Лук репчатый"),
    (r"яблок\w*|яблоки", "Яблоки"), (r"груш\w*", "Груши"), (r"виноград\w*", "Виноград"), (r"арбуз\w*", "Арбуз"),
    (r"дын[яюеи]\w*", "Дыня"), (r"лимон\w*", "Лимоны"), (r"кишмиш\w*", "Кишмиш"),
    (r"фасол\w*", "Фасоль"), (r"горох\w*|горошк\w*", "Горох"), (r"маш\b|маша\b|маше\b", "Маш"),
    (r"рис\b|рис[аеуом]\b|рисов\w*", "Рис"), (r"ячмен\w*", "Ячмень"), (r"пшениц\w*", "Пшеница"),
    (r"кукуруз\w*", "Кукуруза"), (r"отруб\w*", "Отруби"), (r"комбикорм\w*", "Комбикорм"),
    (r"шрот\w*", "Шрот"), (r"шелух\w*", "Шелуха"),
]
_RU_AMBIGUOUS = [(r"мяс[оаеу]\w*", "«мясо» без вида (в каталоге говядина, баранина, мясо птицы)"),
                 (r"масл[оаеу]\w*", "«масло» без вида (подсолнечное, хлопковое, сливочное)")]

_UZ_PRODUCTS: list[tuple[str, str]] = [
    (r"(?:(?:oliy|birinchi|1-)\s*navli\s+)?(?:bug'doy\s+)?non\w*", GRADE_BREAD),
    (r"(?:(?:oliy|birinchi|1-)\s*navli\s+)?(?:bug'doy\s+)?un\w*", GRADE_FLOUR),
    (r"kungaboqar\s+yog'\w*", "Масло подсолнечное (1 литр)"), (r"paxta\s+yog'\w*", "Масло хлопковое (1 литр)"),
    (r"sariyog'\w*", "Масло сливочное"),
    (r"parranda\s+go'sht\w*|tovuq\s+go'sht\w*|tovuq\w*", "Мясо птицы"),
    (r"mol\s+go'sht\w*", "Говядина"), (r"qo'y\s+go'sht\w*", "Баранина"),
    (r"baliq\w*", "Рыба всякая"), (r"\bsut\w*", "Молоко свежее (1 литр)"), (r"tuxum\w*", "Яйца (10 штук)"),
    (r"shakar\w*", "Сахар песок"), (r"manna\s+yorma\w*", "Крупа манная"),
    (r"kartoshka\w*", "Картофель"), (r"pomidor\w*", "Помидоры"), (r"bodring\w*", "Огурцы"),
    (r"sabzi\w*", "Морковь"), (r"karam\w*", "Капуста"), (r"baqlajon\w*", "Баклажаны"),
    (r"bolgar\s+qalampir\w*|qalampir\w*", "Перец болгарский"), (r"sarimsoq\w*", "Чеснок"), (r"qovoq\w*", "Тыква"),
    (r"piyoz\w*", "Лук репчатый"), (r"olma\w*", "Яблоки"), (r"nok\w*", "Груши"), (r"uzum\w*", "Виноград"),
    (r"tarvuz\w*", "Арбуз"), (r"qovun\w*", "Дыня"), (r"limon\w*", "Лимоны"), (r"kishmish\w*", "Кишмиш"),
    (r"loviya\w*", "Фасоль"), (r"no'xat\w*", "Горох"), (r"\bmosh\w*", "Маш"), (r"guruch\w*", "Рис"),
    (r"arpa\w*", "Ячмень"), (r"bug'doy\w*", "Пшеница"), (r"makkajo'xori\w*", "Кукуруза"), (r"kepak\w*", "Отруби"),
    (r"omixta\s+yem\w*", "Комбикорм"), (r"shrot\w*", "Шрот"), (r"po'stloq\w*", "Шелуха"),
]
_UZ_AMBIGUOUS = [(r"go'sht\w*", "«go'sht» без вида (в каталоге говядина, баранина, мясо птицы)"),
                 (r"yog'\w*", "«yog'» без вида (подсолнечное, хлопковое масло)")]

# ---------- месяцы ----------

_RU_MONTHS = [(r"январ\w*", 1), (r"феврал\w*", 2), (r"март\w*", 3), (r"апрел\w*", 4), (r"(?:маем|май|мая|мае|маю)\b", 5),
              (r"июн\w*", 6), (r"июл\w*", 7), (r"август\w*", 8), (r"сентябр\w*", 9), (r"октябр\w*", 10),
              (r"ноябр\w*", 11), (r"декабр\w*", 12)]
_UZ_MONTHS = [(r"yanvar\w*", 1), (r"fevral\w*", 2), (r"mart\w*", 3), (r"aprel\w*", 4), (r"may\w*", 5), (r"iyun\w*", 6),
              (r"iyul\w*", 7), (r"avgust\w*", 8), (r"sent(?:y)?abr\w*", 9), (r"okt(?:y)?abr\w*", 10), (r"noyabr\w*", 11),
              (r"dekabr\w*", 12)]


_UZ_STEMS = [(r"yanvar", 1), (r"fevral", 2), (r"mart", 3), (r"aprel", 4), (r"may", 5), (r"iyun", 6), (r"iyul", 7),
             (r"avgust", 8), (r"sent(?:y)?abr", 9), (r"okt(?:y)?abr", 10), (r"noyabr", 11), (r"dekabr", 12)]
_ANY_UZ_STEM = "|".join(rx for rx, _ in _UZ_STEMS)


def _month_alt(table, prefix: str = "m") -> str:
    return "|".join(f"(?P<{prefix}{n}>{rx})" for rx, n in table)


def _month_of(match: re.Match, prefix: str = "") -> int:
    for n in range(1, 13):
        if match.group(f"{prefix}m{n}"):
            return n
    raise ValueError("месяц не найден")


_ANY_RU_MONTH = "|".join(rx for rx, _ in _RU_MONTHS)
_RU_YEAR = r"(?:(?P<y>20\d\d)(?:\s*(?:года|году|год|г\.|г\b))?|(?P<rel>(?:прошл|предыдущ)\w+\s+год\w*))"
_RU_MENTION = re.compile(
    rf"(?:\b(?P<n1>\d{{1,2}})\.(?P<ny>20\d\d)\b)"                                           # 10.2026
    rf"|(?:\b(?P<iy>20\d\d)-(?P<in>0[1-9]|1[0-2])\b)"                                       # 2026-10
    rf"|(?:\b(?:с\s+(?=(?:{_ANY_RU_MONTH})\s+по\s+))?(?:{_month_alt(_RU_MONTHS)})(?:(?:\s*[–—-]\s*|\s+по\s+)(?:{_month_alt(_RU_MONTHS, 't')}))?"
    rf"(?:\s+{_RU_YEAR})?)", re.I)

_UZ_YEAR = r"(?:(?P<y>20\d\d)\s*-?\s*(?:yil|y\.)\w*\s+)"
_UZ_MENTION = re.compile(
    rf"(?:\b(?P<iy>20\d\d)-(?P<in>0[1-9]|1[0-2])\b)"
    rf"|(?:(?P<rel>o'tgan\s+yil\w*\s+)?{_UZ_YEAR}?\b(?:{_month_alt(_UZ_MONTHS)})(?:\s+oy\w*)?)", re.I)

_RU_BEFORE_B = re.compile(r"(?:\bк|по\s+сравнению\s+с|в\s+сравнении\s+с|относительно|против|по\s+отношению\s+к|"
                          r"\bчем(?:\s+в)?|нежели(?:\s+в)?)\s*$", re.I)
_UZ_AFTER_B = re.compile(r"^\s*(?:nisbatan|qaraganda|solishtirganda|taqqoslaganda)\b", re.I)

# --- диапазоны и «за год к ...» (T-PROOF-3): конструкции, где два месяца — концы одного изменения ---
_RY = r"(?:\s+(?P<{y}>20\d\d)(?:\s*(?:года|году|год|г\.|г\b))?)"
_RU_RANGE = re.compile(rf"\b(?:с|от)\s+(?:{_month_alt(_RU_MONTHS, 'a')})\w*{_RY.format(y='ya')}\s+(?:по|до)\s+"
                       rf"(?:{_month_alt(_RU_MONTHS, 'b')})\w*{_RY.format(y='yb')}?", re.I)
_RU_RANGE_OPEN = re.compile(rf"\b(?:с|от)\s+(?:{_ANY_RU_MONTH})\w*{_RY.format(y='ya')}?\s+(?:по|до)\s+"
                            r"(?:настоящ\w+\s+врем\w+|сегодня\w*|сей\s+день|нынешн\w+\s+\w+)", re.I)
# месяц цифрами: ГГГГ-ММ, ММ.ГГГГ, ММ/ГГГГ (T-F5-7); два конца диапазона — две ветки с разными именами групп
def _numeric_month(tag: str) -> str:
    return (rf"(?:(?P<{tag}y1>20\d\d)-(?P<{tag}m1>0[1-9]|1[0-2])|(?P<{tag}m2>0[1-9]|1[0-2])[./](?P<{tag}y2>20\d\d))"
            rf"(?![\d./-])")


_NUM_RU_RANGE = re.compile(rf"\b(?:с|от)\s+{_numeric_month('a')}\s+(?:по|до)\s+{_numeric_month('b')}", re.I)
_NUM_UZ_RANGE = re.compile(rf"(?<![\d./-]){_numeric_month('a')}\s*dan\s+{_numeric_month('b')}\s*gacha", re.I)


def _num_month(m: re.Match, tag: str) -> tuple[int, int]:
    y, mo = m.group(f"{tag}y1") or m.group(f"{tag}y2"), m.group(f"{tag}m1") or m.group(f"{tag}m2")
    return int(y), int(mo)


_RU_PER_TO = re.compile(rf"\bза\s+(?P<per>год|месяц)\s+(?:к|по|до)\s+(?:{_month_alt(_RU_MONTHS, 'a')})\w*{_RY.format(y='ya')}?", re.I)
_RU_MULTI_TO = re.compile(rf"\bза\s+(?:\d+|дв\w+|тр\w+|четыр\w+|пят\w+)\s+(?:год\w*|лет|месяц\w*)\s+(?:к|по|до)\s+"
                          rf"(?:{_ANY_RU_MONTH})\w*{_RY.format(y='ya')}?", re.I)

_UY = r"(?:(?P<{y}>20\d\d)\s*-?\s*(?:yil|y\.)\w*\s+)"
_UY2 = r"(?:\s+(?P<{y}>20\d\d)(?:\s*-?\s*(?:yil|y\.)\w*?)?)"      # год после месяца: «mart 2024 dan», «mart 2024-yildan»
_UZ_RANGE = re.compile(rf"{_UY.format(y='ya')}?(?:{_month_alt(_UZ_STEMS, 'a')})\w*?{_UY2.format(y='ya2')}?\s*dan\s+"
                       rf"{_UY.format(y='yb')}?(?:{_month_alt(_UZ_STEMS, 'b')})\w*?{_UY2.format(y='yb2')}?\s*gacha", re.I)
_UZ_RANGE_BAD = re.compile(rf"{_UY.format(y='ya')}?(?:{_ANY_UZ_STEM})\w*?dan\s+(?:{_UY.format(y='yb')}?(?:{_ANY_UZ_STEM})\w*?gacha|"
                           r"hozirgacha|bugungacha|hozirgi\s+kungacha)", re.I)
_UZ_PER_TO = [re.compile(rf"bir\s+(?P<per>yil|oy)da\s+{_UY.format(y='ya')}?(?:{_month_alt(_UZ_STEMS, 'a')})\w*?gacha", re.I),
              re.compile(rf"{_UY.format(y='ya')}?(?:{_month_alt(_UZ_STEMS, 'a')})\w*?gacha\s+(?:bo'lgan\s+)?bir\s+(?P<per>yil|oy)da", re.I)]

# относительные периоды без названия месяца: (регулярное выражение, сдвиг базы в месяцах)
_RU_RELATIVE = [(re.compile(r"к\s+(?:предыдущ\w+|прошл\w+)\s+месяц\w*|по\s+сравнению\s+с\s+(?:предыдущ\w+|прошл\w+)\s+месяц\w*|"
                            r"месяц\s+к\s+месяцу|\bм/м\b", re.I), -1),
                (re.compile(r"год\s+к\s+году|\bг/г\b|к\s+аналогичн\w+\s+(?:периоду|месяцу)\s+(?:прошл\w+|предыдущ\w+)\s+года|"
                            r"годом\s+ранее|год\s+назад", re.I), -12)]
_UZ_RELATIVE = [(re.compile(r"(?:oldingi|o'tgan)\s+oy\w*\s+nisbatan", re.I), -1),
                (re.compile(r"o'tgan\s+yil\w*\s+shu\s+(?:oy|davr)\w*(?:\s+nisbatan)?|yilma-yil|bir\s+yil\s+avval", re.I), -12)]
_RU_VAGUE = re.compile(r"за\s+(?:год|месяц|квартал|неделю|полгода)|в\s+годовом\s+выражении|с\s+начала\s+года", re.I)
_UZ_VAGUE = re.compile(r"bir\s+(?:yil|oy|chorak|hafta)da|yil\s+davomida|yil\s+boshidan", re.I)

# ---------- направление ----------

_RU_UP = r"подорожа\w*|вырос\w*|выросл\w+|повысил\w+|увеличил\w+|подня\w+|поднял\w+|прибавил\w*|подскочил\w*|взлетел\w*|"\
         r"удорожани\w*|рост\s+цен\w*|рост\s+цены|дороже|выше"
_RU_DOWN = r"подешевел\w*|снизил\w+|упал\w*|упали|сократил\w+|уменьшил\w+|опустил\w+|просел\w*|удешевл\w*|подешевани\w*|"\
           r"снижени\w+\s+цен\w*|падени\w+\s+цен\w*|дешевле|ниже"
_RU_SAME = r"не\s+изменил\w+|осталас\w+\s+на\s+прежнем\s+уровне|осталс\w+\s+на\s+прежнем\s+уровне|без\s+изменений"
_RU_DIR = re.compile(rf"(?P<same>{_RU_SAME})|(?P<up>\b(?:{_RU_UP}))|(?P<down>\b(?:{_RU_DOWN}))", re.I)
_RU_NEG = re.compile(r"\bне\s+(?:[а-яё]+\s+)?$", re.I)

_UZ_UP = r"oshdi|ortdi|oshgan|ortgan|oshib|ko'tarildi|ko'tarilgan|ko'payd\w+|qimmatlash\w*|qimmatroq|qimmat\b"
_UZ_DOWN = r"kamaydi|kamaygan|tushdi|tushgan|tushib|pasaydi|pasaygan|arzonlash\w*|arzonroq|arzon\b|qisqardi"
_UZ_SAME = r"o'zgarmadi|o'zgarmagan|o'zgarishsiz|o'zgarmay"
_UZ_DIR = re.compile(rf"(?P<same>\b(?:{_UZ_SAME}))|(?P<up>\b(?:{_UZ_UP}))|(?P<down>\b(?:{_UZ_DOWN}))", re.I)
_UZ_NEG = re.compile(r"\b(?:osh|ort|ko'taril|kamay|push|pasay|arzonlash|qimmatlash|qisqar)\w*?ma(?:di|gan|yapti|ydi)\b", re.I)

# ---------- число и единица ----------

_NUM = r"(?P<num>\d{1,3}(?:[  ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
_RU_AMOUNT = re.compile(rf"(?P<minus>[-−–]\s?)?{_NUM}\s*(?P<unit>%|проц\w+|п\.\s?п\.|пп\b|сум\w*|сўм\w*)"
                        rf"(?P<tail>\s+(?:тыс\w*|млн\w*))?", re.I)
_UZ_AMOUNT = re.compile(rf"(?P<minus>[-−–]\s?)?{_NUM}\s*(?P<unit>%|foiz\w*|so'm\w*|sum\w*)"
                        rf"(?P<tail>\s+(?:ming|mln|million)\w*)?", re.I)
_RU_MULT = re.compile(r"в\s+(?:\d+(?:[.,]\d+)?|полтора|два|три)\s+раз\w*|вдвое|втрое|вчетверо", re.I)
_UZ_MULT = re.compile(r"\d+(?:[.,]\d+)?\s+baravar\w*|ikki\s+baravar\w*|\bikki\s+marta\b", re.I)

_QTAIL = r"\s*(?:чем\s+)?(?:на\s+)?$"
# Проверяются все три группы, побеждает совпадение, начавшееся раньше: «не менее чем на» начинается с «не» и
# выигрывает у «менее чем на» (W7-D1).
_RU_QUAL = [("at_least", re.compile(r"(?:не\s+менее|не\s+меньше|не\s+ниже|по\s+меньшей\s+мере|как\s+минимум|минимум|свыше|"
                                    r"более|больше)" + _QTAIL, re.I)),
            ("at_most", re.compile(r"(?:не\s+более|не\s+больше|не\s+выше|не\s+превыш\w+|как\s+максимум|максимум|менее|меньше)"
                                   + _QTAIL, re.I)),
            ("about", re.compile(r"(?:около|примерно|порядка|приблизительно|почти|ровно)\s*(?:на\s+)?$", re.I))]
_UZ_QUAL_BEFORE = [("at_most", re.compile(r"ko'pi\s+bilan\s*$", re.I)), ("at_least", re.compile(r"kamida\s*$", re.I)),
                   ("about", re.compile(r"(?:taxminan|qariyb|deyarli|atrofida|chamasi)\s*$", re.I))]
_UZ_QUAL_AFTER = [("at_most", re.compile(r"^\s*(?:(?:ortiq|ko'p|yuqori|baland)\s+emas|oshmagan|oshmaydigan)\b", re.I)),
                  ("at_least", re.compile(r"^\s*(?:kam\s+emas|kam\s+bo'lmagan|past\s+emas)\b", re.I)),
                  ("at_least", re.compile(r"^\s*(?:ortiq|ko'p|yuqori|baland)\b", re.I)),
                  ("at_most", re.compile(r"^\s*(?:kam|past)\b", re.I))]


def _norm(text: str) -> str:
    """Нижний регистр и единый апостроф, посимвольно (длина строки и индексы сохраняются)."""
    out = []
    for ch in text:
        low = ch.lower()
        if ch in "ʻʼ’‘`´ʹ":
            low = "'"
        out.append(low if len(low) == 1 else ch)
    return "".join(out)


class _Result:
    def __init__(self, text: str, lang: str):
        self.text, self.lang = text, lang
        self.fields: dict = {}
        self.spans: dict = {}
        self.notes: list[str] = []
        self.product_named = False        # в тексте есть упоминание товара (даже если товар не выбран)

    def put(self, name: str, value, start: int, end: int) -> None:
        self.fields[name] = value
        self.spans[name] = {"text": self.text[start:end], "start": start, "end": end}

    def note(self, msg: str) -> None:
        self.notes.append(msg)

    def frag(self, start: int, end: int) -> str:
        return f"«{self.text[start:end].strip()}»"


# ---------- товар ----------

# ---------- уточнения вида и фасовки рядом со словом каталога (W7-D14) ----------
# Слово каталога с уточнением («говядина мраморная», «яйца (20 штук)», «молоко козье») — другой товар: каталогом он
# не назван, поэтому поле product остаётся пустым, причина названа. Разбор по правилам видит уточнение по форме слова
# (окончание прилагательного), по скобке с фасовкой и по слову, которое не может продолжать фразу о цене; остальные
# уточнения (например, узбекские определения перед существительным) правила не различают.

_ADJ_END = re.compile(r"\w{3,}(?:ый|ий|ой|ая|яя|ое|ее|ые|ие|ого|его|ому|ему|ую|юю|ых|их|ым|им|ей|ье|ьи|ьего)$")
_PACK = re.compile(r"\d+(?:[.,]\d+)?\s*(?:штук\w*|шт\b|литр\w*|л\b|кг\b|г\b|гр\b|тонн\w*|т\b|мл\b|dona\b|ta\b|litr\w*)")
_AFTER_OK = frozenset("""в во на за по с со к ко от до из у при над под о об и а но или либо также же ли не ни был была были
было будет стал стала стали стало стоит стоил стоила стоили стоило цене цена цены цен стоимость стоимости теперь
примерно почти более менее практически чуть слегка немного заметно резко свыше около как что чем тогда далее затем
сейчас уже еще ещё всего только лишь год года году месяц месяца""".split())
_VERBISH = re.compile(r"\w+(?:ал|ала|ало|али|ил|ила|ило|или|ел|ела|ело|ели|ыл|ыла|ыло|ыли|ся|сь|ет|ёт|ут|ют|ит|ат|ят|ть)$"
                      r"|(?:вы)?рос\w*|упал\w*|\w*дорож\w*|\w*дешев\w*")
_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")
UZ_SUFFIX = (r"(?:lar)?(?:ning|ni|ga|da|dan|dagi|i|si|lari|ini|im|ing)?(?:ning|ni|ga|da|dan)?\b")
_MONTH_WORD = re.compile("|".join(f"(?:{rx})" for rx, _ in _RU_MONTHS) + "|" + "|".join(f"(?:{rx})" for rx, _ in _UZ_MONTHS))


def _name_stems(pid: str) -> set[str]:
    """Начала слов названия товара каталога: слово, которое каталог сам называет («лук репчатый»), — не уточнение."""
    return {w[:5] for w in re.findall(r"[^\W\d_]+", pid.lower())}


def _modifier_problem(low: str, start: int, end: int, pid: str, lang: str) -> tuple[int, int, str] | None:
    """(начало, конец, пояснение) уточнения рядом с найденным товаром или None."""
    tail = low[end:]
    m = re.match(r"\s*\(([^)]*)\)", tail)
    if m:
        pack = _PACK.search(m.group(1))
        have = re.search(r"\(([^)]*)\)", pid)
        if pack and (not have or set(re.findall(r"\d+", pack.group(0))) != set(re.findall(r"\d+", have.group(1)))):
            return end, end + m.end(), "другая фасовка"
        tail_pos = end + m.end()
    else:
        tail_pos = end
    if lang == "uz":
        return None                     # определения узбекского языка стоят перед существительным без окончаний
    after = _WORD.match(low[tail_pos:].lstrip()) if low[tail_pos:tail_pos + 1] in (" ", "\t") else None
    if after:
        w = after.group(0)
        known = (w in _AFTER_OK or w[:5] in _name_stems(pid) or _VERBISH.fullmatch(w) or _MONTH_WORD.match(w) or (len(w) >= 5 and w.endswith("о")))
        if not known:
            a = tail_pos + (len(low[tail_pos:]) - len(low[tail_pos:].lstrip()))
            return start, a + len(w), "уточнение «" + w + "»"
    before = re.search(r"([^\W\d_]+)\s+$", low[:start])
    if before and _ADJ_END.fullmatch(before.group(1)) and before.group(1) not in _AFTER_OK \
            and before.group(1)[:5] not in _name_stems(pid) and not before.group(1).endswith("ие"):
        return before.start(1), end, "уточнение «" + before.group(1) + "»"
    return None


def _find_product(r: _Result, low: str, table, ambiguous) -> None:
    taken: list[tuple[int, int, str, str]] = []          # (start, end, id, текст)
    for rx, pid in table:
        if r.lang == "uz":              # у слова каталога допустимы только падежные окончания и показатель множественного числа
            rx = re.sub(r"\\w\*", lambda _m: UZ_SUFFIX, rx)
        for m in re.finditer(rf"\b(?:{rx})", low, re.I):
            if m.start() == m.end() or any(not (m.end() <= s or m.start() >= e) for s, e, _, _ in taken):
                continue
            taken.append((m.start(), m.end(), pid, m.group(0)))
    found = []
    for s, e, pid, frag in sorted(taken):
        if pid == GRADE_FLOUR:
            pid = _flour_grade(frag)
        elif pid == GRADE_BREAD:
            pid = _bread_grade(frag, r, s, e)
        found.append((s, e, pid))
    r.product_named = bool(found)
    ok = [(s, e, p) for s, e, p in found if p not in (None, NOT_IN_CATALOG)]
    absent = [(s, e) for s, e, p in found if p == NOT_IN_CATALOG]
    unresolved = [(s, e) for s, e, p in found if p is None]
    distinct = {p for _, _, p in ok}
    if len(distinct) > 1:
        r.note("товар не выбран: в тексте названо несколько товаров ("
               + ", ".join(sorted(distinct)) + "); укажите один вручную")
        return
    if absent:
        r.note(f"товар не выбран: {r.frag(*absent[0])} — такого товара нет в каталоге снимка")
        return
    if unresolved:
        s, e = unresolved[0]
        r.note(f"товар не выбран: {r.frag(s, e)} — не указан сорт; в каталоге есть мука высшего и первого сорта")
        return
    if len(distinct) == 1:
        s, e, pid = ok[0]
        problem = _modifier_problem(low, s, e, pid, r.lang)
        if problem:
            r.note(f"товар не выбран: {r.frag(problem[0], problem[1])} — {problem[2]} не совпадает с каталогом "
                   f"(«{pid}»): другой вид или фасовка; выберите товар вручную")
            return
        r.put("product", pid, s, e)
        if pid == "Хлеб пшеничный из муки 1-го сорта" and not re.search(r"(?:1\s*-?\s*го|перв\w+|birinchi|1-)", low[s:e]):
            r.note("товар «хлеб» взят как единственный хлеб каталога (из муки 1-го сорта): проверьте, что речь о нём")
        return
    for rx, why in ambiguous:
        m = re.search(rf"\b(?:{rx})", low, re.I)
        if m:
            r.product_named = True
            r.note(f"товар не выбран: {r.frag(m.start(), m.end())} — {why}")
            return
    slot = _product_slot(low, r.lang)
    if slot:
        r.product_named = True
        r.note(f"товар не выбран: {r.frag(*slot)} — такого товара нет в каталоге снимка")
        return
    r.note("товар не найден в тексте среди товаров каталога")


# место товара во фразе о цене: «цена на X», «цены X», «X подорожал…», uz «X narxi» — слово X не из каталога
_SLOT_RU = [re.compile(r"\bцен[аыуеой]\w*\s+(?:на\s+)?(?P<w>[^\W\d_]{3,})", re.I),
            re.compile(r"(?P<w>[^\W\d_]{3,})\s+(?:\w*дорожа\w*|\w*дешеве\w*)", re.I)]
_SLOT_UZ = [re.compile(r"(?P<w>[^\W\d_'ʻʼ]{3,})\s+narx\w*", re.I)]
_SLOT_STOP = frozenset("""товар товара товаров товары продукт продукта продуктов продукты продукция продукции всё все всех
него неё нее них его ее её их этот эта это эти этого данный данная данного выросла выросли вырос снизилась снизились
упала упали осталась остались стала стали была были цена цены который которая которые также ещё еще уже
mahsulot mahsuloti mahsulotlar mahsulotlarning uning ularning shu bu barcha tovar tovarlar""".split())


def _product_slot(low: str, lang: str) -> tuple[int, int] | None:
    for rx in (_SLOT_UZ if lang == "uz" else _SLOT_RU):
        for m in rx.finditer(low):
            w = m.group("w")
            if w.lower() in _SLOT_STOP or _MONTH_WORD.fullmatch(w) or _VERBISH.fullmatch(w) and lang == "ru" and rx is _SLOT_RU[0]:
                continue
            return m.start("w"), m.end("w")
    return None


def _flour_grade(frag: str) -> str | None:
    if re.search(r"высш|oliy", frag):
        return "Мука пшеничная высшего сорта"
    if re.search(r"перв|1\s*-?\s*го|birinchi|1-", frag):
        return "Мука пшеничная первого сорта"
    if re.search(r"2\s*-?\s*го|второго", frag):
        return NOT_IN_CATALOG
    return None


def _bread_grade(frag: str, r: _Result, s: int, e: int) -> str:
    if re.search(r"высш|oliy|2\s*-?\s*го|второго", frag):
        return NOT_IN_CATALOG
    return "Хлеб пшеничный из муки 1-го сорта"


# ---------- периоды ----------

def _mentions(r: _Result, low: str, rx: re.Pattern, uz: bool) -> list[dict]:
    out = []
    for m in rx.finditer(low):
        d = {"start": m.start(), "end": m.end(), "year": None, "rel": False, "to": None, "month": None}
        if m.groupdict().get("n1"):
            d.update(month=int(m.group("n1")), year=int(m.group("ny")))
        elif m.groupdict().get("iy"):
            d.update(month=int(m.group("in")), year=int(m.group("iy")))
        else:
            d["month"] = _month_of(m)
            if not uz and any(m.groupdict().get(f"t{n}") for n in range(1, 13)):
                d["to"] = next(n for n in range(1, 13) if m.groupdict().get(f"t{n}"))
            if m.groupdict().get("y"):
                d["year"] = int(m.group("y"))
            if m.groupdict().get("rel"):
                d["rel"] = True
        out.append(d)
    return out


def _ym(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def _shift(ym: str, months: int) -> str:
    total = int(ym[:4]) * 12 + int(ym[5:7]) - 1 + months
    return _ym(total // 12, total % 12 + 1)


def _put_period(r: _Result, name: str, men: dict, year: int | None) -> None:
    if year is None:
        r.note(f"{name}: в {r.frag(men['start'], men['end'])} не указан год — месяц без года не угадывается")
        return
    r.put(name, _ym(year, men["month"]), men["start"], men["end"])
    if men["to"]:
        r.fields[f"{name}_to"] = _ym(year, men["to"])
        r.spans[f"{name}_to"] = r.spans[name]


def _grp_month(m: re.Match, prefix: str) -> int:
    return next(n for n in range(1, 13) if m.group(f"{prefix}{n}"))


def _range_pass(r: _Result, low: str, lang: str) -> tuple[bool, list[tuple[int, int]]]:
    """Конструкции «с X по Y», «за год к Y», «…dan …gacha»: два месяца — концы одного изменения.

    Возвращает (найдена ли конструкция, занятые отрезки текста). Период A — конец (текущий), период B — начало
    (база): утверждение сравнивает конец с началом. Если конструкция неполна или противоречива, периоды остаются
    пустыми, причина — в заметках."""
    uz = lang == "uz"
    blocked: list[tuple[int, int]] = []

    def done(m: re.Match, a: tuple[int, int, int] | None = None, b: tuple[int, int, int] | None = None, why: str | None = None,
             derived: str | None = None) -> bool:
        blocked.append((m.start(), m.end()))
        frag = r.frag(m.start(), m.end())
        if why:
            r.note(f"периоды не заданы: {frag} — {why}; задайте A и B вручную")
            return True
        (ay, am, _), (by, bm, _) = a, b
        r.put("period_a", _ym(ay, am), m.start(), m.end())
        r.put("period_b", _ym(by, bm), m.start(), m.end())
        r.note(derived or f"периоды A и B взяты из {frag}: A — конец (текущий), B — начало (база); сравнивается изменение от начала к концу")
        return True

    rx_num = _NUM_UZ_RANGE if uz else _NUM_RU_RANGE
    m = rx_num.search(low)
    if m:
        (ay, am), (by, bm) = _num_month(m, "a"), _num_month(m, "b")      # a — начало диапазона (база), b — конец
        if _ym(by, bm) <= _ym(ay, am):
            done(m, why="конец диапазона не позже его начала")
        else:
            done(m, (by, bm, 0), (ay, am, 0))
        return True, blocked
    if uz:
        m = _UZ_RANGE.search(low)
        if m:
            ya, yb = m.group("ya") or m.group("ya2"), m.group("yb") or m.group("yb2")
            if not (ya or yb):
                done(m, why="диапазон «…dan … gacha» без года у начала и конца")
                return True, blocked
            ya, yb = int(ya or yb), int(yb or ya)            # один год на диапазон относится к обоим концам
            a, b = (yb, _grp_month(m, "b"), 0), (ya, _grp_month(m, "a"), 0)
            if _ym(a[0], a[1]) <= _ym(b[0], b[1]):
                done(m, why="конец диапазона не позже его начала")
            else:
                done(m, a, b)
            return True, blocked
        m = _UZ_RANGE_BAD.search(low)
        if m:
            done(m, why="диапазон «…dan … gacha» без года у начала или конца, либо без названного конца («hozirgacha»)")
            return True, blocked
        for rx in _UZ_PER_TO:
            m = rx.search(low)
            if m:
                if not m.group("ya"):
                    done(m, why="в «…gacha» не указан год")
                else:
                    shift = -12 if m.group("per") == "yil" else -1
                    end = _ym(int(m.group("ya")), _grp_month(m, "a"))
                    start = _shift(end, shift)
                    done(m, (int(end[:4]), int(end[5:]), 0), (int(start[:4]), int(start[5:]), 0),
                         derived=f"период A — конец из {r.frag(m.start(), m.end())}, период B выведен сдвигом на {'год' if shift == -12 else 'месяц'} раньше")
                return True, blocked
        return False, blocked

    m = _RU_RANGE_OPEN.search(low)
    if m:
        done(m, why="конец периода не назван («по настоящее время»)")
        return True, blocked
    m = _RU_RANGE.search(low)
    if m:
        a = (int(m.group("yb")) if m.group("yb") else None, _grp_month(m, "b"), 0)
        b = (int(m.group("ya")), _grp_month(m, "a"), 0)
        if a[0] is None:
            done(m, why="у конца диапазона не указан год")
        elif _ym(a[0], a[1]) <= _ym(b[0], b[1]):
            done(m, why="конец диапазона не позже его начала")
        else:
            done(m, a, b)
        return True, blocked
    m = _RU_MULTI_TO.search(low)
    if m:
        done(m, why="срок «за N лет/месяцев» не поддерживается")
        return True, blocked
    m = _RU_PER_TO.search(low)
    if m:
        if not m.group("ya"):
            done(m, why="в «к <месяцу>» не указан год")
        else:
            shift = -12 if m.group("per") == "год" else -1
            end = _ym(int(m.group("ya")), _grp_month(m, "a"))
            start = _shift(end, shift)
            done(m, (int(end[:4]), int(end[5:]), 0), (int(start[:4]), int(start[5:]), 0),
                 derived=f"период A — {end} из {r.frag(m.start(), m.end())}, период B выведен сдвигом на {'год' if shift == -12 else 'месяц'} раньше")
        return True, blocked
    return False, blocked


def _find_periods(r: _Result, low: str, lang: str) -> None:
    uz = lang == "uz"
    found, blocked = _range_pass(r, low, lang)
    men = [d for d in _mentions(r, low, _UZ_MENTION if uz else _RU_MENTION, uz)
           if not any(s <= d["start"] < e for s, e in blocked)]
    if found:
        if men:
            r.fields.pop("period_a", None), r.fields.pop("period_b", None)
            r.spans.pop("period_a", None), r.spans.pop("period_b", None)
            r.note("периоды не выбраны: помимо диапазона в тексте названы другие месяцы "
                   + ", ".join(r.frag(d["start"], d["end"]) for d in men[:3]) + "; задайте A и B вручную")
        return
    roles: list[tuple[str, dict]] = []
    for d in men:
        if uz:
            role = "B" if _UZ_AFTER_B.match(low[d["end"]:]) else "A"
        else:
            role = "B" if _RU_BEFORE_B.search(low[max(0, d["start"] - 30):d["start"]]) else "A"
        roles.append((role, d))
    a = [d for ro, d in roles if ro == "A"]
    b = [d for ro, d in roles if ro == "B"]
    if len(a) > 1 or len(b) > 1:
        r.note("периоды не выбраны: в тексте больше двух периодов или роли неясны; задайте A и B вручную")
        return
    a_year = a[0]["year"] if a else None
    if a:
        _put_period(r, "period_a", a[0], a_year)
    if b:
        d = b[0]
        year = d["year"]
        if d["rel"] and a_year is not None:
            year = a_year - 1
        elif d["rel"]:
            year = None
        _put_period(r, "period_b", d, year)
    elif a and "period_a" in r.fields and "period_a_to" not in r.fields:
        rel = _UZ_RELATIVE if uz else _RU_RELATIVE
        for rx, shift in rel:
            m = rx.search(low)
            if m:
                r.put("period_b", _shift(r.fields["period_a"], shift), m.start(), m.end())
                r.note(f"период B выведен из {r.frag(m.start(), m.end())}: тот же месяц {'месяцем' if shift == -1 else 'годом'} ранее, чем период A")
                break
    if "period_a" not in r.fields and not a:
        m = (_UZ_VAGUE if uz else _RU_VAGUE).search(low)
        if m:
            r.note(f"периоды не заданы: {r.frag(m.start(), m.end())} — относительный срок без месяцев снимка; задайте месяцы вручную")
    if "period_b" not in r.fields and "period_a" in r.fields and not b and not any(rx.search(low) for rx, _ in (_UZ_RELATIVE if uz else _RU_RELATIVE)):
        r.note("период B (база сравнения) в тексте не назван")


# ---------- направление, величина, единица ----------

def _find_direction(r: _Result, low: str, lang: str) -> None:
    uz = lang == "uz"
    if "qualifier" in r.spans:                         # «dan oshmagan», «не менее» — это точность, а не направление
        q = r.spans["qualifier"]
        low = low[:q["start"]] + " " * (q["end"] - q["start"]) + low[q["end"]:]
    if uz:
        neg = _UZ_NEG.search(low)
        if neg:
            r.note(f"направление не задано: {r.frag(neg.start(), neg.end())} — отрицание, утверждение о том, чего не было")
            return
    hits = []
    for m in (_UZ_DIR if uz else _RU_DIR).finditer(low):
        kind = next(k for k in ("same", "up", "down") if m.group(k))
        if not uz and kind != "same" and _RU_NEG.search(low[max(0, m.start() - 12):m.start()]):
            r.note(f"направление не задано: перед {r.frag(m.start(), m.end())} стоит отрицание «не»")
            return
        hits.append((kind, m.start(), m.end()))
    kinds = {k for k, _, _ in hits}
    if not hits:
        r.note("направление (выросла/снизилась/не изменилась) не найдено в тексте в форме прошедшего времени")
        return
    if len(kinds) > 1:
        r.note("направление не выбрано: в тексте противоположные слова " + ", ".join(r.frag(s, e) for _, s, e in hits[:3]))
        return
    kind, s, e = hits[0]
    r.put("direction", kind, s, e)
    if kind == "same":
        r.fields["magnitude"], r.spans["magnitude"] = 0, dict(r.spans["direction"])
        r.note("величина 0 следует из «не изменилась» по правилу формы")


def _find_amount(r: _Result, low: str, lang: str) -> None:
    uz = lang == "uz"
    if (_UZ_MULT if uz else _RU_MULT).search(low):
        m = (_UZ_MULT if uz else _RU_MULT).search(low)
        r.note(f"величина не задана: {r.frag(m.start(), m.end())} — кратное изменение («в N раз»); форма принимает проценты и сумы")
        return
    cands = []
    for m in (_UZ_AMOUNT if uz else _RU_AMOUNT).finditer(low):
        before = low[max(0, m.start() - 40):m.start()]
        unit_word = m.group("unit")
        is_sum = bool(re.match(r"су[мў]|so'm|sum", unit_word, re.I))
        if re.search(r"(?:\bдо|\bс|\bпо)\s*$", before) and not uz:
            continue                                                       # уровень «до 15 000 сумов»
        if is_sum and not uz and not re.search(r"\bна\s*$", before):
            continue                                                       # цена-уровень, не изменение
        cands.append(m)
    if not cands:
        return
    if len(cands) > 1:
        r.note("величина не выбрана: в тексте несколько чисел " + ", ".join(r.frag(m.start(), m.end()) for m in cands[:3]))
        return
    m = cands[0]
    unit_word = m.group("unit").lower()
    frag = r.frag(m.start(), m.end())
    if m.group("minus"):
        r.note(f"величина не задана: {frag} — знак минус; направление задаётся словом, а не знаком")
        return
    if m.group("tail"):
        r.note(f"величина не задана: {frag} — «тыс./млн.» не пересчитываются; введите число вручную")
        return
    after = low[m.end():m.end() + 14]
    if re.match(r"п\.\s?п\.|пп", unit_word) or (re.match(r"проц\w+", unit_word) and re.match(r"\s*пункт", low[m.end():])) \
            or re.match(r"\s*(?:ный|ных|ные)?\s*пункт", after) or (uz and re.match(r"\s*(?:punkt|band)", after)):
        r.note(f"величина не задана: {frag} — процентные пункты форма не принимает")
        return
    raw = re.sub(r"[  ]", "", m.group("num")).replace(",", ".")
    value = float(raw)
    num_end = m.start("num") + len(m.group("num"))
    r.put("magnitude", int(value) if value.is_integer() else value, m.start("num"), num_end)
    if unit_word.startswith(("%", "проц", "foiz")):
        r.put("unit", "percent", m.start("unit"), m.end("unit"))
    else:
        r.put("unit", "absolute", m.start("unit"), m.end("unit"))
    _find_qualifier(r, low, uz, m)


def _find_qualifier(r: _Result, low: str, uz: bool, m: re.Match) -> None:
    base = max(0, m.start() - 30)
    window = low[base:m.start()]
    hits = []
    for name, rx in (_UZ_QUAL_BEFORE if uz else _RU_QUAL):
        hit = rx.search(window)
        if hit:
            hits.append((hit.start(), name, hit))
    if hits:
        _, name, hit = min(hits, key=lambda h: h[0])
        r.put("qualifier", name, base + hit.start(), base + hit.end())
        return
    if uz and m.group(0).lower().endswith("dan"):
        tail = low[m.end():]
        for name, rx in _UZ_QUAL_AFTER:
            hit = rx.match(tail)
            if hit:
                r.put("qualifier", name, m.end() + hit.start(), m.end() + hit.end())
                return
    r.note("точность («около», «не менее», «не более») в тексте не названа: форма подставит «около»")


# ---------- интерфейс ----------

def _year_less_range(r: _Result, lang: str) -> None:
    """«с января по март 2026 года» при глаголе изменения и величине — изменение между концами (T-PROOF-4).

    Год начала берётся из конца. Без глагола изменения (утверждение об уровне) остаётся один период A."""
    f, sp = r.fields, r.spans
    if lang != "ru" or "period_a_to" not in f or "period_b" in f or "period_a" not in f:
        return
    span = sp["period_a"]
    if not re.match(r"(?:с|от)\s", _norm(span["text"])) or f.get("direction") not in ("up", "down") or "magnitude" not in f:
        return
    start, end = f["period_a"], f["period_a_to"]
    frag = r.frag(span["start"], span["end"])
    for k in ("period_a", "period_a_to"):
        f.pop(k), sp.pop(k)
    if end <= start:
        r.note(f"периоды не заданы: {frag} — конец диапазона не позже его начала; задайте A и B вручную")
        return
    r.put("period_a", end, span["start"], span["end"])
    r.put("period_b", start, span["start"], span["end"])
    r.note(f"периоды A и B взяты из {frag}: год начала взят из конца; A — конец (текущий), B — начало (база)")


def parse(text: str, lang: str) -> dict:
    """Разбор текста утверждения. lang: «ru» или «uz». Ошибка входа — status = refused, не исключение."""
    base = {"lang": lang, "mvp_version": VERSION, "core_tag": CORE_TAG}
    if lang not in ("ru", "uz"):
        return {**base, "status": "refused", "refusal_reason": "lang: допустимо ru или uz", "fields": {}, "spans": {},
                "unparsed": list(REQUIRED), "confidence_notes": [], "ready_for_check": False}
    if not isinstance(text, str) or not text.strip():
        return {**base, "status": "refused", "refusal_reason": "text: ожидается непустая строка", "fields": {}, "spans": {},
                "unparsed": list(REQUIRED), "confidence_notes": [], "ready_for_check": False}
    if len(text) > 2000:
        return {**base, "status": "refused", "refusal_reason": "text: не более 2000 символов", "fields": {}, "spans": {},
                "unparsed": list(REQUIRED), "confidence_notes": [], "ready_for_check": False}
    low = _norm(text)
    r = _Result(text, lang)
    _find_product(r, low, _UZ_PRODUCTS if lang == "uz" else _RU_PRODUCTS, _UZ_AMBIGUOUS if lang == "uz" else _RU_AMBIGUOUS)
    _find_periods(r, low, lang)
    _find_amount(r, low, lang)
    _find_direction(r, low, lang)
    if "magnitude" not in r.fields and not any("величин" in n for n in r.notes):
        r.note("величина изменения (число с процентом или сумами) не найдена")
    _year_less_range(r, lang)
    unparsed = [f for f in REQUIRED if f not in r.fields]
    if r.fields.get("direction") == "same" and "unit" not in r.fields:
        r.note("единица не названа: для «не изменилась» выберите единицу вручную")
    status = "parsed" if not unparsed else ("partial" if r.fields else "unparsed")
    return {**base, "status": status, "refusal_reason": None, "fields": r.fields, "spans": r.spans, "unparsed": unparsed,
            "confidence_notes": r.notes, "ready_for_check": not unparsed, "product_named": r.product_named,
            "note": "Разбор — подсказка: проверьте каждое поле по фрагменту-источнику и заполните пустые вручную."}


# ---------- оценка на выборке ----------

def evaluate(cases: list[dict]) -> dict:
    """Доля полностью верных разборов: поля и список неразобранных совпали с ожиданием точно."""
    rows, per_lang = [], {}
    for case in cases:
        got = parse(case["text"], case["lang"])
        ok = got["fields"] == case["fields"] and sorted(got["unparsed"]) == sorted(case["unparsed"])
        wrong = sorted(k for k in set(got["fields"]) | set(case["fields"]) if got["fields"].get(k) != case["fields"].get(k))
        rows.append({"lang": case["lang"], "text": case["text"], "exact": ok, "wrong_fields": wrong})
        stat = per_lang.setdefault(case["lang"], {"cases": 0, "exact": 0})
        stat["cases"] += 1
        stat["exact"] += ok
    total = {"cases": len(rows), "exact": sum(r["exact"] for r in rows)}
    for stat in [total, *per_lang.values()]:
        stat["share_exact"] = round(stat["exact"] / stat["cases"], 4) if stat["cases"] else None
    wrong_fields = sum(len(r["wrong_fields"]) for r in rows)
    return {"total": total, "by_lang": per_lang, "wrong_field_values": wrong_fields,
            "failures": [r for r in rows if not r["exact"]]}


def load_cases(path: str = CASES_PATH) -> list[dict]:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))["cases"]


def build_eval() -> dict:
    dev, holdout = evaluate(load_cases()), evaluate(load_cases(HOLDOUT_PATH))
    holdout2 = evaluate(load_cases(HOLDOUT2_PATH))
    return {"mvp_version": VERSION, "parser": "mc_mvp.claims_text (правила, без сети и без моделей)",
            "metric": "доля полностью верных разборов: все поля и список неразобранных совпали с ожиданием точно",
            "dev": {"file": CASES_PATH, "sha256": sha256_file(ROOT / CASES_PATH), **dev,
                    "scope": "развивающая выборка: примеры написаны автором правил, правила на них отлажены (первый прогон: "
                             "70 из 73 до двух правок — «с … по …» и границы слов); это не оценка на новых текстах"},
            "holdout": {"file": HOLDOUT_PATH, "sha256": sha256_file(ROOT / HOLDOUT_PATH), **holdout,
                        "scope": "16 текстов написаны после заморозки правил тем же автором, единичный прогон без правок; "
                                 "выборка мала (границы доли широки), не независима и не новостной поток"},
            "holdout2": {"file": HOLDOUT2_PATH, "sha256": sha256_file(ROOT / HOLDOUT2_PATH), **holdout2,
                         "scope": "T-PROOF-3: 22 текста (14 RU, 8 UZ) о диапазонах периодов записаны до правки правил и прогнаны "
                                  "один раз после неё; тот же автор, выборка мала, не независима; правила писались, зная классы "
                                  "формулировок"}}


def main() -> int:
    doc = build_eval()
    (ROOT / EVAL_PATH).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: doc[k]["total"] for k in ("dev", "holdout", "holdout2")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
