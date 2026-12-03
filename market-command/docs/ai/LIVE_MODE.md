# mc_ai live mode: response time and timeout behaviour

Measured on 2026-12-02 07:37:51Z - 07:43:08Z with `python -m mc_ai.bench --rounds 3 --probe-timeout 3`.
Machine: the project's Windows 11 laptop, one call at a time, nothing heavy in parallel (free RAM 2.5 GB before
the run). Claude Code CLI 2.1.334, model claude-opus-5-5 (default model of the account; every call reported it).
Full report: `docs/ai/live_bench_2026-12-02.json` (every call: start time, wall time, CLI `duration_ms`).

Call: the final `claude -p` command of `docs/ai/MC_AI.md` (JSON output, answer schema, no tools, no MCP, no
settings, empty working directory), document text through stdin.

## Response time

27 calls (3 rounds x 6 documents and 3 statements), **27 succeeded, 0 failed**.

Wall time = process start to exit (what the screen waits); CLI time = `duration_ms` reported by the CLI.

| Set | Calls | Min, s | Median, s | Max, s |
|---|---|---|---|---|
| all, wall time | 27 | 5.8 | 11.4 | 17.7 |
| documents, wall time | 18 | 5.8 | 11.8 | 17.7 |
| statements, wall time | 9 | 6.7 | 9.1 | 16.5 |
| all, CLI `duration_ms` | 27 | 4.2 | 10.2 | 16.4 |

Per document (wall time, 3 calls each):

| Id | Kind | Chars | Min, s | Median, s | Max, s |
|---|---|---|---|---|---|
| A-D1 | cost breakdown | 1075 | 14.9 | 16.1 | 17.1 |
| A-D2 | invoice series | 638 | 10.9 | 11.4 | 11.9 |
| A-D3 | cost breakdown (with prices) | 1160 | 16.4 | 17.2 | 17.7 |
| B-D2 | invoice series, Uzbek | 778 | 11.6 | 12.4 | 13.3 |
| B-D3 | supply contract | 548 | 6.2 | 6.3 | 6.6 |
| C-D2 | supply contract, Uzbek | 478 | 5.8 | 5.8 | 7.0 |
| A-S1 | statement | 308 | 9.1 | 10.3 | 16.4 |
| B-S1 | statement | 290 | 9.0 | 14.9 | 16.5 |
| C-S1 | statement | 271 | 6.7 | 7.3 | 7.4 |

Time grows with the number of fields to extract (cost breakdowns with 30+ fields are the slowest), not with the
text length alone. About 1-1.5 s of each call is CLI start-up (wall time minus `duration_ms`). The two record runs
of the same day (9 calls each, `data/ai_recorded/RUN_LOG.txt` and `board/logs/AG02_ai_record_v3.log`) fall in the
same range: 5.2 - 20.0 s.
The statement records in use now come from a later run with prompt `mc_ai-claims/4`
(`data/ai_recorded/RUN_LOG_claims4.txt`, 3 calls, 0 failures); the bench above measured the earlier statement
prompt, the document prompt `mc_ai-prompt/2` is unchanged.

## Timeout

Timeout probe: document A-D3 (the slowest), timeout 3 s.

| Check | Result |
|---|---|
| live call (`ClaudeCliExtractor`) | `ExtractorUnavailableError`, code `timeout`, interface message "Claude Code CLI did not answer in 3 s" (in Russian), raised after 3.04 s |
| auto mode (`FallbackExtractor`) | recorded answer, `fallback: {code: timeout, mode: ai_recorded}`, 34 fields accepted, 3.07 s in total |
| CLI process | killed: the number of running `claude.exe` processes was the same before the call, after it and after the auto-mode call (8 = other sessions on the machine) |

`subprocess.run(timeout=...)` kills the CLI process on timeout; the empty temporary working directory is removed
in `finally`. No record is written for a failed call.

## Settings for the screen

- Default timeout: **240 s** (`DEFAULT_TIMEOUT_S`; `record` uses 300 s). The slowest observed call is 20 s, so
  the margin is over 10x; a lower value (60 s) would still cover every observed call 3x.
- The screen should show a waiting state for up to ~20 s per document in live mode.
- Without network, login or CLI the live mode falls back to recorded answers with an explicit `fallback` (codes
  in `docs/ai/MC_AI.md`); recorded and manual modes never start the CLI (tests `mc_ai/tests/test_screen.py`).

## Reproduce

```
python -m mc_ai.bench --rounds 3 --probe-timeout 3 --out <path>.json
```

Real calls (about 5 minutes for 3 rounds); one heavy process at a time, at least 1.5 GB of free RAM.
