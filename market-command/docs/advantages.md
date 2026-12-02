# MARKET COMMAND: design properties that can be checked

This document lists properties that can be verified in the repository. Quality numbers are in `docs/benchmark.md`,
which is assembled from the evaluation files and not edited by hand.

| Property | How it is done here | Where to check |
| --- | --- | --- |
| What the system says when data are scarce | A refusal is a regular status with a named reason and a minimal list of the missing data | `mc_contracts/README.md`, rules R1-R7, RP |
| Where a status comes from | It is derived from records by formal rules; a mismatch is caught by the validator | `python -m mc_contracts.validate` |
| Who checks the rules | A second implementation written from the text of the specification without access to the validator code | `mc_verify/`, independent checker reports in `evidence/w7/` |
| Who evaluates quality | A separate evaluator; the closed scenarios were sealed with a hash before the evaluation | `protocol/freeze/`, `evidence/w2/` |
| A proxy instead of costs | Recorded as a signal; it does not rule out hypotheses; no definite conclusion is given | rule P1, `mc_model/real_pairs.json` |
| Checking someone else's number | Recomputation plus a check that the data refer to the claimed product, region, period and base | rule C1, `handoffs/w4/` |
| A statement about a detector's quality | An exact computation on a sample with checked preconditions; repeated runs share one error level | rules S1, S2, `handoffs/w5/` |
| A price asymmetry signal | A model with lags, a correction for the number of pairs, a comparison with simple rules, a refusal when there are few decreases | `mc_screen/SPEC.md` |
| Reproducibility | An observation, a computation and a verdict carry a content hash; the journal is a hash chain | `mc_contracts/hashing.py` |
| Real and synthetic data | Labelled in every record and on every screen; a verdict on a mixed basis is marked | field `synthetic`, `data_basis` |

What the solution does not do and does not promise: it does not determine a violation; it does not replace the
official CPI; it does not guarantee the absence of errors. It measures their rate on independent scenarios and shows
the bound.
