# Changelog

All notable changes since the tag `hackathon-start` (the verified pre-hackathon baseline) are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Every item names the pull request
that brings it; the three commits made directly on `main` before pull requests were in use name their commit.

## [1.0.0-hackathon] - 2026-12-03

### Added

- GitHub Actions CI with the jobs `lint`, `types`, `tests`, `project`, `security`, `english` and `windows` (#1).
- Publication guard and secret scan in the `security` job; contacts are never stored, not even as hashes (#1).
- Manual CI runs through `workflow_dispatch` (#1).
- CI layers step: `mc_core` and `mc_mvp`, EV included, must not import `mc_ai`, also through import chains (#2).
- EV contract v0.2.2: names of the unit cost and unit price fields, explicit document links, canonical units (#3).
- Document check (EV) engine `mc_mvp.evidence`: case schema with value provenance, loading with Decimal numbers, document integrity, value match, four statuses with reason codes (#5).
- EV result schema with the full list of reason codes, validated on every output (#5).
- "Check documents" screen, journal entries and the EV section of the case file (#5).
- "Company explanations" block with EV statuses on the "Why the price changed" page (#5).
- Document quotes on the EV screen with the sha256 of the text and the place of the quote (#5).
- End-to-end test for companies A, B and C, from signal to case file (#5).
- Independent EV acceptance suite written from the contract before the EV code was read (#8).
- CI step "EV acceptance" in the `tests` job: the acceptance suite runs by path on every pull request (#8).
- Independent Windows check of the offline package, with its evidence (#8).
- Ported interface design: shell, side menu, home, the work and market screens, the specialist screens and demo mode (#7).
- "Economist note" (F8) screen and the "Technical IDs" toggle (#7).
- Root `README.md` in English with screenshots, verification and limits (#4).
- EV contract v0.2.1 in English, with references to the interface strings in code and tests (#6).
- `docs/ARCHITECTURE.md`: layers, import boundaries, AI modes, offline operation (commit 8ed4aa7).
- Three-company case design and demo documents (commit 6b01c32).

### Changed

- CI runs on pull requests with any base, so stacked pull requests are each checked against their own base (#1).
- The strict lint profile allows `assert` in `trials/**`, as in `tests/**` (#1).
- The guard keeps no hashed organization names in the repository (#1).
- EV code and documents in English, with stable reason codes, strict typing and lint (#5).
- Demo script numbers rebuilt: the case file contributes only its hashes (#5).
- Case file step titles follow the interface names (#7).
- Case design, demo walkthrough, `MVP.md` and `advantages.md` translated to English; the Russian launch readme is folded into `README.md` (#4).
- The package build writes the English `README.md`; the stale root `MANIFEST.sha256` is removed (#4).

### Fixed

- CI review fixes: robust diff parsing, no silent passes, a tighter secret rule (#1).
- Executable bit on `scripts/browser_e2e.py` and `scripts/e2e_scenario.py` (#1).
- Executable bit on `run_demo.sh` and `scripts/clean_run.sh` (commit 1cf7d97).
- EV acceptance defects: contract validity period and the original F5 answer (#5).
- EV link rule L12 refuses only links to absent documents; a document of another kind gives `no_document` (#5).
- Two contract discrepancies found by the independent EV acceptance (#5).
- Economist note: long lines wrap, and the list sum is no longer quadratic (#7).
- Projector width, contrast and nested records in the ported design (#7).
- The offline check covers the design toggle and fonts (#7).
- Long pick lists scroll instead of wrapping into a hidden column (#7).

[1.0.0-hackathon]: https://github.com/Behruz44/Hackaton/compare/hackathon-start...main
