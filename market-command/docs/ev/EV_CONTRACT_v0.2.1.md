# Evidence Verification (EV): contract v0.2.1

**DRAFT v0.2.1 at the time of writing: pending approval; no code was to be written against it.** Contract v0.2.2
(`docs/ev/EV_CONTRACT_v0.2.2.md`, where present) adds four changes on top of this text.

> Translated from the Russian original; the original text is in the git history of this file. Section numbers, rule
> names, field names, reason codes and examples are unchanged. Labels of the sources: `K:NN` are line numbers of
> contract v0.1; `R4.N` are fixes from section 4 of the implementation review; `P1`-`P11` are fixes from the observer
> review; `FORK-*` are forks from the acceptance scenarios; `RD-N` are numbered project decisions.

## Changes v0.2 → v0.2.1 (night of 2026-12-01/02, project decisions on the findings of the case review; nothing else changed)

| # | decision | where in the text |
|---|---|---|
| a | A default share of 1.0 is forbidden; for `cost_pass_through` the share = unit cost ÷ unit price from a document; no document → `insufficient_data` (already written into v0.2, RD-4) | §C.11.1 (unchanged) |
| b | `geography` is required on a claim, on a series **and on a document**; comparison only when the geography matches, otherwise `insufficient_data` with a reason | §C.11.2 (items 1 and 5 added) |
| c | The date loophole: independent confirmation (`issuer.type ≠ self`) must be dated no later than the statement; if all independent documents were issued after the statement, the status is at most `partially_supported`, with the note "confirmation issued after the statement" | §C.12.1 (new; takes precedence over the "date filter" of §C.5 and the row of §C.10) |
| d | Contracts: a validity period later than the signing date is not a defect; a contract confirms only the terms (contract price and volume), not the fact of delivery; the fact of delivery comes from a delivery note or an acceptance certificate | §C.12.2 (new; takes precedence over §C.3.2 for `supply_contract` and over `dated_before_period_end` of §C.4.1) |
| e | Numbers from JSON are `Decimal` only (`json.loads(..., parse_float=Decimal)`), `float` is forbidden in the module, the sum of shares is compared exactly; acceptance: case A with a sum of shares of exactly 1 | §C.12.3 (new; takes precedence over §C.6 on `float` in the output), §C.10 (acceptance item) |

Compiled on 2026-12-01. Basis:
- contract v0.1 `docs/EV_CONTRACT.md`. References `K:NN` are line numbers of that file;
- the implementation review `docs/EV_CONTRACT_REVIEW.md`. `R4.N` is fix N from its section 4;
- the observer review `docs/defense_draft/01_EV_ARCHITECTURE_REVIEW.md`. `P1`-`P11` are its fixes;
- the acceptance scenarios `docs/ev_prep/SCENARIOS.md`. `FORK-*` are its forks;
- the draft schemas and rules `docs/ev_prep/schema/`: field and code names are taken from there unless stated
  otherwise;
- project decisions `RD-1` (market_context), `RD-2` (series_change), `RD-3` (issuer);
- project decisions of the evening of 2026-12-01 on the findings of the case review: `RD-4` (share of cost in price,
  a default share of 1.0 is forbidden), `RD-5` (`geography`). Added as section §C.11, which takes precedence over
  §C.3, §C.4.3 and §C.4.5 in case of disagreement.

The label **"DECISION REQUIRED"** marks places where neither v0.1 nor the project decisions give a threshold or a
choice. In such places the conservative option was chosen: the outcome `insufficient_data`, not `supported`.

Structure: part A is a summary table of the 12 forks; part B is each fork as "before → after → why"; part C is the
full text of contract v0.2 (self-contained; v0.1 is not needed for the code); part D is the open questions; part E is
what changes for the observer's tests and the acceptance scenarios.

---

## Part A. Summary table of the forks

Forks 1-12 are the fixes of section 4 of the implementation review, in the same order. Column "P" is the overlap with
the observer's fixes, "FORK" with the acceptance forks, "RD" with project decisions.

| # | Topic | Before | After (in short) | P | FORK | RD |
|---|---|---|---|---|---|---|
| 1 | Function name for the case file and the journal | K:28, K:116 | `evidence.check_claim` in the case file and the journal; `check_case` is only the summary | - | - | - |
| 2 | `doc_integrity` | K:51, K:73, K:108 | an exact list of defects; both sum fields `null` → the sum is not checked; tolerance 0.5% relative, bound inclusive; the document date is later than the last month of the period and no later than the check date; another company and another period are a check without a verdict | P2, P4, P5 (duplicates), P9 | FORK-NULLNULL, FORK-TOL, FORK-DOCDATE | - |
| 3 | `market_context` | K:43, K:77, K:106, K:115 | only `market_price_change` with the national average; table of F5 statuses → EV; a city and a purchase price → `insufficient_data` "the aggregated series does not disclose this indicator" | P6 | FORK-MARKET, FORK-S5 | RD-1 |
| 4 | `pass_through_bound` | K:75, K:79, K:90 | "much" removed, strict comparison with a tolerance; Σ over items; required `share_basis` and `scope`; the meaning of `true` is "the computation does not rule it out" | P1 | FORK-PT | RD-3 |
| 5 | `series_change` | K:49, K:76 | the series format in a document; price is the quantity-weighted average of the last month ÷ the base month − 1; volume is the monthly sum; no quantities → `insufficient_data`; an unweighted average is forbidden | P5 | FORK-SERIES | RD-2 |
| 6 | `passed`, the documents block, the order of statuses | K:86-91, K:99-108 | `passed ∈ {true,false,null}` with `null_reason`; a `documents` block; `partially_supported` strictly as in v0.1 ("without a document" = there is no document); `supported` for costs, supply and demand only with a document with `issuer.type ≠ self`; a document issued after the statement does not give `supported` on its own; the field `inconsistent_documents` | P3, P4, P7 | FORK-PARTIAL | RD-3 |
| 7 | Provenance and hashes | K:95 | `mc_mvp.provenance.provenance(...)` plus versions; `case_sha256` of canonical JSON; documents only inside `case.json` | - | FORK-DOCS | - |
| 8 | Forbidden words | K:94, K:109, K:129 | the caveat rewritten without forbidden stems; a test without exceptions; the company's text is not copied into the output; RU and UZ lists | P11 (caveats) | FORK-SCOPE, FORK-QUOTE | - |
| 9 | Journal | K:117 | `fn = "evidence.check_claim"`, request `{case_path (relative), claim_id}` | - | - | - |
| 10 | Who makes the changes outside EV | K:114-118 | changes to `case_file.py`, `journal.py`, `workbench.py`, `mc_demo/workbench.py` are a separate task, assigned by the lead; the EV module does not touch them | - | - | - |
| 11 | Text parsing | K:22 | only `market_price_change` is parsed from text, through `claims_text.parse`; other claims come from the structured case | - | - | - |
| 12 | Statement date and document dates | K:45, K:77 | the statement date is not passed to F5, and `scope_note` says so; a document issued after the statement is marked and does not give `supported` on its own | P2 | FORK-DOCDATE | - |

Completeness check: the table has forks 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, all 12.

Outside the 12 forks but in v0.2 (section B.13): the required `check_date` of the case and `issuer` of a document
(RD-3, P3); the document kind `price_notice` and the observation about company prices (P8, FORK-SIMUL); caveats P11
and on nominal prices; P10 (VAT) postponed.

Coverage of the observer's fixes: P1 → 4; P2 → 2, 12; P3 → 6, B.13; P4 → 2, 6; P5 → 5, 2; P6 → 3; P7 → 6;
P8 → B.13. P9 (tolerance) is open question D.2; P10 is D.6; P11 is 8, B.13.

---

## Part B. Forks: before → after → why

### B.1. Function name (R4.1)

**Before.** K:28: the module provides `load_case`, `check_claim`, `check_case`. K:116: the case file registers
`"evidence.check"`; there is no such function.

**After.**
> `mc_mvp/case_file.FUNCTIONS` and the journal register `"evidence.check_claim"`. Its result is the output for one
> claim (§C.6). `evidence.check_case` returns the case summary (§C.7) and is not registered in the case file or the
> journal.

**Why.** The case file and the journal accept only a `module.function` name from the registry (`journal.py:76-82`);
the name must match a real function.

### B.2. `doc_integrity` (R4.2)

**Before.** K:73: "sum of rows = declared total (tolerance 0.5%), dates within the period, units match"; required
fields `integrity.lines`, `integrity.declared_total`, `period`. In example K:51 both fields are `null`, yet example
K:85 still gives `contradicted`, although K:108 forbids `contradicted` by a document that did not pass
`doc_integrity`. The example date is `2026-10-01` (K:47) with a period up to and including `2026-10`.

**After** (exact text of the rule: §C.4.1):
> A document is intact if it has none of the defects in the list: `bad_period`, `dated_before_period_end`,
> `dated_after_check`, `incomplete`, `sum_mismatch`, `unit_mismatch`, `date_out_of_period`, `duplicate_row`,
> `null_value`, `share_out_of_range`, `share_sum_exceeds_one`, `change_below_minus_one`, `negative_quantity`,
> `nonpositive_price`. An empty list of sum blocks (`integrity: []`) means the sum is not checked (`not_applicable`),
> and the document does not become defective. Sum tolerance: `|S − T| ≤ 0.005 × |T|`, relative, bound inclusive.
> Document date: the month of `date` is strictly later than `period.to`, and `date` is no later than
> `case.check_date`.
> A document of another company, a document without the required field and a document for another period are not
> a defect of the document but a check without a verdict (`passed: null`) with the reasons `wrong_company`,
> `missing_field`, `period_mismatch`.

**Why.** The v0.1 example contradicted its own rule. Deciding FORK-NULLNULL by reading A (both `null` means the sum
is not checked) keeps breakdowns in shares, which by nature have no total; the acceptance author advised fixing the
example, not the rule, and the example in §C.3 was fixed by its date (P2, tests T07, T08, T25). The 0.5% tolerance is
taken from v0.1 unchanged; its size is open question P9 (D.2). "Dates within the period" (FORK-DOCDATE) reads as:
rows and points of a series are within the period, the document itself is after the end of the period. A document
dated within the last month cannot contain the total of that month. "No later than the check date" is a requirement
of the task for v0.2. Another company and another period are a property of the "claim - document" link, not of the
document itself (P4, tests T13, T19).

### B.3. `market_context` (R4.3, RD-1)

**Before.** K:77: a call of F5 `claims_live.check`, "its verdict is carried over unchanged". K:43:
`role: "context_only"`. K:103 requires a document that passed `doc_integrity`, but the market has no document:
`market_price_change` could never get `supported`. K:106: "the aggregated market does not disclose the company's
indicator", with no rule for when that is the case.

**After** (§C.4.5):
> The `market_context` rule checks only a claim of type `market_price_change` about the national average price
> (`metric.region = "national"`). For this rule, instead of "the document passed `doc_integrity`", the requirement
> is "F5 returned `status = checked`". Mapping of the F5 verdict: `supported_within_limits` → `passed: true` (status
> `supported`); `refuted` → `passed: false` (status `contradicted`); `non_identifiable` and `depends_on_reading` →
> `passed: null` (status `insufficient_data`). F5 answers `refused` and `error` → `passed: null`
> (`insufficient_data`). A claim about the price in a city or region, about the company's purchase price or about any
> other indicator of the company on this series → `passed: null`, `null_reason = aggregate_series_not_disclosing`,
> reason "the aggregated series does not disclose this indicator". If `market_context` is not in the claim's
> `required_evidence`, the market is shown alongside as context and does not affect the status.

**Why.** This is project decision RD-1, word for word in meaning. Mapping `refused`/`error` to `insufficient_data`
is a conservative extension of RD-1: there is no definite verdict. FORK-MARKET is decided by reading B (F5 `checked`
replaces `doc_integrity`), FORK-S5 by reading A: a case with `market_context` on a company indicator is not rejected
but gives `insufficient_data` with a named reason (as RD-1 requires). Region (P6, T06): the siat 1329 series is
average prices in stores for the republic; a city is not visible in it.

### B.4. `pass_through_bound` (R4.4, P1)

**Before.** K:75: "the upper bound of an item's contribution: `share × change`". K:79: "if `share × change` is much
smaller than the price rise, the claim contradicts the documents". K:90: strict comparison with
`value − tolerance`. By K:103 one such check with `true` gave `supported`.

**After** (§C.4.3):
> The rule computes `B = Σ_i share_i × change_i` over all items in `inputs` and compares `B ≥ value − tolerance`.
> The word "much" is not used: there is no threshold other than the claim's tolerance. The rule applies only if the
> document has `share_basis = "unit_cost_at_period_start"` (shares of unit cost at the start of the period);
> otherwise `passed: null`, `share_basis_not_unit_cost`. The claim must have `scope ∈ {full, partial}`; with
> `partial` the rule does not check (`passed: null`, `scope_partial_not_checked`). `passed: true` means "the
> computation under proportional pass-through does not rule the claim out", not "the price rise is explained".
> `missing` always contains an entry about the structure of the other costs. The rule's label in the interface:
> "contribution of items under proportional pass-through" (the identifier `pass_through_bound` is kept for schema
> compatibility).

**Why.** The observer showed (T09): with shares of price rather than of unit cost, `share × change` understates the
contribution and gives a false "contradicts" for a company that simply kept its percentage markup. Without
`share_basis` the rule may give neither `true` nor `false`. FORK-PT: `supported` from one such computation remains
possible, but by RD-3 only if the breakdown was not issued by the claimant itself (`issuer.type ≠ self`); the
company's own breakdown gives at most `insufficient_data` (or `contradicted`). The caveat on the meaning of `true` is
required in `scope_note`.

### B.5. `series_change` (R4.5, RD-2)

**Before.** K:76: "the change over a series of documents (invoices, delivery log, sales) for the period of the
claim", with no formula and no series format; K:49: only scalars in a document.

**After** (§C.4.4):
> The series is stored inside the document:
> `series = {qty_unit, price_unit, rows: [{month, qty, price?, supplier?, row_id?}]}`.
> The aggregation method `aggregation` is set in the `required_evidence` entry and depends on the document kind:
> `invoice_series` → `qty_weighted_price`; `delivery_log`, `sales_report` → `sum_qty`.
> `qty_weighted_price`: `P(m) = Σ(qty × price) / Σ qty` over all rows of month `m`; the change is
> `c = P(period.to) / P(period.from) − 1`. If any row of these two months has no `qty` → `passed: null`,
> `quantity_missing` (status `insufficient_data`). An unweighted average of prices is forbidden.
> `sum_qty`: `Q(m) = Σ qty`; `c = Q(period.to) / Q(period.from) − 1`.
> No rows in one of the two months → `passed: null`, `series_point_missing`. The months are set by the claim; the rule
> does not pick a month itself, and intermediate months do not enter the computation. `c` is compared with the claim
> as in `value_match`.

**Why.** RD-2, word for word in meaning. Observer test T24: company B bought 368 t at 5,060 and 32 t at
5,800 UZS/kg; the weighted price 5,119.2 gives +11.29%, the unweighted 5,430 gives +18.04% and would falsely
"confirm" a claimed 18%. FORK-SERIES is decided by reading A (the series inside the document). Volumes are summed by
month, and the claim itself names the months (P5): the result for "October to October" and "August to August" can
differ (T03 and T20), and the rule may not pick the month.

### B.6. `passed`, the documents block, the order of statuses (R4.6, RD-3)

**Before.** K:86-91: a check has only `passed: true|false`. K:99-107: a status table with no order for mixed
outcomes; `partially_supported` is "entries ≥ 2; ≥ 1 check `passed: true` on an intact document; no `false`; the
rest without a document" (K:104). There is no `defective` mark in the output (K:108 mentions it, K:84-96 give no
field). Who issued a document is not recorded.

**After** (§C.5):
> `passed ∈ {true, false, null}`; `null` always comes with `null_reason`. The output has a `documents` block. The
> status is computed in steps: (1) there is a `false` → `contradicted`; (2) every `required_evidence` entry has all
> checks `true` → candidate `supported`; (3) entries ≥ 2, ≥ 1 entry has all checks `true`, the others have a single
> check with `null_reason = no_document` → candidate `partially_supported`; (4) otherwise `insufficient_data`.
> Candidate (2) or (3) must pass two filters, otherwise it becomes `insufficient_data`: the source filter: for the
> types `cost_pass_through`, `cost_level`, `supply_volume` (and `demand_change`, see D.1) the documents with `true`
> include at least one with `issuer.type ≠ self`, otherwise the reason is "a counterparty or independent document is
> needed"; the date filter: every entry with `true` has at least one document with `true` issued no later than the
> statement date. `contradicted` is not subject to the filters: a discrepancy in the company's own documents is a
> valid `contradicted`. If within one entry some documents gave `true` and others `false`, the status is
> `contradicted` and `inconsistent_documents` is filled.

**Why.** The order "`false` wins" and "`supported` only without a single `null`" is taken from v0.1 (K:103, K:105)
and the implementation review. FORK-PARTIAL is decided by reading A, literally by K:104: "without a document" only
when the company has no document of the required kind; a defective document, a document without the field, another
period, an undetermined series or F5 give `insufficient_data`. This is the strict rule of v0.1, as the task
requires. The source filter is RD-3 (P3); extending it to `partially_supported` and `demand_change` is conservative
and moved to D.1. The date filter is a requirement of the task for v0.2 (fork 12). The field `inconsistent_documents`
(P7) shows that the discrepancy is between documents; it does not change the status.

### B.7. Provenance and hashes (R4.7)

**Before.** K:95: `provenance: {ev_version, rules_version, case_sha256, inputs_sha256}`; it is not said what the
hash is computed from. K:30: documents in `documents/*.json`, K:46: inside `case.json`.

**After** (§C.6.3):
> `provenance` = the result of `mc_mvp.provenance.provenance(inputs, params)` (`mvp_version`, `core_tag`,
> `inputs: {"case": {path, sha256}}`, `params`) plus `ev_version = "ev-0.2"`, `rules_version = "ev-rules/0.2"`,
> `case_sha256` and `docs_sha256: {doc_id: sha256}`. The hashes of the case and of a document are `sha256_obj` of
> canonical JSON (sorted keys, UTF-8, separators without spaces). In v0.2 documents are only inside `case.json`.
> Computations are in `Decimal`; output numbers are `float`, rounded to 10 decimal places (`ROUND_HALF_EVEN`).

**Why.** A hash of the file bytes changes with CRLF/LF (observer test N05); the F7 case file and the journal read
provenance from `provenance.inputs` (`case_file.py:173-180`) and reject `Decimal` (`case_file.py:86-88`,
`journal.py:150-153`). FORK-DOCS: documents inside the case, as in the v0.1 example, the acceptance scenarios and
the observer's case.

### B.8. Forbidden words (R4.8)

**Before.** K:94: `scope_note_ru` contains a caveat with a stem from the forbidden list (the Russian stem for
"violation"). K:109: the test requires that such words are absent from the output. K:129: with `insufficient_data`
there is no "contradicts" and no "not confirmed, therefore false".

**After** (§C.8):
> No string of the EV output (the per-claim result and the summary, recursively, RU and UZ) matches the regular
> expressions of the §C.8 list. There are no exceptions: the fixed EV caveats are themselves written without the
> forbidden stems. The text of the company's statements and claims (`statement.text_ru`, `claim.text_ru`) is not
> copied into the EV output.

**Why.** FORK-SCOPE by reading A (advice of the acceptance author): a test without exceptions is easier to check and
cannot be bypassed by declaring any phrase a "caveat". FORK-QUOTE: no; a company may itself write a forbidden word,
and the test would fail on someone else's text. The caveat "not a legal qualification" is already used in F5
(`claims_live.py`, `DISCLAIMER`). The caveats of P11 ("the number is checked, not a causal link") are added to the
same list.

### B.9. Journal (R4.9)

**Before.** K:117: "the call of `evidence.check` is written with a function code, for example `EV`".

**After.**
> Journal: `fn = "evidence.check_claim"`, request `{"case_path": <path relative to the repository root>,
> "claim_id": …}`. An absolute path is not allowed.

**Why.** The journal does not know codes like `EV`; `fn` is a name from the registry, absolute paths are forbidden
(`journal.py:30, 106`).

### B.10. Who makes the changes outside EV (R4.10)

**Before.** K:114-118: changes to F4, F5, F7, the journal and the interface names, with no one assigned.

**After.**
> The EV module (`mc_mvp/evidence.py`, schemas, EV tests) does not change `case_file.py`, `journal.py`,
> `workbench.py`, `mc_demo/workbench.py`. The changes needed there (§C.9) are a separate task, assigned by the lead.
> Until they are made, EV works and is tested without the F7 case file.

**Why.** These files are outside the paths allowed to the EV implementer; changing the version of the case-file
schema changes the hashes of the case-file examples (`bundle_sha256`), which must be done in one agreed commit.

### B.11. Text parsing (R4.11)

**Before.** K:22: claims from the structured case and, "if desired, from text by deterministic parsing following
`mc_mvp/claims_text.py`".

**After.**
> Only `market_price_change` is parsed from text, by the existing `claims_text.parse`. Other claim types are taken
> only from the structured case. Every extracted field is confirmed by the analyst.

**Why.** `claims_text` parses only a change in the price of a catalogue product (`claims_text.py:30`); there is no
parser for cost shares, supply or demand, and writing one in 48 hours is a new risk.

### B.12. Statement date and document dates (R4.12)

**Before.** K:45: the statement has a `date`, but it is not used anywhere. K:77: F5 is called without the statement
date.

**After** (§C.4.5, §C.5):
> The statement date is not passed to F5 (F5 takes the moment of the claim to be the moment of the snapshot).
> `scope_note` for `market_context` says: "compared with the snapshot data; the company's statement date is not
> taken into account". A document with `date > statement.date` is marked `issued_after_statement: true` and gets a
> note in the result; by the date filter (§C.5) such a document alone does not give `supported` or
> `partially_supported`. `contradicted` based on it is possible.

**Why.** A requirement of the task: a document issued after the statement cannot confirm the statement on its own,
otherwise a confirmation could be produced after the fact. A discrepancy found in such a document is still
information for the analyst, so `contradicted` is not forbidden.

### B.13. Outside the 12 forks but in v0.2

1. **`check_date` of the case** (required field): the date of the check, set by the analyst. The machine clock is
   not used, so a repeated run gives the same output (N06).
2. **`issuer` of a document** (RD-3, required field): `{type: self | counterparty | independent | official, name}`.
3. **`price_notice`** (P8): the company's price notice (`price_before`, `price_after`, `price_unit`,
   `effective_date`). It does not take part in the v0.2 rules; it is needed for the observation about company prices
   (§C.7.2).
4. **Observation K:110** (FORK-SIMUL): there are no thresholds for "almost simultaneous and equal" either in v0.1 or
   in the project decisions. In v0.2 closeness is not assessed: if ≥ 2 companies have a `price_notice`, a table of
   dates and sizes of price changes is shown, marked "not evidence of coordination". DECISION REQUIRED (D.3).
5. **Caveats** (P11 and nominal prices): §C.8.2.
6. **P10 (VAT)** is postponed: the field `vat_included` is not introduced and there is no VAT caveat in the output;
   the question is D.6.

---

## Part C. EV contract v0.2 (full text)

### C.1. What EV does

EV takes companies' explanations ("costs went up", "supply disruptions", "demand changed", "market prices went up")
in the form of numerical claims and checks each one against the attached documents and market data by deterministic
rules. The result for a claim: a status, checks with sources, discrepancies, missing information, caveats.

What EV does not do:
- it gives no legal qualification of the company's actions and does not assess whether the price is justified;
- it draws no conclusion from the absence of a document;
- it does not treat a parallel price rise as evidence of coordination;
- it does not request documents from businesses: the list "what may be needed" is preparation for the analyst;
- it does not check a causal link: the number is checked.

No LLM is used. Only `market_price_change` is parsed from text, through `claims_text.parse`; the other claims are
given in the case in structured form. Every extracted field is confirmed by the analyst.

The frozen core (`protocol/freeze/*.json`, `mc_contracts/`) does not change.

### C.2. Files

| What | Where |
|---|---|
| Module | `mc_mvp/evidence.py`: `load_case(path)`, `check_claim(case, claim_id)`, `check_case(case)` |
| Case schema | `mc_mvp/schemas/evidence_case.schema.json` (JSON Schema 2020-12, `jsonschema`), version `mc_mvp.evidence_case/0.2` |
| Result schema | `mc_mvp/schemas/evidence_result.schema.json` |
| Demo case | `data/synthetic/ev_case_three_companies_v1/case.json` (documents inside) |
| Tests of the EV implementer | `mc_mvp/tests/test_evidence_*.py` |
| Independent acceptance scenarios | `trials/ev/` (expectations are committed before the run) |

### C.3. Input: the case

Values of the `*_ru` fields are Russian text; in this translation they are replaced by descriptions in angle brackets.

```json
{
  "schema": "mc_mvp.evidence_case/0.2",
  "case_id": "ev_demo_three_companies_v1",
  "synthetic": true,
  "synthetic_note_ru": "<Companies, documents and numbers are fictional. The real series is market context only: individual companies are not visible in aggregated statistics.>",
  "check_date": "2026-11-25",
  "market_context": {"pair_id": "bread_flour1", "window": {"start": "2025-10", "end": "2026-10"},
                     "source": "<siat 1329 (aggregated series, national average prices in stores)>", "role": "context_only"},
  "companies": [{"company_id": "A", "name_ru": "<Fictional bakery A>", "synthetic": true, "explanation_type": "cost_increase"}],
  "statements": [{"statement_id": "A-S1", "company_id": "A", "date": "2026-11-10", "text_ru": "<the company's words>"}],
  "documents": [{
    "doc_id": "A-D1", "company_id": "A", "kind": "cost_breakdown", "date": "2026-11-05", "synthetic": true,
    "issuer": {"type": "self", "name": "<Fictional bakery A>"},
    "period": {"from": "2025-10", "to": "2026-10"},
    "share_basis": "unit_cost_at_period_start",
    "fields": {"cost_share.flour": {"value": 0.42, "unit": "share"},
               "cost_change.flour": {"value": 0.12, "unit": "ratio"}},
    "integrity": []
  }],
  "claims": [{
    "claim_id": "A-C1", "company_id": "A", "statement_id": "A-S1", "type": "cost_pass_through", "scope": "full",
    "text_ru": "<The 9% price rise is fully explained by the rise in the cost of flour>",
    "metric": {"name": "price_change_explained_by_cost", "unit": "ratio", "period": {"from": "2025-10", "to": "2026-10"},
               "operator": ">=", "value": 0.09, "tolerance": 0.005},
    "required_evidence": [
      {"rule": "pass_through_bound", "inputs": ["cost_share.flour", "cost_change.flour"], "doc_kinds": ["cost_breakdown"]}
    ]
  }]
}
```

Changes against the v0.1 example: document date 2026-11-05 (after the end of the period), statement date
2026-11-10; `check_date`, `issuer`, `share_basis`, `scope`, `integrity: []` added.

#### C.3.1. Fields

- `check_date` (`YYYY-MM-DD`, required): the date of the check. All statement dates are no later than it (otherwise
  the case is rejected).
- `companies[].explanation_type`: an informational field; it does not affect the status.
- `documents[]`: required fields `doc_id`, `company_id`, `kind`, `date`, `synthetic`, `issuer`, `integrity`;
  `period` is required for all kinds except `price_notice`.
  - `issuer = {"type": "self" | "counterparty" | "independent" | "official", "name": string}`. `self` is the company
    itself; `counterparty` is a supplier or a buyer; `independent` is a third party (an auditor, a laboratory);
    `official` is a state body.
  - `fields`: scalars `{value, unit}`: `cost_share.<item>` in `share`; `cost_change.<item>`,
    `supply_change.<what>`, `sales_change.<what>` in `ratio`.
  - `share_basis` of a `cost_breakdown`: `unit_cost_at_period_start` | `unit_cost_at_period_end` |
    `price_at_period_start` | `other`. Absence = not `unit_cost_at_period_start`.
  - `series` of `invoice_series`, `delivery_log`, `sales_report`: `{"qty_unit": string, "price_unit": string | null,
    "rows": [{"month": "YYYY-MM", "qty": number | null, "price": number | null, "supplier": string?,
    "row_id": string?}]}`. For `delivery_log` and `sales_report`, `price_unit = null` and there is no `price`.
  - `integrity`: a list of sum blocks `[{"block_id", "declared_total": {value, unit} | null, "lines": [{label_ru,
    value, unit, date?}] | null}]`. An empty list means the sum is not checked. A breakdown for the start and the end
    of the period has two blocks.
  - `price_notice`: `price_before`, `price_after`, `price_unit`, `effective_date`.
- `claims[]`: `claim_id`, `company_id`, `statement_id`, `type`, `text_ru`, `metric`, `required_evidence`;
  `scope ∈ {full, partial}` is required for `cost_pass_through`.
  - `metric = {name, unit: "ratio", period: {from, to}, operator: ">=" | "<=" | "=", value, tolerance}`; for
    `market_price_change` also `product` (a name from the F5 catalogue) and `region` (`"national"` or another value).
  - `required_evidence[] = {rule, inputs?, doc_kinds, doc_id?, aggregation?}`. `doc_id` is an optional link to a
    specific document.

#### C.3.2. Claim types, rules, document kinds

| Type | Allowed `required_evidence` entries | Source filter (§C.5) |
|---|---|---|
| `cost_pass_through` | exactly one: `pass_through_bound` on `cost_breakdown` | yes |
| `cost_level` | `value_match` on `cost_breakdown` (field `cost_change.*`); `series_change` (`qty_weighted_price`) on `invoice_series` | yes |
| `supply_volume` | `value_match` on `supply_contract`/`delivery_log` (field `supply_change.*`); `series_change` (`sum_qty`) on `delivery_log` | yes |
| `demand_change` | `value_match` on `sales_report` (field `sales_change.*`); `series_change` (`sum_qty`) on `sales_report` | yes (D.1) |
| `market_price_change` | exactly one: `market_context` | no (there are no documents) |

A `market_context` rule on a type other than `market_price_change` does not make the case rejected: the check gives
`passed: null`, `aggregate_series_not_disclosing` (§C.4.5).

Document kinds: `cost_breakdown`, `invoice_series`, `supply_contract`, `delivery_log`, `sales_report`, `price_notice`.

Numbers are stored as fractions (`ratio`, `share`) or with an explicit unit. Percentages appear only in text and in
the interface.

#### C.3.3. Loading (`load_case`): when the whole case is rejected

The case is rejected with a code if: it does not pass the schema (including a missing `issuer`, `check_date`, or
`scope` of a `cost_pass_through`); L1: identifiers are not unique; L2: a `company_id` is not in `companies`; L3: a
`statement_id` does not exist or belongs to another company; L4: `period.from > period.to` of a claim or a window;
for `market_price_change`, `from = to`; L5: in `pass_through_bound` the items `cost_share.X` and `cost_change.X` are
not paired; L6: `market_price_change`: `product` is neither the product nor the input of the pair
`market_context.pair_id`, or the period is outside the window; L7: `synthetic: false` on the case with synthetic
companies or documents; L8: a `required_evidence` entry is not allowed for the type (table C.3.2), except
`market_context`; L9: a `value_match` field of the wrong kind for the type; L10: `aggregation` does not match the
document kind; L11: `statement.date > check_date`; L12: the `doc_id` of an entry points to a document of a kind not in
`doc_kinds`.

Substantive errors in a document do not make the case rejected: `doc_integrity` catches them.

### C.4. Rules (`rules_version: ev-rules/0.2`)

General conventions: computations in `Decimal` (precision 28, `ROUND_HALF_EVEN`), comparisons are exact, bounds are
inclusive. The month of a date is `date[:7]`; months are compared as `YYYY-MM` strings.

#### C.4.0. Selecting documents for entry `r` of claim `c` (rules with documents)

1. If `r.doc_id` is set: there is no such document → one check `null`, `no_document`; the document's `company_id` ≠
   `c.company_id` → one check `null`, `wrong_company`. Otherwise `D = [this document]`.
   If `doc_id` is not set: `D` = the documents of company `c.company_id` with `kind ∈ r.doc_kinds`; empty → `null`,
   `no_document`. A document of another company without an explicit `doc_id` is not considered.
2. `E` = the documents from `D` that have all fields of `r.inputs` (for `series_change`, `series`). Empty → `null`,
   `missing_field`.
3. `P` = the documents from `E` compatible by period: for `value_match` and `pass_through_bound`,
   `doc.period = c.metric.period`; for `series_change`, the document's period covers the claim's period. Empty →
   `null`, `period_mismatch`.
4. For each document from `P` (in `doc_id` order), one check. A document with a defect → `null`,
   `document_defective`. Otherwise the rule is applied.

The `documents` block of the result lists all documents from `D` with the outcome of `doc_integrity`, a "used" flag
and the reason if not used.

#### C.4.1. `doc_integrity`

A property of the document as a whole. All conditions are checked, and all defects are collected.

| Code | Defect condition |
|---|---|
| `bad_period` | `period.from > period.to` |
| `dated_before_period_end` | month of `date` ≤ `period.to` (the document cannot contain the total of the last month) |
| `dated_after_check` | `date > case.check_date` |
| `incomplete` | in an `integrity` block exactly one of `declared_total`, `lines` is `null`, or `lines = []` |
| `sum_mismatch` | `S = Σ lines.value`, `T = declared_total.value`: with `T ≠ 0`, `\|S − T\| > 0.005 × \|T\|`; with `T = 0`, `S ≠ 0` |
| `unit_mismatch` | the unit of a line ≠ the unit of the total; `cost_share.*` not in `share`; `*_change` not in `ratio`; a series has no `qty_unit`, and an `invoice_series` has no `price_unit` |
| `date_out_of_period` | the date of a block line or the month of a series row is outside `[period.from; period.to]` |
| `duplicate_row` | a series has two rows with the same `(month, supplier, row_id)` (a missing field counts as `null`) |
| `null_value` | `value = null` of a field in `fields`; `qty = null` in a `sum_qty` series; `price = null` in an `invoice_series` |
| `share_out_of_range` | `cost_share.*` outside `[0; 1]` |
| `share_sum_exceeds_one` | `Σ cost_share.* > 1` (no tolerance; D.4) |
| `change_below_minus_one` | `*_change < −1` |
| `negative_quantity` | `qty < 0` |
| `nonpositive_price` | `price ≤ 0` |

A document with a defect never gives `true` or `false`: the rules are not applied to it.

#### C.4.2. `value_match`

Input: a document, the field `f = r.inputs[0]`, `x = fields[f].value`; the claim's `v`, `t`, `op`.

| `op` | `passed = true` if | `expected` |
|---|---|---|
| `>=` | `x ≥ v − t` | `{">=", v − t}` |
| `<=` | `x ≤ v + t` | `{"<=", v + t}` |
| `=` | `\|x − v\| ≤ t` | `{"in", [v − t, v + t]}` |

Otherwise `false`; the discrepancy is `{claim_field: "metric.value", stated: v, computed: x, docs: [doc_id]}`.

#### C.4.3. `pass_through_bound`: contribution of items under proportional pass-through

> **Changed by RD-4 (§C.11.1):** before the comparison, `B` is multiplied by the share of cost in price `s_cost` from
> a document; without such a document, `insufficient_data`.

1. `c.scope = partial` → `null`, `scope_partial_not_checked`.
2. `doc.share_basis ≠ unit_cost_at_period_start` → `null`, `share_basis_not_unit_cost`.
3. `B = Σ_i share_i × change_i` over all item pairs in `inputs`; `passed = (B ≥ v − t)`; the claim's operator is only
   `>=` (schema).
4. `computed = {B, "ratio", "0.42 × 0.12 + …"}`; with `false`, the discrepancy is `{claim_field: "metric.value",
   stated: v, computed: B, docs}`.
5. `missing` always contains: "structure of the other costs for the same period": "without it one cannot assess
   whether other items explain the rise".
6. `passed: true` means "the computation does not rule the claim out". The required caveat is in §C.8.2.

#### C.4.4. `series_change`

1. `m0 = c.metric.period.from`, `m1 = c.metric.period.to`. No rows for month `m0` or `m1` → `null`,
   `series_point_missing`.
2. `aggregation = qty_weighted_price` (`invoice_series`): any row of months `m0`, `m1` has no `qty` → `null`,
   `quantity_missing`. `P(m) = Σ(qty × price) / Σ qty`; `Σ qty = 0` in `m0` or `m1` → `null`, `division_by_zero`;
   `x = P(m1) / P(m0) − 1`. An unweighted average of prices is not computed in any form.
3. `aggregation = sum_qty` (`delivery_log`, `sales_report`): `Q(m) = Σ qty`; `Q(m0) = 0` → `null`,
   `division_by_zero`; `x = Q(m1) / Q(m0) − 1`.
4. `x` is compared with the claim using the table of §C.4.2. `computed.formula` shows the sums, for example
   `"((368×5060 + 32×5800)/400) / ((400×4600)/400) − 1"`.
5. The months are set by the claim. The rule does not pick a month and does not use intermediate rows; the whole
   series is shown to the analyst in `checks[].inputs`.

#### C.4.5. `market_context`

> **Changed by RD-5 (§C.11.2):** the condition of item 1, "`metric.region ≠ "national"`", is replaced by a comparison
> of the `geography` of the claim and of the series.

1. The claim is not of type `market_price_change`, or `metric.region ≠ "national"` → `null`,
   `aggregate_series_not_disclosing`; `reason_ru`: "the aggregated series does not disclose this indicator" (in
   Russian in the output). The series is shown alongside as context.
2. Otherwise `claims_live.check(form)` is called: `product = metric.product`; `period_a = period.to`;
   `period_b = period.from`; `unit = "percent"`; `magnitude = |v| × 100`; `tolerance = t × 100`; `region` is not
   passed (the snapshot has one region, the republic).

   | `op` | sign of `v` | `direction` | `qualifier` |
   |---|---|---|---|
   | `>=` | `v ≥ 0` | `up` | `at_least` |
   | `<=` | `v ≤ 0` | `down` | `at_least` |
   | `=` | `v > 0` / `v < 0` / `v = 0` | `up` / `down` / `same` | `about` |
   | `<=` with `v > 0`; `>=` with `v < 0` | - | - | not expressible in F5 → `null`, `f5_inexpressible` |

3. Mapping of the F5 answer (RD-1):

   | F5 answer | `passed` | `null_reason` | Claim status |
   |---|---|---|---|
   | `checked` + `supported_within_limits` | `true` | - | `supported` |
   | `checked` + `refuted` | `false` | - | `contradicted`; discrepancy with `source: "market_f5"` |
   | `checked` + `non_identifiable` | `null` | `f5_non_identifiable` | `insufficient_data` |
   | `checked` + `depends_on_reading` | `null` | `f5_depends_on_reading` | `insufficient_data` |
   | `refused` | `null` | `f5_refused` | `insufficient_data` |
   | `error` | `null` | `f5_error` | `insufficient_data` |

   The original F5 answer (status, verdict, `verdict.id`) is copied unchanged into `checks[].f5`.
4. The statement date is not passed to F5. The market is not recomputed: F5 computes it.
5. If `market_context` is not in the claim's `required_evidence`, the market does not affect the status
   (`context_only`).

### C.5. Statuses

Input: the checks of the claim; each has `requirement_index`, `passed`, `null_reason`, a document. `n` is the number
of `required_evidence` entries.

```
def status(claim, checks, docs, statement):
    if any(ch.passed is False for ch in checks):
        return "contradicted"                                    # step 1, not subject to the filters
    per_req = group checks by requirement_index
    ok    = [i for i in per_req if all(ch.passed is True for ch in per_req[i])]
    nodoc = [i for i in per_req if len(per_req[i]) == 1 and per_req[i][0].null_reason == "no_document"]
    if len(ok) == n:                                      cand = "supported"            # step 2
    elif n >= 2 and len(ok) >= 1 and len(ok) + len(nodoc) == n: cand = "partially_supported"  # step 3
    else:                                                 return "insufficient_data"    # step 4
    if claim.type in SOURCE_FILTERED:                    # cost_pass_through, cost_level, supply_volume, demand_change
        true_docs = [ch.doc for i in ok for ch in per_req[i]]
        if all(d.issuer.type == "self" for d in true_docs):
            return "insufficient_data"                   # status_reasons: issuer_self_only
    for i in ok:                                         # date filter; market_context has no documents: skipped
        ds = [ch.doc for ch in per_req[i] if ch.doc is not None]
        if ds and all(d.date > statement.date for d in ds):
            return "insufficient_data"                   # status_reasons: only_post_statement_documents
    return cand
```

| Status | When | What it does NOT mean |
|---|---|---|
| `supported` | all checks of all entries are `true` on intact documents (or F5 `checked`) and both filters pass | that the price is economically justified; that the rise is explained by exactly this (for `pass_through_bound`) |
| `partially_supported` | entries ≥ 2; ≥ 1 entry has all checks `true`; for the others there is no document of the required kind (`no_document`); no `false`; both filters pass | that the missing part will be confirmed |
| `contradicted` | ≥ 1 check `false` on an intact document (including a document of the company itself or one issued after the statement) or F5 `refuted` | that the company acted in bad faith |
| `insufficient_data` | everything else | that the explanation is false |

- A defective document, a document without the field, another period, another company, a missing series point,
  missing quantities, an undetermined F5 answer give `null` and never lead to `supported`, `partially_supported` or
  `contradicted`.
- If within one entry some documents gave `true` and others `false`: the status is `contradicted`, and
  `inconsistent_documents` gets `{requirement_index, docs_true, docs_false}`.
- Source filter (RD-3): if it fails, `status_reasons` gets `issuer_self_only`, and `missing` gets "a counterparty
  document or an independent document": "a counterparty or independent document is needed".
- Date filter: if it fails, `status_reasons` gets `only_post_statement_documents`, and `missing` gets "a document
  issued no later than the statement date": "a document issued after the statement does not confirm the statement on
  its own".
- If all documents with `true` or `false` are the company's own, `notes` gets: "Consistent with the company's own
  documents; there is no independent confirmation" (with `supported`) or "The check used only the company's own
  documents" (with `contradicted`).

### C.6. Output for a claim (`check_claim`)

Values of the `*_ru` and `*_uz` fields are Russian and Uzbek text; here they are replaced by English renderings in
angle brackets (the exact strings: §C.8).

```json
{
  "claim_id": "A-C1", "company_id": "A", "type": "cost_pass_through",
  "status": "contradicted", "status_label_ru": "<The number differs from the attached documents>",
  "status_label_uz": "<the same label in Uzbek: STATUS_LABELS>", "status_reasons": [],
  "checks": [{"requirement_index": 0, "rule": "pass_through_bound",
              "doc": {"doc_id": "A-D1", "date": "2026-11-05", "issuer": {"type": "self", "name": "<Fictional bakery A>"}},
              "inputs": [{"doc_id": "A-D1", "field": "cost_share.flour", "value": 0.42, "unit": "share", "date": "2026-11-05"},
                         {"doc_id": "A-D1", "field": "cost_change.flour", "value": 0.12, "unit": "ratio", "date": "2026-11-05"}],
              "computed": {"value": 0.0504, "unit": "ratio", "formula": "0.42 × 0.12"},
              "expected": {"operator": ">=", "value": 0.085, "from": "claim.metric.value − tolerance"},
              "passed": false, "null_reason": null,
              "reason_ru": "<contribution of flour under proportional pass-through 5.04%, claimed at least 9% (tolerance 0.5 p.p.)>"}],
  "documents": [{"doc_id": "A-D1", "integrity": "ok", "defects": [], "sum_check": "not_applicable", "used": true,
                 "not_used_reason": null, "issuer": {"type": "self", "name": "<Fictional bakery A>"},
                 "issued_after_statement": false}],
  "contradictions": [{"requirement_index": 0, "claim_field": "metric.value", "stated": 0.09, "computed": 0.0504,
                      "docs": ["A-D1"], "source": "document"}],
  "inconsistent_documents": [],
  "missing": [{"what_ru": "<structure of the other costs for the same period>",
               "why_ru": "<without it one cannot assess whether other items explain the rise>"}],
  "notes_ru": ["<The check used only the company's own documents.>"],
  "scope_note_ru": "<base caveat + pass_through_bound caveat (§C.8.2)>",
  "scope_note_uz": "…",
  "provenance": {"mvp_version": "…", "core_tag": "…", "inputs": {"case": {"path": "data/synthetic/ev_case_three_companies_v1/case.json", "sha256": "…"}},
                 "params": {"claim_id": "A-C1"}, "ev_version": "ev-0.2", "rules_version": "ev-rules/0.2",
                 "case_sha256": "…", "docs_sha256": {"A-D1": "…"}}
}
```

#### C.6.1. Fields of a check

`requirement_index`, `rule`, `doc` (or `null` for `market_context` and for `no_document`), `inputs`, `computed`
(or `null`), `expected`, `passed`, `null_reason` (required with `null`), `reason_ru`, `reason_uz`, `f5` (only for
`market_context`).

List of `null_reason`: `no_document`, `missing_field`, `period_mismatch`, `wrong_company`, `document_defective`,
`share_basis_not_unit_cost`, `scope_partial_not_checked`, `series_point_missing`, `quantity_missing`,
`division_by_zero`, `aggregate_series_not_disclosing`, `f5_inexpressible`, `f5_non_identifiable`,
`f5_depends_on_reading`, `f5_refused`, `f5_error`.

List of `status_reasons`: `issuer_self_only`, `only_post_statement_documents`.

Invariants: `contradicted ⇔ contradictions ≠ []`; `partially_supported` and `insufficient_data` ⇒ `missing ≠ []`.

#### C.6.2. `missing` texts by `null` reason

The texts are Russian in the output. The exact strings are in `mc_mvp/evidence.py`: RU `what_ru` and `why_ru` in
`_missing_text` (the `table` mapping by `null_reason`), UZ reasons in `NULL_REASON_UZ`. English renderings:

| `null_reason` | `what_ru` | `why_ru` |
|---|---|---|
| `no_document`, `missing_field` | a document of kind {doc_kinds} with indicator {inputs} for {period} | without it there is nothing to check this part of the claim against |
| `period_mismatch` | the same indicator for the period of the claim {period} | an indicator for another period is another number |
| `wrong_company` | a document of company {company_id} | a document of another company does not relate to this claim |
| `document_defective` | a corrected or complete document {doc_id} | the document did not pass the integrity check: {defects} |
| `share_basis_not_unit_cost` | item shares of unit cost at the start of the period | with another basis of shares the contribution computation is wrong |
| `scope_partial_not_checked` | - | a claim of a partial explanation is not checked by this rule |
| `series_point_missing` | rows of series {input} for {from} and {to} | the change is computed for the named months |
| `quantity_missing` | the quantity of each row for {from} and {to} | the price is computed as a quantity-weighted average |
| `division_by_zero` | a non-zero quantity for {from} | a change from zero is not defined |
| `aggregate_series_not_disclosing` | data on indicator {name} for {region} | the aggregated series does not disclose this indicator |
| `f5_*` | market data for {from} and {to} for product {product} | the check against the market gave no definite result |

The wording is preparation for the analyst: no "provide", "are obliged", "is required of the company".

#### C.6.3. Provenance

`provenance` = `mc_mvp.provenance.provenance({"case": <path relative to the root>}, {"claim_id": …})` plus
`ev_version = "ev-0.2"`, `rules_version = "ev-rules/0.2"`, `case_sha256 = sha256_obj(case)`,
`docs_sha256 = {doc_id: sha256_obj(document)}`. `sha256_obj` is canonical JSON (`sort_keys`,
`separators=(",", ":")`, UTF-8). Output numbers are `float`, rounded to 10 places (`ROUND_HALF_EVEN`) after the
computation in `Decimal`; the field `formula` holds the original numbers without rounding. A repeated run of the
same case with the same `check_date` gives the same output byte for byte.

### C.7. Case summary (`check_case`)

#### C.7.1. Contents

`{case_id, check_date, counts: {supported, partially_supported, contradicted, insufficient_data}, results: [the
check_claim output for each claim], defective_documents: [{doc_id, defects}], missing: [union without repeats],
observations: [...], scope_note_ru, scope_note_uz, provenance}`. It is not registered in the F7 case file or the
journal.

#### C.7.2. Observation about company prices (K:110)

If ≥ 2 companies have a `price_notice`, `observations` gets a table `{company_id, effective_date,
change = price_after / price_before − 1}` and the text (in Russian): "Observation: dates and sizes of the companies'
price changes according to their notices. This is not evidence of coordination." In v0.2 the closeness of dates and
sizes is not assessed and gets no status (D.3).

### C.8. Texts and forbidden words

The exact RU and UZ strings of this section are output data of the interface and live only in code and tests, not
in this document. This section describes them in English and names where each one is:

| What | Exact strings |
|---|---|
| Status labels (§C.8.1) | `mc_mvp/evidence.py`: `STATUS_LABELS` (code → (RU, UZ)); for `market_price_change`, `STATUS_LABELS_MARKET` |
| Note on unreviewed Uzbek | `mc_mvp/evidence.py`: `UZ_NOTE` |
| Fixed caveats (§C.8.2) | `mc_mvp/evidence.py`: `SCOPE_NOTES` (keys `base`, `pass_through_bound`, `market_context`, `number_not_causality`, `observation`) |
| Notes (only own documents, document after the statement, confirmation after the statement) | `mc_mvp/evidence.py`: `NOTES` (keys `self_documents_only_supported`, `self_documents_only_contradicted`, `issued_after_statement`, `independent_confirmation_after_statement`) |
| Forbidden stems (§C.8.3) | `mc_mvp/tests/test_evidence_demo.py`: `ALWAYS` and `WHEN_INSUFFICIENT`, used by `test_no_forbidden_words` |

The English text below gives the meaning; where it and the code differ, the code and its tests are authoritative for
the exact wording.

#### C.8.1. Status labels

| Status | Meaning of the label (exact RU and UZ: `STATUS_LABELS`) |
|---|---|
| `supported` | Supported by the attached documents |
| `partially_supported` | Partially supported; the rest was not checked |
| `contradicted` | The number differs from the attached documents |
| `insufficient_data` | Not enough data for the check |

For `market_price_change`, in the labels of `supported` and `contradicted` "the attached documents" is replaced by
"the market data of the snapshot" (`STATUS_LABELS_MARKET`). The Uzbek texts have not been reviewed by a native
speaker; the output carries `uz_note` (`UZ_NOTE`).

#### C.8.2. Fixed caveats (the single list: `SCOPE_NOTES` and `NOTES` in `mc_mvp/evidence.py`)

Each item gives the key in the code and the meaning of the RU and UZ text.

- `SCOPE_NOTES["base"]`: "A specific numerical claim was checked against the attached documents and, where
  indicated, against the market data of the snapshot. This is not an assessment of whether the price is justified
  and not a legal qualification. The numbers are nominal, not adjusted for inflation."
- `SCOPE_NOTES["pass_through_bound"]`: "The contribution computation assumes proportional pass-through: item shares
  of unit cost at the start of the period and an unchanged percentage markup. Agreement with the computation does
  not rule out other causes of the price rise."
- `SCOPE_NOTES["market_context"]`: "Checked against aggregated national average prices at the time of the snapshot;
  the company's statement date is not taken into account, individual companies are not visible in these data."
- `SCOPE_NOTES["number_not_causality"]` (for `supply_volume`, `demand_change`): "The number was checked, not a causal
  link between it and the price."
- Only the company's own documents: `NOTES["self_documents_only_supported"]`: "Consistent with the company's own
  documents; there is no independent confirmation."; `NOTES["self_documents_only_contradicted"]`: "The check used
  only the company's own documents."
- Document after the statement: `NOTES["issued_after_statement"]`: "Document {doc_id} was issued after the company's
  statement ({date})."
- `SCOPE_NOTES["observation"]`: "Observation: dates and sizes of the companies' price changes according to their
  notices. This is not evidence of coordination."

Every caveat has a UZ text next to the RU one in the same constant; the Uzbek texts carry `uz_note`.

#### C.8.3. Word test

All strings of the `check_claim` and `check_case` output are checked recursively, after normalisation (lower case;
`ʻ ʼ ‘ ’ \`` → `'`), matching from the start of a word. There are no exceptions. The company's text is not copied
into the output. The exact regular expressions are `ALWAYS` and `WHEN_INSUFFICIENT` in
`mc_mvp/tests/test_evidence_demo.py` (test `test_no_forbidden_words`).

- Always forbidden (`ALWAYS`): RU stems meaning violation, collusion, cartel, guilty, abuse, fraud, deception,
  unlawful, crime, deceitful, lie; UZ stems meaning violation of rules, violation of law, offence, collusion,
  cartel, guilty, fraudster, deception (two stems), lie, unlawful, crime.
- Additionally, with `insufficient_data` in the result of this claim (`WHEN_INSUFFICIENT`): RU stems meaning
  contradicts, differs, not confirmed, false, refuted; UZ stems meaning contradiction, does not match, not confirmed.

The test checks the output of the EV functions, not the export of the F7 case file: the case-file caveat
(`case_file.DISCLAIMER`) is outside EV.

### C.9. Link with F4, F5, F7 and the journal

The lead assigns who makes the changes in files outside EV (B.10). The EV module does not change these files.

- **F4 "Situation analysis".** If the case's `market_context.pair_id` and window match the pair and window of the
  analysis, the page shows a block "Company explanations: N claims, statuses" with a link to the EV page.
  `investigate.run` does not change.
- **F5 "Fact check".** The `market_context` rule calls `claims_live.check` (§C.4.5). The market computation is not
  duplicated.
- **F7 "Analytical case file".** `case_file.FUNCTIONS` registers `"evidence.check_claim"`. The key fields
  (`claim_id`, `status`, check rules, `computed.value`, `contradictions`, `missing`) are selected by a separate
  branch of `_key_numbers` (`_get` cannot walk through lists). Needed: EV statuses in `_CHIP`; `scope_note_ru` in
  `_limits_of`; the case-file schema version `mc_mvp.case_file/0.2` here and in `mc_demo/workbench.py`; recomputing
  `bundle_sha256` of the example in `evidence/mvp/case/`.
- **Journal.** `fn = "evidence.check_claim"`, request `{"case_path": <relative path>, "claim_id": …}`; inputs come
  from `provenance.inputs`.
- **Workstation.** EV is added to `workbench.FUNCTIONS`.
- **Names in the interface** (K:118): in v0.2 the name strings in `case_file.py` do not change (that would change the
  hashes of case files); renaming is a separate decision (D.5).

### C.10. Required tests

- For each status, at least two cases; separately, each defect code of §C.4.1 and each `null_reason` of §C.6.1.
- Source filter: `supported` only by `self` → `insufficient_data`; `contradicted` only by `self` stays.
- Date filter: `true` only by a document issued after the statement → `insufficient_data`; `false` by it →
  `contradicted`.
- `series_change`: weighted price (the observer's case T24: +11.287% against a claimed 18% → `contradicted`; the
  unweighted +18.04% must not appear anywhere in the output); no quantities → `insufficient_data`; a duplicate row →
  a defect.
- `market_context`: all six rows of the F5 mapping table; a claim about a city and about a purchase price →
  `aggregate_series_not_disclosing`.
- The five independent acceptance scenarios: the document agrees; the document contradicts; there is no document;
  the document has an error or is incomplete; the market indicators are insufficient.
- The word test of §C.8.3.
- The case hash does not depend on CRLF/LF or key order; a repeated run gives the same output byte for byte.
- (v0.2.1) Case A with a sum of shares of exactly 1: no defect; `float` is not used in the module (§C.12.3).
  Independent documents only after the statement → `partially_supported` with a note (§C.12.1). A contract against
  the fact of delivery → `null`, `contract_terms_only` (§C.12.2). A document with another `geography` → `null`,
  `geography_mismatch` (§C.11.2 item 5).
- The recomputation of the demo case matches the independent reference (the reference is computed separately, not by
  the EV code).
- After a change: the full `pytest`, `python -m mc_demo.check` (0 findings), the end-to-end scenario.

---

### C.11. Project decisions of the evening of 2026-12-01 (RD-4, RD-5): take precedence over §C.3, §C.4.3, §C.4.5

Added by the lead, word for word in the meaning of the decisions; the rest of the v0.2 text did not change (the
instruction was not to change the contract further until it was reviewed).

#### C.11.1. RD-4: share of cost in price; a default share of 1.0 is forbidden

1. For `cost_pass_through` the share is **cost within price**: `s_cost = unit cost ÷ unit price`, both values from a
   case document (a breakdown of cost and price for one period, the start of the claim period).
2. The rule computes `B = s_cost × Σ_i share_i × change_i` (`share_i` are item shares of unit cost, as in §C.4.3),
   then `passed = (B ≥ v − t)`. `computed.formula` shows `s_cost` and its document.
3. There is no document from which the unit cost and the unit price are taken → `passed: null`,
   `null_reason = cost_share_in_price_missing`, the claim status is `insufficient_data` with the reason "a breakdown
   is needed: unit cost and unit price from a document".
4. A default value is forbidden: `s_cost` is not substituted as 1.0 and is not taken from a "total" line of a
   breakdown with a share of 1.0. Such a line as the source of `s_cost` → `passed: null`,
   `cost_share_in_price_missing`. Reason: a share of 1.0 overstates the explainable part of the price rise and gives
   a false `supported`.
5. `s_cost ≤ 0` or `s_cost > 1` → the document is `defective` (`cost_share_out_of_range`).
6. RD-3 applies: `supported` by this rule only if the document with `s_cost` was not issued by the claimant itself
   (`issuer.type ≠ self`).

#### C.11.2. RD-5: `geography` is required on a claim and on a series

1. A required field on every claim and on every market series: `geography: {level: country | region | city |
   company, name}`. No field → the case is rejected at load (`refused`, a schema error).
2. `market_context` checks a claim only if its `geography` matches the `geography` of the series (`level` and
   `name`). The F5 series in the snapshot is the country (`level = country`, "Republic of Uzbekistan").
3. Otherwise → `passed: null`, `null_reason = geography_mismatch`, status `insufficient_data`, reason "the
   aggregated series for {series geography} does not disclose the indicator for {claim geography}".
   Example: company C's claim about prices in its city against the national series is not "contradicts" but
   `insufficient_data`.
4. The condition of §C.4.5 item 1 about `metric.region` is replaced by this item; the mapping of F5 statuses (RD-1)
   does not change.
5. (v0.2.1) `geography` is also required on every document of the case. A document is checked against a claim only
   if their `geography` match (`level` and `name`); otherwise the check → `passed: null`,
   `null_reason = geography_mismatch`, reason "the document refers to {document geography}, the claim to {claim
   geography}"; the resulting status for such an entry is at most `insufficient_data`.

### C.12. Project decisions of the night of 2026-12-01/02 (v0.2.1): take precedence over §C.3-§C.6 and §C.10 in case of disagreement

#### C.12.1. Independent confirmation and the statement date

1. Independent confirmation is a document with `issuer.type ≠ self` dated **no later** than the statement date
   (`doc.date ≤ statement.date`).
2. `supported` requires at least one such document (together with the source filter of RD-3).
3. If all checks of a claim are `true` and there are documents with `issuer.type ≠ self`, but **all** of them were
   issued after the statement (`doc.date > statement.date`), the status is **at most `partially_supported`**;
   `status_reasons` gets `independent_confirmation_after_statement`, and `notes` gets "confirmation issued after the
   statement". For this case the rule replaces the outcome `insufficient_data` of the "date filter" of §C.5.
4. `false` by such a document still gives `contradicted` (as in §C.5).
5. Tests: an independent document before the statement → `supported` is possible; all independent documents after
   the statement → `partially_supported` with a note; only `self` → `insufficient_data` (RD-3, unchanged).

#### C.12.2. Contracts

1. A `supply_contract` may have a validity period (`valid_from`…`valid_to`) later than its signing date (`date`).
   This is not a defect: the rule `dated_before_period_end` does not apply to a contract; for a contract only
   `date ≤ check_date` is checked.
2. A contract confirms only **terms**: the price and the volume **under the contract**. A claim about the fact of
   delivery (what was delivered and how much) is not confirmed by a contract: a check against a contract →
   `passed: null`, `null_reason = contract_terms_only`, reason "a contract confirms terms, not the fact of delivery".
3. The fact of delivery is confirmed by a delivery note or an acceptance certificate: `invoice_series` (delivery
   notes) or `delivery_log` (acceptance certificate or delivery log).

#### C.12.3. Numbers: Decimal only

1. Numbers from the case JSON are read only as `Decimal`: `json.loads(text, parse_float=Decimal)` (integers are
   `int` and convert to `Decimal` without loss). `float` is forbidden in the EV module: in computations, comparisons
   and intermediate values.
2. The sum of shares is compared exactly: `Σ share = 1` is normal, `Σ share > 1` is the defect
   `share_sum_exceeds_one` (no tolerance, as in v0.2).
3. Output numbers: `Decimal`, written as a string or as a JSON number from `Decimal` without passing through `float`
   (replaces the wording of §C.6 "output numbers are `float`, rounded to 10 places"; rounding `ROUND_HALF_EVEN` to 10
   places is kept).
4. A required acceptance item: case A with a sum of shares of **exactly 1** (for example, 0.1 + 0.2 + 0.7): the
   document is intact, there is no `share_sum_exceeds_one` defect; the same case read through `float` would give
   1.0000000000000002, and the test checks that the module does not read it that way.

## Part D. Open questions

1. **The source filter beyond RD-3.** RD-3 speaks of `supported` for costs and supply. In v0.2 the filter is
   conservatively extended to `partially_supported` and to `demand_change` (the company's own sales report).
   Confirm or narrow.
2. **The 0.5% sum tolerance (P9).** Kept from v0.1: relative, bound inclusive. The observer notes that for a
   breakdown of 1 kg of bread this is 25 UZS (T11). The observer's alternative: "half a unit of the last digit × the
   number of lines".
3. **Observation about prices (K:110, FORK-SIMUL).** There are no thresholds for "almost simultaneous and equal". In
   v0.2 a table is shown without assessing closeness. If an assessment is needed, name the thresholds (the
   implementation review proposes: ≥ 2 companies, 31 days, difference ≤ 1 p.p.).
4. **The `share_sum_exceeds_one` threshold** and the reconciliation of shares with breakdown lines (P1; the observer
   proposes ±0.0005). In v0.2: a sum of shares > 1 without tolerance is a defect; shares are not reconciled with
   lines.
5. **Renaming F4/F5 in the case file** (K:118): changes the hashes of case files. Not done in v0.2.
6. **VAT (P10).** The field `vat_included` is not introduced; the limitation is not stated in the output. Postpone
   until after the hackathon or add a caveat.
7. **A statement about a period that has not ended.** If `statement.date` is earlier than the end of
   `metric.period`, any intact document is issued after the statement, and `supported` is impossible by the date
   filter. Is this intended, or does the claim need a separate mark?
8. **Negative levels and zero prices** in series: v0.2 treats `qty < 0` and `price ≤ 0` as defects; confirm.

---

## Part E. Impact on tests

Moved out of the contract: the EV tests are independent of the code author. The file is kept by the lead, for the
project owner and the acceptance-test author.
