# MARKET COMMAND analyst workstation: demo

This is preparatory material for a demo, not a finished competition solution. The screens show real prices from
the Statistics Committee and one synthetic teaching case; which is which is stated on every screen by a badge:
"REAL DATA", "SYNTHETIC DATA" or "FORMAT EXAMPLE" (invented values, no real result). The four-minute demo script
with exact actions is `demo/SCRIPT.md`. The Uzbek interface text was written by the code author and awaits review
by a native speaker.

Screen names and on-screen labels in this file are English renderings of the Russian interface; they refer to the
current interface with tabs at the top.

## Launch

From the repository root (`market-command/`), with one command:

    python -m mc_demo.serve --port 8765

The server prints the address `http://127.0.0.1:8765/`; open it in a browser. The server listens only on
127.0.0.1 and needs no internet: the page makes no requests to any external address. The `jsonschema` package is
required; the launch was checked on Python 3.13 and not on other versions.

By default "Monitoring" reads the Statistics Committee data described in `demo/real/source.json` (the index, the
flat price file, the basket declaration, the audit, and the data handoff with the index computation). If these
files cannot be read, the screen switches to the synthetic sample `demo/sample/` and says so. To force it:

    python -m mc_demo.serve --port 8765 --data demo/sample

Files of other components are read as they are; their code is not imported: price pass-through signals from
`handoffs/w9/*.json` (or `--signals file.json`), real PROOF ENGINE claims from `handoffs/w4/real_claims*.json`
(or `--claims file.json`, may be repeated). The `content_hash` of the signals file is recomputed, and the result is
shown on screen.

## Screens

| Screen | What it shows |
|---|---|
| Monitoring | Price index by basket and prices by product on Statistics Committee data; what the index is not; data audit; source, snapshot and sha256 always on screen |
| Price pass-through signals | Table of pairs "product ← direct input": status, CPT⁺, CPT⁻, asymmetry, adjusted p, number of months of input rise and fall; expanding a pair shows the contribution by lag, episodes, text, limitations, data needed. The caption "Signal for investigation. Not evidence of a violation." is permanent. Reads the signals file of the screening component (`handoffs/w9/*.json`, format `mc_screen.signal/0.1`) and recomputes `content_hash`; while there is no file, a format example with invented values |
| Investigation | On real data: signal → remaining hypotheses → limitations → what data is needed, with no definite conclusion about sellers' conduct. Real "product - direct input" pairs over all full annual windows, and a synthetic case. Step by step: observations → explanations → measurements → result → what could help get an answer. Live recomputation |
| Claim check | PROOF ENGINE verdict: "what is claimed" against "what the data cover" (claim scope), computations, axes, limitations, assumptions. Real claims are read from `handoffs/w4/real_claims*.json` together with the real case from `handoffs/w3/real_*.json`; while they are absent, a synthetic example |
| Blind spot | Both BLINDSPOT runs: the current verdict and the previous one, the preconditions of the guarantee |
| Journal | Hash chain of the current investigation and of the end-to-end bundle; a note that the journal was reconstructed by the assembler |
| Quality and limits | Measured quality ("open sets, not the final evaluation"; numbers only from the evaluation file), when an answer is possible within the declared model, what the system does not claim |

Every number on screen can be clicked: a "Where this number comes from" panel opens on the right with the record,
the computation from the registry, inputs, parameters and hash. An index value leads to the computation record in
the data handoff and further to the input prices. The "Source IDs" button shows the source identifier next to every
number. Language (RU / UZ) and theme are at the top right. Any state can be opened by a link from the address bar.

## What to say honestly, in any scenario

- On real prices the system almost always declines to conclude, and this is the main result of the demo: store
  prices cannot tell whether sellers' conduct has changed. The summary over all windows is on the "Investigation"
  screen.
- A definite conclusion "sellers' conduct has changed" is never shown on real data: instead there is a signal, the
  remaining hypotheses, limitations and what data is needed.
- Costs in the real cases are measured by a proxy (stop condition `proxy_limited`): the store price of the input.
  Noise is declared as an assumption; the pair mapping and the model were written down after the first look at the
  data. This is an application of the method, not a test of it.
- The verdict does not establish the causes of a price change and does not assess the conduct of specific sellers.
- The index is not the official CPI: no weights, stores only, national average.

## Showing it

Four minutes, exact actions, a fallback without the server: `demo/SCRIPT.md`. What to say honestly in any demo is
written above. The index is captioned everywhere "Experimental index on open data. Not the official CPI."; prices
are nominal, annual windows overlap, the 2021 base is computed, and the "product ← input" mapping was declared
after the first look at the series.

## If the jury asks "change the data"

- **Real data cannot be changed on the page, and this is intentional.** Any declared pair and any full window can
  be chosen; the core runs again on every choice, and there are no pre-recorded answers.
- **To show that the verdict follows the data**, switch to the synthetic case (item 6): there the viewer closes
  access to a measurement, cuts the budget, adds noise or substitutes a contradictory observation. Each time the
  line "Checked by two independent implementations" is visible.
- **If asked for arbitrary numbers**: the page accepts only a choice from the declared list; no numbers, files or
  JSON. A new variant is added to `demo/cases/<name>/case.json` (see below) and appears after the server restarts;
  the check `python -m mc_demo.check --sample 12` takes about a minute.
- **If asked for another product**: the "product - direct input" pairs are declared in advance in
  `mc_model/real_pairs.json`; a pair cannot be added during the demo, as that would be selection after looking at
  the data.

## If something fails

- **The page does not open.** Check that the server is running and the port is free:
  `python -m mc_demo.serve --port 8766`.
- **"Monitoring" says a synthetic sample is shown.** The files from `demo/real/source.json` were not read; the
  reason is written next to it. The other screens work.
- **A screen shows "Bundle not received" or "REFUSAL" in the line of the two checks.** This is not a demo failure:
  the core or the checker refused on this input, and the reason is on screen. Go back to another window or to the
  base case.
- **The server does not start at all.** The fallback is a static report that opens as a file without a server:

      python -m mc_report.report handoffs/w6/bundle_real.json -o /tmp/mc_report_out

  and open `/tmp/mc_report_out/report.html`. A ready copy is in `evidence/w6/report_real/report.html`.
- **To make sure everything is intact before the demo:** `python -m mc_demo.check --sample 12` (about a minute)
  prints PASS and the number of numbers checked. Full check of all variants and windows: `python -m mc_demo.check`.

## How to add a synthetic case

1. Create the directory `demo/cases/<name>/` (lowercase Latin letters, digits, underscores).
2. Put a `case.json` into it following `demo/cases/conduct/case.json`:
   - `scenario_id`, `title` and `summary` in `ru` and `uz`, without digits: numbers on screen come only from
     records;
   - `observed`: pairs of values (base period, current period) for the four variables of the declared model;
   - `controls.availability`: for each measurement, a list of allowed availability values; the first is the base;
   - `controls.budget`, `controls.observations`, `controls.noise`: lists of variants with the key `key` and the
     name `title`; the first variant is the base. Observation variants replace the pairs of variable values.
3. Write the core input for the base variant: `python -m mc_demo.cases --write-input demo/cases/<name>`.
   The file `input.json` is the core input in the format of `mc_model/README.md`; a test checks it against the case
   description.
4. Check: `python -m mc_demo.check --sample 12` and `python -m pytest mc_demo -q`. Every combination of values must
   produce a bundle that passes both checkers; combinations on which the checkers disagree are not included in the
   lists (see `evidence/w6/checker_disagreement.json`).

Real cases are not added this way: pairs and windows are set by `mc_model/real_pairs.json`, and the input is built
by `mc_model.real_case`.

## Offline check and screenshots

    unshare -n python -m mc_demo.offline --out evidence/w6/demo_offline.json --shots evidence/w6/screens

The command runs in a network namespace that has only the loopback interface; outside such isolation it refuses to
run. If the environment has a headless browser, it takes screenshots at widths 1280 and 1920, repeats the viewer's
actions (synthetic case, real case, the "where from" panel on monitoring) and checks the numbers in the rendered
page tree.
