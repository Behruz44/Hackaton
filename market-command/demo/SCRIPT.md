# Four-minute demo script

Preparatory material, not a finished competition solution. The workstation starts with one command and does not go
to the network:

    python -m mc_demo.serve --port 8765

Open `http://127.0.0.1:8765/`. Language RU, light theme. I read numbers from the screen and do not name a single
one from memory. Every screen has a provenance badge at the top: "REAL DATA", "SYNTHETIC DATA" or "FORMAT EXAMPLE".
I name it aloud on every screen.

Screen names, button names and on-screen captions are English renderings of the Russian interface (the current
interface with tabs at the top). The spoken text is given in English translation.

| Time | Screen | Action | What I say |
|---|---|---|---|
| 0:00–0:40 | Monitoring | The page is open on "Monitoring". Show the "REAL DATA" badge and the first line: source, snapshot time, sha256 of the file. Show the index chart and the caption under it. Click the last point of the line: the "Where this number comes from" panel opens on the right, showing the record `jevons_index`; click an input of the computation: the observation with the cell of the source file is visible. | "These are real Statistics Committee prices, dataset 1329. The index is experimental, on open data, not the official CPI: the caption is on the chart, on the table and on every value. Prices are nominal, the 2021 base values are computed. Any number leads to the computation record and to the cell of the source file." |
| 0:40–1:25 | Price pass-through signals | Tab "Price pass-through signals". Show the permanent caption "Signal for investigation. Not evidence of a violation.", the line "The data were viewed before the procedure was declared: this is an application, not a test", the badge and the line "Content hash matches". In the table expand the first pair ("Bread ← First-grade flour"): contribution by lag, episodes, limitations, data needed. | "This is the result of the screening procedure: status, pass-through of rises and falls of the input price, asymmetry, p adjusted for the family of pairs. It is a signal for investigation, not evidence. I looked at the data before the procedure was declared, so this is an application of the method, not a test of it. The input price is a proxy for costs; this is stated in the limitations." |
| 1:25–2:15 | Investigation (real data) | In the expanded pair click "To the analysis of this pair" (or the "Investigation" tab). Read from top to bottom: the caveats block with the dark "REAL DATA" bar; "1 Signal"; "2 Remaining hypotheses"; "3 Limitations" (saffron bar "No definite conclusion: …", remarks of the independent check); "4 What data is needed" (the line about the proxy and the list of measurements). Click another window in the list of months. | "I do not show a definite conclusion about sellers' conduct on these data: costs are measured by a proxy, and such a conclusion would be unproven. Instead there are four steps: the signal, the explanations that remain, the limitations and what data is needed. Costs are measured by a proxy, so it does not rule out hypotheses. Annual windows overlap, prices are nominal, the "product ← input" mapping was declared after the first look at the series. The list of months contains all full windows; I selected nothing by the result." |
| 2:15–3:00 | Investigation (synthetic) | In the "Case" list choose "Retail price rose, wholesale price unchanged": the "SYNTHETIC DATA" badge, the azure result tile "QUESTION RESOLVED within the limitations", the line "Checked by two independent implementations: OK". Then in the "Observations" list choose "sales volume and margin share unchanged (contradicts the declared model)": the terracotta result tile "ALARM". The "To the base case" button returns to the start. | "Here I set the input data myself, so a definite answer is possible, and it is marked as synthetic. The core runs again on every choice; there are no pre-recorded answers. If the observations contradict all declared explanations, that is an alarm: the system says that the model does not describe the data." |
| 3:00–3:25 | Claim check | Tab "Claim check". Show the group "Claims on real data" (if the PROOF ENGINE file is in the repository; otherwise the line "There are no real claims in the repository yet" and a synthetic example), the table "Claim scope: what is claimed and what the data cover", the column "Matches". | "On the left is what the claim states: variable, product, region, period, base period. On the right is what the observations actually cover. If they do not match, a supported verdict is not given. The scope is written and confirmed by a person; the system does not read the text of the claim." |
| 3:25–3:40 | Blind spot | Tab "Blind spot": two runs of the detector check and the preconditions of the guarantee. | "The first run: not enough data; the second: supported. You can see which preconditions were checked by the protocol and which were only declared. The "SYNTHETIC DATA" badge: this is a teaching example." |
| 3:40–4:00 | Quality and limits | Tab "Quality and limits". The first block is "Closed final evaluation": the terracotta FAIL tile and under it the two unmet criteria; the line "protocol … sealed before the run; core frozen …". In the criteria table show the two tinted FAIL rows: missed alarm outside the families (cases, upper bound, threshold) and cost against the baseline strategy. Click the upper bound in the missed-alarm row: "Where this number comes from" leads to `evidence/w2/final_decision_1_0.json`. Do not go through the open sets below (caption "Open sets, before the freeze"). Scroll to the list "What the system does not claim" and show the item about situations outside the declared model. | "This is the closed final evaluation: the protocol was sealed before the run, the core is frozen, the scenarios are new, and the core ran without access to the truth and without network. The result is FAIL on two of the evaluator's criteria. The first is missed alarms when the truth lies outside the declared families: [I read from the screen the number of misses, the number of definite answers, the upper bound and the threshold]. The second is cost: on average the core spends more than the baseline strategy "cheapest first" [I read the difference from the screen]. The other criteria are met, but this is not a claim that there are no errors: each number is cases and an upper bound. Therefore I limit the claim: the system does not claim reliable detection of situations outside the model. The independent checker's criteria and its recomputation are separate; the recomputation is in progress. The system does not establish guilt. The project is work in progress." |

## If asked

- "Change the data." Real data cannot be changed on the page; this is intentional. Any declared pair and any full
  window can be chosen. To show that the result follows the input, switch to the synthetic case: "Measurement
  availability" → "request needed" for costs, "Budget" → "zero", "Observations" → "nothing changed".
- "Why is there no conclusion on real data?" This is my decision: when cost indicators are incomplete, the screen
  shows the signal, hypotheses, limitations and what data is needed instead of a conclusion.
- "Is this the CPI?" No; the caption "Experimental index on open data. Not the official CPI." is on every value and
  chart.

## Fallback without network and without the server

The server does not use the network at all: the page makes no requests to any external address, so turning the
network off does not change the demo. Check with the network off:
`unshare -n python -m mc_demo.offline --out evidence/w6/demo_offline.json --shots evidence/w6/screens`.

If the server itself does not start:

1. Screenshots of every screen are in `evidence/w6/screens/` (widths 1280 and 1920). Go through them in the order
   of the table: `monitor`, `signals`, `investigation_real_*`, `investigation_conduct_*`, `proof`, `blindspot`,
   `limits` (in Uzbek: `limits_uz`).
2. Static report without a server: `python -m mc_report.report handoffs/w6/bundle.json -o /tmp/mc_report_out`, open
   `/tmp/mc_report_out/report.html`. A ready copy: `evidence/w6/report_fixture/report.html`.
3. If "Monitoring" says a synthetic sample is shown, the files from `demo/real/source.json` were not read; the
   other screens work.

Check before the demo: `python -m mc_demo.check --sample 12` (about a minute) prints PASS and the number of numbers
checked.
