# report_11c (T-W7-11, после T-F5-8, mvp-0.2.2, integration ff66d86)

Ожидания e11.json без правки. Сравнение с results11_after_T_F5_7.json (с исправленным регэкспом). Правку T-F5-8 делал не независимый автор (W0): проверка независима от неё.

PASS из 20: до 18/18/14 (прямо/страница/ссылка), после 20/20/17.

| id | вид | прямо | страница | ссылка (блок claim) |
|---|---|---|---|---|
| C01 | months_words_range | PASS | PASS | PASS |
| C02 | months_words_vs | PASS | PASS | PASS |
| C03 | iso_vs | PASS | PASS | PASS |
| C04 | mm_yyyy_vs | PASS | PASS | PASS |
| C05 | no_periods | PASS | PASS | не исправлено |
| C06 | not_in_catalog | PASS | PASS | исправлено |
| C07 | negative | PASS | PASS | PASS |
| C08 | months_words_range | PASS | PASS | PASS |
| C09 | iso_range | PASS | PASS | PASS |
| C10 | mm_yyyy_range | PASS | PASS | PASS |
| C11 | no_periods_negative | PASS | PASS | не исправлено |
| C12 | same | PASS | PASS | PASS |
| C13 | absolute | PASS | PASS | PASS |
| C14 | uz_dan_gacha_words | PASS | PASS | PASS |
| C15 | uz_dan_gacha_negative | исправлено | исправлено | исправлено |
| C16 | uz_iso | PASS | PASS | PASS |
| C17 | uz_mm_yyyy | PASS | PASS | PASS |
| C18 | uz_no_periods | PASS | PASS | не исправлено |
| C19 | uz_not_in_catalog | исправлено | исправлено | исправлено |
| C20 | uz_negative | PASS | PASS | PASS |

Особо:
- C06 (бананы, вне каталога): без ссылки и по ссылке товар не подставляется, на странице отказ «Отказ: ответ не выдан, поле product: выберите товар»; блока claim нет. Исправлено (High закрыт).
- C15 (uz «mart 2024 dan mart 2025 gacha»): разобрано A 2025-03, B 2024-03, товар молоко, блок claim по тексту и по странице, и по ссылке. Исправлено.
- C19 (uz «iyundan … sentabrgacha», бананы): A 2025-09, B 2025-06, товар не подставлен, по ссылке тоже. Исправлено.
- C05, C11, C18 по ссылке: остаются FAIL по моему ожиданию периода B 2026-09 (ссылка даёт 2025-10, моё предположение). Товар из текста, периоды из ссылки, пометка «из ссылки» на странице есть. Поведение считаю корректным, ожидание не правлю.
- Регрессов нет. Не проверено: /code-review ultra недоступна.
