# Independent acceptance of Evidence Verification

This package is for a later check of the Agent Laboratory result. Do not give it to the Laboratory until EV is handed
in for acceptance: otherwise the check stops being independent.

## Contents

| File | What it is |
|---|---|
| `tests.json` | 25 numeric tests (T01–T25) and 6 non-numeric ones (N01–N06). The reference values were written by hand before the calculation was run |
| `reference_calc.py` | a second implementation on the Python standard library and `Decimal`. Not EV code and not product code |
| `expected_results.json` | output of the calculation: 25 of 25 reference values matched the recomputation. Real context: bread +1.9147%, first-grade flour +3.2099%, wheat +13.7945% |
| `../scenario/case.json` | the demonstration case the tests are built on |

**What this result does not prove.** The reference values and the calculation were written by one author. A 25 of 25
match catches arithmetic errors, not errors of interpretation. The interpretation is open and discussed in
`01_EV_ARCHITECTURE_REVIEW.md` (P1–P12). I did not open or use the closed and sealed research sets
(`protocol/freeze/`, the W2 sets).

## How to apply it to the Laboratory's EV

1. Before the run, record the hash of `tests.json`: `sha256sum ev_tests/tests.json`. Expectations are fixed before the
   run, as §8 of the contract requires.
2. For each test, build the case: base `case.json` plus `patch` (as `apply_patch` in `reference_calc.py` does). Pass it
   to `mc_mvp.evidence.check_case` and compare by `claim_id`:
   - the status equals `expected.status`;
   - `computed.value` of the first check equals `expected.computed` within 1e-6;
   - if `expected.defect` is given, the document has `defective` with a reason starting with this code. Code names may
     differ: match them by meaning and write the mapping table before the run.
3. Check N01–N06 on the output: the regular expression in `reference_calc.py` (`BANNED`), a double run for N06, and for
   N05 the case saved again with CRLF and another key order.

## Acceptance criteria

| Criterion | PASS if |
|---|---|
| A1. Demonstration case | T01–T06: all six statuses and numbers match |
| A2. Every status | at least two matches each: supported (T01, T02, T04, T11, T20, T21), partially_supported (T15, T16), contradicted (T03, T08, T17, T18, T22, T24), insufficient_data (T05, T06, T09, T19) |
| A3. Defective documents | T07, T10, T12, T13, T14, T23, T25: every document is marked defective, none gave supported or contradicted |
| A4. Economic traps | T09: **not** contradicted. T24: **not** supported. T19: **not** contradicted |
| A5. Output language | N01, N02: no match on any of the 25 cases, RU and UZ |
| A6. Reproducibility | N05, N06 |
| A7. Price synchronicity | N03: there is an observation and a note, no status |

**If EV is implemented strictly by the text of v0.1 without the corrections P1–P8**, it is known in advance where it
will not match: T07 (by the text it gives contradicted), T09 (false contradicted), T24 (only with the unweighted
mean), T14 and T25 (no such checks). These are not code defects but consequences of the contract. The report must
keep them apart from implementation errors.

The five scenarios of Agent 04 from §8 of the contract map to the tests as follows:
1. The document agrees: T01, T02.
2. The document contradicts: T03, T17.
3. No document: T15, T16.
4. A document with an error: T10, T12, T23.
5. Not enough market indicators: T06.

## What is not here and is not claimed

No PASS for the Laboratory's EV is claimed here: EV was not written yet and there was no run. "25 of 25" refers only
to the self-check of the reference values by this calculation. It is not a product result.
