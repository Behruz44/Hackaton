# MARKET COMMAND: working MVP for AI-14 (since 2026-11-29)

Goal: a workstation for a Committee analyst in which the analyst chooses the data, runs the checks and gets a case
file with traceable numbers. The presentation is secondary. The final criterion is what the analyst can do and
which independent trials confirm it.

## What the analyst does in the MVP (functions and trials)

| # | Function | Independent trial |
|---|---|---|
| F1 | Data catalogue: which real series exist (product, months, source, freshness, sha256), gaps and quality | every number of the catalogue checked against the snapshot file |
| F2 | Index and monitoring (exists) | exists (wave 3) |
| F3 | Screening on demand: any "input → product" pair from the catalogue and a window → CPT⁺/CPT⁻/asymmetry, Holm-adjusted p, refusal when data are insufficient, a note on false signals and power | synthetic pairs with and without a given asymmetry through the product function: share of false signals and power; regression on 7 real pairs |
| F4 | Investigation: a pair and a window on real data; the analyst marks which data they have → the frozen core gives a verdict or a refusal, what could help and what it would cost | windows with known truth (synthetic data in the real format) through the product function |
| F5 | Checking one's own claim: a form (product, periods A and B, direction, size) → PROOF ENGINE on the real index | claims with known truth on a synthetic index plus manual recomputation on the real one |
| F6 | Checking a statement about a detector: claimed miss rate, volume, observed misses, how the check is set up → BLINDSPOT | statements with known truth (binomial model) |
| F7 | Case file: the session's results as a report (HTML for printing to PDF) and a JSON bundle with input hashes and the code version | every number of the report traced to a file |
| F8 | Economist's note for each pair: how the market works, why a proxy is used, which official data would give direct costs (with sources) | every link opened, every statement confirmed |
| F9 | Operation: launch with one command without network, self-check at start, status page, run log | clean installation without network; faulty inputs do not crash the server |

## Development rules

- The frozen core (`freeze-core-1.0`, manifest `protocol/freeze/core_freeze_1_0.json`) and the closed evaluation do
  not change. New functions call the frozen code as a library from the new package `mc_mvp/`. A change to the
  computational logic is only possible as a separate new version with new trials, not in this branch.
- The server stays read-only (GET, 127.0.0.1); forms are GET parameters with strict validation; user input is only
  a choice from the catalogue and numbers within declared ranges (no upload of arbitrary files in this version).
- Every result carries its provenance: sha256 of the inputs, the core tag, the `mc_mvp` version. Every number on
  screen comes from the registry (checked by `mc_demo.check`).
- A new module comes only with a concrete analyst function (F1-F9) and a test. Rework without a measurable
  improvement is not accepted: no more than two review rounds per task, each round driven by a list of defects with
  regression tests.

## `mc_mvp` interfaces (a dict in, a dict out; user errors are a refusal with a reason, not an exception)

- `catalog.list_series() -> list[dict]`: `id, name_ru, name_uz, unit, freq, periods[first,last], n_obs, missing,
  source, snapshot_sha256`; `catalog.pairs() -> list[dict]`: allowed pairs `input_id → output_id` with a rationale.
- `screening_live.run(input_id, output_id, start, end) -> dict`: `status` (`signal|no_signal|refused`), statistics,
  p and Holm, `refusal_reason`, `calibration` (links to measured rates), `provenance`.
- `investigate.run(pair_id, start, end, available: list[str]) -> dict`: the core's verdict record (contract 0.3.x)
  plus `provenance`.
- `claims_live.check(claim: dict) -> dict`: PROOF ENGINE verdict plus coverage plus `provenance`.
- `blindspot_live.check(claim: dict) -> dict`: BLINDSPOT verdict plus the required volume plus `provenance`.
- `econ.note(pair_id) -> dict`: note with sources (RU/UZ).
- `case_file.build(session: list[dict]) -> (html, bundle)`: the case file.
