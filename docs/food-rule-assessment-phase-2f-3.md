# AI Pantry · Phase 2F.3 guarded runner readiness

25 December 2026 UTC · [Operating guide](../tests/food_accuracy/phase2f3/README.md) · [Execution manifest](../tests/food_accuracy/phase2f3/readiness/manifest.json) · [Verification record](../tests/food_accuracy/phase2f3/readiness/verification.json) · [Unissued authorization draft](../tests/food_accuracy/phase2f3/authorization-draft.md)

**GO for the offline implementation. NO-GO for live use today.** A full synthetic run completed all 24 slots across two separate worker processes. A simultaneous second worker was blocked. Every packet matched its frozen digest and no slot was replayed. Current project isolation, credential binding, model access, pricing and live transport behavior remain unverified. Separate authorization and a successful preflight are required.

**New requests 0 · New spending US$0 · Credential reads 0.** No production data or settings were involved. No paid account, clipboard or provider was contacted. No live ledger was created. All simulated accounting was temporary.

### Execution fingerprint

`7f6dd7777a8f785c7993a894b265e82867b6a0b0a17b4f4e82bd00b4b02a13a8`

This is the SHA-256 of the canonical JSON specification, with no whitespace, sorted keys, ASCII escapes and finite numbers. The formatted JSON file has a different byte digest. The manifest contains no permission to run. The fingerprint binds 30 direct files, including seven new Python files, the prior evidence and all three sources used to extract the frozen validator and request builder. Individual text digests normalize line endings. Running the offline verifier reproduces the entire manifest and verification record.

## What was preserved

The [Phase 2E.1 plan](food-rule-assessment-phase-2e-1.md) led to [720 metered Phase 2F results](food-rule-assessment-phase-2f.md). The original 720-request authorization is exhausted. The [Phase 2F.1 audit](food-rule-assessment-phase-2f-1.md) could localize 356 losses to validation but could not recover the rejected content or branch. The [Phase 2F.2 proposal](food-rule-assessment-phase-2f-2.md) selected six total failures, three historical safety cases and three controls. All 71 files in the protected baseline, including the prior ledger, proposal and validator sources, matched their pre-work hashes after verification.

For each of the [12 selected cases](../tests/food_accuracy/phase2f2/readiness/schedule.csv), use only `gpt-5.5-2026-04-23` and `gpt-5.4-mini-2026-03-17`, prompt B and one trial. The starting model alternates. The independent calculation rebuilt all 24 packet hashes and evidence hashes from the original request builder. The messages, schema, original validation, reference labels, safety flags, grading rules, order, accounting ceilings and per-request settings remain fixed. No alternate model, prompt, repair or repeat exists.

### Complete manifest differences

| Field | Change from Phase 2F.2 and purpose |
|---|---|
| format, mode | `pantry-2f.3-v1`, `offline-default`. A default invocation does no work. The optional paid path has a separate console gate. |
| predecessor, ancestry | The immediate parent is `0f489ef4c78928d83d23f53a4240a88fab1e405484154e7ac9575a0b5a5be4f7`. The lineage retains Phase 2E.1 `f21a9a49fb8a6de3e1037afeef53fcf52f95478bdaa9b2a53129f39b513bae4c`. |
| accounting | Ledger version 2, new fixed home directory and a sibling custody directory. These are the only three accounting differences. No previous ledger can supply spending capacity. |
| stop_conditions | Added stale evidence, custody error, dispatch conflict, invalid outer envelope and approval mismatch. These turn formerly implicit failures into explicit barriers. |
| files, runtime | Added source and evidence digests, exact Python version, platform, isolation flags and local dependencies for the execution path. The older implementation map remains intact. |
| controls | Added interactive consent, Windows user key source, required project, 15-minute confirmation window, private pipes, single POST, durable dispatch receipt, link checks and a 262,144-byte outer response limit. |
| testing, independent | Added the mock-only suite definition and a separate cost calculation using the published historical table, paired ordering and hard-coded historical rates. |

All other specification fields compare equal, including `authority=false`. The environment, pricing and access claims for any future run must come from fresh evidence. The extra transport safeguards leave the frozen request body unchanged.

## Verification results

The [machine-readable report](../tests/food_accuracy/phase2f3/readiness/verification.json) gives every control count and code path. Its 290 successful checks across 46 control labels overlap. They measure test coverage. They are neither paid attempts nor an accuracy sample.

| Area | Verified offline |
|---|---|
| Inherited checks | Reconciled all 720 prior rows. Original 542 synthetic and 364 retained normalized answers had zero validator differences. |
| Diagnostics | All 47 codes exercised. 45 passed through the runner, including deliberate diagnostic faults. Two batch-only cases used separate fixtures. A purported batch-only result for a single pair stops the runner. |
| Request path | A full uninterrupted panel and a separate two-process rehearsal passed. The latter paused after 12 and finished the remaining 12 once. A competing process and an independent second lock handle were refused. |
| Identity and consent | Checked all eight operator fields, start versus resume, three foreign digests, nine modified specifications with recomputed hashes, a changed project, expired authority and a bypass attempt. |
| Transport | Nine non-success statuses including redirects, throttling and server errors produced one dispatch each. No follow-up, retry or error-body read. Tested timeouts, connection loss, malformed envelopes, identity and tier drift, refusals, truncation and missing or inconsistent usage. |
| Accounting | Fourteen damaged or replaced states blocked both restart and resume. Seven interrupted dispatch paths preserved the open hold. No repeated slot, second initialization or slot 25. A stop after dispatch retained valid billing and blocked continuation. A stop after simulated connection setup prevented the POST. |
| Privacy and safety | Planted payload, exception, authentication and header markers were absent from journals and reports. A panel of intentionally negative answers produced 20 missed concerns, two flagged uncertainty probes and two negative controls. Every review stayed pending. These are synthetic results. |
| Spending | The guard accepted exact cap equality, rejected an excess of $0.00000001 for each model, kept cache discounts out of headroom and prevented the next dispatch after a high-usage interruption. |

## Spending assessment

**Cumulative limits remain 24 requests and US$11 across all interruptions and resumes.** Actual spending in this phase was zero. These scenarios use historical Standard rates dated 24 December 2026. Estimates assume the same billing model, without extra charges.

| Scenario | Input tokens | Output tokens | Usage estimate | Largest prior debit plus next hold |
|---|---:|---:|---:|---:|
| Same 24 historical cells | 8,766 | 1,756 | $0.05727825 | $10.57580325 |
| Serialized bytes divided by four, rounded up per request | 12,929 | 2,640 | $0.08268325 | $10.59975325 |
| Historical input and all completions at 512 | 8,766 | 12,288 | $0.23717025 | $10.74303525 |

The per-request guard reserves $10.52304000 for GPT-5.5 or $0.30230400 for Mini, using full input context and 512 output tokens. A pending or unmetered call keeps its full hold. A valid return releases only the difference between the hold and uncached debit. At the modeled maximum output, peak headroom is $0.25696475. Different inputs may stop the run early. The forecasts cannot guarantee a bill. Incorrect pricing, unavailable proof of maximum charges or any additional fee outside the bound blocks execution.

## Security assessment and decision limits

* The trusted operator must independently verify the project, access, credential binding and prices. Text confirmations record an operator decision in the running process. They cannot authenticate provider facts or prove that another operator has not used the same authorization elsewhere. A dedicated project header is required on each future request. A contradictory returned project header stops execution.
* The console and worker are separate processes. Only the future approved console path can create the credential reader. The worker receives a restricted OS path environment. Transient raw response bytes cross a private local pipe and are discarded after classification. Only categorical events, counts and accounting evidence persist. No dumps, HTTP debugging or third-party tracing should be enabled. Process memory, crash dumps and provider-side retention were outside this test.
* The two append-only directories detect one-sided deletion, drift, stale records and malformed receipts. They do not secure against coordinated deletion or rollback of both stores, hostile local code, an administrator or another machine. Fresh operator custody evidence is essential. File contents are flushed before use. Power failure and storage hardware guarantees were not tested. Windows denied creation of a synthetic hard link. Hard-link and reparse-point rejection were tested with simulated file metadata.
* The connection tests use a substitute at the HTTPS boundary. No real DNS, TLS, credential lookup, provider response format, project enforcement, billing or rate limit was exercised. The 45-second timeout applies to socket operations. A stop cannot recall an already transmitted request.
* The study is intentionally enriched for failures. New first-failure codes would describe new answers only. Zero new validation failures would leave their mechanism inconclusive. No result can recover the 356 historical rejections. All three prior false reassurances still require independent review. A correct format or grade cannot establish semantic safety.

**Next decision.** A separately authorized preflight may proceed using the [operating guide](../tests/food_accuracy/phase2f3/README.md). Stop if an operator cannot prove every prerequisite without an extra request or change. Keep all model selection and deployment decisions on hold.
