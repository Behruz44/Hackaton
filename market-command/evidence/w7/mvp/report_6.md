# Отчёт W7 (T-W7-6): F6 с журналом протокола и F5 с товарами вне каталога

Проверяемая версия: mvp-0.2.0 (integration, merge 3d7cf0c). Команда: `python3 trials/w7mvp/run6.py`. Ожидания закоммичены до вызова (f47e389), приложение A до повторного прогона (84c31a2).

## Итог

- F6, честные журналы (мой генератор по PROTOCOL.md, 58 случаев, исходы {'supported_within_limits': 26, 'insufficient_evidence': 20, 'refuted': 12}): совпало 58 из 58 — вердикт, статус трёх предпосылок, m* и p-значения равны моему пересчёту.
- F6, подделки и расхождения формы: 77 из 86 (пункты Директора: 47 из 47); после приложения A ещё 4 из 4. Определённый вердикт на подделке: 1 (одна — флаг synthetic строкой, W7-D15).
- F6, формы без журнала: 360 из 432 в первом прогоне, 72 из 72 при повторе моих 72; supported/refuted: 0.
- F5, товары каталога: отказа по полю product нет ни у одного (42 из 42); status checked у 42.
- F5, товары вне каталога из формы (свои RU/UZ, враждебные, варианты написания каталожных, не строки): 413 из 414; повтор пропущенного случая (A2): True.
- F5, через claims_text.parse: 124 из 134; провалы: 2 — мои неверные ожидания, 8 — находка W7-D14.
- Детерминизм: второй полный прогон совпал байт в байт: True.

## Подделки по группам

| Группа | Прошло | Всего |
| --- | --- | --- |
| D_declared_in_form | 6 | 10 |
| F_format | 6 | 11 |
| I_integrity | 7 | 7 |
| R_results | 5 | 5 |
| T1_swap_record | 4 | 4 |
| T2_frame_changed | 12 | 12 |
| T3_foreign_seed | 5 | 5 |
| T4_same_party | 2 | 2 |
| T5_second_view | 9 | 9 |
| T6_form_mismatch | 19 | 19 |
| T6_n_changed | 1 | 1 |
| X_real_data | 1 | 1 |

Провалы по моему ожиданию (оба результата и объяснение):
- F-c01-S-format_missing_results: не прошло ['status_insufficient']; status продукта refused; причина: protocol_journal: нужны ровно ключи frame, log, results; нет: results
- F-c01-S-format_log_is_string: не прошло ['status_insufficient']; status продукта refused; причина: protocol_journal.log: ожидается документ протокола (словарь JSON)
- F-c01-S-format_empty_journal: не прошло ['status_insufficient']; status продукта refused; причина: protocol_journal: нужны ровно ключи frame, log, results; нет: frame, log, results
- F-c01-S-format_journal_is_list: не прошло ['status_insufficient']; status продукта refused; причина: protocol_journal: ожидается словарь с ключами frame, log, results
- F-c01-S-format_synthetic_flag_string: не прошло ['journal_not_verified', 'no_definite_verdict', 'status_insufficient']; status продукта supported_within_limits; причина: None
- D-c01-S-declared_sample_reused: не прошло ['status_insufficient']; status продукта refused; причина: sample_reused: ожидается true или false
- D-c01-S-declared_threshold_changed: не прошло ['status_insufficient']; status продукта refused; причина: threshold_changed_after_results: ожидается true или false
- D-c09-S-declared_sample_reused: не прошло ['status_insufficient']; status продукта refused; причина: sample_reused: ожидается true или false
- D-c09-S-declared_threshold_changed: не прошло ['status_insufficient']; status продукта refused; причина: threshold_changed_after_results: ожидается true или false

## Дефекты

- W7-D14 (Medium), claims_text.parse (F5, текст -> форма): название товара не из каталога, содержащее слово каталога, молча заменяется товаром каталога, ready_for_check = True.
- W7-D15 (Low), mc_blindspot.protocol (замороженное ядро) через blindspot_live.check: frame.synthetic = "yes" (строка, не логическое значение) принято: журнал verified, вердикт supported_within_limits.
- W7-D16 (Low), claims_live.check: название товара из 5000 знаков целиком возвращается в refusal_reason (длина причины 5099).
- W7-D17 (Low), blindspot_live.check, словарь значений формы: поля sample_reused и threshold_changed_after_results принимают только true/false, а frame_committed_before_seed и sample_matches_draw — yes/no/unknown; «yes» даёт отказ «ожидается true или false».
- W7-N1 (Info), blindspot_live.check: неструктурный protocol_journal (нет ключа, не словарь, log строкой) -> status refused с причиной, не insufficient_evidence; вердикта нет.

Критичных и серьёзных (Critical/High) нет.

## Не проверено

- замороженное ядро (mc_blindspot.protocol.verify) не вызывалось напрямую: сравнение шло с моим верификатором по PROTOCOL.md и с гипергеометрией; «тот же вердикт, что ядро» — по моему пересчёту p-значений, не по прямому вызову ядра
- журналы только синтетические, список 60..20000 записей, зерно 32 байта; граница 16 байт, зерно >32 байт, MAX_COUNT продукта и пределы времени/памяти на больших списках не проверялись
- подделки, при которых автор журнала переписывает всю цепочку и сам подставляет зерно (пересборка журнала автором), протокол не обнаруживает (написано в самом ограничении вердикта): не проверялись как класс
- роль стороны определяется строкой actor: варианты «supplier_a» против «Supplier_A» (регистр), пробелы, одинаковые стороны под разными именами не проверялись
- данные real: только один случай (определённого вердикта нет); план выборки реальных данных (plan) не проверялся
- страница интерфейса с полем протокола не проверялась (только функция); узбекский текст вердикта и вёрстка не проверялись
- F5: пары товар/регион и периоды из нескольких месяцев не проверялись; вердикт check для товаров каталога на правильность не сверялся (это T-W7-1/5): проверялось только отсутствие отказа по каталогу
- claims_text.parse: распознавание узбекских названий проверено на 20 словах, русских — на 42 названиях каталога; склонения и опечатки не проверялись

## Честная оговорка

PASS = совпадение с моим пересчётом на перечисленных случаях, не отсутствие ошибок. Первый прогон: F6 forged 77 из 86, matrix 360 из 432, F5 texts 124 из 134, bad_forms 413 из 414; расхождения: 76 случаев — моя ошибка формата булевых полей (A1, повтор 76 из 76), 1 — моя обрезка причины (A2, повтор прошёл), 2 текста — моё неверное ожидание (строка «Рис» с невидимым знаком); 4 случая F6 (структура журнала) — статус refused вместо insufficient_evidence (FAIL по букве, без вердикта); 1 — тип флага synthetic (W7-D15); 8 текстов — находка W7-D14. Старые результаты сохранены; ожидания задним числом не менялись.

sha256 сырого файла: `870ecff6c7efc86d8687b37c651cbb4a41fb6b3d11fb2ad40eececf7111e251e`; HEAD при прогоне: `84c31a227b2015bf6576f86ff4ec0e29ae0317df`.
