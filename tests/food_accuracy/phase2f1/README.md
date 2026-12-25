# Phase 2F.1 · Offline validation lab

[Audit findings](../../../docs/food-rule-assessment-phase-2f-1.md) · [Interactive comparison](../../../docs/food-rule-assessment-phase-2f-1.html) · [Reproduction summary](results/summary.json) · [Cases requiring review](results/issues.csv)

This directory contains a separate, offline audit. It has no live command, environment-key lookup, SDK client or deployment step. Run these standalone scripts from the repository root using the original account and existing Python 3.11 environment.

```powershell
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f1/isolated.py
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f1/checks.py
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f1/audit.py
```

The first two commands require only the frozen source and fixtures. The third requires the private original ledger, opens it with SQLite `mode=ro`, rebuilds all six files under [results](results/) in memory and fails on drift. No command above writes results. The optional `--write` flag on the third script is solely for first creation of a missing Phase 2F.1 results directory. It refuses an existing destination. Never remove a ledger or results directory to obtain a new run.

[isolated.py](isolated.py) checks the source signature, then compiles only the frozen schema constructor, text filters, decision validator and request builder from the three application source files. It omits application imports and startup. The approved dry configuration is regenerated in memory. The offline hook rejects Python network, registry and subprocess operations as a guard against accidental use. It is intended for these trusted scripts, not as an OS security boundary. All tests use `composition=False`, the exact evaluation mode. The application’s optional composition branch and other workflows are out of scope.

## Pipeline and diagnostic taxonomy

Follow [experiment.py](../phase2e/experiment.py) through `body`, `attempt`, `token_cost`, `classify` and `history`. The application-side rules are in [rule_analysis_jobs.py](../../../PushShoppingList/services/rule_analysis_jobs.py), [ingredient_assessments.py](../../../PushShoppingList/services/ingredient_assessments.py) and [ingredient_assessment_jobs.py](../../../PushShoppingList/services/ingredient_assessment_jobs.py).

| Stage | What happens | Historical failures |
|---|---|---:|
| Request | Transport returns a completion object. Failure would leave the reservation at its full bound. | 0 |
| Usage | Match snapshot and tier. Check input, cached, output and total tokens and calculate a debit. | 0 |
| Completion | Require exactly one stopped, non-refused choice. | 0 |
| JSON | Parse content. Duplicate object properties fail even when nested. | 0 |
| Validation | Check pair shape and fields, normalize, look up the pair and classify it. This is one broad stage in the original driver. | 356 |
| Ledger | Store the validated pair and outcome or only failure metadata, plus measured usage and timing where available. | 0 missing slots |

The local checker recognizes only the exact schema subset used here. It does not prove remote provider enforcement. The root and check objects are closed, with all properties required. A check contains two integer indices, one enumerated finding and two strings. The array has no length constraints. The integer type as a mathematical value can include 0.0, while Python strictly requires `type(x) is int`. The exact validator remains authoritative in the observer.

| First recorded code | Trigger or transformation | Can a locally schema-conforming payload reach it? |
|---|---|---|
| ROOT_SHAPE | Root is not exactly an object with checks. | No |
| CHECKS_TYPE | Checks is not a list. | No |
| CHECKS_COUNT | Expected one entry per name and key. Zero or two fail in this run. | Yes |
| PAIR_FIELDS | An entry is not an object or has extra or missing fields. | No |
| INDEX_TYPE | Boolean, string, float or other non-integer Python type. | Whole-valued float only among tested examples |
| INDEX_RANGE | Index outside the list. Only 0 and 0 are allowed here. | Yes |
| DUPLICATE_PAIR | Already processed the same resolved name and rule key. | Multi-pair tasks only |
| FINDING_ENUM | Finding is outside the frozen five choices. | No |
| TEXT_TYPE | Reason or verify is not a string. | No |
| TEXT_LENGTH | More than 260 Python characters before stripping, including padding. | Yes |
| UNSAFE_SLASH | The first unsafe match is a forward slash, including ordinary alternatives. | Yes |
| UNSAFE_PATTERN | Other unsafe match such as a URL, specified punctuation, a long numeric sequence or an instruction keyword. | Yes |
| WHITESPACE_ONLY | Nonempty input collapses to empty under cleaning. | Yes |
| CLAIM_PATTERN | A prohibited claim pattern occurs anywhere, even in a disclaimer or question. | Yes |
| MISSING_EXPLANATION | Zero-length reason or action on potential conflict, cross-contact or verify. | Yes |
| NEGATIVE_WITH_TEXT | A no-indication answer has any remaining text. | Yes |
| GENERIC_TO_UNKNOWN | The reason reduces to generic phrases. The decision is changed and both fields replaced. | Yes, accepted |
| UNKNOWN_TEMPLATE | An explicit unknown gets standard text, even if it contained specific wording. | Yes, accepted |
| OK | No rejection or unknown rewrite. No assertion about semantic correctness. | Yes, accepted |
| UNCLASSIFIED | Unexpected exception or disagreement in the shadow observer. Stop a future diagnostic experiment. | Unspecified |

This is ordered first-failure attribution for the **prototype**. For example, two entries on a single-pair task fail the count check first. A claim in a negative explanation can fail before contradictory text is tested. Whitespace-only text fails before missing-content checks. The old driver combined duplicate and invalid findings under one exception and combined multiple text checks under another. Even preserving those messages alone would give insufficient resolution.

## Regression evidence and the proposed observer

[checks.py](checks.py) records 114 named [probes](results/tests.csv), including 101 validator tests and 13 stage tests. Of the 101, 97 single-pair examples also passed through the original attempt routine using fixed in-memory objects. The remaining four cover synthetic batches. An additional 336 combined field cases compare acceptance and normalization, and three synthetic privacy sentinels check the restricted event shape. The stage probes simulate local return objects and exceptions without an SDK or network. The deliberately constructed tests do not estimate prevalence.

[diagnostics.py](diagnostics.py) is an observer prototype. It calls the exact validator first, uses a shadow decision tree on rejection and detects normalization on acceptance. It never edits the payload or retries a failure. Its diagnostic output consists solely of an acceptance boolean, a fixed code and an optional field enum. It does not return request text, output text, identifiers, matches, tracebacks, keys or exception messages. Unknown errors remain rejected. A generic pattern may be associated with more than one interpretation. A code identifies the first check, not the model’s intention.

For a future versioned evaluation runner, keep the original validator as the single gate and add an observer beside it. Bind each restricted event to its reserved slot in the same private ledger transaction and checksum the event with the result. Join slot to condition locally from the manifest. Use fixed stage codes for envelope failures, and fixed flags for normalization, retained text presence and schema compatibility. Keep structural decisions separate from later editorial assessments of evidence, unsupported assertions or false reassurance. Never generate an alternative answer from an exception.

Allow no raw prompt, response, hidden reasoning, credential, personally identifying field or free-text error in the diagnostic channel. Reject an event with any other key or unknown code. Stop on disagreement, telemetry loss, an unrecognized source hash or diagnostic failure. Test observer parity for all gates before releasing a separately approved runner. Preserve consumed slots and full reservations when usage is unavailable. Privacy and active-run stop behavior need separate integration tests before any future live use.

## Analysis files

* [metrics.csv](results/metrics.csv) uses condition labels current, mini and nano for the pinned versions in the [original plan](../phase2e/readiness/option-b.json). Costs use exact historical token arithmetic. An empty ratio means a zero denominator. The all row pools attempts across the six conditions. Strict scoring credits the correct warning subtype or a correct negative. Wrong types only earn broad credit. A probe is never a determinate case.
* [paired.csv](results/paired.csv) includes 15 contrasts each for the primary and sensitivity views. Differences are first minus second. Validity uses all cases, while correctness uses determinate cases only. Matched scores require both responses to be valid on the same question. Confidence intervals resample connected product and dish clusters. Extreme bounds assign no invented labels to individual cases.
* [strata.csv](results/strata.csv) covers the seven original groupings, plus two exploratory checks of string values in product evidence for literal filter patterns or the exact conjunction “and/or”. The latter checks exclude JSON punctuation and do not inspect rejected outputs. Groups overlap.
* [issues.csv](results/issues.csv) includes every accepted negative on a concern, false alarm, wrong warning type and escalation on an unresolved probe. An individual judgment or withheld decision is not a diagnosis of the cause of a rejection.
* [audit.py](audit.py) independently reconciles row identity, schedule, charges, classifications, condition counts and paired differences. The historical verifier also runs separately from this script. No historical file is used as an output target.
