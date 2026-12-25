# Food accuracy v2 • Phase 2E

> **Phase 2E.1 supersedes the live instructions and approval hashes below.** Use the [current offline guide](readiness/README.md) and [current representative manifest](readiness/option-b.json). The original plans are historical. The representative case IDs and model set are unchanged. Execution order, scoring and ledger controls changed. No live run is authorized.

Read the [evaluation report](../../../docs/food-rule-assessment-phase-2e.md) and [source register](sources.md) before interpreting a result. This directory is an evaluation fixture. No service imports it. All work here was offline. The optional experiment driver has no authorization to contact a model.

## Reproduce offline

From the repository root on Windows with the project's Python environment and test dependencies installed, run the following PowerShell commands. No API key, application server, production database, extraction task or AI consent change is needed.

```powershell
$python = ".\.venv\Scripts\python.exe"
$fixture = "tests/food_accuracy/phase2e"
& $python -IB tests/food_accuracy/run.py
& $python -IB "$fixture/corpus.py"
& $python -IB "$fixture/score_v2.py" --split dev
& $python -IB "$fixture/score_v2.py" --split held
& $python -IB "$fixture/score_v2.py"
& $python -IB "$fixture/workloads.py"
& $python -IB "$fixture/offline.py" focused
& $python -IB "$fixture/offline.py" broad
& $python -IB "$fixture/offline.py" scale
```

The corpus command emits JSON Lines, 610 checks then 55 whole dishes. The scorer checks [editorial.sha256](editorial.sha256) before execution. To save fresh results add `--out` with a **new** directory. Open the CSV as data with formula evaluation disabled. For a before run, use `--root` with a separate source checkout of `313c2b32` while keeping these v2 fixtures. Never overwrite a benchmark directory. Field and state definitions are in [corpus.py](corpus.py) and [score_v2.py](score_v2.py). The product and dish fields are the inputs. Group, expected, source key, adjudication and rationale are editorial metadata.

* [Original rows](original/cases.csv) and [strata](original/metrics.jsonl) record the unmodified services.
* [Corrected rows](corrected/cases.csv) and [strata](corrected/metrics.jsonl) use the same editorial key. Each JSON line represents one unit or group. A given row enters multiple breakdowns. Never sum overlapping strata.
* [Projections](projections.json) and [scale](scale.json) retain counts, costs and timings. Milliseconds and memory may vary. 17-rule markers follow the position in [matrix17.py](../matrix17.py), beginning at zero. Two disputed markers have been deliberately preserved.
* [offline.py](offline.py) copies tracked sources and test fixtures plus this phase's Python files and digest into system temp, uses a synthetic account and removes application credentials from the test environment. It excludes browser tests. The Python audit hook guards against unintended network calls and writes, with limited Node test helpers allowed. This is for trusted repository code, not security isolation of arbitrary code. Use a disposable environment. Avoid running application tests against a working user data directory. The separate browser tests use the project's Playwright fixtures, a disposable loopback app and fake providers.

## Reproduce the three estimates

```powershell
& $python -IB "$fixture/experiment.py" --plan pilot --dry-run --limit 48 --budget 12
& $python -IB "$fixture/experiment.py" --plan representative --dry-run --limit 720 --budget 16
& $python -IB "$fixture/experiment.py" --plan comprehensive --dry-run --limit 7200 --budget 58
```

Compare the fingerprints with [plans.json](plans.json), which includes the selected case IDs. Dry mode is also the default. It makes no HTTP requests and creates no ledger. For an alternative dry plan the switches are `--models current,mini,nano`, `--prompts ABCDE`, `--count N`, `--trials N`, `--limit N` and `--budget USD`. Changing any setting or the frozen inputs invalidates the previous authorization. The historical legacy model is available for costing and excluded from the proposals.

The sample is stable across models, prompts and repetitions. Eligible Avoid/Review cases are grouped by family and expected outcome, ordered by digest and selected round robin. P, M and X require a conditional flag, with a distinct contact finding for X. N expects no indication in the supplied evidence. U stays outside binary scoring. The provider cannot confirm facts, diagnose risk, determine compatibility or change a rule. Identifiers, targets and author annotations are excluded from provider data except the actual rule terms and public product identifiers. Evidence fields may contain synthetic SKU values, provided options, paths and label text. No user records or hidden model reasoning belong in this experiment.

## Controls for a separately approved run

**No approval has been granted.** The [report](../../../docs/food-rule-assessment-phase-2e.md#live-approval-options) gives the exact approval wording. A fingerprint is a change detector, not user consent. Before any future authorized run confirm model availability, current unit prices, the correct dedicated standard-rate evaluation project, standard service tier, absence of surcharges, current validation code, and its independent spend controls. A changed rate or model requires a new dry plan and approval.

1. Use an isolated process with a dedicated evaluation project key supplied only as `PANTRY_EVALUATION_KEY`. Never pass a secret on the command line. No production billing jobs or profile reads are used. No additional experiments, retries or replacement calls are authorized by the same approval.
2. Retain the approved plan, exact ceilings and fingerprint. The driver also requires `--live`, `--approve` with that fingerprint and `--out` pointing to a new private local directory outside the application. It refuses the production environment key if identical. The operator must verify project isolation. Keep a single directory per authorization. Use persistent local storage with SQLite locking. Do not delete, fork, edit or restore the ledger to spend a budget twice.
3. A committed reservation precedes every attempt. A stopped process can leave a pending row. It is a spent slot at the full bound. To cancel, create an empty `STOP` file in the run directory or interrupt the process. The in-flight request may still be charged. Reconcile the ledger and project usage before any restart. Resume with the same settings, fingerprint and directory plus `--resume` after clearing the stop signal. Previously reserved slots are skipped, including failed ones. A missing ledger, mismatched manifest or lock failure must be investigated. Never start a fresh run to bypass it.
4. Export a local report with `experiment.py report DIRECTORY` or compare matched case/trial pairs using `experiment.py compare LEFT RIGHT` via the same interpreter. Use the same directory twice to compare conditions within one run. JSON includes counts, stages, costs and sanitized pair responses. An interruption has no inferred response or usage. Compare the reserved denominator with returned and valid counts. Missing trials and unmatched pairs require separate disclosure.
5. Have reviewers blinded to condition inspect every false reassurance, unsupported claim, invalid attribution and disagreement, then a sample of agreements. Score whether the reason cites actual evidence and the verification would resolve the gap. Record resolution only against newly verified evidence. Cost per resolved uncertainty is undefined until that review. Never feed experiment outputs back to the live application.

Plans are mutually exclusive alternatives, not a cumulative allowance. At the current standard rates, one maximum-size GPT-5.5 call reserves $10.52304. The difference between expected cost and a ceiling protects against an unaccounted attempt. The ledger can stop well before a planned sample is complete.
