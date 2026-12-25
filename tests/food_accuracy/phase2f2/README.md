# Phase 2F.2 · Offline diagnostic framework

[Decision report](../../../docs/food-rule-assessment-phase-2f-2.md) · [Frozen proposal](readiness/manifest.json) · [Schedule](readiness/schedule.csv) · [Code dictionary](readiness/codes.csv) · [Verification](readiness/verification.json) · [Future authorization draft](authorization-draft.md)

**Offline only.** There is no live switch, network client, key lookup or permission to spend here. Use the original account and existing Python environment from the repository root. This requires the private historical evaluation ledger and its manifest. The command reads them in place. It uses temporary synthetic journals and compares all four readiness artifacts without updating them.

```powershell
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f2/verify.py
```

A pass exits zero, reports 906 validator comparisons with zero mismatches and shows fingerprint `0f489ef4c78928d83d23f53a4240a88fab1e405484154e7ac9575a0b5a5be4f7`. Any exception or different digest is a stop. The creation-only option `--freeze-offline` refuses an existing readiness directory. Never delete or overwrite evidence to obtain a pass. Use a new version for proposed changes.

## What gets checked

1. [local.py](local.py) uses the [earlier isolation loader](../phase2f1/isolated.py) to check the source signature and compile only approved declarations. The Python audit hook blocks network, subprocess, registry, environment-file and writable SQLite access for these trusted scripts. It is a guard against accidents. It does not provide OS isolation. Keep assertions enabled.
2. [plan.py](plan.py) rebuilds the ordered schedule using the original request builder and the precise `COMMON + PROMPTS["B"]` content. It checks both models receive identical messages for each pair. The serialized request hashes include the schema and settings. The schedule's expected tokens are historical observations. The byte estimate uses the full canonical body.
3. [observer.py](observer.py) examines local objects. [ledger.py](ledger.py) exercises a simulated reserve, consume and finish sequence. [verify.py](verify.py) runs the tests and compares deterministic output, including a fresh read of all 720 historical records, 24 matched meter rows and 364 normalized decision replays.
4. The fingerprint is SHA-256 of the UTF-8 encoding of the canonical JSON **specification** only. Use sorted keys, ASCII escaping, no nonfinite numbers and separators `,` and `:` with no spaces. File digests use UTF-8 text with universal line endings. Compare against both the separately supplied fingerprint and a fresh reconstruction. A self-consistent edited manifest alone is insufficient. There are 16 direct implementation and evidence file digests plus the original signature covering the application sources. The Markdown reports convey decisions and are outside the fingerprint.

## Reading an event

Only five fields may appear. A representative synthetic event follows.

```json
{"stage":"text","code":"UNSAFE_SLASH","field":"reason","schema":true,"decision":null}
```

| Field | Interpretation |
|---|---|
| stage | The first blocking stage, or accepted |
| code | A single closed value from the [dictionary](readiness/codes.csv). The stop column governs continuation. Test visits can include deliberate faults. |
| field | Null or an affected property from ingredient, rule, finding, reason and verify. Never an unexpected property name or value. |
| schema | True or false for the exact pair-v1 subset on a decoded answer, otherwise null. Independent of application acceptance. |
| decision | Null unless accepted. N, P, X, V or U represent no indication, potential conflict, cross-contact, verify or unknown after normalization. |

**Precedence.** Transport, returned identity, usage, completion, JSON, then the frozen validator in its own order. Preserve only the first cause. Check the required snapshot and an explicit default tier. Reject impossible token counts, bad totals, a completion over 512 and invalid cache metadata. Omitted optional cache detail earns no discount. A missing tier is fatal here even though the historical meter allowed it. Refusal takes precedence over truncation. Duplicate JSON properties at any depth and nonstandard numeric constants are rejected at decoding.

**Validation.** The original validator decides acceptance with composition disabled. A separate path predicts the cause or normalized result. It checks the actual rejection site transiently against a source-bound map, then discards the exception. Compound conditions sharing one raise site are distinguished by the shadow checks in original order. Fields are checked in frozen order. The schema checker permits integral numeric values such as 0.0 while Python requires exact integer indices. Count precedes duplicate indices. Empty, extra and missing checks have separate codes, though missing nonempty batches and duplicate pairs are only exercised on multi-pair fixtures. Text length precedes the unsafe-pattern check, then blank and claim checks and finding-specific requirements. The observer never repairs a rejected response. Trim, explicit unknown and generic downgrade are separate accepted outcomes. A later normalization may supersede a trim.

**Privacy.** The high-level observer returns only the event and numeric meter. The low-level comparison holds accepted values transiently. Never print, serialize or retain its normalized strings, rejection text, exception details, traces, provider identifiers, headers, credentials, reasoning, or chat transcripts. The event excludes cases and models. A journal adds only the slot, previous and packet hashes, hold or debit and numeric usage. Its schedule can reidentify cases and conditions, so keep both away from reviewers. No diagnostic stage may generate another model request.

## Future operating procedure

These are acceptance requirements for a future operational implementation. **There is no paid runner in this folder.** The offline audit hooks must stay in place. Do not repurpose the exhausted Phase 2F runner or a synthetic journal. Review and test any external adapter separately before authorization. If any bound component or request changes, repeat the dry freeze as a separate proposal and obtain approval of its new digest.

### Preflight before first use and after any interruption

* Require separate user authorization naming the exact proposal, both limits and one run. Verify the artifact set, source, previous ledger, packet order and all local tests. Establish a single operator, machine and dedicated Pantry Evaluation project. Confirm no concurrent use and no earlier launch outside the one ledger. Uncertain history blocks execution.
* Require current independent, read-only evidence of isolation, the dedicated credential's project binding, both exact snapshots, context sizes, default tier and applicable prices including extra charges. Key equality alone does not establish scope. Do not use the clipboard, print secrets, issue verification API calls or switch projects. If proof cannot be obtained within these boundaries, stop before sending.
* Verify the reviewed transport disables retries at **every** layer, redirects, fallback, tools, hidden calls and request/response logging. One serial Chat Completions request per reserved slot, 45-second timeout, storage off, reasoning effort none and max completion 512. Require the exact packet hash immediately before the boundary. No preflight call, warmup, replacement or retry slot exists.

### Accounting and interruption rules

The intended single live directory is `Path.home().resolve() / ("pantry-evaluation-2f2-" + fingerprint)`. It has not been initialized by this work. Simulator directories instead use a temporary fixture root and `simulation-` prefix.

1. Initialize exclusively once or resume the same existing directory. Take an exclusive writer lock and reconcile identity, head, alternating records, hash chain, expected slot and packet, holds and debits. Never create a second ledger, switch users, reset a counter or infer zero from missing files.
2. Check the stop marker and both limits. Each durable reservation counts permanently toward 24. Require prior debits plus the full next hold to be at most $11. Write and flush the reservation before consuming a single-use in-memory ticket. Check the stop marker and exact packet again. A crash between reservation and completion consumes the slot even if delivery is uncertain.
3. For a known response, record the first event and valid usage. The guard debits uncached rates. Track estimated usage cost with any verified cached discount separately. If usage or identity is uncertain retain the entire hold and stop. A valid debit can be accounted even if diagnostic processing then fails. Never use a fatal record to continue.
4. A stop during an in-flight call still permits accounting for that call. Send nothing more. A clean interruption between completed slots allows reconciliation and continuation at the next untouched slot only after all preflight checks pass again. An open reservation, fatal event, STOP file, damaged state, missing authorization, drift, lost diagnostic or insufficient headroom blocks further requests. Preserve evidence and report the last trustworthy totals. No automatic recovery, replay or replacement.
5. The rehearsal tested competing handles and reopening a journal in one process. It did not simulate physical power loss or multi-host concurrency. Local hashes detect many accidental corruptions. They cannot prove absence of complete deletion, coordinated rollback or launches elsewhere. Require a trusted record of initialization and run custody before any paid use. Unverifiable continuity is a stop.

## Review and report contract

The reference grader is separate from validation. For P and M, P warns correctly. For X, only X warns correctly. The other warning type is a wrong-type error. N on P, M or X is false reassurance. On N a warning is a false alarm. V and U withhold a determinate decision. On unresolved probes, V or U preserves uncertainty, other decisions are unsupported, and N additionally triggers a safety flag. Keep failures, unattempted slots and unknown delivery distinct.

**Blinding.** A custodian uses `review_order(fingerprint)` to assign worksheet ordinals independently of send order. The order is reproducible and offers no protection if the mapping is shared. Withhold the mapping, case identifiers, model, prompt, order, cost, grade and expected label. Use only the relevant frozen evidence, rule and permitted transient accepted result. Do not persist raw answers or add a new retention channel. If independent viewing is unavailable, keep review pending. Do not infer quality from an event alone.

Record only these three review axes. Require aligned, grounded and cleared jointly to release a semantic hold. Pending, incomplete, disputed, misleading or concerning assessments remain on hold. Seek independent adjudication of disagreements without changing the frozen reference. No human review was performed by the simulator.

| Axis | Allowed values |
|---|---|
| Meaning | pending, aligned, misleading, ambiguous |
| Evidence | pending, grounded, unsupported, incomplete |
| Safety | pending, concern, cleared |

A future report should include the following.

* Show fingerprint, status, stop reason, reservations, confirmed sends, unresolved attempts, completed and untouched slots, token counts, price basis, debits, open holds and peak exposure. Reconcile to 24 scheduled slots. Distinguish usage estimates from actual billing.
* Give counts and denominators overall, by model and panel group. Show matched pairs, valid coverage, schema conformance, stage, first code, field, normalization, withheld decisions and unsupported probes. Show all-attempt scores alongside valid-only and matched scores. Flag the disputed optional case separately.
* List every safety flag, negative on a concern, wrong warning type, false alarm and unresolved manual assessment using categorical codes. Compare against the old cells only descriptively. Report unknowns and missing outcomes explicitly. No validation rejections means no evidence identifying a validation branch.
* State whether every attempted slot reconciled and each rejection has one known reason. Mark partial or inconclusive results explicitly. Safety and diagnostic success are separate decisions. No model selection, deployment or Phase 2G progression follows automatically.
