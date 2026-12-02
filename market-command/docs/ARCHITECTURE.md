# MARKET COMMAND architecture

Principle: **AI extracts, rules decide, a human confirms.** The model only reads documents and proposes fields with
quotes. Statuses are set by the deterministic EV rules, using only the fields the user has confirmed.

## Layers and import direction

An arrow means "may import". Reverse arrows are forbidden. The graph below is the actual import graph of the
codebase (2026-12-02), excluding tests.

| Layer | Packages | Imports | Purpose |
|---|---|---|---|
| Contracts (frozen) | `mc_contracts` | - | schema, validator, calculation registry; changed only by owner decision (`protocol/freeze`) |
| Model and core | `mc_model`, `mc_core` | `mc_contracts` (+ `mc_model` for `mc_core`) | price pass-through computation, calculation runs |
| Data and analysis | `mc_data`, `mc_screen`, `mc_proof`, `mc_blindspot`, `mc_report`, `mc_verify` | `mc_contracts` | official statistics data (flat files), screening, claim checks, reports |
| Product | `mc_mvp` (including EV: `mc_mvp/evidence.py`) | the layers above, `mc_demo` (only `DEMO_VERSION`) | functions F1-F9, journal, case file, EV |
| Interface | `mc_demo` | `mc_mvp`, `mc_core`, `mc_report`, `mc_verify`, `mc_model`, `mc_contracts`; **`mc_ai`** | local server, pages, demo mode |
| AI extraction | **`mc_ai`** (new) | standard library, `jsonschema`; reads the EV schema as a file | field extraction with quotes |

Known quirk: `mc_mvp/workbench.py` imports the version number from `mc_demo`. Therefore `mc_demo/__init__.py` must
not import `mc_ai`, even indirectly; otherwise `mc_mvp` would reach `mc_ai` through that chain.

## The mc_ai boundary

- `mc_core`, `mc_mvp` and EV **do not import `mc_ai`**: not directly, not through a chain of modules, and not via
  `importlib.import_module` / `__import__`. Enforced by the CI step `layers` (`scripts/check_layers.py`, introduced by branch `lead/ci-layers`), which builds
  a module-level import graph and searches for a path to `mc_ai`.
- `mc_ai` returns JSON that follows the EV case schema (`mc_mvp/schemas/evidence_case.schema.json`,
  `mc_mvp.evidence_case/0.2`). Every field carries a value **and a verbatim quote** from the source, with a document
  reference. A field is rejected if the quote is missing, if it does not occur verbatim in the source text, or if
  the number in the quote does not match the value.
- The user confirms or edits fields in the interface (`mc_demo`). Only confirmed fields go to EV
  (`check_claim` / `check_case`). Statuses are set only by EV rules; `mc_ai` never sets or suggests a status.

## AI modes

| Mode | What it does | Network | Used for |
|---|---|---|---|
| `live` | calls the model through the Claude Code CLI (`claude -p`) on the owner's subscription; the project holds no API keys | required | new documents |
| `recorded` | replays real model responses recorded in advance; every record stores sha256 of input and response, a mismatch is a refusal | not required | demo, tests, clean machine |
| `manual` | the user enters fields directly; quotes are required in the same way | not required | fallback |

Invariant: for identical confirmed fields, EV statuses are identical in all three modes (tested on case A/B/C).

## Offline operation

- `run_demo` installs dependencies only from `wheels/` (`pip --no-index`) and serves on the loopback address.
- The default mode in the demo package is `recorded`; `live` is enabled explicitly and, when the CLI or network is
  unavailable, says so instead of substituting an answer.
- Checks: `mc_demo.offline` (Linux, `unshare -n`), `mc_demo/tests/test_offline_windows.py`,
  `mc_demo/tests/test_offline_loopback.py`; `mc_demo.check` compares every number on screen with the computation
  (0 violations required).

## The chain on the three-company case

signal (`signals` / `inv`) -> causes of the price change (F4) -> claim check (F5) -> document check (`mc_ai` extracts
-> the user confirms -> `evidence.check_claim`) -> case file (F7). Every step is recorded in the journal under its
`module.function` name, and every number carries its provenance (file, line, hash).

## References

EV contract: `docs/ev/EV_CONTRACT_v0.2.1.md`. Frozen core: `protocol/freeze/`. Checks: `scripts/ci.py`.
