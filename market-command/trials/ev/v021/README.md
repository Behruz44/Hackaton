# ag04: independent EV acceptance against contract v0.2.1 (pre-registration, 2026-12-02)

The tests were written **before** the EV code and only from `docs/ev/EV_CONTRACT_v0.2.1.md` and the case
`docs/case_design/CASE_PACK.md`. The case was checked against the ag05 version for v0.2.1 (branch `ag05/demo`
95aeb22, read only). The ag01 code (`mc_mvp/evidence.py`, branches `ag01/*`) was not opened. The input JSON files
are built here and were not taken from ag01. From ag01 only two schemas were read: the case schema (field names,
see assumption 1) and the result schema `mc_mvp/schemas/evidence_result.schema.json` (ag01/ev 0cfcc26, the code
lists).

| File | What it is |
|---|---|
| `build_cases.py` | case generator, standard library only; numbers are written as Decimal text; `--check` compares the files with the generator |
| `cases/*.json` | 34 input cases: `base` (A/B/C from CASE_PACK), edge variants, observer T01-T23 for v0.2.1 (T23 in two variants), `base_crlf_reordered` |
| `ev_v021_acceptance.py` | pytest, 87 tests. The file is not named `test_*`, so the common pytest run and `ci.py` do not collect it. Run it only by path |

Run from `market-command/`; the command is light, under a minute:

```
..\..\..\lab\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp=..\..\..\.tmp\pytest trials/ev/v021/ev_v021_acceptance.py
```

On a tree without the EV module and without the result schema: 3 passed (`test_ref_*`, self-check of the
references), 6 failed (`test_no_float_in_module`: no file; `test_expected_codes_are_schema_codes` x5: no schema),
78 errors (`ModuleNotFoundError: mc_mvp.evidence`). This is expected.

## Machine codes

Every outcome is asserted on its code, not on text:
- undecided check: `checks[].reason_code` (helper `null_codes`); for every check `reason_code` equals `null_reason`
  when `passed` is null, and is `within_claim` / `outside_claim` otherwise (`invariants`);
- `status_reasons`, `documents[].defects`, `notes[].code`, the load refusal `refusal_code` (T15: `L8`; T23: `schema`);
- every code of an output (`checks`, `missing`, `status_reasons`, `notes`, `defects`, `not_used_reason`) must be a
  code of the result schema;
- `test_expected_codes_are_schema_codes`: every code this file expects exists in the schema.

Russian texts (`notes_ru`, observation `text_ru`, banned words) are still asserted where they are interface text.

## Assumptions (names absent from the contract; recorded before the run)

1. **Unit cost and unit price (§C.11.1).** The contract does not name the fields. The case uses
   `fields.unit_cost_at_period_start` and `fields.unit_price_at_period_start`, `{value, unit: "UZS/kg"}`, in A-D3,
   as in the ag01 case schema (`fields` propertyNames). The same document has `integrity` blocks "price 2025-10 /
   2026-10" with a markup row. Only the `ASSUMED` table in `build_cases.py` holds these names.
2. **Money and quantity units:** `UZS/kg` (Director decision: ISO 4217 currency code, as in the ag01 demo case)
   and `t`. Different units of a line and its total -> `unit_mismatch` (case `unit_mismatch_money`).
6. **Document links (Director decisions on F1 and T16).** Requirements name their documents in `doc_id`; the
   engine does not guess links. `no_linked_document` applies to the claim as a whole: the claim has no document
   link at all -> `insufficient_data`, `reason_code` `no_linked_document`. If the claim has links but no document
   of the kind a rule needs -> `no_document` (T16). This code is not yet in the ag01 result schema 0cfcc26, so
   `test_expected_codes_are_schema_codes[null_reason]` fails until ag01 adds it.
3. **Contract (§C.12.2):** `period` plus `valid_from`/`valid_to`, `fields: {}`.
4. **Geography:** the series is `market_context.geography = {country, <Republic of Uzbekistan>}`; documents and
   claims of A, B and C-C1 are `{company, "<name>"}`; C-C2 is `{city, <city N>}` (values in Russian in the cases). Statements have no geography: the
   contract does not require it.
5. **Price notices** `A-N1`, `B-N1`, `C-N1` (`price_notice`) are added for the §C.7.2 observation (N03). They take
   no part in the rules.

## Findings on the contract and the case (for the lead and the Director)

- **F1 (Medium, resolved): A-C1 without `doc_id` was ambiguous.** CASE_PACK names A-D1 and A-D3 as the documents of A-C1. By
  §C.4.0 both are selected without `doc_id`. A-D1 (no price) gives `null`, `cost_share_in_price_missing`. By the
  §C.5 pseudocode an entry with [`null`, `true`] is not "all `true`", so the status is `insufficient_data`, not
  `supported` as CASE_PACK expects. If `s_cost` is taken from any document of the case ("both values from a case
  document"), the result is `supported`. In the acceptance case A-C1 has `doc_id: "A-D3"`, so `supported` follows
  from the contract under either reading. Without `doc_id` there is a separate test
  **Director decision:** a claim with no document link at all -> `insufficient_data`, `no_linked_document`; links
  are explicit in the data. Test `test_claim_without_doc_link_is_insufficient`; `doc_id` was added to A-C2, B-C1,
  B-C2, C-C1 (base), B-C4 (weighted_18) and A-C3 (T17).
- **F2 (Low): the float trap example of §C.12.3 item 4 and CASE_PACK §0 does not fire in Python.** Both
  `0.1 + 0.2 + 0.7` and the A shares (`0.648 + 0.12 + 0.14 + 0.052 + 0.04`) give exactly `1.0` in float, in any
  order. Also, `sum()` in Python 3.12+ adds floats with compensation. So "case A sums to exactly 1" does not tell
  Decimal from float. Case `float_trap` with shares `0.34 + 0.56 + 0.10` is added: sequential addition gives
  `1.0000000000000002`. Plus a static test: no name `float` in `evidence.py`. Checked by
  `test_ref_float_trap_is_real`.
- **F3 (Low): C-C2.** In integration (16c6101) CASE_PACK still says `aggregate_series_not_disclosing`, in ag05/demo
  95aeb22 it says `geography_mismatch`. The test expects `geography_mismatch` (§C.11.2 item 4 replaces the
  `region` condition).

## Observer tests (`trials/ev/draft/`, T01-T25, N01-N06) against v0.2.1

`draft/` is unchanged: it records the expectations before v0.2. The table shows what was carried over and how.

| Test | Under v0.2.1 | Where |
|---|---|---|
| T02, T03, T04 | kept in meaning; numbers from CASE_PACK (A-C2 0.125; B-C1 -0.08; B-C2 0.112870) | `T_TABLE`, acceptance |
| T05 | rewritten: `insufficient_data`, reason `period_mismatch` (was: no point) | `T_TABLE`, `test_C_insufficient` |
| T06 | rewritten: `geography_mismatch` | `T_TABLE`, `test_C_insufficient` |
| T01 | rewritten: the company's own cost breakdown -> `insufficient_data`, `issuer_self_only`, computed 0.1 | `T_TABLE` |
| T07 + T25 | merged: a document inside the last month -> `dated_before_period_end` | `T_TABLE` |
| T08 | rewritten for RD-4: "flour alone" 0.862069 x 0.081 = 0.069828 -> `contradicted` | `T_TABLE` |
| T09, T10, T12, T13, T19 | kept; codes by v0.2 (`share_basis_not_unit_cost`, `sum_mismatch`, `incomplete`, `wrong_company` as `null_reason`, `period_mismatch`) | `T_TABLE` |
| T23 | split by the Director decision of 2026-12-03 (contract v0.2.2): case `T23` (unit `percent`, not canonical) -> refused at load, `refusal_code` `schema`; case `T23b` (canonical units, but `UZS/kg` on one change field of A-D3 among `ratio`) -> defect `unit_mismatch`, integrity `defective`, `document_defective`, `insufficient_data` | `test_T23_...`, `test_T23b_...` |
| T11 | kept: total within 0.5% -> `supported` (on A-D3, independent) | `T_TABLE` |
| T14 | kept, code `duplicate_row`; the status is not `contradicted` | `T_TABLE` |
| T15 | rewritten: two entries for `cost_pass_through` -> the case is refused (`refusal_code` L8) | `test_T15_...` |
| T16 | kept: [`true`, `no_document`] -> `partially_supported` (the claim has a link; no document of the needed kind; Director decision) | `T_TABLE` |
| T17, T18 | kept: `contradicted` (`reason_code` `outside_claim`) | `T_TABLE` |
| T20 | rewritten: August to August -0.333333, the company's own log -> `insufficient_data` (`issuer_self_only`) | `T_TABLE` |
| T21, T22 | rewritten: status = F5 verdict translated by the RD-1 table (F5 is called in the test) | `test_T21_T22_...` |
| T24 | kept: 18% against 11.287% -> `contradicted`; 5430 / 18.04% appear nowhere | `test_weighted_average_18_vs_11_3` |
| N01, N02 | stricter: the §C.8.3 list without exceptions plus the Russian word for "guilt" | `test_no_banned_words` (31 cases that load), `test_company_text_not_copied` |
| N03 | observation "not evidence of coordination" (Russian text in the output, `code: observation`) | `test_case_summary` |
| N04, N05, N06 | kept | `test_N04...`, `test_N05...`, `test_N06...` |
