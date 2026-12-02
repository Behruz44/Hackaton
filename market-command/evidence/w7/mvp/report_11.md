# report_11 (T-W7-11, до T-F5-7): разбор утверждения текстом, 20 формулировок ru/uz

Вершина integration 7065439. PASS: прямой разбор 14/20, страница только с текстом 14/20, страница с переходом по ссылке пары 11/20.

Ожидания записаны и закоммичены до вызова (expectations11/e11.json, коммит 2a63049); источник только текст.

| id | вид | прямо | страница | ссылка |
|---|---|---|---|---|
| C01 | months_words_range | PASS | PASS | PASS |
| C02 | months_words_vs | PASS | PASS | PASS |
| C03 | iso_vs | PASS | PASS | PASS |
| C04 | mm_yyyy_vs | PASS | PASS | PASS |
| C05 | no_periods | PASS | PASS | FAIL |
| C06 | not_in_catalog | PASS | PASS | PASS |
| C07 | negative | PASS | PASS | PASS |
| C08 | months_words_range | PASS | PASS | PASS |
| C09 | iso_range | FAIL | FAIL | FAIL |
| C10 | mm_yyyy_range | FAIL | FAIL | FAIL |
| C11 | no_periods_negative | PASS | PASS | FAIL |
| C12 | same | PASS | PASS | PASS |
| C13 | absolute | PASS | PASS | PASS |
| C14 | uz_dan_gacha_words | PASS | PASS | PASS |
| C15 | uz_dan_gacha_negative | FAIL | FAIL | FAIL |
| C16 | uz_iso | FAIL | FAIL | FAIL |
| C17 | uz_mm_yyyy | FAIL | FAIL | FAIL |
| C18 | uz_no_periods | PASS | PASS | FAIL |
| C19 | uz_not_in_catalog | FAIL | FAIL | FAIL |
| C20 | uz_negative | PASS | PASS | PASS |

FAIL по группам:
- Периоды, заданные как ГГГГ-ММ или ММ.ГГГГ в диапазоне «с … по …» (C09, C10) и узбекские «… dan … gacha» с ГГГГ-ММ, ММ.ГГГГ и «mart 2024 dan» (C15, C16, C17): периоды не разобраны ни прямо, ни на странице (High, известный дефект, правит T-F5-7).
- C19 (uz, «iyundan … sentabrgacha», товар вне каталога): period_a = 2025-06, period_b пусто; ожидалось A 2025-09, B 2025-06.
- Текст без периодов (C05, C11, C18) при переходе со страницы пары: периоды ссылки в форму не попали (ожидал 2026-10 / 2026-09). Если так задумано, это расхождение с моим ожиданием, не правлю.
- Подмена периодов текста периодами ссылки в этом наборе не воспроизвелась: там, где текст периоды разобрал, ссылка их не заменила.

Не проверено: /code-review ultra недоступна. Повтор после T-F5-7 без правки ожиданий: report_11b.
