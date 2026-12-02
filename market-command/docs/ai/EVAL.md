# Statement parsing: AI extraction against the rule parser (engineering check)

An engineering check on a small fictional set: 24 statements, 28 claims. It shows how the two parsers behave on
these texts and where each one fails. It is not an estimate of accuracy on other texts. The set was written by the
same author as the prompt and the rules, it is small, and every number below can change with a few texts.

## Set and procedure

- **Set:** `data/ai_eval/statements_v1.json`. 24 fictional statements, 14 in Russian and 10 in Uzbek (Latin script),
  with 28 expected claims; 4 statements hold two claims each.
  - Each expected claim is labelled in the F5 form of `mc_mvp.claims_live`, the form the market check uses:
    product (a catalog name, or null when the text does not determine one, for example flour without a grade),
    period A (current month), period B (base month), direction, magnitude, unit (percent | absolute) and
    qualifier. The named place is labelled too.
  - The set was committed (059babd) before either parser was run on it, and it was not changed after the run.
- **AI:** `mc_ai.statement.extract_claims` with prompt `mc_ai-claims/3`. Every model field passes `mc_ai.fields`
  (the quote must be verbatim in the text and the number or month must be in the quote). Then the rules derive the
  F5 form from the accepted fields: product by the rule parser on the claim phrase, months, direction, magnitude,
  unit and qualifier.
  - One real `claude -p` call per statement, a single run on 2026-12-02 12:48–12:51 UTC, model
    claude-opus-5-5. All 24 calls succeeded. Time per call: min 4.5 s, median 6.4 s, max 10.4 s.
  - Records with the full CLI JSON answer are in `data/ai_eval/recorded/`, the run log in
    `data/ai_eval/recorded/RUN_LOG.txt`. Scoring is offline from these records.
- **Rules:** `mc_mvp.claims_text.parse`. It returns at most one claim per text.
- **Scoring:** `python -m mc_ai.evaluate` writes `docs/ai/eval_v1.json`.
  - A predicted claim is paired with the expected claim it agrees with on the most fields; each claim is used once.
  - For each of the 7 fields:
    - a correct value is a true positive (TP);
    - a wrong value, or a value where the label is null, is a false positive (FP);
    - an expected value not predicted correctly is a false negative (FN).
  - An absent qualifier counts as "about" on both sides, because that is the default of the F5 form.
  - Precision = TP / (TP + FP); recall = TP / (TP + FN).

## Results

| | AI + rules | Rule parser |
|---|---|---|
| Claims predicted (expected 28) | 26 | 24 |
| Statements with every claim and field correct (of 24) | 16 | 17 |
| All fields: precision | 0.959 (139 TP, 6 FP) | 0.985 (129 TP, 2 FP) |
| All fields: recall | 0.822 (30 FN) | 0.763 (40 FN) |
| Russian (14 statements): precision / recall | 0.929 / 0.782 | 0.974 / 0.733 |
| Uzbek (10 statements): precision / recall | 1.000 / 0.882 | 1.000 / 0.809 |
| Named place found (2 statements name one) | 2 | 0 |

Per field (all statements):

| Field | AI + rules: precision / recall | Rule parser: precision / recall |
|---|---|---|
| product | 0.957 / 0.880 | 1.000 / 0.760 |
| period A | 0.917 / 0.647 | 0.933 / 0.824 |
| period B | 0.917 / 0.647 | 1.000 / 0.647 |
| direction | 0.958 / 0.821 | 1.000 / 0.821 |
| magnitude | 0.958 / 0.852 | 0.950 / 0.704 |
| unit | 1.000 / 0.889 | 1.000 / 0.704 |
| qualifier | 0.962 / 0.893 | 1.000 / 0.857 |

### Validator rejections of model fields (`mc_ai.fields`)

11 model fields were rejected. Most of these rejections are the validator's own misses, not model errors:

- **`month_mismatch` (9).** The month is correct, but the validator does not find it in the quote:
  - in Russian ranges whose first month has no year, for example "from January to June 2026" written with the year only once (3 cases);
  - in Uzbek case forms of month names, for example "sentyabrga", "avgustga", "iyungacha", "oktyabrgacha"
    (6 cases).

  These rejections cost the AI its months in 6 claims. That is why the AI's recall on months (0.647) is lower than
  the rule parser's recall on period A (0.824).
- **`number_mismatch` (1).** R11, "20 percent cheaper" with value -0.2: the validator does not read percent written
  as a Russian word as a percent sign. The validator rejected a correct field.
- **`text_not_in_quote` (1).** R03: the product "top-grade flour" was given in the nominative case, while the quote
  has it in the genitive case. The validator rejected it correctly. The product was still found by the rules from the claim phrase.

### Where each parser fails

- **AI, wrong or missing claims:**
  - R01: no claim at all. The prompt tells the model that a company raising its own price is not a separate claim,
    and the model read "our bread became more expensive" that way.
  - R10: the model skipped the company's own bread price cut for the same reason; this produced 1 FP and 5 FN.
  - R13: the model read "grew by 7% over the year, while the cost grew by 9%" as at_least; this produced 1 FP.
  - R05 ("did not change"): the model gave no value, so the rules derived no direction.
- **Rule parser, misses:**
  - It returns one claim per text, so it misses the second claim in R07, R10, R13 and U06.
  - With two numbers in one text it leaves the magnitude empty (R07, R13, U06).
  - In Uzbek texts with "X ga nisbatan" it does not take the base month (U01, U04, U06).

## What this shows on this set

- On these texts the AI extraction finds more of the expected fields (recall 0.822 against 0.763). The difference
  comes from statements with two claims and from texts with two numbers.
- The rule parser is wrong less often (6 FP against 2 FP). The AI's false values come from the claim-selection rule
  in the prompt (R10, R13).
- Neither parser sets a status. Wrong or missing fields mean that a check does not run, or that the specialist
  fills the field in F5.
- Fixes this check points to:
  - the validator's month recognition in ranges and in Uzbek case forms;
  - percent written as a word;
  - the prompt rule about the company's own price.

  Measuring the effect of any fix needs a new set written after the fix; this set has served its purpose.
