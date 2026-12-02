# MARKET COMMAND

**A workstation for competition analysts: price signals on open data and number-by-number checks of the
explanations companies give for price increases.**

> **Status: work in progress.** This is a working prototype, not a finished product. Known failures of its own
> evaluations are listed under [Status](#status). The user interface is in Russian and Uzbek; engineering text is in
> English, except `protocol/`, the frozen core and `evidence/`, which stay in their original language (mostly
> Russian) because they are sealed by hashes.

## What it is and who it is for

MARKET COMMAND is a local, offline workstation for an analyst at a competition authority. When several companies
raise prices at about the same time, the analyst has to decide where to look and then check the explanations the
companies send in. MARKET COMMAND helps with both steps and keeps a record of every number it shows:

- it watches open market price data and flags pairs "product - input" where prices behave unusually;
- it breaks down why a price changed into the explanations that the data can or cannot rule out;
- it checks a quantitative claim ("bread rose by more than X% over the year") against the data;
- it checks the numbers in a company's explanation against the documents the company attached (EV, in
  development, see below);
- it collects every step into a case file that a colleague can recompute.

Every number on screen opens its provenance: the source file and cell, the calculation, its inputs and hashes.

## The chain

```
market data  ->  signal  ->  explanations  ->  claim and document checks (EV)  ->  case file
(open prices)    (screening)  (why the price    (does the number in the claim       (all steps, sources,
                              changed)           match the data / documents?)        hashes, caveats)
```

| Step | Screen (menu name in the interface) | Module |
|---|---|---|
| Market data | "Prices on the market", "Where to look" | `mc_data`, `mc_mvp.catalog`, `mc_mvp.refresh` |
| Signal | "Where to look", "Price pass-through by pair" | `mc_mvp.screening_live`, `mc_screen` |
| Explanations | "Why the price changed" | `mc_mvp.investigate`, `mc_core` |
| Claim check | "Check a claim" | `mc_mvp.claims_live`, `mc_mvp.claims_text`, `mc_proof` |
| Document check (EV) | "Check documents" | **in development**; contract draft `market-command/docs/ev/EV_CONTRACT_v0.2.1.md` |
| Case file | "Case" | `mc_mvp.case_file`, `mc_mvp.journal` |

Screen names are English renderings of the Russian menu items.

## What the system does not do

- It does **not** establish violations, collusion, guilt or the cause of a price change. A signal is a reason to
  look, not evidence. The decision is always the analyst's.
- "Supported" means that a number agrees with the documents for the stated period. It does not mean that the price
  is justified.
- It does not detect forged documents: a carefully invented document passes the arithmetic checks.
- Open national averages do not show individual companies or cities. Where the data cannot answer, the system says
  so and lists the data that would be needed.

## Data

**Real data.** Open price statistics of the National Statistics Committee of the Republic of Uzbekistan, portal
[siat.stat.uz](https://siat.stat.uz/data/1329/), dataset 1329 "Dynamics of average prices of some goods in stores"
(indicator code 1.11.03.0003): monthly average prices in stores, national level, no breakdown by company or city.

- Snapshot of 2026-11-25; SHA-256 of the source file
  `870ecff6c7efc86d8687b37c651cbb4a41fb6b3d11fb2ad40eececf7111e251e` (68,803 bytes).
- The raw source file is **not** in the repository: its metadata contains contact details of an official. The
  repository holds the snapshot manifest, the flat file `market-command/data/tidy/siat_1329_20261125.csv`,
  derived files and checks. How to fetch the raw file: `market-command/data/raw/README.md`.
- Terms of use: stat.uz states that its materials are available under Creative Commons Attribution 4.0
  International, with a mandatory link to www.stat.uz (read on 2026-11-25). No separate terms were found on
  siat.stat.uz or in the dataset file; applying the stat.uz terms to siat.stat.uz is an assumption that still has
  to be confirmed. Details: `market-command/data/raw/siat_1329_20261125.LICENSE.txt` (in Russian).

**Fictional data, clearly marked.**

- The three-company demo case (companies A, B and C, their statements, documents, counterparties, city "N" and all
  their numbers) is invented: `market-command/docs/case_design/`. Only the national market context in it is real.
- The synthetic teaching case (`market-command/demo/cases/`) and the development scenarios (`market-command/data/devset/`)
  are generated.
- Every screen carries a provenance badge: real data, synthetic data, or format example (invented values, no real
  result).

## Architecture

Principle: **AI extracts, rules decide, a human confirms.** Statuses come from deterministic rules; a language model
may only propose fields with verbatim quotes, which the user confirms.

```
Interface        mc_demo        local server on 127.0.0.1, pages in RU/UZ, demo mode
                   |
Product          mc_mvp         functions F1-F9, journal, case file; EV (in development)
                   |
Data, analysis   mc_data  mc_screen  mc_proof  mc_blindspot  mc_report  mc_verify
                   |
Model, core      mc_model  mc_core           (core frozen: protocol/freeze/)
                   |
Contracts        mc_contracts   schema, validator, calculation registry (frozen)
```

An arrow from top to bottom means "may import"; the reverse is forbidden and checked. The planned AI extraction
module `mc_ai` sits next to the interface and is never imported by the core, the product functions or EV. Layers,
import boundaries, AI modes and offline operation: [`market-command/docs/ARCHITECTURE.md`](market-command/docs/ARCHITECTURE.md).

## Running it

Requirements: Python 3.12 or 3.13 (on Windows, from python.org with "Add python.exe to PATH"). No network access is
needed.

| Platform | Command |
|---|---|
| Linux, macOS | `bash run_demo.sh` |
| Windows | `run_demo.bat` |

Then open <http://127.0.0.1:8765/>. Stop the server with Ctrl+C.

- The first run creates `.venv` next to the scripts and installs the only dependency (`jsonschema` and its
  dependencies) from the bundled `wheels/` folder with `pip --no-index`. Nothing is downloaded.
- The server listens only on 127.0.0.1, and the pages make no requests to external addresses.
- Options: `PORT=8766` to change the port; `CHECK=1` to verify every number on the demo screens before starting
  (`python -m mc_demo.check --sample 12`, about a minute). On Windows use `set PORT=8766` and `set CHECK=1`.
- Self-check of the frozen core and data: the "Status and run log" section of the interface.
- Because the raw file of dataset 1329 is not included, its SHA-256 cannot be compared with the snapshot
  manifest, and the snapshot status is shown as `NOT_VERIFIED`. The flat file and the rest of the pipeline work.

Without the scripts, from `market-command/`:

```bash
pip install -r requirements.txt
python -m mc_demo.serve --port 8765
```

Offline check on Linux (network namespace with loopback only):
`unshare -n python -m mc_demo.offline --out evidence/w6/demo_offline.json`.

## Tests and CI

GitHub Actions runs on every pull request (pull requests are stacked, each checked against its own base) and on
pushes to `main` (`.github/workflows/ci.yml`; every step runs from `market-command/`):

| Job | What it checks |
|---|---|
| `lint` | `ruff` on the whole codebase (baseline profile), a strict profile on new code, the full rule set on changed lines |
| `types` | `mypy --strict` on new code |
| `tests` | the full `pytest` suite |
| `project` | `scripts/ci.py` (frozen core hashes, fixtures, handoff files, isolation, layer boundaries: `mc_core` and `mc_mvp` must not import `mc_ai`); `mc_demo.check` (every number on every screen matches the computation, 0 violations required); `scripts/demo_script_numbers.py --check` |
| `security` | secret scan; publication guard (hashed term lists, raw data, forbidden directories, contacts, machine traces) |
| `english` | no Cyrillic in commit messages, PR text, Python comments and docstrings, and Markdown on changed lines (interface strings in RU/UZ are allowed) |
| `windows` | on pushes to `main` only: `run_demo.bat` serves `/health`, and the `mc_demo` tests pass with known platform exceptions listed in `tests/windows_known_failures.txt` |

Locally, from `market-command/`:

```bash
pip install -r requirements-ci.txt
ruff check .
python -m pytest -q
python scripts/ci.py
python -m mc_demo.check --sample 12        # quick; drop --sample for all variants and windows
python scripts/demo_script_numbers.py --check
```

## Repository layout

```
run_demo.sh, run_demo.bat   offline launch (Linux/macOS, Windows)
wheels/                     bundled dependency wheels for offline installation
market-command/
  mc_contracts/             schema, validator, calculation registry (frozen)
  mc_model/, mc_core/       declared market model and core (frozen)
  mc_data/                  data adapters, snapshots, flat files
  mc_screen/                screening for asymmetric price pass-through
  mc_proof/                 checks of one quantitative claim
  mc_blindspot/             audit of a detector's claimed quality on an unselected segment
  mc_report/                case bundle with journal, static report, traceability of numbers
  mc_verify/                independent second implementation of the bundle checks
  mc_mvp/                   product functions F1-F9, journal, case file
  mc_demo/                  local server and pages (RU/UZ)
  mc_devsim/                synthetic scenario generator and evaluator
  data/                     snapshot manifests, flat files, synthetic development sets
  demo/                     demo materials, demo cases, demo walkthrough
  docs/                     architecture, EV contract, case design
  protocol/                 PASS/FAIL thresholds, power analysis, frozen hashes
  fixtures/, handoffs/      contract fixtures, files exchanged between components
  evidence/                 recorded runs and evaluation reports
  scripts/                  CI, checks, sealing, packaging
  tasks/                    original task statements of the components (referenced by code, tests, evidence)
  tests/, trials/           tests and evaluation trials
```

## Status

Work in progress. What the recorded checks show:

- **Closed evaluation of core 1.0: FAIL** on 2 of 7 evaluator criteria: missed alarms when the truth lies outside
  the declared families, and cost against the baseline strategy. The other five are met. Source:
  `market-command/evidence/w2/final_decision_1_0.json`.
- **Signal screening (F3) trial: FAIL on power.** 31 detections out of 300 against a 50% threshold; false signals
  10 out of 1,200, within the threshold. A missing signal therefore proves nothing. Source:
  `market-command/evidence/w2/mvp/trial_F3_v2.json`.
- **Document check (EV)** is in development. Its contract is a draft (`market-command/docs/ev/EV_CONTRACT_v0.2.1.md`);
  the expected results of the three-company case were computed by hand before any EV code
  (`market-command/docs/case_design/`).
- The Uzbek interface text was written by the code author and still needs review by a native speaker.

No claim of accuracy or readiness is made beyond what these reports show.
