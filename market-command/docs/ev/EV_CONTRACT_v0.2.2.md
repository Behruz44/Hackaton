# Evidence Verification (EV) contract v0.2.2

**v0.2.2 = v0.2.1 (`docs/ev/EV_CONTRACT_v0.2.1.md`) plus the four changes below.** Design decisions of
2026-12-02. Every other rule, status, reason and example of v0.2.1 stays as written there. Where this document and
v0.2.1 disagree, this document wins. Reason codes are stable lower-case English identifiers.

## 1. Names of the unit cost and unit price fields (RD-4, section C.11.1)

Section C.11.1 of v0.2.1 requires `s_cost = unit cost / unit price`, both taken from a case document for the start of
the claim period, but did not name the fields. They are:

| Field (in `documents[].fields`) | Meaning | Value |
|---|---|---|
| `unit_cost_at_period_start` | unit cost at the start of the claim period | `{value, unit}`, a money unit (section 3) |
| `unit_price_at_period_start` | unit price at the start of the claim period | `{value, unit}`, the same unit as the unit cost |

- Both fields come from one document; `s_cost = unit_cost_at_period_start / unit_price_at_period_start`.
- A document without both fields is not used by `pass_through_bound`
  (`not_used_reason = cost_share_in_price_missing`), exactly as in C.11.1 items 3-4.
- The names follow the existing `share_basis` vocabulary of v0.2.1 (`unit_cost_at_period_start`).

## 2. Explicit document links: no guessing (reason codes `no_linked_document` and `no_document`)

- Every item of a claim's `required_evidence` names its document explicitly in `doc_id`. The engine never infers
  the link (not by document kind, issuer, date or company).
- **Claim level - `no_linked_document`:** the claim has no link to any document (no `required_evidence` item has a
  `doc_id`). Status `insufficient_data`, `reason_code = no_linked_document`. Nothing is evaluated.
- **Rule level - `no_document`:** the claim has links, but for a given rule there is no linked document of the kind
  that rule needs (`doc_kinds`): the item has no `doc_id`, or its `doc_id` names an existing document of another
  kind. That item is not evaluated: `passed: null`, `reason_code = no_document`; the claim status follows the status
  rules of v0.2.1 (section C.5). A wrong document kind is a question of evidence, not a structural error.
- A `doc_id` that names no document of the case is a structural error (section 4): the case is refused at load.
- The text for the user names the missing link or document; it never says the claim is false.
- Case data that relied on implicit matching is corrected in the data (for the three-company case: the links of
  claim A-C1), not by a rule in the engine.

## 3. Canonical units (reason code `unit_mismatch`)

- Money: an ISO 4217 currency code, optionally per unit of measure: `UZS`, `UZS/kg`, `UZS/t`, `UZS/l`, `UZS/pcs`.
- Quantity: a unit of measure: `kg`, `t`, `l`, `pcs`.
- Dimensionless values (shares, changes): `ratio`.
- A unit outside this form is a schema error: the case is refused at load.
- Values compared or combined by a rule must have identical units. The engine does not convert units (not even
  `t` to `kg` or between currencies). Different units: `passed: null`, `reason_code = unit_mismatch`; if this leaves
  the claim without a decided item, the claim status is `insufficient_data` with `reason_code = unit_mismatch`.

## 4. Load rule L12: only structural errors refuse a case

`load_case` refuses a case (`status: refused`, errors listed) only for structural errors:

1. a schema violation;
2. a reference to a document id that does not exist in the case;
3. a unit that is not in the canonical form of section 3.

Everything else is a question of evidence and is decided by the rules with a status and a `reason_code`
(for example, an existing document of the wrong kind gives `no_document`; different units give `unit_mismatch`).

## Clarification (2026-12-03)

1. `unit_mismatch` (section 3) applies only to values that a rule compares or combines **between the claim and the
   documents, or between documents**.
2. Different units **inside one document** (for example, a row and its total) are a defect of that document under
   v0.2.1 section C.4.1: `unit_mismatch` is listed in the document's `defects`, its `integrity` is `defective`, and a
   rule that would use it gets `passed: null` with `null_reason = document_defective`.
3. The canonical unit for shares and changes is `ratio`; it replaces `share` from v0.2.1. A non-canonical unit, for
   example `percent`, refuses the case at load (rule L12, section 4).

## Where this is enforced

- Case schema `mc_mvp/schemas/evidence_case.schema.json` (`mc_mvp.evidence_case/0.2`): the two field names of
  section 1 in `documents[].fields`; the unit pattern of section 3.
- Engine `mc_mvp/evidence.py`: reason codes `no_linked_document`, `no_document` and `unit_mismatch`, listed in the
  result schema `mc_mvp/schemas/evidence_result.schema.json`.
- Case data `data/synthetic/ev_case_three_companies_v1/case.json` and the independent acceptance tests
  (`trials/ev/v021/`): canonical units and explicit `doc_id` links.
