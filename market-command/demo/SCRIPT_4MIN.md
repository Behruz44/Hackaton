# Demo walkthrough: four minutes, six steps

Prepared for showing to the jury. No numbers are written into this file: every number is read from the screen, and
a key in square brackets, such as `[step1_signal.p_adjusted]`, says where it is recorded. The key is a path inside
`evidence/mvp/demo/script_numbers.json`; that file is written by `python3 scripts/demo_script_numbers.py` through
live calls of `mc_mvp` functions on the data snapshot (the file also records the sha256 of the snapshot and the
repository HEAD). To check that the file is fresh: `python3 scripts/demo_script_numbers.py --check`.

Launch: `python -m mc_demo.serve --port 8765`, address `http://127.0.0.1:8765`, language RU. The addresses below
are workstation addresses (`/view/workbench?...`); they always work. In demo mode the same step also opens with
`w.fn=demo&w.step=N` (N is the step number). The product of the walkthrough is "Wheat bread from first-grade
flour", the input is "First-grade wheat flour", real Statistics Committee prices (dataset 1329). Windows and
numbers are chosen by a rule in the code (`choice_rule` in the numbers file), not picked for a nice answer.

Screen names, buttons and captions are English renderings of the Russian interface; the spoken text is given in
English translation.

| Step | Time | What to click | What appears | What I say |
|---|---|---|---|---|
| 1. Price signal | 0:00–0:35 | Open `w.fn=screen&w.in=flour_first&w.out=bread_first&w.from=<start>&w.to=<end>`, where the window is `[step1_signal.request]` | Status "signal"; Holm-adjusted p `[step1_signal.p_adjusted]`, family size `[step1_signal.family_size]`, months in the computation `[step1_signal.n_months_used]`; caption "Signal for investigation, not evidence of a violation"; a badge saying that the series were viewed before the procedure was declared | "This is the result of screening on real prices. I call it a signal, not evidence: it says the pair is worth analysing. I saw the data before the procedure was declared, so this is an application of the method, not a test of it. Screening power is low; I will come back to it at the end." |
| 2. Investigation | 0:35–1:20 | Open `w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=<end>`, where `<end>` is `[step2_investigation.request.end]` | "REAL DATA" badge; change in the product price `[step2_investigation.retail_price_change_pct]` and in the input price `[step2_investigation.input_price_change_pct]`; status `[step2_investigation.status]`, number of live hypotheses `[step2_investigation.alive_hypotheses]`; blocks "Remaining hypotheses" and "What data is needed" | "The system gives no definite conclusion about sellers' conduct, and this is intentional: the input price is a proxy for costs, not the costs themselves. Instead it names the hypotheses that remain and the data that would separate them. The analyst has sales and margin data; the system does not." |
| 3. Analyst's data | 1:20–2:05 | On the same page switch on "sales volume" and "margin share", enter the start and end of the window `[step3_specialist_data.entered]` (address: `...&w.volume=1&w.volume0=<start>&w.volume1=<end>&w.margin=1&w.margin0=<start>&w.margin1=<end>`) | The entered changes `[step3_specialist_data.entered_changes]`; the core declines (`[step3_specialist_data.refusal_kind]`; no definite answer is given on real data); next to it the observed product price `[step3_specialist_data.observed_price]` and input price `[step3_specialist_data.observed_input_price]` from the snapshot | "I enter my own numbers. The system recomputes them with the same functions as the core, but on real data it gives no answer and says so directly, and next to it keeps what was actually observed in prices. What was entered is kept apart from what was observed." |
| 4. Claim check | 2:05–2:50 | Open `w.fn=claim&w.c.text=<text>`, where the text is `[step4_claim.text]`; click "Check". Move for the jury: ask the jury to dictate their own claim about a catalogue product and months, and type it into the "Claim text" field (after coming from the pair page the text overrides the link values; if the product or periods are not in the text, a "not from the text" mark is shown next to them) | Parsed fields with the matched fragments of text (`[step4_claim.fields]`), the recomputed value `[step4_claim.recomputed_pct]`, the verdict `[step4_claim.verdict]` | "This is a claim as a news item would put it. The system parses the text into fields, shows what it understood and recomputes from the data. The verdict is definite but within limits: it checks the number, not the cause. If you have a claim of your own, dictate it, I will type it in, and you will see what the system understood and what it did not." |
| 5. Case file | 2:50–3:20 | Open `w.fn=case`, tick the steps of the walkthrough, click "HTML" (`/case.html`) and "JSON" (`/case.json`) | The case file with all steps `[step5_case.steps]`, the case hash `[step5_case.bundle_sha256]`, the caveats of each step | "Everything I have just shown is collected into one case file. Each step has its own hash and a link to the source. I can hand this case file to a person who has not seen the screen." |
| 6. Limits | 3:20–4:00 | Open the "Quality and limits" tab (block "Closed final evaluation") | Result `[limits.closed_evaluation_1_0.overall]`; unmet criteria `[limits.closed_evaluation_1_0.failed]`; upper bound of missed alarms `[limits.closed_evaluation_1_0.missed_alarm_upper_95]` against the threshold `[limits.closed_evaluation_1_0.missed_alarm_threshold]`; cost difference `[limits.closed_evaluation_1_0.cost_difference_mean]` | "Now what the system cannot do. The closed evaluation of core 1.0 ended with FAIL on two criteria: missed alarms outside the declared families and cost against the baseline strategy. Screening power is low: among the points without lowered noise, none confirms reaching the target power (`[limits.f3_power.points_without_lowered_noise_below_target]` of `[limits.f3_power.points_total]`); the windows of the dataset are shorter than needed. The system does not establish guilt." |

Total for the six steps: 4:00. There is no time reserve, so if there is a delay, step 5 is cut down to showing
`/case.html`.

## Mandatory caveats (say them aloud, do not skip)

1. A signal is not evidence of a violation. It is a reason for investigation.
2. The closed evaluation of core 1.0 is FAIL on two criteria: `core_out_of_family_missed_alarm` and `core_cost`
   (`[limits.closed_evaluation_1_0.failed]`, source `evidence/w2/final_decision_1_0.json`).
3. The power of F3 screening is low. Reason: the dataset window is no longer than 70 months, and the target power
   `[limits.f3_power.target_power]` is not reached without lowered noise in the recorded measurements
   (`[limits.f3_power.reason]`, source `evidence/mvp/screening/power_by_length.json`).
4. The input price is a proxy for costs. There is no definite conclusion about sellers' conduct on real data.
5. The data were viewed before the procedure was declared (`[step1_signal.viewed_before_declaration]`): this is an
   application, not a test.

## Fallback when a step fails

General fallback: the backup video `MARKET_COMMAND_demo_backup_18c6f7539c.mp4` (3:01, 1920×1080, no sound; handed
over as a separate file, not stored in git). It records the real work of demo mode (steps 1-6 and `/case.html`) on a
server without network; how it was recorded and checked: `evidence/mvp/demo/video/manifest_18c6f7539c.json`,
scripts `scripts/record_demo_video.py` and `scripts/build_demo_video.py`. Also the screenshots in
`evidence/w6/screens/`.

| Step | If it did not open | What I do |
|---|---|---|
| 1 | the F3 page does not respond | Workstation address `w.fn=overview` (overview of all pairs): the same pair and the same status are there; then the video, the fragment of step 1. |
| 2 | the F4 page does not respond | `w.fn=overview` -> "Investigate this pair"; then the video. As a last resort I read the numbers from `evidence/mvp/demo/script_numbers.json` (`step2_investigation`). |
| 3 | the core answered differently from the record | This is not a failure: I show what is on screen and compare it with `step3_specialist_data`. If the form does not accept the numbers, the address with the `w.volume*`/`w.margin*` parameters from the table. |
| 4 | the text was not parsed (including the jury's claim) | Say: "The system did not understand this wording and states directly what it did not understand; this is a deliberate refusal, not guessing. I set the fields by hand, the check runs on them, and the edit is marked as mine." Then enter the fields by hand: `w.fn=claim&w.c.product=...&w.c.period_a=...&w.c.period_b=...` (values from `step4_claim.fields`). |
| 5 | the case file was not assembled | Open the `/case.html` saved in advance (save it before the demo) or read `step5_case` from the numbers file. |
| 6 | the tab did not open | Read `evidence/w2/final_decision_1_0.json` and `limits` from the numbers file; say caveats 2 and 3 in any case. |

## Before the demo

1. `python3 scripts/demo_script_numbers.py --check`: the numbers file matches a live recomputation.
2. Go through steps 1-6 at the workstation addresses, open `/case.html` in advance and save a copy.
3. The server does not use the network; the demo works without internet.

## Not verified

Timing is estimated from the amount of speech; no live run with timing and a jury has been held. Demo mode
`w.fn=demo&w.step=1..6` is merged and was checked independently (36 of 36 checks). The backup video was recorded
at revision 18c6f7539c.
