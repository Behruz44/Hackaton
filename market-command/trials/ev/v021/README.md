# ag04: независимая приёмка EV по контракту v0.2.1 (предрегистрация, 02.12.2026)

Тесты написаны **до** кода EV и только по тексту `docs/ev/EV_CONTRACT_v0.2.1.md` и кейсу
`docs/case_design/CASE_PACK.md`. Я сверял кейс с версией ag05 под v0.2.1 (ветка `ag05/demo` 95aeb22, только чтение).
Код ag01 (`mc_mvp/evidence.py`, ветки `ag01/*`) не открывал. Входные JSON собраны здесь, у ag01 не брались.

| Файл | Что это |
|---|---|
| `build_cases.py` | генератор кейсов на стандартной библиотеке; числа пишутся текстом Decimal; `--check` сверяет файлы с генератором |
| `cases/*.json` | 32 входных кейса: `base` (A/B/C по CASE_PACK), граничные варианты, T01–T23 наблюдателя под v0.2.1, `base_crlf_reordered` |
| `ev_v021_acceptance.py` | pytest, 80 тестов. Файл назван не `test_*`, поэтому общий pytest и `ci.py` его не собирают. Запуск — только явным путём |

Запуск из `market-command/`, команда лёгкая, меньше минуты:

```
..\..\..\lab\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp=..\..\..\.tmp\pytest trials/ev/v021/ev_v021_acceptance.py
```

Пока модуля нет: 3 passed (`test_ref_*` — самопроверка эталонов), 1 failed (`test_no_float_in_module` — нет файла),
76 errors (`ModuleNotFoundError: mc_mvp.evidence`). Так и должно быть.

## Допущения (имён нет в контракте; записаны до прогона)

1. **Себестоимость и цена единицы (§C.11.1).** Контракт не называет поля. В кейсе это `fields.unit_cost` и
   `fields.unit_price`, `{value, unit: "sum/kg"}`, у A-D3. Там же блоки `integrity` «цена 2025-10/2026-10» со строкой
   наценки. Если у ag01 другие имена, правится только таблица `ASSUMED` в `build_cases.py` (потом `build_cases.py` и
   `--check`). Ожидания при этом не меняются.
2. **Единицы денег и количества:** `sum/kg` и `t`.
3. **Договор (§C.12.2):** `period` плюс `valid_from`/`valid_to`, `fields: {}`.
4. **География:** ряд — `market_context.geography = {country, «Республика Узбекистан»}`; документы и утверждения A, B,
   C-C1 — `{company, «<название>»}`; C-C2 — `{city, «Н»}`. У заявлений (`statements`) поля нет: контракт его не требует.
5. **Уведомления о цене** `A-N1`, `B-N1`, `C-N1` (`price_notice`) добавлены для наблюдения §C.7.2 (N03). В правилах
   они не участвуют.

## Находки по контракту и кейсу (для ведущего и Директора)

- **Н1 (Medium) — A-C1 без `doc_id` неоднозначен.** CASE_PACK называет документами A-C1 и A-D1, и A-D3. По §C.4.0 без
  `doc_id` отбираются оба. A-D1 (без цены) даёт `null`, `cost_share_in_price_missing`. По псевдокоду §C.5 запись с
  [`null`, `true`] не «все `true`», поэтому статус `insufficient_data`, а не `supported`, как ожидает CASE_PACK.
  Если же `s_cost` берётся из любого документа кейса («обе величины — из документа кейса»), выходит `supported`.
  В приёмочном кейсе у A-C1 стоит `doc_id: "A-D3"`: так `supported` следует из контракта при любом прочтении.
  Без `doc_id` — отдельный тест `test_a_c1_without_doc_id_not_contradicted`: допускает оба исхода, запрещает
  `contradicted`. Нужно решение Директора.
- **Н2 (Low) — пример ловушки float в §C.12.3 п. 4 и в CASE_PACK §0 не срабатывает в Python.** И `0.1 + 0.2 + 0.7`,
  и доли A (`0.648 + 0.12 + 0.14 + 0.052 + 0.04`) в float дают ровно `1.0`, в любом порядке. Кроме того, `sum()` в
  Python 3.12+ складывает float с компенсацией. Значит, «кейс A с суммой ровно 1» не отличает Decimal от float.
  Добавлен кейс `float_trap` с долями `0.34 + 0.56 + 0.10`: при сложении подряд выходит `1.0000000000000002`.
  Плюс статический тест: имени `float` в `evidence.py` нет. Это проверено тестом `test_ref_float_trap_is_real`.
- **Н3 (Low) — C-C2:** в integration (16c6101) CASE_PACK ещё пишет `aggregate_series_not_disclosing`, в ag05/demo
  95aeb22 — `geography_mismatch`. Тест ждёт `geography_mismatch` (§C.11.2 п. 4 заменяет условие о `region`).

## Старые тесты наблюдателя (`trials/ev/draft/`, T01–T25, N01–N06) против v0.2.1

`draft/` не изменён: это запись ожиданий до v0.2. Ниже показано, что перенесено сюда и как.

| Тест | По v0.2.1 | Где |
|---|---|---|
| T02, T03, T04 | оставлены по смыслу; числа — из CASE_PACK (A-C2 0,125; B-C1 −0,08; B-C2 0,112870) | `T_TABLE`, приёмка |
| T05 | переписан: `insufficient_data`, причина `period_mismatch` (было: точки нет) | `T_TABLE`, `test_C_insufficient` |
| T06 | переписан: `geography_mismatch` | `T_TABLE`, `test_C_insufficient` |
| T01 | переписан: калькуляция самой компании → `insufficient_data`, `issuer_self_only`, computed 0,1 | `T_TABLE` |
| T07 + T25 | объединены: документ внутри последнего месяца → `dated_before_period_end` | `T_TABLE` |
| T08 | переписан под РД-4: «одна мука» 0,862069 × 0,081 = 0,069828 → `contradicted` | `T_TABLE` |
| T09, T10, T12, T13, T19, T23 | оставлены; коды по v0.2 (`share_basis_not_unit_cost`, `sum_mismatch`, `incomplete`, `wrong_company` как `null_reason`, `period_mismatch`, `unit_mismatch`) | `T_TABLE` |
| T11 | оставлен: итог в пределах 0,5% → `supported` (на A-D3, independent) | `T_TABLE` |
| T14 | оставлен, код `duplicate_row`; статус не `contradicted` | `T_TABLE` |
| T15 | переписан: две записи у `cost_pass_through` → кейс отвергается (L8) | `test_T15_…` |
| T16 | оставлен: [`true`, `no_document`] → `partially_supported` | `T_TABLE` |
| T17, T18 | оставлены: `contradicted` | `T_TABLE` |
| T20 | переписан: август к августу −0,333333, журнал самой компании → `insufficient_data` (`issuer_self_only`) | `T_TABLE` |
| T21, T22 | переписаны: статус = перевод вердикта F5 по таблице РД-1 (F5 вызывается в тесте) | `test_T21_T22_…` |
| T24 | оставлен: 18% против 11,287% → `contradicted`; 5 430 / 18,04% нигде нет | `test_weighted_average_18_vs_11_3` |
| N01, N02 | строже: список §C.8.3 без исключений плюс «вина» | `test_no_banned_words` (30 кейсов), `test_company_text_not_copied` |
| N03 | наблюдение «не доказательство координации» | `test_case_summary` |
| N04, N05, N06 | оставлены | `test_N04…`, `test_N05…`, `test_N06…` |
