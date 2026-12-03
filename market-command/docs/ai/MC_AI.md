# MARKET COMMAND architecture: the AI layer (mc_ai)

Principle: **the AI extracts, rules decide, a person confirms.** The model only proposes document or claim fields,
each with a verbatim quote. mc_ai rules check the quote, the number and the EV schema. The specialist confirms or
corrects. Only EV (`mc_mvp/evidence.py`) computes a status; mc_ai never produces statuses. `mc_core` and `mc_mvp`
do not import `mc_ai` (checked by a test).

```
document text ──► Extractor ──► proposed fields {path, value, unit, label, quote}
                   │ ClaudeCliExtractor (claude -p, source = ai_live)
                   │ RecordedExtractor  (data/ai_recorded, source = ai_recorded)
                   │ ManualExtractor    (specialist input, source = manual)
                   ▼
             mc_ai.fields rules: allowed path → quote verbatim in text → number/date/month in quote equals
             value → EV sub-schema   ⇒ accepted / rejected (reason_code + reason_ru)
                   ▼
             specialist: accept / reject / correct   (mc_ai.pipeline.confirm)
                   ▼
             EV document (fields carry source, source_span, doc_ref) ──► mc_mvp.evidence.check_claim ──► status
```

## Modules

| Module | Purpose |
|---|---|
| `mc_ai/extractor.py` | `Extractor` interface (`extract_document(text, meta)`, `extract_claims(text)`); `ClaudeCliExtractor`, `RecordedExtractor`, `ManualExtractor`, `FallbackExtractor` (live → recorded), `get_extractor(mode)` |
| `mc_ai/fields.py` | allowed field paths per document kind, field check, EV document assembly, validation against `mc_mvp/schemas/evidence_case.schema.json` |
| `mc_ai/textcheck.py` | quote lookup; numbers "1 234,5", "1234.5", "12,5%" = 0.125; dates and months (Russian, Uzbek Latin) |
| `mc_ai/prompt.py` | model prompts and the answer schema; `PROMPT_VERSION` (documents), `CLAIMS_PROMPT_VERSION` (statements) |
| `mc_ai/statement.py` | statement -> claims: `extract_claims` (recorded / live / rules), F5 form and EV claim by the rules, `confirm_and_check`, journal params |
| `mc_ai/evaluate.py` | statement parsing evaluation by runs (`--run`): `record` (one real call per labelled statement), offline `score` against the rule parser -> `docs/ai/eval_*.json`; see `docs/ai/EVAL.md` |
| `mc_ai/pipeline.py` | interface function: `propose` → `confirm` → `check` |
| `mc_ai/record.py` | `python -m mc_ai.record`: records real model answers for the demo documents |
| `mc_ai/screen.py` | logic of the AI document input (M3): `Inbox` (operator folder), `read_document` (text or PDF), `document_meta`, `parse_manual`, `propose` (recorded / manual / live with the operator flag), `confirm_and_check`; flat journal params |
| `mc_ai/pdftext.py` | text layer of a PDF, standard library only (Flate streams, object streams, ToUnicode CMaps); scans are refused with `no_text_layer` |
| `mc_ai/bench.py` | `python -m mc_ai.bench`: live mode timing and timeout probe; results in `docs/ai/LIVE_MODE.md` |
| `mc_ai/demo.py`, `data/ai_demo_docs/` | texts of documents and statements of companies A/B/C (fictional data; B-D2 and C-D2 are in Uzbek, Latin script) |

## In the product: AI document input (M3)

Workbench function `AI` ("document to check (AI)" in the interface, `wb_fn_ai`), right after `EV` in the menu.

Code in three layers, so a redesign of the screen changes only the markup:
- `mc_ai/screen.py`: inbox, document reading, proposal, confirmation and EV check, journal params;
- `mc_demo/ai_input.py`: request parameters (`parse`) and the screen document (`compute`), JSON types only;
- `mc_demo/workbench.py`: markup only (`ai_form`, `ai_result`, `ai_quote`).

- **Documents come from the operator's inbox folder**: `python -m mc_demo.serve --ai-docs <folder>` (default: the
  demo documents `data/ai_demo_docs`). The server stays GET-only with whitelisted parameters. The browser sends
  only a file name (`w.a.doc`), and that name must be in the listing of the folder: plain `.txt` / `.pdf` files
  directly in the folder; no subfolders, links, paths or `..`. A file the folder index (`index.json`) does not
  describe needs a company (`w.a.co`) and a document kind (`w.a.kind`) chosen from lists.
- **Modes** (`w.a.mode`): `recorded` (default), `manual` (`w.am.text`: `path = value | quote; ...`, quote
  optional), and `live` only when the operator starts the server with `--ai-live`. Without the flag the live
  button is not shown and `w.a.mode=live` is refused with 400. A live proposal is made once per document text and
  metadata in the server process; page reloads reuse it.
- **Proposal on screen:** accepted fields with value and quote, fields rejected by the rules with reason code and
  text, warnings. The specialist rejects or restores fields (`w.a.rej`: numbers of accepted fields) and confirms
  (`w.a.ok=1`). The confirmed document replaces the document with the same doc_id in the EV demo case;
  `evidence.check_claim` runs on the claims of its company and the screen shows status, status reasons and
  missing items per claim.
- **Journal** (`demo/journal/runs.jsonl`, function `AI`): `mode`, `live_allowed` (the operator flag), `source`,
  `model`, `prompt_version`, `doc_id`, `file`, `doc_sha256` (document text), `file_sha256` (file),
  `answer_sha256` (verbatim model answer, or canonical JSON of manual input), `fallback`, counts, and after
  confirmation `ready_for_ev`, `rejected_by_specialist` and `statuses`.

### Quote markup and its check

A quote of a document on a page is an element with class `quote` carrying the sha256 of the document text and
the place of the fragment:

```
<span class="quote" data-doc="<sha256 of the text>" data-at="<start>" data-len="<length>">verbatim fragment</span>
```

- `start` and `length` are 0-based character offsets (Unicode code points) in the text that
  `mc_ai.screen.read_document` returns (UTF-8, LF line endings; for a PDF, the extracted text layer).
  `mc_ai.textcheck.quote_span` finds them: the quote matches the text after whitespace normalization, and the
  span covers the source characters verbatim. The whole document text is shown the same way (`<pre class="quote">`).
- `mc_demo.check` (`check_quotes`, called by `check_fragment`) reads every inbox document again, extracts its
  text and keys it by sha256. Digits inside a quote element are allowed only when the shown text equals
  `text[start:start + length]` of that document. Otherwise there is a violation: a quote without the three
  attributes, an unknown document, a different text at that place (for example a changed digit), or markup
  inside the quote. Tests: `mc_demo/tests/test_workbench_ai.py`.

## In the product: company statement -> claims (AIS)

Workbench function `AIS` (`wb_fn_ais`), right after `AI`. The principle is the same: AI extracts, the rules decide,
the specialist confirms. Three layers again: `mc_ai/statement.py` (logic), `mc_demo/ais_input.py` (request parameters
and the screen document), `mc_demo/workbench.py` (markup only: `ais_form`, `ais_result`).

- **Input.** A demo statement of the EV case (`w.s.demo`: A-S1, B-S1, C-S1) or pasted text (`w.s.text`, up to 2000
  characters, no control characters), language `w.s.lang` (ru | uz). GET-only, whitelisted parameters as everywhere.
- **Extraction** (`mc_ai.statement.extract_claims`). Every claim has fields with verbatim quotes: `text_ru` (the
  claim phrase), `type`, `metric.value` with its unit (`ratio` for percentages, `UZS/kg`, `UZS`),
  `metric.operator`, `metric.period.from/to` (only months named in the text), `metric.product`, `geography`. Every
  field passes `mc_ai.fields` (quote verbatim in the text, number in the quote). Modes (`w.s.mode`):
  - `recorded` (default): a recorded real model answer (prompt `mc_ai-claims/4`; records for A-S1, B-S1, C-S1 in
    `data/ai_recorded`, run log `RUN_LOG_claims4.txt`);
  - `live`: only with the operator flag `--ai-live`; on a CLI failure the recorded answer, with `fallback`;
  - no record for the text: the rule parser `mc_mvp.claims_text` proposes the fields (`source = rules`,
    `fallback.code = no_record`); `rules` asks it directly.
- **Rules after the specialist's confirmation** (`w.s.rej`, `w.s.ok=1`, company `w.s.co`):
  - *market context* (`mc_mvp.claims_live`, the frozen engine on the siat.stat.uz snapshot): the rules build the
    F5 form. Product: the rule parser on the claim text (for example "flour" without a grade stays empty: two flour grades in the
    catalog). Months: `period.to` is A, `period.from` is B, else the rule parser on the claim text. Direction and
    magnitude: from the sign and unit of the value. Qualifier: from the operator, except `cost_pass_through`, whose
    `>=` is the EV bound and not a qualifier of the stated price change (qualifier "about"). A named place outside the snapshot
    regions blocks the check (`geography_outside_snapshot`). With a field missing the check does not run; the page
    links to F5 with the derived fields filled, where the specialist completes the rest;
  - *documents* (EV): the claim takes the evidence plan of the company's case claim of the same type and subject
    (`required_evidence`, metric name, tolerance); value, operator, text and named months come from the statement;
    `evidence.check_claim` gives the status. No plan for the type and subject: `no_evidence_plan`; no company:
    `no_company`; rule-parser claims have no type: `no_type`.
- **Journal** (function `AIS`): `mode`, `live_allowed`, `lang`, `source`, `model`, `prompt_version`, `text_sha256`,
  `answer_sha256`, `fallback`, number of claims; after confirmation `company`, `rejected_by_specialist`, `market`
  and `ev` outcomes per claim.

The demo statements name the period of the EV case explicitly (2025-10 to 2026-10, as in
`docs/case_design/CASE_PACK.md`); numbers and meaning are those of the case.

| Demo statement | Claims (recorded answer) | EV status | Market check |
|---|---|---|---|
| A-S1 | bread price +10% explained by costs; flour +12.5%; gas and electricity +20%; markup in sums unchanged | supported; supported; no_evidence_plan; no_evidence_plan | bread: runs, `refuted` (the snapshot gives about +1.9% for bread); others: product not determined |
| B-S1 | price +9.6% explained by costs; supplies -30%; flour about +11% | no_evidence_plan; contradicted; supported | not run: product not named or not determined |
| C-S1 | own price +10.4%; demand +15%; bread in "our city" about +10% | no_evidence_plan; insufficient_data; insufficient_data | not run: product not named; the city is outside the snapshot |

## Claude Code CLI call (final command)

Flags were checked against `claude --help` of the installed version **2.1.334 (Claude Code)** on 2026-12-02:

```
claude -p --output-format json --json-schema <answer schema> --system-prompt <mc_ai prompt> \
       --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands --no-session-persistence \
       [--model <model>]
```

- **Input and output.** The document text goes through **stdin**. The answer is the CLI JSON envelope; its
  `result` holds the model answer that follows `--json-schema`. The answer is parsed with `Decimal` only
  (`parse_float=Decimal`).
- **Isolation:**
  - working directory: an empty temporary `market-command/.mc_ai_tmp/<uuid>/` inside the project, removed after
    the call (listed in `.gitignore`); `TEMP`/`TMP` of the process point there too;
  - `--tools ""`: built-in tools disabled (no file reads, commands or web access);
  - `--strict-mcp-config` without `--mcp-config`: no MCP servers are loaded;
  - `--setting-sources ""`: user, project and local settings are not loaded;
  - `--disable-slash-commands`: skills and commands disabled;
  - `--no-session-persistence`: the session is not saved.
- **Why not `--bare`.** With `--bare` the CLI accepts only `ANTHROPIC_API_KEY` and does not read the OAuth
  login.
- **Isolation test.** The live test `mc_ai/tests/test_live_isolation.py` (`MC_AI_LIVE=1`) checks that the model
  cannot read a sentinel file inside the project and cannot list the project files.
- **Timeout.** 240 s (300 s in `record`).
- **Errors.** `ExtractorUnavailableError.code` is one of `no_cli`, `no_login`, `no_network`, `timeout`, `cli_error`,
  `empty_answer` (empty CLI output or model answer), `bad_answer` (CLI output or model answer not a JSON object).
  In `auto` mode (`FallbackExtractor`) such an error switches to the recorded answer, and the result carries
  `fallback: {code, message_ru, mode: "ai_recorded"}`.

## Recorded answers

`data/ai_recorded/<key>.json`. The key is the sha256 of: task, prompt version and prompt sha256, input sha256 and
document metadata. Each record holds:
- `model` (from the CLI answer);
- `recorded_utc`;
- `prompt_version`, `prompt_sha256`;
- `input_sha256`;
- `command` (without the prompt and schema text);
- `model_result_text` (the model answer verbatim).
- `cli_stdout` (the CLI JSON answer verbatim: `session_id`, `modelUsage`, `usage`, `duration_ms`,
  `total_cost_usd` and the other envelope fields), `cli_stdout_sha256`, `cli_session_id`.

Records are created only by `python -m mc_ai.record`, that is by real calls; hand-written records are forbidden.

**Provenance.** `python -m mc_ai.record --log <path>` writes a run log; the log of the run that produced the
current records is `data/ai_recorded/RUN_LOG.txt`. It holds the run start and end (UTC), the CLI version, the
number of calls, and per call: id, task, model, call time, input sha256, prompt sha256, sha256 of the verbatim
answer, CLI session id, sha256 of the verbatim CLI answer and the record file. The test `test_every_record_matches_the_run_log` checks every record against it.
When the prompt text changes, no record matches until the answers are recorded again.

## Field check (mc_ai.fields)

Machine `reason_code` values (the interface shows `reason_ru`):
- `unknown_path`;
- `no_quote`;
- `quote_not_in_text`;
- `instruction_in_quote` (the quote is an instruction addressed to the model, see below);
- `number_mismatch`, `date_mismatch`, `month_mismatch`;
- `text_not_in_quote`;
- `schema`;
- `duplicate_path`;
- `rejected_by_specialist`.

Proposal text warnings (`propose(...)["text_warnings"]`, `{code, ref, message_ru}`):
- `instruction_like_text`: the document text contains fragments that look like instructions to the model.

Assembly warnings (`{code, ref, message_ru}`):
- `integrity_block_incomplete`: the block is not passed to EV;
- `series_row_without_month`.

Document schema errors (`{code, path, message}`) use `code = schema_<keyword>`, for example
`schema_required` for a missing `issuer`.

Quote matching normalizes only whitespace, line endings and Uzbek Latin apostrophes (`ʻ ʼ ’` → `'`). A number
without a sign in the quote matches a signed value (for example Russian "decreased by 30%" → −0.30); such a field is
accepted with the interface note "sign from the words of the quote".

Numbers with a multiplier word ("1,2 mln", "5 ming", "10" with the Russian word for thousand, "1,5 mlrd") match the scaled value
and, as before, the bare value.

## Safety

Prompt injection inside a document: a field is accepted only with a verbatim quote and a matching number, and a
quote that looks like an instruction to the model (`mc_ai.textcheck.instruction_markers`, EN/RU/UZ patterns) is
rejected with `instruction_in_quote`; the proposal then carries the text warning `instruction_like_text`. Safety
tests and their results: `docs/ai/SAFETY_TESTS.md`.
