# Новые и изменённые узбекские строки интерфейса (латиница) для вычитки носителем языка

Источник: mc_demo/i18n.py (волна 3, 26.11.2026). Перевод сделан автором кода, не носителем. Столбцы: ключ, русский текст, узбекский текст.
Особенно важны: постоянные подписи («Сигнал для исследования…», «Экспериментальный индекс…»), условие proxy_limited (ключ stop_proxy_limited и need_proxy), плашки происхождения.

Изменённые прежние ключи отмечены звёздочкой.

| ключ | русский | узбекский |
|---|---|---|
| nav_signals | Сигналы переноса издержек | Xarajatlarning narxga o'tishi signallari |
| *nav_limits | Качество и границы | Sifat va chegaralar |
| *synthetic | СИНТЕТИЧЕСКИЕ ДАННЫЕ | SINTETIK MA'LUMOTLAR |
| *real_bundle | Пакет не помечен как синтетический: записи относятся к данным источника. | Paket sintetik deb belgilanmagan: yozuvlar manba ma'lumotlariga tegishli. |
| plaque_example | ПРИМЕР ФОРМАТА | FORMAT NAMUNASI |
| example_note | Значения вымышлены. Настоящих результатов потока скрининга в репозитории пока нет. | Qiymatlar o'ylab topilgan. Skrining oqimining haqiqiy natijalari repozitoriyda hozircha yo'q. |
| origin_undeclared | Происхождение данных в файле не объявлено: считать их синтетическими. | Faylda ma'lumotlar manbasi e'lon qilinmagan: ularni sintetik deb hisoblang. |
| sig_title | Сигналы переноса издержек | Xarajatlarning narxga o'tishi signallari |
| sig_caption | Сигнал для исследования. Не является доказательством нарушения. | Tadqiqot uchun signal. Qoidabuzarlik isboti emas. |
| sig_viewed | Данные были просмотрены до объявления процедуры — это применение, а не проверка. | Ma'lumotlar tartib e'lon qilinishidan oldin ko'rib chiqilgan — bu qo'llash, tekshirish emas. |
| sig_what | Вопрос скрининга: переносится ли рост цены входа в цену товара сильнее, чем снижение, с учётом задержек. | Skrining savoli: kirish narxining o'sishi tovar narxiga pasayishdan kuchliroq o'tadimi, kechikishlarni hisobga olganda. |
| sig_cpt_note | CPT⁺ — суммарный перенос роста цены входа, CPT⁻ — суммарный перенос снижения; асимметрия — их разность. | CPT⁺ — kirish narxi o'sishining jami o'tishi, CPT⁻ — pasayishning jami o'tishi; asimmetriya — ularning ayirmasi. |
| sig_pair | Пара | Juftlik |
| sig_status | Статус | Holat |
| sig_cpt_up | CPT⁺ | CPT⁺ |
| sig_cpt_down | CPT⁻ | CPT⁻ |
| sig_asym | Асимметрия | Asimmetriya |
| sig_p_adj | p с поправкой | tuzatilgan p |
| sig_p | p без поправки | tuzatilmagan p |
| sig_up | Месяцев роста входа | Kirish o'sgan oylar |
| sig_down | Месяцев снижения входа | Kirish pasaygan oylar |
| sig_months | Месяцев использовано | Foydalanilgan oylar |
| sig_lag | Объявленный лаг | E'lon qilingan lag |
| sig_signal | сигнал | signal |
| sig_no_signal | сигнала нет | signal yo'q |
| sig_insufficient_data | данных недостаточно | ma'lumot yetarli emas |
| sig_family | Семейство проверок | Tekshiruvlar oilasi |
| sig_procedure | Процедура | Tartib |
| sig_family_size | пар в семействе | oiladagi juftliklar |
| sig_method | поправка | tuzatish |
| sig_hash | Хеш содержимого | Tarkib xeshi |
| sig_hash_ok | сошёлся с записанным в файле | faylda yozilgani bilan mos keldi |
| sig_hash_bad | НЕ СОШЁЛСЯ с записанным в файле: файл изменён после расчёта или записан с ошибкой | faylda yozilgani bilan MOS KELMADI: fayl hisobdan keyin o'zgartirilgan yoki xato yozilgan |
| sig_hash_recorded | записан | yozilgan |
| sig_hash_computed | пересчитан | qayta hisoblangan |
| sig_explain | Объяснение | Izoh |
| sig_by_lag | Вклад по лагам | Laglar bo'yicha hissa |
| sig_episodes | Эпизоды | Epizodlar |
| sig_limits | Ограничения | Cheklovlar |
| sig_needed | Какие данные нужны | Qanday ma'lumotlar kerak |
| sig_details | Прочие поля записи | Yozuvning boshqa maydonlari |
| sig_open | объяснение, ограничения, нужные данные | izoh, cheklovlar, kerakli ma'lumotlar |
| sig_error | Файл сигналов не прочитан | Signallar fayli o'qilmadi |
| sig_none | Файла сигналов нет: блок не показывается. | Signallar fayli yo'q: blok ko'rsatilmaydi. |
| sig_to_case | К разбору этой пары | Ushbu juftlik tahliliga |
| sig_rows_capped | Показаны первые строки списка; все строки — в файле. | Ro'yxatning birinchi qatorlari ko'rsatilgan; barcha qatorlar faylda. |
| sig_nested | вложенное значение, см. файл | ichki qiymat, faylga qarang |
| sig_fields_note | Названия столбцов — имена полей файла, как их записал поток скрининга. | Ustun nomlari — skrining oqimi yozgan fayl maydonlari nomlari. |
| sig_not_legal_missing | В файле нет отметки, что результат не является правовым выводом. | Faylda natija huquqiy xulosa emasligi haqida belgi yo'q. |
| idx_caption | Экспериментальный индекс по открытым данным. Не является официальным ИПЦ. | Ochiq ma'lumotlar bo'yicha eksperimental indeks. Rasmiy iste'mol narxlari indeksi emas. |
| real_signal_title | Сигнал | Signal |
| real_signal_note | Это наблюдаемые изменения — сигнал для исследования, а не вывод о поведении продавцов. | Bular kuzatilgan o'zgarishlar — tadqiqot uchun signal, sotuvchilar xatti-harakati haqidagi xulosa emas. |
| real_hyps_title | Оставшиеся гипотезы | Qolgan gipotezalar |
| real_hyps_note | Объяснения, которые не исключены выполненными прямыми измерениями. Они дают разные ответы на вопрос. | Bajarilgan to'g'ridan-to'g'ri o'lchovlar bilan chiqarilmagan izohlar. Ular savolga turli javob beradi. |
| real_hyps_gone | Исключённые объяснения | Chiqarilgan izohlar |
| real_hyps_count | осталось / исключено | qoldi / chiqarildi |
| real_limits_title | Ограничения | Cheklovlar |
| real_no_conclusion | Определённого вывода нет | Aniq xulosa yo'q |
| real_needs_title | Какие данные нужны | Qanday ma'lumotlar kerak |
| real_needs_note | Список из записи вердикта: измерения, без которых вопрос не решается. | Hukm yozuvidagi ro'yxat: ularsiz savol hal bo'lmaydigan o'lchovlar. |
| real_record_title | Записи для проверки: измерения и вердикт | Tekshirish uchun yozuvlar: o'lchovlar va hukm |
| real_withheld | В записи вердикта стоит определённый ответ. На реальных данных с неполными показателями издержек он как вывод не показывается (решение владельца). Вместо него — сигнал, гипотезы, ограничения и нужные данные. | Hukm yozuvida aniq javob bor. Xarajat ko'rsatkichlari to'liq bo'lmagan haqiqiy ma'lumotlarda u xulosa sifatida ko'rsatilmaydi (egasining qarori). Uning o'rniga — signal, gipotezalar, cheklovlar va kerakli ma'lumotlar. |
| real_withheld_short | определённый ответ в записи; как вывод не показывается | yozuvda aniq javob bor; xulosa sifatida ko'rsatilmaydi |
| var_retail_price | цена товара | tovar narxi |
| var_upstream_cost | показатель издержек | xarajat ko'rsatkichi |
| var_sales_volume | объём продаж | sotuv hajmi |
| var_margin_share | доля маржи в цене | narxdagi marja ulushi |
| out_up | рост | o'sish |
| out_flat | без изменения | o'zgarishsiz |
| out_down | снижение | pasayish |
| out_ambiguous | исход неоднозначен из-за шума | natija shovqin sababli noaniq |
| proxy_mark | показатель-заместитель: сигнал, а не свидетельство; объяснений не исключает | o'rinbosar ko'rsatkich: signal, dalil emas; izohlarni chiqarib tashlamaydi |
| proxy_declared | в записи пары издержки объявлены показателем-заместителем | juftlik yozuvida xarajatlar o'rinbosar ko'rsatkich deb e'lon qilingan |
| need_retail_price | розничная цена товара по месяцам | tovarning oylar bo'yicha chakana narxi |
| need_upstream_cost | прямые данные об издержках производителя: закупочная цена входа и прочие издержки, а не цена входа в магазине | ishlab chiqaruvchi xarajatlari haqida to'g'ridan-to'g'ri ma'lumotlar: kirishning xarid narxi va boshqa xarajatlar, do'kondagi kirish narxi emas |
| need_sales_volume | объём продаж товара по месяцам | tovarning oylar bo'yicha sotuv hajmi |
| need_margin_share | доля маржи в цене товара (структура цены) | tovar narxidagi marja ulushi (narx tuzilmasi) |
| need_other | измерение из записи | yozuvdagi o'lchov |
| need_proxy | Показатель издержек — заместитель. Нужны прямые данные об издержках: закупочные цены производителей и структура себестоимости за те же месяцы. | Xarajat ko'rsatkichi — o'rinbosar. Xarajatlar haqida to'g'ridan-to'g'ri ma'lumotlar kerak: ishlab chiqaruvchilarning xarid narxlari va o'sha oylar uchun tannarx tuzilmasi. |
| need_proxy_row | в открытом наборе есть только заместитель (цена входа в магазине); прямых данных об издержках там нет, их нужно получить у производителей или запросом сведений | ochiq to'plamda faqat o'rinbosar bor (do'kondagi kirish narxi); xarajatlar haqida to'g'ridan-to'g'ri ma'lumot u yerda yo'q, uni ishlab chiqaruvchilardan yoki ma'lumot so'rovi orqali olish kerak |
| w7_title | Замечания независимой проверки | Mustaqil tekshiruv mulohazalari |
| w7_overlap | Годовые окна перекрываются: соседние окна не независимы, их нельзя считать отдельными подтверждениями. | Yillik oynalar bir-birini qoplaydi: qo'shni oynalar mustaqil emas, ularni alohida tasdiq deb hisoblab bo'lmaydi. |
| w7_nominal | Цены номинальные: общий рост цен из них не вычтен. | Narxlar nominal: umumiy narx o'sishi ulardan ayirilmagan. |
| w7_base | Значения базы за первый год ряда источник называет расчётными, а не наблюдёнными. | Qatorning birinchi yilidagi asos qiymatlarini manba kuzatilgan emas, hisoblangan deb ataydi. |
| w7_mapping | Сопоставление «товар ← вход» объявлено после первого просмотра рядов. | «Tovar ← kirish» mosligi qatorlar birinchi ko'rilgandan keyin e'lon qilingan. |
| scope_title | Область утверждения: что заявлено и что покрывают данные | Da'vo sohasi: nima bildirilgan va ma'lumotlar nimani qamraydi |
| scope_field | Поле | Maydon |
| scope_claimed | Что заявлено | Nima bildirilgan |
| scope_data | Что покрывают данные | Ma'lumotlar nimani qamraydi |
| scope_same | Сходится | Mos keladi |
| scope_base | Базовый период | Asos davr |
| scope_coverage | Покрытие | Qamrov |
| scope_none | в записи утверждения область не задана | da'vo yozuvida soha belgilanmagan |
| scope_none_note | Без записанной области нельзя сверить заявленное с данными: показано только то, что покрывают наблюдения. | Yozilgan sohasiz bildirilganni ma'lumotlar bilan solishtirib bo'lmaydi: faqat kuzatuvlar qamragan narsa ko'rsatilgan. |
| scope_any_product | не об одном товаре | bitta tovar haqida emas |
| scope_no_base | базового периода нет | asos davr yo'q |
| cov_full | каждый день периода покрыт наблюдениями | davrning har bir kuni kuzatuvlar bilan qamrangan |
| cov_partial | период покрыт наблюдениями не полностью | davr kuzatuvlar bilan to'liq qamranmagan |
| cov_data | периоды наблюдений основания | asos kuzatuvlari davrlari |
| scope_human | Область записывает и подтверждает человек; система сверяет с ней наблюдения, но текст утверждения не читает. | Sohani inson yozadi va tasdiqlaydi; tizim kuzatuvlarni u bilan solishtiradi, lekin da'vo matnini o'qimaydi. |
| claims_real_title | Утверждения на реальных данных | Haqiqiy ma'lumotlardagi da'volar |
| claims_real_none | Реальных утверждений в репозитории пока нет: ниже — синтетический пример. | Repozitoriyda haqiqiy da'volar hozircha yo'q: quyida — sintetik misol. |
| claims_file | Файл передачи | Uzatma fayli |
| q_plaque | Открытые наборы, не финальная оценка. | Ochiq to'plamlar, yakuniy baho emas. |
| mod_stale | Цифры посчитаны для другой версии объявленной модели, чем та, что в репозитории сейчас | Raqamlar repozitoriydagi hozirgi versiyadan boshqa e'lon qilingan model versiyasi uchun hisoblangan |
| stop_proxy_limited | издержки измерены показателем-заместителем: он даёт сигнал, но объяснений не исключает | xarajatlar o'rinbosar ko'rsatkich bilan o'lchangan: u signal beradi, lekin izohlarni chiqarib tashlamaydi |

## Волна 6, 28.11.2026: закрытая финальная оценка на экране «Качество и границы»

Статус: **не вычитано носителем языка.** Перевод сделан автором кода (W6). Апострофы по официальной орфографии: ʻ (U+02BB) в oʻ, gʻ и ʼ (U+02BC) для тутук белгиси (eʼlon, maʼlumot). Места {n}, {d}, {pv}, {core}, {w}, {base} — числа и коды из файлов, порядок слов в узбекской строке свой. PASS и FAIL на экране не переводятся (значения из файла).

Изменённые ключи отмечены звёздочкой.

| ключ | русский | узбекский |
|---|---|---|
| *q_plaque | Открытые наборы, до заморозки. | Ochiq toʻplamlar, muzlatishdan oldin. |
| *q_note | Это открытые учебные наборы, посчитанные до заморозки ядра; закрытая финальная оценка — в блоке выше. Доля — число случаев и односторонняя верхняя граница; это не утверждение об отсутствии ошибок. | Bular yadro muzlatilishidan oldin hisoblangan ochiq oʻquv toʻplamlari; yopiq yakuniy baholash — yuqoridagi blokda. Ulush — holatlar soni va bir tomonlama yuqori chegara; bu xatolar yoʻqligi haqidagi daʼvo emas. |
| fin_title | Закрытая финальная оценка | Yopiq yakuniy baholash |
| fin_missing | Файлы закрытой оценки не найдены: итог не показан. | Yopiq baholash fayllari topilmadi: natija koʻrsatilmagan. |
| fin_rule | Итог протокола. PASS — только если выполнены все критерии. | Protokol natijasi. PASS — faqat barcha mezonlar bajarilganda. |
| fin_failed | Не выполнены критерии оценщика: | Baholovchining bajarilmagan mezonlari: |
| fin_unknown | итога в файле нет | faylda natija yoʻq |
| fin_run | протокол {pv} запечатан до прогона; ядро заморожено ({core}); {n} новых синтетических сценариев; ядро запускалось без доступа к истине и без сети | protokol {pv} sinovdan oldin muhrlangan; yadro muzlatilgan ({core}); {n} ta yangi sintetik ssenariy; yadro haqiqatga kirishsiz va tarmoqsiz ishga tushirilgan |
| fin_run_unconfirmed | Условия прогона (печать протокола, заморозка ядра, изоляция от сети) в файлах не подтверждены. | Sinov shartlari (protokol muhri, yadro muzlatilishi, tarmoqdan ajratish) fayllarda tasdiqlanmagan. |
| fin_caption | Критерии оценщика: закрытый набор, ядро заморожено | Baholovchi mezonlari: yopiq toʻplam, yadro muzlatilgan |
| fin_col_criterion | Критерий | Mezon |
| fin_col_cases | Случаев | Holatlar |
| fin_col_value | Верхняя граница или значение | Yuqori chegara yoki qiymat |
| fin_col_threshold | Порог, не больше | Boʻsagʻa, koʻpi bilan |
| fin_col_result | Итог | Natija |
| fin_none | — | — |
| fk_statistical | верхняя граница | yuqori chegara |
| fk_mandatory | число случаев | holatlar soni |
| fk_deterministic | средняя парная разность | oʻrtacha juft farq |
| fk_other | значение | qiymat |
| fin_cost_detail | ядро {core}, базовая стратегия {base} | yadro {core}, bazaviy strategiya {base} |
| fc_core_valid_outputs | Сбои ядра, выход без вердикта, несовпадение случая | Yadro nosozliklari, hukmsiz natija, holat mos kelmasligi |
| fc_core_hypothesis_model | Выводы ядра не уже выводов оракула | Yadro xulosalari orakul xulosalaridan tor emas |
| fc_core_in_family_wrong | Неверные среди определённых ответов, истина внутри семейств | Aniq javoblar orasida notoʻgʻrilari, haqiqat oilalar ichida |
| fc_core_in_family_false_alarm | Ложные тревоги среди всех сценариев, истина внутри семейств | Barcha ssenariylar orasida yolgʻon ogohlantirishlar, haqiqat oilalar ichida |
| fc_core_out_of_family_missed_alarm | Пропуск тревоги среди определённых ответов, истина вне семейств | Aniq javoblar orasida oʻtkazib yuborilgan ogohlantirishlar, haqiqat oilalardan tashqarida |
| fc_core_coverage_of_resolvable | Нет верного ответа на разрешимый вопрос, данные без шума | Hal qilinadigan savolga toʻgʻri javob yoʻq, shovqinsiz maʼlumotlar |
| fc_core_cost | Стоимость измерений против базовой стратегии «самое дешёвое первым» | Oʻlchovlar xarajati «eng arzoni birinchi» bazaviy strategiyasiga nisbatan |
| fc_other | критерий из файла | fayldagi mezon |
| fin_always | Сообщается всегда, без гарантии | Har doim maʼlum qilinadi, kafolatsiz |
| fin_refusal_title | «Отказ при вопросе, разрешимом по данным без шума» по уровням шума | «Shovqinsiz maʼlumotlar boʻyicha hal qilinadigan savolda rad etish» shovqin darajalari boʻyicha |
| fin_noise | Уровень шума | Shovqin darajasi |
| fin_noise_all | все уровни | barcha darajalar |
| fin_missed_title | Пропуск тревоги по обнаружимости противоречия в пределах бюджета (истина вне семейств и подложенные противоречия) | Byudjet doirasida ziddiyatni aniqlash mumkinligi boʻyicha oʻtkazib yuborilgan ogohlantirishlar (haqiqat oilalardan tashqarida va kiritilgan ziddiyatlar) |
| fin_detect | Противоречие | Ziddiyat |
| fin_det_true | обнаружимо | aniqlash mumkin |
| fin_det_false | не обнаружимо | aniqlab boʻlmaydi |
| fin_w7 | Критерии независимого проверяющего {w} (PROOF ENGINE, BLINDSPOT, воспроизводимость, прослеживаемость, изоляция) и его пересчёт — отдельно; пересчёт идёт. | Mustaqil tekshiruvchi {w} mezonlari (PROOF ENGINE, BLINDSPOT, takrorlanuvchanlik, kuzatiluvchanlik, izolyatsiya) va uning qayta hisobi — alohida; qayta hisob davom etmoqda. |
| lim_out_of_model | Не утверждает надёжного обнаружения ситуаций вне объявленной модели. | Eʼlon qilingan modeldan tashqaridagi holatlarni ishonchli aniqlashni daʼvo qilmaydi. |
| lim_out_of_model_final | Не утверждает надёжного обнаружения ситуаций вне объявленной модели: в закрытой оценке пропущено {n} тревог из {d} определённых ответов (критерий не выполнен). | Eʼlon qilingan modeldan tashqaridagi holatlarni ishonchli aniqlashni daʼvo qilmaydi: yopiq baholashda {d} ta aniq javobdan {n} tasida ogohlantirish oʻtkazib yuborilgan (mezon bajarilmagan). |
