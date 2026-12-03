> **FICTIONAL CASE (2026-12-01). These are data, not code and not JSON.** The companies, documents,
> counterparties, city "N" and all numbers of sections 2-5 are fictional. Only the market series (section 1) is
> real, and it contains no individual companies.
>
> Once the contract is approved, these tables become the input data of the EV module. Field names follow contract
> v0.2.1 (`docs/ev/EV_CONTRACT_v0.2.1.md`, §C.3, §C.11, §C.12; a draft until approved). Reconciled with v0.2.1 on
> 2026-12-02: the expected statuses did not change. Design and explanations: `THREE_COMPANIES.md` (v3). The
> arithmetic was recomputed by `recalc_case.py` (Decimal, exact comparisons, bounds inclusive). Company names are
> given in English translation.

# Data of the "Three companies" case for EV

## 0. Case and general rules

| Field | Value |
|---|---|
| `case_id` | `ev_demo_three_companies_v1` |
| `synthetic` | true |
| `check_date` (date of the check) | **2026-11-25** |
| Currency and units | UZS; prices in UZS/kg; quantities in t; changes and shares as fractions (`ratio`, `share`), percentages only in text |
| Geography of the companies | fictional city "N" |

**Date rules.** EV checks them; the case is built so that none of them fires by accident.
1. The document date is no later than the check date 2026-11-25. Otherwise defect `dated_after_check`.
2. The month of the document date is later than the last month of the period (`dated_before_period_end`). A
   document cannot contain the total of a month that has not ended yet. This rule does not apply to contracts
   (`supply_contract`): for them only "no later than the check date" is checked (§C.12.2).
3. A document issued after the company's statement is marked `issued_after_statement: true`. `contradicted` based
   on such a document is possible.
4. `supported` for costs, supply and demand only if the documents with `true` include one with
   `issuer.type ≠ self`. Otherwise `insufficient_data`, reason `issuer_self_only`.
5. (§C.12.1) Independent confirmation is a document with `issuer.type ≠ self` dated no later than the statement.
   If all checks are `true` but all independent documents were issued after the statement, the status is at most
   `partially_supported`, reason `independent_confirmation_after_statement`.
6. (§C.12.2) A contract confirms only terms (contract price and volume), not the fact of delivery: `null`,
   `contract_terms_only`. The fact of delivery comes from `invoice_series` or `delivery_log`.
7. (§C.11.2 item 5) `geography` is required on every document. A document is checked against a claim only if
   their `geography` match; otherwise `null`, `geography_mismatch`.

**Numbers.** All values in JSON are read as Decimal from the text of the number (`parse_float=Decimal` or strings).
Through float, the sum of A's shares 0.648 + 0.12 + 0.14 + 0.052 + 0.04 comes out greater than 1. A-D1 and A-D3
would then falsely get the defect `share_sum_exceeds_one`, and A-C1 would fall to insufficient_data. Recorded in
contract v0.2.1, §C.12.3.

**`series_change`.** Price is the quantity-weighted average: `P(m) = Σ(qty × price) / Σ qty`,
`x = P(m1) / P(m0) − 1`. Volume is the monthly sum: `x = Q(m1) / Q(m0) − 1`. An unweighted average is forbidden.
If there are no quantities, the result is `null`, not an unweighted substitute.

## 1. Market context (real)

| Field | Value |
|---|---|
| `pair_id` | `bread_flour1` |
| Source | siat 1329, snapshot 20261125, `data/tidy/siat_1329_20261125.csv` |
| Geography | Republic of Uzbekistan (`national`), average prices in stores |
| Window | 2025-10 to 2026-10 |
| `role` | `context_only` |

| Series | 2025-10, UZS/kg | 2026-10, UZS/kg | Change | Computation |
|---|---|---|---|---|
| Wheat bread from first-grade flour | 6,282.9 | 6,403.2 | +1.91% | 6,403.2 / 6,282.9 − 1 = 0.019147 |
| First-grade wheat flour | 6,800.8 | 7,019.1 | +3.21% | 7,019.1 / 6,800.8 − 1 = 0.032099 |
| Wheat | 3,388.3 | 3,855.7 | +13.79% | 3,855.7 / 3,388.3 − 1 = 0.137945 |

## 2. Company A "Orange Umbrella": costs

### 2.1. Statement

| Field | Value |
|---|---|
| `statement_id` | A-S1 |
| Statement date | 2026-11-12 |
| Text | "From 1 October we raised the selling price of bread by 10%. This is entirely the growth of unit cost: flour became 12.5% more expensive for us, gas and electricity 20%, other items grew a little too. We did not change our markup in sums." |
| Geography | company A, city "N" |
| Company price | 5,800 → 6,380 UZS/kg from 2026-10-01; 6,380 / 5,800 − 1 = 0.1 |

### 2.2. Documents

| `doc_id` | `kind` | `issuer` | date | after the statement? | period | units | geography |
|---|---|---|---|---|---|---|---|
| A-D1 | `cost_breakdown` | self: "Orange Umbrella" | 2026-11-05 | no | 2025-10 to 2026-10 | UZS/kg; `share`; `ratio` | company A |
| A-D2 | `invoice_series` | counterparty: mill "Stone Ford" | 2026-11-06 | no | 2025-10 to 2026-10 | qty t; price UZS/kg | supply to company A |
| A-D3 | `cost_breakdown` (cost within price) | independent: audit firm "Clear Square" | 2026-11-10 | no | 2025-10 to 2026-10 | UZS/kg; `share`; `ratio` | company A |

**A-D1 and A-D3: values.** The items are the same in both documents. `share_basis = unit_cost_at_period_start`,
that is, shares are computed from the unit cost of 1 kg for 2025-10.

| Item | 2025-10, UZS/kg | 2026-10, UZS/kg | `cost_share.*` | `cost_change.*` |
|---|---|---|---|---|
| `flour` (0.675 kg × 4,800 → 5,400) | 3,240 | 3,645 | 3,240 / 5,000 = 0.648 | 3,645 / 3,240 − 1 = 0.125 |
| `energy` gas and electricity | 600 | 720 | 0.12 | 0.2 |
| `labor` labour | 700 | 742 | 0.14 | 0.06 |
| `packaging` packaging and other | 260 | 273 | 0.052 | 0.05 |
| `rent` rent and depreciation | 200 | 200 | 0.04 | 0 |
| Unit cost | 5,000 | 5,580 | sum of shares 1.000 | 5,580 / 5,000 − 1 = 0.116 |
| Markup (A-D3 only) | 800 | 800 | - | 0 |
| Price (A-D3 only) | 5,800 | 6,380 | - | 0.1 |

Integrity (`integrity`):
- **A-D1, two blocks** "unit cost 2025-10" and "unit cost 2026-10": 3,240 + 600 + 700 + 260 + 200 = 5,000 and
  3,645 + 720 + 742 + 273 + 200 = 5,580. Both sums equal the total.
- **A-D3, two blocks** "price 2025-10" and "price 2026-10": five items plus a markup of 800. 5,000 + 800 = 5,800
  and 5,580 + 800 = 6,380; both sums equal the total.

**A-D2: invoice series.** Supplier "Stone Ford".

| month | qty, t | price, UZS/kg | amount, UZS |
|---|---|---|---|
| 2025-10 | 216 | 4,800 | 1,036,800,000 |
| 2026-10 | 216 | 5,400 | 1,166,400,000 |
| total | | | 2,203,200,000 |

### 2.3. Claims and expected statuses

| `claim_id` | type | text | period | metric | rule, documents | manual computation | `passed` | status |
|---|---|---|---|---|---|---|---|---|
| A-C1 | `cost_pass_through`, `scope = full` | "The 10% price rise is explained by the growth of unit cost" | 2025-10 to 2026-10 | `>=` 0.10, t 0.005, `ratio` | `pass_through_bound` on `cost_breakdown`: A-D1, A-D3; `inputs`: all 10 fields `cost_share.{flour,energy,labor,packaging,rent}` and `cost_change.{flour,energy,labor,packaging,rent}` (both documents contain all 10) | B = 0.648×0.125 + 0.12×0.2 + 0.14×0.06 + 0.052×0.05 + 0.04×0 = 0.081 + 0.024 + 0.0084 + 0.0026 + 0 = **0.116**; 0.116 ≥ 0.10 − 0.005 = 0.095 | A-D1 true, A-D3 true | **supported** |
| A-C2 | `cost_level` | "Flour became 12.5% more expensive" | 2025-10 to 2026-10 | `=` 0.125, t 0.005, `ratio` | `series_change`, `qty_weighted_price` on `invoice_series`: A-D2 | P(2025-10) = 216×4,800 / 216 = 4,800; P(2026-10) = 216×5,400 / 216 = 5,400; x = 5,400 / 4,800 − 1 = **0.125**; \|0.125 − 0.125\| = 0 ≤ 0.005 | true | **supported** |

Filters:
- **Source.** A-C1 has A-D3 (independent), A-C2 has A-D2 (counterparty). Passed.
- **Date.** All documents were issued no later than 2026-11-12. Passed.

**Status of A: supported, within narrow limits.** The number is confirmed, not the justification of the price and
not the size of the markup. `true` from `pass_through_bound` only means that the computation under proportional
pass-through does not rule the claim out.

Manual cross-check outside the rule (markup fixed in sums): 5,000 / 5,800 × 0.116 = 0.1 ≥ 0.095.

**Correction under §C.11.1 (added in v0.2; takes precedence over the A-C1 row above).** The rule computes
`B = s_cost × Σ share × change`, where `s_cost` is unit cost ÷ unit price from the document for the start of the
period.
- **A-D3 (independent):** `s_cost` = 5,000 / 5,800 = 0.862069; B = 0.862069 × 0.116 = **0.1** ≥ 0.095 → `true`.
- **A-D1 (self):** no price → `null`, `cost_share_in_price_missing`.

The status of A-C1 is the same, **supported**, because the `true` comes from an independent document. Control
variants under §C.11.1:
- "flour alone": 0.862069 × 0.081 = 0.0698 < 0.095 → **contradicted**;
- without A-D3: only `null` remains → **insufficient_data** (`cost_share_in_price_missing`).

**Geography under §C.11.2:** `geography = {level, name}`.
- Claims of A, B and C-C1: `{company, "<company name>"}`.
- C-C2: `{city, "N"}`.
- Series: `{country, "Republic of Uzbekistan"}`.
- C-C2 → `geography_mismatch` (instead of `aggregate_series_not_disclosing`); the status is the same,
  insufficient_data.

Under v0.2.1, geography is required on documents (§C.11.2 item 5). Every document of the case has
`geography = {company, "<name of the company that made the statement>"}`: A-D1, A-D2, A-D3: "Orange Umbrella";
B-D1, B-D2, B-D3: "Copper Compass"; C-D1, C-D2: "Blue Lighthouse". The "geography" column in the document tables
explains this value. The match with the claims of A, B and C-C1 is complete; there is no `geography_mismatch` on
documents. C-C2 uses no documents.

**Control variants** (for acceptance tests; not shown in the demo):
- "The rise is due to flour alone": 0.648 × 0.125 = 0.081 < 0.095, `passed = false`, status **contradicted**.
- Without A-D3: `true` remains only by A-D1 (self), status **insufficient_data** (`issuer_self_only`).
- A single `total` item with a share of 1.0 without a document: forbidden by a project decision, not part of the
  case.

## 3. Company B "Copper Compass": supply

### 3.1. Statement

| Field | Value |
|---|---|
| `statement_id` | B-S1 |
| Statement date | 2026-11-14 |
| Text | "From 6 October we raised the price by 9.6%. Our main supplier cut flour deliveries by 30%, and we bought the shortfall at a higher price from another supplier. On average flour became about 11% more expensive for us." |
| Geography | company B, city "N" |
| Company price | 6,250 → 6,850 UZS/kg from 2026-10-06; 6,850 / 6,250 − 1 = 0.096 |

### 3.2. Documents

| `doc_id` | `kind` | `issuer` | date | after the statement? | period | units | geography |
|---|---|---|---|---|---|---|---|
| B-D1 | `delivery_log` | self: "Copper Compass" | 2026-11-07 | no | 2025-08 to 2026-10 | qty t | warehouse of company B |
| B-D2 | `invoice_series` | counterparty: "White Valley" (main supplier) and "Field Dividers" (reserve) | 2026-11-07 | no | 2025-10 to 2026-10 | qty t; price UZS/kg | supply to company B |
| B-D3 | `supply_contract` | counterparty: "White Valley" | 2025-01-12 | no | 2025-01 to 2026-12 | t/month | company B |

**B-D1: receipts from the main supplier, t.**

| month | 2025-08 | 2025-09 | **2025-10** | 2025-11 | 2025-12 | 2026-01 | 2026-02 | 2026-03 | 2026-04 | 2026-05 | 2026-06 | 2026-07 | 2026-08 | 2026-09 | **2026-10** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qty | 390 | 395 | **400** | 398 | 405 | 402 | 396 | 400 | 404 | 398 | 390 | 385 | 260 | 340 | **368** |

The period of B-D1 starts in 2025-08. Otherwise the rows for August and September 2025 would give the defect
`date_out_of_period`.

**B-D2: invoice series.**

| month | supplier | qty, t | price, UZS/kg | amount, UZS |
|---|---|---|---|---|
| 2025-10 | "White Valley" | 400 | 4,600 | 1,840,000,000 |
| 2026-10 | "White Valley" | 368 | 5,060 | 1,862,080,000 |
| 2026-10 | "Field Dividers" | 32 | 5,800 | 185,600,000 |
| total | | | | 3,887,680,000 |

**B-D3:** contracted volume 400 t/month. The document is context and is not in the claims' `doc_kinds`. The
contract was signed before the end of the period; under v0.2.1 this is not a defect (§C.12.2). A contract confirms
only terms, not the fact of delivery, so it does not fit B-C1 (fact of delivery) and the case does not use it.

### 3.3. Claims and expected statuses

| `claim_id` | type | text | period | metric | rule, documents | manual computation | `passed` | status |
|---|---|---|---|---|---|---|---|---|
| B-C1 | `supply_volume` | "Deliveries fell by 30%" | 2025-10 to 2026-10 | `=` −0.30, t 0.05, `ratio` | `series_change`, `sum_qty` on `delivery_log`: B-D1 | Q(2025-10) = 400, Q(2026-10) = 368; x = 368 / 400 − 1 = **−0.08**; \|−0.08 − (−0.30)\| = 0.22 > 0.05 | **false** | **contradicted** |
| B-C2 | `cost_level` | "On average flour became about 11% more expensive" | 2025-10 to 2026-10 | `=` 0.11, t 0.005, `ratio` | `series_change`, `qty_weighted_price` on `invoice_series`: B-D2 | P(2026-10) = (368×5,060 + 32×5,800) / (368 + 32) = 2,047,680 / 400 = 5,119.2; P(2025-10) = 400×4,600 / 400 = 4,600; x = 5,119.2 / 4,600 − 1 = **0.112870**; \|0.112870 − 0.11\| = 0.002870 ≤ 0.005 | true | **supported** |

**Status of B: contradicted** by B-C1. The discrepancy is in the field `metric.value`: −0.30 stated, −0.08 by B-D1.
Document B-D1 was issued by the company itself, but `contradicted` is not subject to the filters. B-C2 is
supported at the same time: B-D2 was issued by counterparties before the statement.

**Control variants:**
- The unweighted average (5,060 + 5,800) / 2 = 5,430 would give 5,430 / 4,600 − 1 = 0.180435. That is a false
  contradicted for B-C2; this computation is forbidden.
- August 2026 against August 2025: 260 / 390 − 1 = −0.333. The month named by the company is a different one. EV
  does not pick the month.

## 4. Company C "Blue Lighthouse": demand and market

### 4.1. Statement

| Field | Value |
|---|---|
| `statement_id` | C-S1 |
| Statement date | 2026-11-18 |
| Text | "From 10 October we raised the price by 10.4%. Demand for our products grew by 15% over the year, and we are working at full capacity. Bread in our city as a whole became about 10% more expensive." |
| Geography | company C; the market claim: **city "N"** |
| Company price | 5,750 → 6,348 UZS/kg from 2026-10-10; 6,348 / 5,750 − 1 = 0.104 |

### 4.2. Documents

| `doc_id` | `kind` | `issuer` | date | after the statement? | period | units | geography |
|---|---|---|---|---|---|---|---|
| C-D1 | `sales_report` | self: "Blue Lighthouse" | 2026-11-12 | no | **2026-01 to 2026-10** | qty t | sales of company C |
| C-D2 | `supply_contract` | counterparty: retail chain "North Court" | 2026-01-15 | no | 2026-01 to 2026-12 | - | company C |

**C-D1: sales, t.**

| month | 2026-01 | 02 | 03 | 04 | 05 | 06 | 07 | 08 | 09 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| qty | 610 | 598 | 615 | 620 | 618 | 612 | 625 | 630 | 640 | 655 |

**C-D2:** supply contract for 2026, no volumes for the previous year. This is context and is not in the claims'
`doc_kinds`. Like B-D3, under v0.2.1 it is not defective (§C.12.2) and would confirm only terms.

### 4.3. Claims and expected statuses

| `claim_id` | type | text | period | geography | metric | rule, documents | manual computation | `passed` | status |
|---|---|---|---|---|---|---|---|---|---|
| C-C1 | `demand_change` | "Demand grew by 15% over the year" | 2025-10 to 2026-10 | company C | `=` 0.15, t 0.02, `ratio` | `series_change`, `sum_qty` on `sales_report`: C-D1 | the period of C-D1 (2026-01 to 2026-10) does not cover the period of the claim, so there is no 2025-10 point. Result `null`, `period_mismatch` | null | **insufficient_data** |
| C-C2 | `market_price_change` | "Bread in our city became about 10% more expensive" | 2025-10 to 2026-10 | **city "N"**: `geography = {city, "N"}` | `=` 0.10, t 0.01, `ratio`, product: bread from first-grade flour | `market_context` | the siat series is the Republic of Uzbekistan; the city is not disclosed in it. F5 is not called: `null`, `geography_mismatch` (§C.11.2) | null | **insufficient_data** |

**Status of C: insufficient_data.** There is no "contradicts" conclusion. What is missing:
- C's sales for 2025-10;
- bread prices in city "N" for both Octobers.

**Control variants:**
- January → October 2026: 655 / 610 − 1 = 0.073770. This is a different period and must not be substituted.
- Calling F5 on the national series (+1.91% against 10%) would give a false "refuted". This is excluded by the
  geography rule.

## 5. Summary of expectations

| Company | Claims | Company status* |
|---|---|---|
| A "Orange Umbrella" | A-C1 supported, A-C2 supported | supported (within narrow limits) |
| B "Copper Compass" | B-C1 contradicted, B-C2 supported | contradicted |
| C "Blue Lighthouse" | C-C1 insufficient_data, C-C2 insufficient_data | insufficient_data |

\* In contract v0.2, only a claim has a status. "Company status" is a display label taken from the worst of its
claims: contradicted > insufficient_data > supported.

- Counters by claim: supported 3, partially_supported 0, contradicted 1, insufficient_data 2.
- None of the documents used is defective. No document was issued after a statement.
- Independent confirmation under §C.12.1: A-D3 (2026-11-10) precedes the statement of A (2026-11-12); B-D2
  (2026-11-07) precedes the statement of B (2026-11-14). Therefore A-C1 and B-C2 stay supported.
- By `issuer`:
  - independent: A-D3;
  - counterparty: A-D2, B-D2, B-D3, C-D2;
  - self: A-D1, B-D1, C-D1.

**Observation without a status.** Prices rose by 0.1, 0.096 and 0.104 between 2026-10-01 and 2026-10-10 (9 days
between the first and the last date); this is shown marked "not evidence of coordination".

## 6. Questions on contract v0.2, resolved in v0.2.1

Found while assembling the data. The case does not depend on the answers. Answers: question 1 → §C.12.1; 2 →
§C.11.2 item 5; 3 → §C.12.2; 4 → §C.12.3. The text of the questions is kept for the record.

1. **The source and date filters are checked separately (§C.5).** Suppose A-D3 (independent) is dated after the
   statement, while A-D1 (self) was issued before it. Then A-C1 gets supported: the source filter sees A-D3, the
   date filter sees A-D1. Independent confirmation would then be issued entirely after the statement. If the rule
   "a document issued after the statement does not by itself give supported" should cover this too, the source
   filter must count only documents issued no later than the statement. The current case has no such situation.
2. **`geography` of a document.** In v0.2, geography exists only on a market claim (`metric.region`). Documents
   have no such field, so in the tables above it is given as text. Is a schema field needed?
3. **Contracts (`supply_contract`).** A contract is usually signed before the end of the period, so under
   `dated_before_period_end` it is, as a rule, defective. If contracts are to take part in `value_match`, the rule
   for them needs to be clarified.
4. **Parsing JSON numbers.** The contract requires Decimal but does not say how numbers are read from JSON. Through
   float, the sum of A's shares exceeds 1, and the document becomes falsely defective. Proposal: record
   `json.load(..., parse_float=Decimal)`.

The reading of questions 1-3 was confirmed by an independent read-only review that reconciled the case with the
contract on 2026-12-01.

## 7. Not done yet

- No JSON following the schema has been prepared at this stage.
- The reference result for the acceptance tests and `REFERENCE.md` follow the approval of the contract.
