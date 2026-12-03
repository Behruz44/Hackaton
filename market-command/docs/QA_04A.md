# QA 04-A — independent check of the base snapshot on Windows

Reviewer: Agent 04 (Independent QA). Date: 2026-12-01. Goal: find defects, not confirm readiness. Product code was not
changed. Interface strings are quoted in English translation; the originals are in the evidence files.

## What was checked

- Package `incoming/MARKET_COMMAND_mvp_674cacf298.zip`, SHA-256
  `e62d8aeb49181a8f0bde0498ca5ba4427f4569c95d7529e04db9f24d4ff2b6cd`, equal to the expected one.
- Build: `674cacf298 (BUILD.json)`, mvp-0.2.2, core freeze-core-1.0, Python 3.13.7.
- Own clean unpack: `WS\lab\tmp\ag04\unpack\MARKET_COMMAND_mvp_674cacf298\`. The archive has no names with `..`, no
  absolute paths and no `:`.
- `MANIFEST.sha256` before pytest: 2565/2565 OK; the archive holds 2566 files (2565 plus the manifest itself). A second
  check after `run_demo.bat`, `mc_demo.check` and the user path: again 2565/2565 OK
  (`evidence/qa/04A/manifest_check_before.txt`).
- Every heavy step ran through `lab\tools\heavy.py`, one at a time. When the slot was busy, the rule was to wait 60 s
  and start again. Project Python: `lab\venv` (except `run_demo.bat`, which creates its own `.venv`).

## Result per item

| # | Item | Result | Command / evidence |
|---|---|---|---|
| 1 | `run_demo.bat`: "Build" and "Self-check" on the status page | **PASS** | `heavy.py … -- python -I -X utf8 lab/tools/demo_probe.py <unpack> lab/tmp/ag04/out/run_demo 8771`. Health after 6.6 s (including the `.venv` creation and the offline pip install). Page lines: "Self-check passed", "Build 674cacf298 (BUILD.json)". Server output: self-check PASS, freeze unchanged, data 5/5, function modules ready 7/7, core freeze-core-1.0, mc_mvp mvp-0.2.2. rc 0, 8.4 s. Log `logs/ag04_run_demo.log`, screenshots `run_demo/status_1280.png`, `run_demo/status_1920.png` |
| 2 | `python -m mc_demo.check --sample 12` | **PASS** | `heavy.py … -- lab/venv/Scripts/python.exe -m mc_demo.check --sample 12` (cwd `market-command`). Last line: PASS, 108 variants checked, 139 screen states, 12577 numbers matched, 0 violations. rc 0, 74.2 s. Log `logs/ag04_demo_check.log` |
| 3 | Full pytest | **FAIL** | `heavy.py … -- lab/venv/Scripts/python.exe -m pytest -q -p no:cacheprovider -rfEs --junitxml=…`. Last line: `32 failed, 2800 passed, 26 skipped in 1329.40s (0:22:09)`, rc 1, lowest free memory 1.82 GB. Failures of the run: **12 Windows limitations (KT-1), 20 process start failures (environment)**. See "pytest failures". Log `pytest/ag04_pytest_full.log`, junit `pytest/pytest_junit.xml` |
| 4 | User path: catalog → monitoring (pair `bread_flour1`) → situation analysis with volume and margin → claim "The price of bread rose by 5% from March 2024 to March 2025" from the pair page → "Add to case" → `/case.html`, `/case.json` | **PASS** (automated, not manual) | `heavy.py … -- python -I -X utf8 userpath.py <market-command> lab/venv/Scripts/python.exe <out> 8772 9333`. Steps A1–A8 PASS, details below. Log `logs/ag04_userpath.log`, screenshots `userpath/A01…A08_*.png` |
| 5 | The text "The price of bananas rose by 5% from March 2024 to March 2025" from the bread pair page is refused, not checked as bread | **PASS** | Answer: refusal, no answer given, field product: choose a product. Analysis: product not chosen, "bananas" is not in the snapshot catalog. The pair's product was not substituted. Screenshot `userpath/B01_claim_bananas_from_bread_pair.png`, text `userpath/B01_view.txt` |
| 6 | Demonstration mode, steps 1–6 | **PASS** (with finding M-1) | Steps 1→6 passed with the "Next" button (`a[data-go=demo-next]`). No errors and no whitelist refusals. Step 6 has the links `/case.html` and `/case.json`. Screenshots `userpath/C01…C06_*.png` |
| 7 | The journal has DEMO entries | **PASS** | `userpath/runs.jsonl` has 6 DEMO entries, steps 1–6. All entries by function: F9 — 1, F1 — 3, F3 — 2, F4 — 10, F5 — 6, F7 — 11, DEMO — 6. Entries are visible on the F9 screen (`userpath/D01_status_journal.png`) |
| 8 | F9: self-check at start | **PASS** | Line "self-check PASS" in the server output. First journal line: `F9`, `event=server_start`, `selfcheck=PASS`, written before the first request |
| 9 | F9: the self-check catches tampering (on a copy of the unpack, without journal) | **PASS** | `heavy.py … -- python -I -X utf8 tamper.py …`. (a) One LF→CRLF in `data/tidy/siat_1329_20261125.csv` → self-check FAIL: freeze changed 1, missing 0; data 4/5, and a warning line. (b) A line added to `mc_core/__init__.py` → self-check FAIL: freeze changed 1. In both cases F4 shows the warning banner. Files `tamper/tamper_results.json`, `logs/ag04_tamper.log` |
| 10 | F9: run journal | **PASS** | See items 7–8. "In case" marks and case builds are written as F7 |
| 11 | F9: refusal on garbage input (broken parameters, long address, non-GET) | **FAIL** (63 of 64 as expected) | 64 cases, `userpath/F9_garbage_input.json`. All refusals but one came with the expected code. 400: unknown screen, theme, language; repeated parameter; parameter without `=`; empty name; broken UTF-8 and `%`; 25 parameters; value longer than 200 characters; values outside the whitelist for pair, window, length, numbers, NaN, demo step and case step; text longer than 500 characters; control character and U+2028; unknown fields and parameters; `/health`, `/case.*` and `/origin` with parameters; foreign Host and Host without port. 404: `..` in the font path and `/view`. 414: address of 4001 and 70000 characters. 405: POST, PUT, DELETE, PATCH, OPTIONS, HEAD. 501: TRACE, CONNECT, FOO. 431: 101 headers, a header of 70000 characters. 400/505 (answer without a status line, per the server journal): garbage request line and HTTP/9.9. The one difference: an absolute address in the request line gives 200 (finding L-1). After everything `/health` → 200 ok. No 500 answers and no "processing failure" lines. The only traceback in the server journal is a `ConnectionResetError` in the stdlib when the script closed Chrome; not a product failure |

## User path (item 4): how it was checked and what it does not prove

**The path was run automatically, not by hand.** There was no interactive browser. The script
`evidence/qa/04A/userpath.py` starts the server (`python -m mc_demo.serve --port 8772 --journal <out>/runs.jsonl`) and
headless Chrome (`--remote-debugging-port`, profile in `lab\tmp\ag04`). It drives the page over CDP while the page's
own script runs:

- click: `element.click()`, the page's `click` handler fires;
- input: focus, then `Input.insertText` and blur, the page's `change` handler fires (`fetch /view/…`,
  `history.replaceState`);
- `a.go` links: full navigation to the address.

The server and Chrome stop within the same `heavy.py` call.

Steps and results:

- **A1.** Catalog F1 opened.
- **A2.** "Overview of all pairs" (F3): there is an "Investigate this pair" link for `bread_flour1`. I read
  "monitoring" in the task as this screen; the top "Monitoring" tab was not walked separately.
- **A3.** Investigation F4: `w.pair=bread_flour1&w.len=12&w.end=2026-10`.
- **A4.** Marks "sales volume" and "margin share", then input 1200 → 1100 and 0.2 → 0.3. The address holds all 6
  parameters. The page shows "Entered by the specialist", changes −8.33% and +0.10 share. The core refuses: a definite
  verdict on non-synthetic data is forbidden.
- **A5.** "Check a claim on this pair": the link carries the pair's product, period A = 2026-10, period B = 2025-10.
- **A6.** Text input. Parse: product "Wheat bread from first-grade flour", A = 2025-03, B = 2024-03, 5%, "rose". The
  text overrides the link values. Verdict `refuted` ("the number differs from the recomputation"), step hash
  `sha256:d33bb97e…`.
- **A7.** "Add to case" (`w.fn=case&w.add=9`): "Case built, steps in case: 1".
- **A8.** `/case.html` → 200 (10494 B), `/case.json` → 200 (16273 B): `status=ok`, one step `claims_live.check` with
  the same hash. Files `userpath/case.html`, `userpath/case.json`, screenshot `A08_case_html.png`.

**What the automated path does not prove:**

- usability and clarity for a person;
- work with mouse and keyboard in a window with the interface (focus, Tab order, response time);
- behaviour in other browsers, at another zoom and with other system fonts;
- that the headless screenshot matches the look in a normal window;
- opening `/case.html` from a file saved to disk.

All navigation used exact CSS selectors. If an element looks different but the selector matched, the script does not
notice.

## pytest failures (item 3)

The 32 failures were analysed by the lead (`WS\board\logs\S4_ag04_extra_failures.txt`). I compared it with my junit
on a sample.

- **12 Windows limitations, the same as in KT-1** (`WS\board\KT-1.md`): CRLF when writing text — 4, symlink WinError
  1314 — 3, file name not UTF-8 — 1, Linux-only test — 1, need analysis — 3. Per the lead's list, all 12 reproduced.
- **20 child process start failures (environment):** 16 × code 3221225794 (0xC0000142, STATUS_DLL_INIT_FAILED),
  including `git rev-parse` with the same code; 2 × `BrokenProcessPool`; 1 × empty CLI stdout (`test_cli_json`). The
  system was short of memory at the time: Claude Code was stopping background tasks. The run itself completed.
- Checked myself in `pytest/pytest_junit.xml`:
  - `mc_mvp.tests.test_claims_live::test_frozen_core_untouched` — `3221225794`;
  - `mc_mvp.tests.test_demo_script_numbers::test_recorded_numbers_equal_a_live_recomputation` — `git rev-parse HEAD`
    with code `3221225794`;
  - `mc_devsim.tests.test_oracle::test_cached_table_matches_recomputation` — `BrokenProcessPool`;
  - `mc_verify.tests.test_cli_and_evidence::test_cli_json` — `JSONDecodeError: Expecting value: line 1 column 1
    (char 0)`.

  This agrees with the lead's analysis.
- Conclusion: the run is FAIL. No product defects are visible among the 20 extra failures, but I did not recheck them
  under normal load: a new heavy run was not allowed.

### The unpack after pytest

`sha256sum -c MANIFEST.sha256`: not OK — **107 of 2565 files**:

- 105 in `market-command/fixtures/`;
- 2 in `market-command/evidence/mvp/data/` (`catalog.json`, `cost_datasets.json`).

All 107 equal the source in the zip after a CRLF→LF replacement. No other differences. The self-check files
(`data/tidy`, `handoffs/w1`, `handoffs/w3`, `mc_model/real_pairs.json`) are untouched. Details:
`evidence/qa/04A/manifest_check_after_pytest.txt`.

## Findings

No Critical and no High.

- **M-1 (Medium). The demonstration case holds steps that are not from this demonstration.**
  - What is seen: step 6 has the heading "Case built from the steps of this demonstration" and "5 steps in the
    package". But step 1 of the package is the bread claim that the user marked "in case" before the demonstration
    (same hash `sha256:d33bb97e…`, request A = 2025-03, B = 2024-03). Only 4 steps come from the demonstration: F3,
    F4, F4 with data, F5.
  - Cause: on step 6 only the marks of the previous demonstration run (`state.demo_marked`) are removed from the case;
    marks the user set by hand stay.
  - Where: `mc_demo/workbench.py:1674-1683`; heading text `mc_demo/i18n.py:842` (`dm_case`), output
    `mc_demo/demo_mode.py:389`.
  - Risk: in the jury demonstration, unrelated steps get into the "demonstration case", and the heading and the step
    count are wrong.
  - Evidence: `userpath/case_after_demo.json`, `userpath/C06_demo_step6.png`.
  - Reproduction: mark any step in the case, then walk the demonstration 1→6.
- **L-1 (Low). An absolute address in the request line is accepted.**
  - What is seen: `GET http://evil.example/ HTTP/1.1` with a correct `Host` → 200 and the full page. The part of the
    address before the path is dropped silently.
  - Where: `mc_demo/serve.py:72` (`urlsplit(target)`, only `.path` and `.query` are used), check in
    `serve.py:127-136`.
  - Risk: small, because `Host` is checked in `serve.py:122-125`. But strict refusal on garbage input is broken.
- **L-2 (Low, interface). Tables are cut at a width of 1280–1366.**
  - What is seen: the hash column in "Status and journal" and "Case" is cut, and so are the right columns of the
    "Observed prices in the window" table of F4.
  - Evidence: `run_demo/status_1280.png`, `userpath/A04_investigation_with_volume_margin.png`,
    `userpath/A07_case_after_add.png`.
- **Info**
  - The banana refusal shows the internal field name ("field product: choose a product").
  - A refused step also has the "Add to case" button.
  - The F5 claim text has a grammatical agreement error in Russian (the noun "percent" after "5" is not inflected).
  - In F4, the outcome "flat up" for a product price +1.91% with dead zone 1 has an unclear meaning.
  - `run_demo.bat` opens the system browser (`start ""`) on the desktop of a shared machine.
  - In the case, the hash of the F3 step is written without the `sha256:` prefix; the other steps have it.
  - On full navigation by an `a.go` link the theme falls back from `light` to `auto`: `wb_href` does not pass it.

## Not checked

- A manual walk in a normal browser window (see "What the automated path does not prove").
- The "Monitoring" tab of the top menu. The Uzbek language. The dark theme.
- A repeat of the full pytest without the memory shortage: a new heavy run was not allowed.
- F9 conditions that need the closed W2 set (only the Director has it).
- `mc_demo.check` and pytest ran from `lab\venv`, not from the `.venv` created by `run_demo.bat`.

## Evidence files (`market-command/evidence/qa/04A/`)

- `manifest_check_before.txt`, `manifest_check_after_pytest.txt`: manifest check before and after pytest.
- `logs/`: `heavy.py` logs `ag04_run_demo`, `ag04_demo_check`, `ag04_userpath`, `ag04_tamper`.
- `pytest/`: `ag04_pytest_full.log`, `pytest_junit.xml`.
- `run_demo/`: `status.html`, screenshots of the status page, output of the bat file.
- `userpath/`: A/B/C/D screenshots, screen texts, `case.html`, `case.json`, `case_after_demo.json`, `runs.jsonl`,
  `server.log`, `F9_garbage_input.json`, `results.json`.
- `tamper/`: results of the tampering check.
- `userpath.py`, `tamper.py`, `retry_heavy.sh`: the reviewer's scripts. `userpath.py` and `tamper.py` were later
  restructured for the strict lint profile of new code (annotations, smaller functions, narrower exception lists),
  without changing the requests, checks or texts. The versions that produced this evidence are in the commit
  "QA 04-A: independent Windows check of snapshot 674cacf298, with evidence".

Absolute paths of the working directory are replaced with `<WS>`, the user name with `<USER>`, the machine name with
`<HOST>`.
