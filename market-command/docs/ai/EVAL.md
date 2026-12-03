# Statement parsing: AI extraction against the rule parser (engineering check)

An engineering check on two small fictional sets (24 and 26 statements). It shows how the two parsers behave on
these texts, where each one fails, and what the fixes after the first run changed. It is not an estimate of accuracy
on other texts. Both sets were written by the same author as the prompt, the validator and the rules; they are
small, and every number below can change with a few texts.

## Order of work

| Step | Commit | What |
|---|---|---|
| 1 | 059babd | Set v1 (`data/ai_eval/statements_v1.json`): 24 statements (14 RU, 10 UZ), 28 claims, labelled before any run |
| 2 | afbee9b | Run 1: set v1, prompt `mc_ai-claims/3`, the validator of then. Findings below |
| 3 | 8f80e47 | Set v2 (`data/ai_eval/statements_v2.json`): 26 statements (13 RU, 13 UZ), 29 claims, other wording, products and months; labelled after run 1 and before the fixes |
| 4 | c353706 | Fixes chosen by the project reviewer from the run 1 findings (validator, prompt `mc_ai-claims/4`, pass-through qualifier) |
| 5 | this commit | Run 2: set v2 after the fixes (the measurement of the fixes). Run 3: set v1 after the fixes (for comparison only: v1 was seen while fixing) |

## Procedure (all runs)

- **Labels.** Each expected claim is labelled in the F5 form of `mc_mvp.claims_live`, the form the market check uses:
  - product: a catalog name, or null when the text does not determine one (for example flour without a grade);
  - period A (current month) and period B (base month);
  - direction, magnitude, unit (percent | absolute) and qualifier.

  The named place is labelled too. In v2 a statement about the company's own price is a claim like any other.
- **AI.** `mc_ai.statement.extract_claims`. Every model field passes `mc_ai.fields`: the quote must be verbatim in
  the text, and the number or month must be in the quote. The rules then derive the F5 form from the accepted
  fields.
  - Each run made one real `claude -p` call per statement; model claude-opus-5-5, 0 failed calls.
  - Records with the full CLI JSON answer and the run log are in the run's directory (table below). Scoring is
    offline from these records.
- **Rules.** `mc_mvp.claims_text.parse`. It returns at most one claim per text and does not change between runs.
- **Scoring.** `python -m mc_ai.evaluate score --run <run>`.
  - A predicted claim is paired with the expected claim it agrees with on the most fields; each claim is used once.
  - For each of the 7 fields:
    - a correct value is a true positive (TP);
    - a wrong value, or a value where the label is null, is a false positive (FP);
    - an expected value not predicted correctly is a false negative (FN).
  - An absent qualifier counts as "about" on both sides, because that is the default of the F5 form.
  - Precision = TP / (TP + FP); recall = TP / (TP + FN).

| Run | Set | Prompt, validator | Calls (UTC, 2026-12-02) | Time per call: min / median / max | Records, result |
|---|---|---|---|---|---|
| 1 | v1 | `mc_ai-claims/3`, before the fixes | 24, 12:48–12:51 | 4.5 / 6.4 / 10.4 s | `data/ai_eval/recorded/`, `docs/ai/eval_v1.json` (frozen: computed with the validator of then) |
| 2 | v2 | `mc_ai-claims/4`, after the fixes | 26, 17:05–17:09 | 6.1 / 7.1 / 21.9 s | `data/ai_eval/run2_v2/`, `docs/ai/eval_run2_v2.json` |
| 3 | v1 | `mc_ai-claims/4`, after the fixes | 24, 17:09–17:12 | 4.8 / 8.2 / 11.7 s | `data/ai_eval/run3_v1/`, `docs/ai/eval_run3_v1.json` |

## Results

### Table 1. Set v1 (run 1 before the fixes; run 3 after them, on a set that was seen while fixing)

| | Run 1: AI + rules | Run 3: AI + rules | Rule parser |
|---|---|---|---|
| Claims predicted (expected 28) | 26 | 28 | 24 |
| Statements with every claim and field correct (of 24) | 16 | 22 | 17 |
| All fields: precision | 0.959 (139 TP, 6 FP) | 1.000 (166 TP, 0 FP) | 0.985 (129 TP, 2 FP) |
| All fields: recall | 0.822 (30 FN) | 0.982 (3 FN) | 0.763 (40 FN) |
| Russian (14): precision / recall | 0.929 / 0.782 | 1.000 / 0.990 | 0.974 / 0.733 |
| Uzbek (10): precision / recall | 1.000 / 0.882 | 1.000 / 0.971 | 1.000 / 0.809 |
| Validator rejections of model fields | 11 | 3 | — |
| Named place found (of 2) | 2 | 2 | 0 |

### Table 2. Set v2 (written before the fixes; run 2 after them)

| | Run 2: AI + rules | Rule parser |
|---|---|---|
| Claims predicted (expected 29) | 29 | 26 |
| Statements with every claim and field correct (of 26) | 17 | 14 |
| All fields: precision | 0.994 (158 TP, 1 FP) | 0.965 (136 TP, 5 FP) |
| All fields: recall | 0.919 (14 FN) | 0.791 (36 FN) |
| Russian (13): precision / recall | 0.988 / 0.933 | 0.958 / 0.775 |
| Uzbek (13): precision / recall | 1.000 / 0.904 | 0.971 / 0.807 |
| Validator rejections of model fields | 9 | — |
| Named place found (of 2) | 2 | 0 |

Per field, precision / recall:

| Field | v1 run 1: AI | v1 run 3: AI | v1: rules | v2 run 2: AI | v2: rules |
|---|---|---|---|---|---|
| product | 0.957 / 0.880 | 1.000 / 1.000 | 1.000 / 0.760 | 1.000 / 0.962 | 0.958 / 0.885 |
| period A | 0.917 / 0.647 | 1.000 / 0.941 | 0.933 / 0.824 | 1.000 / 0.895 | 0.882 / 0.789 |
| period B | 0.917 / 0.647 | 1.000 / 0.941 | 1.000 / 0.647 | 1.000 / 0.895 | 1.000 / 0.579 |
| direction | 0.958 / 0.821 | 1.000 / 0.964 | 1.000 / 0.821 | 1.000 / 0.862 | 1.000 / 0.793 |
| magnitude | 0.958 / 0.852 | 1.000 / 1.000 | 0.950 / 0.704 | 1.000 / 0.920 | 0.905 / 0.760 |
| unit | 1.000 / 0.889 | 1.000 / 1.000 | 1.000 / 0.704 | 1.000 / 0.920 | 1.000 / 0.760 |
| qualifier | 0.962 / 0.893 | 1.000 / 1.000 | 1.000 / 0.857 | 0.966 / 0.966 | 1.000 / 0.897 |

## What changed between run 1 and the later runs

The project reviewer chose these fixes from the run 1 findings (commit c353706):

- **Months in ranges with the year written once** (Russian "from January to June 2026"). A month word without its
  own year now takes the year of the nearest month in the same quote that has one. It takes the previous year when
  the range crosses the new year.
- **Uzbek case forms of months** ("sentyabrga nisbatan", "iyungacha", "mayga qadar"). The same rule applies when the
  year is in the quote. The next year is used only for the end of a range.
- **Percent written as a word.** Russian noun forms of "percent" and Uzbek "foiz" with case endings count as the
  percent sign; percentage points do not.
- **The company's own price.** Prompt `mc_ai-claims/4`:
  - a change of the company's own price is a claim (`cost_level`);
  - a cost item named with its own number is a separate claim next to `cost_pass_through`;
  - the market form takes the qualifier of a `cost_pass_through` claim as "about", because its `>=` is the EV bound,
    not a qualifier of the stated price change.
- **A slip in the first version of the month fix.** The Russian stems of June and July (three letters long) were left
  out of the month words that take a year from the quote. Run 3 showed it on R10 ("from July to September 2026").
  The fix was corrected before this commit, and run 2 and run 3 were rescored. Run 2 did not change; in run 3 one
  validator rejection went away and no score changed.

### Effect on set v1 (run 1 → run 3)

- 9 `month_mismatch` → 2. The 2 left are quotes that hold no year at all ("sentyabrga nisbatan", "sentyabrgacha"):
  the validator cannot check a year that is not in the quote.
- R11 percent written as a word: accepted.
- R01 and R10, the company's own price: now found.
- R13 qualifier: correct.

On v1 these fixes were written while looking at the failures, so run 3 is a check that the fixes do what they were
written for. It does not measure them.

### Measurement of the fixes on set v2 (run 2)

On v2, written before the fixes, the AI extraction reaches precision 0.994 and recall 0.919. The rule parser reaches
0.965 and 0.791 on the same set.

What the AI still misses on v2:

- **Month quotes without a year (3 rejections; M01, M02, M04).** The model quoted only the month word ("mayga
  qadar", "oktyabrga nisbatan", "aprelgacha"). The validator correctly cannot confirm the year, so both months of M01
  and M02 are lost. M04 keeps its months: the rule parser takes them from the claim phrase.
- **Product in another grammatical case (4 rejections; N05, N07, N08, N10).** For example the model gave
  "potatoes" in the nominative case while the quote has the genitive. The validator rejected these correctly.
  - The product was still found by the rules from the claim phrase, except in N08.
- **"No change" (2 rejections; N08, M13).** The model gave value 0 for "without changes" / "o'zgarmadi". The quote
  holds no digit, so the value is rejected and the direction "same" is lost.
  - N05 and M11 ("by almost a third") have no number by design, and no direction was derived either.
- **Sum per litre (N09, M06).** The model gave the unit as sum per litre. The rules know only `UZS/kg` and `UZS`,
  so magnitude and unit stay empty.
- **N04 "cheaper by at least 5%".** The model gave `<=` (a signed reading of a decrease), so the qualifier is
  at_most instead of at_least. In v1 R08 ("at most 1%") the operator was right. This is the only false value of
  run 2.

### What this shows on these sets

- After the fixes the AI extraction finds more of the expected fields than the rule parser on both sets. On v2 the
  recall is 0.919 against 0.791, at a precision of 0.994 against 0.965.
- The rule parser misses the second claim of a text (N06, N11, M08). It also misses the base month in Uzbek
  "X ga nisbatan" (M02, M05, M09, M10) and directions in several Uzbek texts.
- Neither parser sets a status. A wrong or missing field means a check does not run, or the specialist fills the
  field in F5.
- Open findings, not fixed:
  - month quotes without a year;
  - "no change" without a digit;
  - sum per litre;
  - the operator of a decrease "by at least".

  Measuring any further fix needs another set written before it.
