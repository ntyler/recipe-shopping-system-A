# Phase 2E.1 • Offline reproduction

Read the [readiness decision](../../../../docs/food-rule-assessment-phase-2e-1.md) before interpreting the artifacts. All provider calls here were simulated. The original [corpus](../corpus.py), [digest](../editorial.sha256), [v2 outputs](../corrected/) and [Phase 2E estimates](../plans.json) are unchanged. The old approval strings and ledger format are obsolete.

## Recheck locally

Run from the project root using the existing test environment. No server, personal data, production credentials or provider calls are needed.

```powershell
$python = ".\.venv\Scripts\python.exe"
$here = "tests/food_accuracy/phase2e"
& $python -IB tests/food_accuracy/run.py
& $python -IB "$here/score_v2.py"
& $python -IB "$here/adjudication.py"
& $python -IB "$here/later_components.py"
& $python -IB "$here/preflight.py"
& $python -IB "$here/experiment.py" --dry-run --plan representative --limit 720 --budget 16
& $python -IB "$here/offline.py" focused
& $python -IB "$here/offline.py" broad
```

The three new audit commands default to comparisons against saved outputs and fail on drift. Optional `--out` destinations differ. Adjudication creates a new directory, later-components writes one new file and preflight writes two new files into an existing directory. Preserve this set. The scripts use isolated application imports or pure fixture data. Tests run on a disposable synthetic copy using the project's existing offline runner. Its network guard excludes browser tests. The SDK tests use intercepted HTTP requests with dummy keys. The 720-call rehearsal uses a constant fake reply to exercise storage, summaries, resume and budget handling. No result from these responses is evidence of model accuracy.

## Files and independent review

* [audit.json](audit.json) gives sample, overlap and disagreement counts.
* [adjudication.csv](adjudication.csv) is the complete crosswalk. [proposals.csv](proposals.csv) contains the eight suggested alternate states only. Both include frozen and observed states. Keep these files away from blinded reviewers. Import all cells as text.
* [blind-review.jsonl](blind-review.jsonl) is a shuffled, outcome-free worksheet containing 665 records. Provide a copy to each independent reviewer. Do not distribute the crosswalk, original key or evaluator outputs with it. Reviewers assess the supplied data and exact terms. They may consult the relevant primary references from [sources.md](../sources.md). Use key to join the separate reviews afterward. No human decisions have been supplied.
* [dish-order.json](dish-order.json) reproduces the five rotations and ablations. [later-components.json](later-components.json) records 55 supplementary questions. Their distinct later witnesses do not change v2 or Option B.
* [option-b.json](option-b.json) is the sole current dry manifest. The approval fingerprint is `f21a9a49fb8a6de3e1037afeef53fcf52f95478bdaa9b2a53129f39b513bae4c`. Its input is the configuration, including the exact schedule and implementation hash. The displayed breakdown and mode are additional metadata outside that hash. Reproduce the fingerprint through the CLI.

### Review instructions

Classify only the supplied evidence and selected option. Distinguish ingredient identity, preparation, uncertainty and contact. Use P for an affirmative in-scope term, M for a conditional possibility, X for contact only, N for no affirmative evidence in the text, U for insufficient information, V for compatible evidence verified in the stated scope, F for a stated preference, R for a requirement matched and A for a missing requirement. Do not treat N as verified absence. A false or missing declaration cannot be ruled out by a synthetic test. Record reviewer_state, evidence_basis, missing_detail and review_needed. Record disagreements before opening the key, resolve independently, and version any approved change separately. Keep all 24 unresolved ingredient probes and the separate unknown dish out of definitive counts.

### Operator controls for a later authorization

No authorization is conveyed by these files. Only the exact current representative configuration can reach the real factory. Before any separately authorized work, check the pinned versions, service tier, current rates and dedicated project controls. The real run directory must be the path returned by Python's `Path.home().resolve()` joined with `pantry-evaluation-` followed by the **full** fingerprint. Do not create the directory manually. The first invocation creates it exclusively. Use only the authorized machine and operator account. Do not start an additional ledger.

The driver requires the live switch, exact approval fingerprint, explicit request limit and budget, and that output path. It uses a dedicated `PANTRY_EVALUATION_KEY` and rejects reuse of matching application or admin keys. The operator must verify the billing project independently. Never put credentials in a file in this repository or a command line.

To stop, create a STOP file in the run directory. In-flight requests may still be charged. Resolve billing discrepancies before clearing STOP and resuming with the same explicit parameters and resume switch. Any pending reservation permanently consumes one slot and its maximum debit. Use the report and compare subcommands described in the [original guide](../README.md) on v2 ledgers only. Do not recreate a missing or corrupted ledger. No automatic retry, refill, extra trial, migration of old ledgers or approval for a changed fingerprint is implied.
