> **FICTIONAL CASE, design version 3 (2026-12-01).** This document is the design. The EV input tables are in
> `docs/case_design/CASE_PACK.md`. Contract: EV v0.2.1 (`docs/ev/EV_CONTRACT_v0.2.1.md`, a draft until approved):
> a share of 1.0 is forbidden; `geography` is required on claims, series and documents; `series_change` is
> quantity-weighted only; independent confirmation must be dated no later than the statement; a contract confirms
> terms only; numbers are Decimal only. The case was reconciled with v0.2.1 in `CASE_PACK.md`, section 0; the
> statuses did not change.
>
> **Sources of numbers.** [case]: fictional data of this document; every derived number was recomputed by
> `docs/case_design/recalc_case.py` (Decimal). [siat]: `data/tidy/siat_1329_20261125.csv`.
>
> **v3 against v2:** the statements moved to 2026-11-12, 2026-11-14 and 2026-11-18, otherwise documents of A and C
> would have been issued after the statement; A-D3 is dated 2026-11-10; A-C1 is computed by the v0.2 rule (shares of
> unit cost, `share_basis = unit_cost_at_period_start`); check date 2026-11-25.

# Demo case "Three companies": design

> The companies, documents, counterparties, the city and all numbers in sections 2-5 are fictional. The names
> were searched for matches with real companies in Uzbekistan (section 7). Only the market context (section 1) is
> real, and individual companies are not visible in it. Company names are given here in English translation.

## 0. Single table of numbers

The video, the walkthrough and the slides take their numbers only from here.

| Key | Value |
|---|---|
| Market | bread from first-grade flour, fictional city "N", selling price per 1 kg |
| Period of all claims | 2025-10 to 2026-10, October to October |
| A "Orange Umbrella": price | 5,800 → 6,380 UZS/kg, **+10.0%**, from 2026-10-01 |
| B "Copper Compass": price | 6,250 → 6,850 UZS/kg, **+9.6%**, from 2026-10-06 |
| C "Blue Lighthouse": price | 5,750 → 6,348 UZS/kg, **+10.4%**, from 2026-10-10 |
| Spread of increase dates | 2026-10-01 to 2026-10-10: 9 days between the first and the last date |
| Statement dates | A: 2026-11-12; B: 2026-11-14; C: 2026-11-18 |
| Check date (`check_date`) | 2026-11-25 |

Check [case]: 580 / 5,800 = 0.1000; 600 / 6,250 = 0.0960; 598 / 5,750 = 0.1040.

**How to present it (decided: about 10%, keep).** Nationally, bread rose by 1.91% over the year [siat]. Three
companies in one city raised prices by about 10% almost at the same time. This gap is an unusual signal, a reason
to look closer, not a conclusion. On screen and in speech always keep apart:
- the national series is **real and aggregated**;
- the companies and the city are **fictional**.

The acceptance-test case (2% growth) is independent test data. It must not coincide with the demo case.

## 1. Market context (real, context only)

Pair `bread_flour1`, siat 1329, snapshot 20261125, file `data/tidy/siat_1329_20261125.csv`. Average prices in
stores, UZS/kg. `geography`: **Republic of Uzbekistan**.

| Series | 2025-10 | 2026-10 | Change |
|---|---|---|---|
| Wheat bread from first-grade flour | 6,282.9 | 6,403.2 | 120.3 / 6,282.9 = **+1.91%** |
| First-grade wheat flour | 6,800.8 | 7,019.1 | 218.3 / 6,800.8 = **+3.21%** |
| Wheat | 3,388.3 | 3,855.7 | 467.4 / 3,388.3 = **+13.79%** |

In the case, `market_context.role = "context_only"`. Caption on screen: "Average prices in stores nationwide.
These data contain no companies and no cities."

## 2. Company A "Orange Umbrella": cost growth → expected `supported` (within narrow limits)

**Statement A-S1 (2026-11-12).** "From 1 October we raised the selling price of bread by 10%. This is entirely the
growth of unit cost: flour became 12.5% more expensive for us, gas and electricity 20%, other items grew a little
too. We did not change our markup in sums."

**Documents**

| id | type (`kind`) | issuer | date | content |
|---|---|---|---|---|
| A-D1 | `cost_breakdown` | self (the company itself) | 2026-11-05 | cost of 1 kg by item, Oct 2025 and Oct 2026 |
| A-D2 | `invoice_series` | counterparty: mill "Stone Ford" | 2026-11-06 | flour invoices: Oct 2025, 216 t at 4,800 UZS/kg (1,036,800,000 UZS); Oct 2026, 216 t at 5,400 UZS/kg (1,166,400,000 UZS); total 2,203,200,000 UZS |
| A-D3 | `cost_breakdown`, cost by item and unit price | independent: audit firm "Clear Square" | 2026-11-10 | cost items, markup and price of 1 kg for Oct 2025 and Oct 2026, confirmed against primary documents |

**A-D1, cost by item (UZS per 1 kg)**

| Item | Oct 2025 | Oct 2026 | Change |
|---|---|---|---|
| Flour (0.675 kg × 4,800 → 5,400) | 3,240 | 3,645 | +12.5% |
| Gas and electricity | 600 | 720 | +20.0% |
| Labour | 700 | 742 | +6.0% |
| Packaging and other | 260 | 273 | +5.0% |
| Rent and depreciation | 200 | 200 | 0 |
| **Unit cost** | **5,000** | **5,580** | **+11.6%** |

Integrity of A-D1: 3,240 + 600 + 700 + 260 + 200 = 5,000; 3,645 + 720 + 742 + 273 + 200 = 5,580. Both sums equal
the total.

**A-D3, cost within price (UZS per 1 kg), issuer independent**

| Line | Oct 2025 | Oct 2026 | share of unit cost Oct 2025 (`cost_share.*`) | change (`cost_change.*`) |
|---|---|---|---|---|
| Flour | 3,240 | 3,645 | 0.648 | 0.125 |
| Gas and electricity | 600 | 720 | 0.12 | 0.2 |
| Labour | 700 | 742 | 0.14 | 0.06 |
| Packaging and other | 260 | 273 | 0.052 | 0.05 |
| Rent and depreciation | 200 | 200 | 0.04 | 0 |
| **Unit cost** | **5,000** | **5,580** | 1.000 (sum of item shares) | 0.116 |
| Markup | 800 | 800 | - | 0 |
| **Price** | **5,800** | **6,380** | - | 0.1 |

- `share_basis = unit_cost_at_period_start`: shares of unit cost for Oct 2025 [case].
- Integrity: items + markup = price: 5,000 + 800 = 5,800 and 5,580 + 800 = 6,380.
- A share of 1.0 is never set: the five item shares sum to 1 by construction of the breakdown, and each share is
  taken from the document.
- Cross-check of documents: the items of A-D3 match A-D1 in both periods.

**Claims**

| id | type | metric | rule and computation | passed |
|---|---|---|---|---|
| A-C1 "the 10% price rise is explained by the growth of unit cost" | `cost_pass_through`, `scope = full` | `>=` 0.10, t 0.005 | `pass_through_bound` (v0.2): B = Σ share × change = 0.648×0.125 + 0.12×0.2 + 0.14×0.06 + 0.052×0.05 + 0.04×0 = 0.081 + 0.024 + 0.0084 + 0.0026 + 0 = **0.116**; 0.116 ≥ 0.095. By A-D1 (self) the same 0.116 → true; by A-D3 (independent) → true | true |
| A-C2 "flour became 12.5% more expensive" | `cost_level` | `=` 0.125, t 0.005 | `series_change` on A-D2 (counterparty), quantity-weighted average price: (1,166,400,000 / 216,000) / (1,036,800,000 / 216,000) − 1 = 5,400 / 4,800 − 1 = **0.125**; \|0.125 − 0.125\| = 0 ≤ 0.005 | true |

**Status of A: `supported` within narrow limits.** The source filter passes (A-D3 independent, A-D2
counterparty), the date filter passes (all documents before 2026-11-12). On screen, say:
- the number is confirmed, not the justification of the price and not the size of the markup;
- `true` from `pass_through_bound` means "the computation under proportional pass-through does not rule the claim
  out";
- manual cross-check with a markup fixed in sums (outside the rule): share of unit cost in price × its growth =
  5,000/5,800 × 0.116 = **0.1**, also ≥ 0.095;
- unit cost is confirmed by an independent breakdown (A-D3), flour by the mill's invoices (A-D2);
- "the rise is due to flour alone" would not pass: 0.648 × 0.125 = **0.081** < 0.095, that is **contradicted**.
- **Under §C.11.1** the rule multiplies this by `s_cost` = 5,000 / 5,800 from A-D3: B = 0.862069 × 0.116 = **0.1**,
  still ≥ 0.095. For "flour alone" it gives 0.0698. A-D1 has no price and gives `null`
  (`cost_share_in_price_missing`). Details: `CASE_PACK.md` §2.3.

**Traps for the implementation**
- Taking a share of 1.0 (a single `total` item) instead of the shares from the document: forbidden by a project
  decision.
- If A-D3 is removed, A-C1 gives `true` only by A-D1 (self) → `insufficient_data` (`issuer_self_only`). This is a
  good extra demonstration of "what is missing".
- If A-D3 were dated after the statement (for example, 2026-11-20), under the v0.2 pseudocode (§C.5) A-C1 would
  still be `supported`: the source filter sees A-D3 (independent), the date filter sees A-D1 (before the statement),
  and the filters are checked separately. Independent confirmation would then be issued entirely after the
  statement. This question was raised in `CASE_PACK.md`, section 6, and is resolved in v0.2.1 (§C.12.1).

## 3. Company B "Copper Compass": supply → expected `contradicted`

**Statement B-S1 (2026-11-14).** "From 6 October we raised the price by 9.6%. Our main supplier cut flour
deliveries by 30%, and we bought the shortfall at a higher price from another supplier. On average flour became
about 11% more expensive for us."

**Documents**

| id | type | issuer | date | content |
|---|---|---|---|---|
| B-D1 | `delivery_log` | self | 2026-11-07 | flour received from the main supplier, t/month; period 2025-08 to 2026-10 |
| B-D2 | `invoice_series` | counterparty: "White Valley" (main) and "Field Dividers" (reserve) | 2026-11-07 | Oct 2025: "White Valley" 400 t × 4,600 = 1,840,000,000 UZS; Oct 2026: "White Valley" 368 t × 5,060 = 1,862,080,000 and "Field Dividers" 32 t × 5,800 = 185,600,000; total 3,887,680,000 |
| B-D3 | `supply_contract` | counterparty: "White Valley" | 2025-01-12 | contracted volume 400 t/month; not used in the checks (not in the claims' `doc_kinds`; under v0.2.1 a contract is not defective but confirms only terms, not the fact of delivery, §C.12.2) |

**B-D1, t/month:** Aug 2025: 390, Sep: 395, **Oct 2025: 400**, Nov: 398, Dec: 405, Jan 2026: 402, Feb: 396,
Mar: 400, Apr: 404, May: 398, Jun: 390, Jul: 385, **Aug 2026: 260**, Sep: 340, **Oct 2026: 368**.

Integrity of B-D2: 1,840,000,000 + 1,862,080,000 + 185,600,000 = 3,887,680,000, equal to the total.

| id | type | metric | rule and computation | passed |
|---|---|---|---|---|
| B-C1 "deliveries fell by 30%" | `supply_volume` | `=` −0.30, t 0.05 | `series_change` on B-D1, Oct 2026 against Oct 2025: 368 / 400 − 1 = **−0.08**; \|−0.08 + 0.30\| = 0.22 > 0.05 | **false** |
| B-C2 "purchased flour about +11%" | `cost_level` | `=` 0.11, t 0.005 | `series_change` on B-D2, weighted by tonnes: (368 × 5,060 + 32 × 5,800) / 400 = 5,119.2; 5,119.2 / 4,600 − 1 = **0.11287**; \|0.11287 − 0.11\| = 0.00287 ≤ 0.005 | true |

**Status of B: `contradicted`** by B-C1. The contradiction is in the field `metric.value`: −0.30 stated, −0.08 by
document B-D1 for October. Claim B-C2 is `supported` at the same time.

On screen:
- "For the stated period the company's own log shows −8%, not −30%."
- In August 2026 the drop was 260 / 390 − 1 = −33.3%. Perhaps the wrong month was named. This is a question for
  the company, not a conclusion about its conduct. The system does not pick another month by itself.
- B-D1 was issued by the company itself; there is no independent confirmation of the volume.

**Trap.** The unweighted average (5,060 + 5,800) / 2 = 5,430 gives 5,430 / 4,600 − 1 = 0.1804, and B-C2 would get
a false contradicted.

## 4. Company C "Blue Lighthouse": demand and market → expected `insufficient_data`

**Statement C-S1 (2026-11-18).** "From 10 October we raised the price by 10.4%. Demand for our products grew by 15%
over the year, and we are working at full capacity. Bread in our city as a whole became about 10% more expensive."

**Documents**

| id | type | issuer | date | content |
|---|---|---|---|---|
| C-D1 | `sales_report` | self | 2026-11-12 | sales, t/month, **January to October 2026 only**: 610, 598, 615, 620, 618, 612, 625, 630, 640, 655 |
| C-D2 | `supply_contract` | counterparty: retail chain "North Court" | 2026-01-15 | supply contract for 2026, no volumes for the previous year; not used in the checks |

| id | type | `geography` | metric | rule and computation | passed |
|---|---|---|---|---|---|
| C-C1 "demand +15% over the year" | `demand_change` | company C, city "N" | `=` 0.15, t 0.02 | `series_change` on C-D1: the document period 2026-01 to 2026-10 does not cover 2025-10 to 2026-10 → `period_mismatch` | null |
| C-C2 "bread in the city became about 10% more expensive" | `market_price_change` | **city "N"** (`geography = {city, "N"}`) | `=` 0.10, t 0.01 | `market_context`: the series is the Republic of Uzbekistan ≠ city "N". F5 is not called, `geography_mismatch` | null |

**Status of C: `insufficient_data`** on both claims. There is no "contradicts" conclusion.

What the analyst may need (preparation, not a request):
- C's sales for October 2025;
- bread prices in city "N" for both Octobers.

**Traps**
- C-C1: growth from January to October 2026 is 655 / 610 − 1 = +7.38% [case]. This is a different period and
  must not be substituted.
- C-C2: calling F5 on the national series (+1.91% against 10%) would give a false "refuted". The `geography` rule
  excludes this.

## 5. Market observation (no status)

Prices rose by 10.0%, 9.6% and 10.4% between 2026-10-01 and 2026-10-10 (9 days between the first and the last
date). This is shown as an observation marked **"not evidence of coordination"**. Common causes of such a rise are
possible:
- a common input: flour from the same grain, wheat nationwide +13.79%;
- a common contract calendar;
- common demand.

The observation changes neither the statuses nor the counters.

## 6. Summary of expectations

| Company | Claims | Company status |
|---|---|---|
| A "Orange Umbrella" (costs) | A-C1 supported, A-C2 supported | **supported**, within narrow limits |
| B "Copper Compass" (supply) | B-C1 **contradicted**, B-C2 supported | **contradicted** |
| C "Blue Lighthouse" (demand and market) | C-C1 insufficient_data, C-C2 insufficient_data | **insufficient_data** |

- By claim: supported 3, partially_supported 0, contradicted 1, insufficient_data 2. None of the documents used in
  the checks is defective. B-D3 and C-D2 (contracts) are used by no claim: under v0.2.1 a contract confirms only
  terms (§C.12.2).
- Issuer:
  - independent: A-D3;
  - counterparty: A-D2, B-D2, B-D3, C-D2;
  - self: A-D1, B-D1, C-D1.

**Next steps.** The case JSON (`case.json`) and `REFERENCE.md` are prepared separately; the reference result is
computed independently of the EV code and committed before the run. The numbers above were recomputed by
`recalc_case.py` (Decimal) on 2026-12-01, v3. The words "violation", "collusion" and "cartel" are not used in the
case texts.

## 7. Name check

The names were checked by search (orginfo.uz and a general web search); the result is in
`docs/case_design/NAMES_CHECK.md`.
