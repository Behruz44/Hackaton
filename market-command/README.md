# MARKET COMMAND: project directory

The overview of the project (purpose, data, architecture, launch, tests, status) is in the
[repository README](../README.md). This file covers what is specific to the `market-command/` directory.

MARKET COMMAND is one reproducible research cycle on prices with two narrow verification mechanisms: PROOF ENGINE
(checking one quantitative claim) and BLINDSPOT (checking a detector's claimed quality by auditing an unselected
segment), plus the analyst workstation built on them (`mc_mvp/`, `mc_demo/`).

**Provenance.** The repository starts from an import of existing project snapshots, not from the original
development history, which is not published. The snapshots are `MARKET_COMMAND_mvp_31802ff8f4.zip`
(SHA-256 `ED169C82D277EBC3D5AF7AAF0BC1549B6EBBC6C2DFA3C9341CB6EF7E610596AA`) and the baseline
`MARKET_COMMAND_mvp_674cacf298.zip` (SHA-256 `e62d8aeb49181a8f0bde0498ca5ba4427f4569c95d7529e04db9f24d4ff2b6cd`).
Commits referenced by files in `evidence/` are not part of this repository.

**Isolation.** The repository contains no code, data, schemas, algorithms or names of the owner's other projects.
This is checked on every build.

**Language.** Engineering text is in English; the interface is in Russian and Uzbek. `protocol/`, the frozen core
and `evidence/` are kept in their original language (mostly Russian) because they are sealed by hashes. `tasks/`
holds the original task statements of the components; code docstrings, tests and `evidence/` refer to it, so it is
kept as is.

## Checks

```bash
pip install -r requirements.txt
python scripts/ci.py                # all checks; evidence in evidence/ci/<UTC time>/
python scripts/ci_selftest.py       # the build catches planted violations
python -m mc_contracts.validate <file.json>
```

## Layout

| Path | Contents |
| --- | --- |
| `mc_contracts/` | Schema, validator, calculation registry, fixture generator; rules in `mc_contracts/README.md` |
| `mc_model/` | Declared market model, scenario format, core interface: `mc_model/README.md` |
| `fixtures/` | Valid and invalid bundles, inputs and reference outputs of the components |
| `tasks/` | Original task statements of the components and the common rules `COMMON.md` |
| `handoffs/wN/` | Output files of the components, following the contract |
| `evidence/` | Evidence: build runs, component reports, evaluations |
| `protocol/` | PASS/FAIL thresholds, power analysis, hash seals, isolation list |
| `scripts/` | Build, build self-test, isolation check, hash sealing, packaging |

## Claiming readiness

A claim is accepted only together with an output file that passes the validator, a green build and a file
`evidence/wN/<task>.json`. Details: `tasks/COMMON.md`.

## Hash sealing

```bash
python scripts/seal.py verify contracts          # the contracts have not changed since sealing
python scripts/seal.py commit <name> <paths>     # open seal of a set of files
python scripts/seal.py commit-sealed ...         # commitment without disclosing the contents
```

The PASS/FAIL thresholds are in `protocol/passfail.json` (sealed, version 1.0.1); the earlier draft is
`protocol/passfail_draft.json`.

## Notes

- The list of forbidden strings is stored as hashes so that the names of closed projects do not appear in the
  repository. This protects against accidental transfer, not against deliberate guessing.
