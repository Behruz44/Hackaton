# Отчёт W7 (T-W7-4): дело специалиста (F7) и сквозной сценарий

Команда: `python3 trials/w7mvp/run4.py` (около 20 с). Ожидания (14 правил) записаны и закоммичены до вызовов (c428c8b); `compare4.py` сверяет их sha256 по манифесту. Мой разбор HTML и мои хеши; `mc_mvp` вызывается только как набор функций.

Проверяемый код: git HEAD `c428c8befdb8e178dec00c275e283e9162f51032`, mc_mvp mvp-0.1.0, `case_file.py` sha256 `f5d21882795c7975a7b1a6b99445b2fb4d9930a0a903c33b4b38b8d93a9c07b7`.

## Итог

F7 `case_file.build`: **FAIL**, 31 из 33 проверок. Сессий из настоящих вызовов: 4 (26 вызовов F3, F4, F5, F6, F8), плохих сессий: 20, враждебных строк: 14.

| Сессия | Шагов | Функции | Статусы результатов |
|---|---|---|---|
| A_demo | 6 | screening_live.run, investigate.run, claims_text.parse, claims_live.check, blindspot_live.plan, econ.note | signal, ok, parsed, checked, plan, ok |
| B_other | 9 | screening_live.run, screening_live.run, investigate.run, investigate.run, claims_text.parse, claims_live.check, blindspot_live.check, blindspot_live.plan, econ.note | refused, no_signal, ok, ok, partial, refused, refused, plan, ok |
| C_refusals | 5 | screening_live.run, investigate.run, claims_text.parse, econ.note, blindspot_live.plan | refused, refused, partial, refused, refused |
| D_hostile | 6 | claims_text.parse, claims_text.parse, investigate.run, econ.note, econ.note, investigate.run | partial, partial, refused, refused, <script>alert(1)</script, <svg/onload=alert(5)> |

### Правила (записаны до вызова)

- R10_determinism: build дважды -> одинаковые html и bundle побайтно; сборка в отдельном процессе -> тот же bundle_sha256; та же сессия после JSON-копии и перестановки ключей -> тот же bundle_sha256; изменение одного числа на последний знак float -> другой bundle_sha256; перестановка шагов -> другой session_sha256
- R11_refusals: BAD_SESSIONS: refused -> html пустой, status refused, refusal_reason непустая, step_index = номер шага (если указан), исключений нет; ok-случаи собираются
- R12_notice: в HTML сверху и снизу есть строка «Не правовая квалификация; сигнал — не доказательство нарушения.»; в дело не добавляются утверждения о нарушении или сговоре, которых нет в результатах шагов (проверка: слова из списка находятся только в тексте результатов, запроса или в этой строке)
- R13_end_to_end_raw: в шаге F4 изменение цены товара и входа в bundle и в HTML = мой пересчёт из сырого файла (процент, 10 значащих цифр)
- R14_D10_recheck: если T-INV-1 влит: пример W7-D10 (объём 1200->1100, маржа 0.2->0.3, отметки volume и margin) возвращает введённые числа: объём -8.3333..., маржа 0.1; статус refused/not_expressible сохраняется. Если не влит — пометка «ещё не влит»
- R1_structure: bundle: schema, status ok, step_count = число шагов, steps по порядку; у шага: fn, request = запрос (после JSON-копии), result = результат функции (глубокое равенство после JSON-копии), статус = result.status
- R2_hashes: result_sha256 = sha256 канонического JSON результата (sort_keys, separators (',',':'), ensure_ascii=False); hash шага: result.content_hash, иначе result.verdict.content_hash, иначе result_sha256; bundle_sha256 = sha256 канонического JSON bundle без поля bundle_sha256; session_sha256 = sha256 списка {fn, request, result_sha256}
- R3_key_numbers: каждое число в key_numbers = значению поля результата по указанному пути (мой разбор пути); обязательные поля (KEY_MUST) присутствуют, если есть в результате; у F4 все изменения summary.changes.*.value присутствуют
- R4_html_parse: мой разбор HTML (html.parser): таблица шагов (номер, название, статус, хеш), по шагу — запрос (JSON в pre = запрос), таблица ключевых чисел (подпись, значение, путь), хеш в code, происхождение (пути и sha256 входов), ограничения; шапка и подвал содержат bundle_sha256 = bundle.bundle_sha256
- R5_display_rounding: число на экране = format(value, '.10g') для float, str для int, да/нет для bool, JSON для списков и словарей; относительное отличие от полного значения не более 5e-10
- R6_hash_vs_function: hash шага в bundle и в HTML = content_hash/verdict.content_hash результата функции, если функция его вернула; иначе = мой sha256 результата
- R7_provenance: если результат функции содержит provenance, то он совпадает в bundle и в HTML (пути и sha256 входов); sha256 входов-файлов репозитория = sha256 этих файлов на диске (мой подсчёт)
- R8_self_contained: в HTML нет script, iframe, object, embed, img, link, form, нет атрибутов on*, нет внешних адресов (http://, https://, //), нет url( и @import в CSS; ссылки только якорные #stepN
- R9_escaping: каждая враждебная строка из запроса или результата попадает в HTML только как текст: мой разбор не находит ни одного элемента или атрибута, которых нет в шаблоне; после снятия экранирования строка найдена в тексте (не потеряна); нет сырого '<script' в тексте файла

### Проверки

| Проверка | Итог | n |
|---|---|---|
| R10: повторная сборка той же сессии: html и bundle побайтно те же | PASS | 4 |
| R10: сессия после JSON-копии: тот же bundle_sha256 и html | PASS | 4 |
| R10: обратный порядок ключей: тот же bundle_sha256 и html | PASS | 4 |
| R10: отдельный процесс, два значения PYTHONHASHSEED: тот же bundle_sha256 | PASS | 4 |
| R10: число на последний знак float другое -> другой bundle_sha256 | PASS | 1 |
| R10: перестановка шагов -> другой session_sha256 | PASS | 1 |
| R1: сессия собрана (status ok, step_count = числу шагов) | PASS | 4 |
| HTML разбирается без лишних закрывающих тегов | PASS | 4 |
| R2: bundle_sha256 = мой sha256 bundle без этого поля | PASS | 4 |
| R2: session_sha256 = мой sha256 списка {fn, request, result_sha256} | PASS | 4 |
| R4: bundle_sha256 в шапке и подвале HTML = bundle | PASS | 4 |
| R12: предупреждение сверху и снизу | PASS | 4 |
| R4: число разделов шагов и таблица шагов | PASS | 4 |
| R1: шаг: fn, request, result (глубокое равенство), статус, result_sha256 = мой sha256 результата | PASS | 26 |
| R6: хеш шага в bundle = content_hash/verdict.content_hash результата, иначе мой sha256 | PASS | 26 |
| R3: каждое ключевое число в bundle = полю результата по своему пути | PASS | 144 |
| R3: обязательные поля результата есть среди ключевых чисел (включая все изменения F4 и поля разбора F5) | PASS | 26 |
| R4: строка таблицы шагов: номер, название, статус, хеш | PASS | 26 |
| R4: запрос в HTML (JSON в pre) = запрос шага | PASS | 26 |
| R5: таблица ключевых чисел в HTML: подпись, значение (10 значащих цифр), путь; отличие от полного значения не более 5e-10 | PASS | 144 |
| R6: хеш шага в HTML = тот же | PASS | 26 |
| R7: sha256 входов-файлов в provenance = sha256 файлов на диске (мой подсчёт) | FAIL | 66 |
| R7: пути и sha256 входов в HTML = provenance результата | PASS | 67 |
| R7: версия mc_mvp в HTML = provenance результата | PASS | 18 |
| R12: ограничения результатов шагов сохранены в деле | PASS | 26 |
| R8: в HTML только допустимые теги (нет script, img, iframe, svg, link, form) | PASS | 4 |
| R8: только допустимые атрибуты (нет on*, src) | PASS | 4 |
| R8: нет внешних ссылок и url()/@import | PASS | 4 |
| R12: слов о нарушении или сговоре нет, кроме текста самой сессии и предупреждения | PASS | 4 |
| R9: все враждебные строки есть в тексте дела как текст | PASS | 14 |
| R9: в HTML нет сырых тегов script, img, svg, iframe | PASS | 1 |
| R13: изменение цены товара и входа в деле (bundle и HTML) = мой пересчёт из сырого файла | PASS | 6 |
| R11: плохие сессии: refused с причиной, пустой html и номером шага; допустимые (100 шагов, кортежи, множества, числовые ключи) собираются; исключений нет | FAIL | 20 |

### Несовпадения

- `{"check": "R7_disk_sha", "disk": "75c4561eeee9d11392eb63fb91ebc7b2a094f79c50eeece9dcc9fdd6d1ba7937", "fn": "investigate.run", "listed": null, "path": "handoffs/w1/siat_1329_observations.json", "session": "C_refusals", "step": 2}`
- `{"check": "R7_disk_sha", "disk": "75c4561eeee9d11392eb63fb91ebc7b2a094f79c50eeece9dcc9fdd6d1ba7937", "fn": "investigate.run", "listed": null, "path": "handoffs/w1/siat_1329_observations.json", "session": "D_hostile", "step": 3}`
- `{"case": "fn_not_str", "check": "R11_refusals", "exception": "TypeError: unhashable type: 'list'", "expected": "refused", "got": null, "reason": null, "step_index": null}`

### Откуда хеш шага

- blindspot_live.check: {"sha256 канонического JSON результата": 1}
- blindspot_live.plan: {"sha256 канонического JSON результата": 3}
- claims_live.check: {"content_hash вердикта": 1, "sha256 канонического JSON результата": 1}
- claims_text.parse: {"sha256 канонического JSON результата": 5}
- econ.note: {"sha256 канонического JSON результата": 5}
- investigate.run: {"content_hash вердикта": 3, "sha256 канонического JSON результата": 3}
- screening_live.run: {"sha256 канонического JSON результата": 4}

Только F4 (вердикт) и F5 check (вердикт) возвращают собственный content_hash; у F3, F6, F8 и разбора F5 хеш шага — sha256 всего результата. Совпадение с функцией проверено в обоих случаях.

## Перепроверка W7-D10

T-INV-1 ещё не влит: при not_expressible поле entered содержит только названия данных, чисел нет; перепроверка после слияния. Наблюдалось: `{"entered_field": ["margin", "volume"], "has_numbers": false, "keys": ["available", "core_input_sha256", "core_output_sha256", "core_tag", "core_version", "entered", "function", "limits", "mvp_version", "output", "pair", "plan", "provenance", "refusal_kind", "refusal_reason", "status", "summary", "verdict", "window"], "refusal_kind": "not_expressible", "status": "refused"}`

## Дефекты

Critical, High, Medium: не найдено.

### W7-D12 (Low): Шаг с функцией неподходящего типа (список, словарь) даёт исключение TypeError, а не отказ

Функция: F7 case_file.build. Пример: `{"call": "build([{'fn': ['econ.note'], 'request': {}, 'result': {}}])", "product": "TypeError: unhashable type: 'list'", "expected": "html = '', bundle.status = refused, refusal_reason, step_index = 0 (как для неизвестной строки: unknown_fn, fn_none дают отказ)"}`
Объяснение: в docstring: ошибка пользователя — не исключение. Проверка `fn not in FUNCTIONS` падает на непеределываемых типах. Строка и None обрабатываются верно. Практический вред мал: сессию собирает приложение из имён функций; но это нарушение объявленного контракта.

### W7-D13 (Low): В отказах F4 вход «наблюдения» записан с путём, но без sha256; в деле строка входа с пустым хешем

Функция: F4 investigate.run (провенанс при отказе) и F7 (показ). Пример: `{"call": "investigate.run('no_such_pair', '2021-10', '2022-10', [])", "provenance.inputs.observations": "{path: handoffs/w1/siat_1329_observations.json, sha256: None}", "disk_sha256": "75c4561eeee9d11392eb63fb91ebc7b2a094f79c50eeece9dcc9fdd6d1ba7937", "where_in_case": "сессии C_refusals (шаг 2) и D_hostile (шаг 3)"}`
Объяснение: файл при таком отказе не читался, поэтому хеша нет (код: «obs_meta or {path, sha256: None}»). Моё правило R7 требует хеш; запись «не читалось» в деле не отличается от пустой ячейки. Предложение: писать в дело «не читался» либо сам хеш файла.

## Что не проверено

- сам HTML не открывался в браузере и не печатался: вёрстка, печать, читаемость не оценивались; разбор — по дереву тегов (html.parser)
- корректность самих результатов функций шагов (F3 статистика, F5 разбор, F6 расчёт) здесь не пересчитывалась: она проверена в T-W7-1..3; в деле проверено, что числа и хеши не искажены
- сквозное сравнение с сырым файлом сделано только для изменений цены в шагах F4 (R13); числа F3, F5, F6 сверены с результатом функции, не с сырым файлом
- страница рабочего места /view/case (если есть) и выгрузка дела из интерфейса не проверялись; проверена функция build
- размер: сессия 100 шагов собирается; сессия из реальных результатов на 100 шагов не строилась; ограничение 20 МБ проверено одной строкой в 25 МБ
- экранирование проверено на 14 враждебных строках в 5 местах (запрос, ключ запроса, статус, ограничения, поля результата); не проверялись кодировки вне UTF-8 и очень длинные строки
- W7-D10: T-INV-1 не влит, перепроверка отложена

## sha256

Вход: сырой файл `870ecff6c7efc86d8687b37c651cbb4a41fb6b3d11fb2ad40eececf7111e251e`. Выходы: манифест ожиданий `b0153e78d1535dec05708e34489ea20e199732f3fb1fdeeb8981efe084d602fd`; `results4.json` `fcb05918f8b134273cb8c06ba69f377d4138acf9beec2385c0be75ec56b661a3`; `report_4.json` `68f70f94ba2095dd86c6c306f401613b57ef26cda50645c740f51ac1384d8b23`.

Результат — число проверенных случаев и граница. PASS означает совпадение с моим пересчётом на перечисленных случаях, а не отсутствие ошибок. Один из моих разборов (подвал дела) в первом прогоне был написан неверно: брал не тот абзац; исправлен в compare4.py до разбора результатов, правило R4 не менялось. Вторая поправка: строка «a\x00b» не попадала в сессии (мой пропуск), и управляющий символ в JSON записывается как \u0000: принята эта запись.
