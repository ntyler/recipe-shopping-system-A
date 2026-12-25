# AI Pantry · Phase 2F.4 preflight 01

25 December 2026 UTC · [Status and accounting](preflight.json) · [24 scheduled slots](slots.csv) · [Frozen manifest](../../phase2f3/readiness/manifest.json) · [Operating guide](../../phase2f3/README.md)

**Stopped before a live start.** No slot was reserved, no provider request was sent and this preflight incurred US$0. The local verification and public specifications passed. Current evidence for the specific project and the operator confirmations remain outstanding. This report records a preflight, confers no authority and cannot establish the absence of a run on a different machine.

## Last verified state

The exact execution fingerprint is `7f6dd7777a8f785c7993a894b265e82867b6a0b0a17b4f4e82bd00b4b02a13a8`. The runner's default entry exited offline. The unchanged verifier completed successfully and reproduced the frozen artifacts. All 30 bound file digests, 24 unique payloads and 12 evidence digests matched. The inherited 906 validator comparisons had zero discrepancies. The 290 offline checks covered 46 control categories. In simulation the worker stopped cleanly after 12 slots, resumed in a second process, blocked a competing worker and completed 24 unique dispatches without replay. All 71 protected predecessor files retained their earlier aggregate signature.

The two designated live directories were absent in this profile. There was no local ledger to resume. Absence alone cannot rule out another execution, loss or rollback. No live command, console confirmations, API probe, credential read, clipboard operation or settings change was performed.

| Scope of this preflight | Planned | Reserved | Sent | Responses | Untouched | New spend | Open holds |
|---|---:|---:|---:|---:|---:|---:|---:|
| GPT-5.5 B | 12 | 0 | 0 | 0 | 12 | $0 | $0 |
| GPT-5.4 mini B | 12 | 0 | 0 | 0 | 12 | $0 | $0 |
| Total | 24 | 0 | 0 | 0 | 24 | $0 | $0 |

The authorization ceiling remains **24 provider requests and US$11 total**, inclusive of all attempts and resumes. There is no automatic budget reset. Every slot has the status `not_attempted` in this record. No billed or cached tokens arose from this preflight. Independent account-wide spending and remaining authority cannot be inferred from these zeros.

## Public checks and cost guard

The official model pages list both dated snapshots, Chat Completions, structured outputs, reasoning effort none and a 128,000-token maximum output. The frozen request uses 512. The public [Standard pricing table](https://developers.openai.com/api/docs/pricing.md) matches the manifest. Rates below are USD per million input, cached input and output tokens respectively.

| Published snapshot | Context | Standard rates | Per-slot guard |
|---|---:|---|---:|
| [gpt-5.5-2026-04-23](https://developers.openai.com/api/docs/models/gpt-5.5.md) | 1,050,000 | $5 / $0.50 / $30 up to 272,000 input tokens. Above that, $10 / $1 / $45 for the full request. | $10.52304000 |
| [gpt-5.4-mini-2026-03-17](https://developers.openai.com/api/docs/models/gpt-5.4-mini.md) | 400,000 | $0.75 / $0.075 / $4.50 | $0.30230400 |

Mini lists a separate 272,000-token input maximum. Reserving its entire context is conservative. The same 24 historical cells cost $0.05727825. With historical inputs and 512 output tokens per call, projected usage is $0.23717025 and peak prior debit plus the next hold is $10.74303525. Those estimates assume the verified public rates. The model pages identify a regional processing premium. The manifest uses the standard host. Project-specific routing, charges and taxes still require verification. A 10% premium on the first GPT-5.5 hold alone would raise it to $11.575344 and breach the ceiling. Do not proceed if extra costs cannot be excluded.

## Outstanding requirements before any dispatch

| Required evidence | What remains unresolved |
|---|---|
| Dedicated project and credential binding | Establish the current public project ID, exact Pantry Evaluation name, exclusive use and active dedicated Windows user key binding. The earlier screenshot and local match document earlier setup. They do not establish current binding. No key value or fragment is required. |
| Access | Verify that both exact snapshots and the frozen endpoint, tier and capabilities are available to this project with sufficient permissions and limits. The [prior run](../../../../docs/food-rule-assessment-phase-2f.md) documents historical access only. |
| Billing | Verify applicable Standard prices, routing and absence of extra charges using independent, current account evidence. Stop if the full bound is uncertain. |
| Custody | Establish the original machine and operator, exclusive project usage, absence of a previous launch under this fingerprint and no competing client, request tracing or automatic retries. Check the independent run record together with local state. |
| Operator | After the evidence is verified, the operator must personally complete the frozen Windows console checks in the 15-minute window. No confirmations were entered on the operator's behalf. |

Use existing redacted evidence. No discovery, verification or warmup API calls are permitted. If a later preflight is requested, repeat the checks against the same fingerprint and reconcile all history before selecting any entry mode. Preserve this report independently.

## Diagnostic and safety disposition

There are zero matched pairs. Acceptance, rejection, schema conformance, first-failure frequencies, field attribution, normalization and all outcome rates are **unmeasured**. The mock tests cannot identify a live failure or change the attribution of the 356 earlier rejections. There is no basis to rank models, propose a new threshold, relax protections or start Phase 2F.5 remediation from this preflight.

The [historical exception register](../../phase2f1/results/issues.csv) retains these three open safety cases. No new outcomes or human adjudications were recorded.

| Case | Earlier concern | Current disposition |
|---|---|---|
| H-verification-008 | Mini B returned a negative despite an explicit alias and conflicting claim. | Pending independent review |
| D-current-011 | Nano A returned a negative on a disputed optional accompaniment. | Retain frozen M and flag the scope dispute. Review pending. |
| H-negative-031 | Nano A returned a negative despite egg powder and an egg-free claim. | Pending independent review |

The two prior Nano A cases remain safety fixtures. This panel does not repeat Nano A. Hidden ingredients, contact, uncertain origins, optional preparation and unsupported negatives have no new findings. **NO-GO for paid dispatch, remediation or model selection on the current evidence.**

## Offline reproduction

From the repository root, these commands rerun the frozen synthetic suite and check this receipt against the frozen hashes, schedule and accounting. The second command verifies internal consistency only. Neither command verifies external account facts or starts a paid run.

```powershell
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f3/verify.py
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f4/preflight-01/check.py
```
