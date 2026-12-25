# AI Pantry · Phase 2F.4.1 · Preflight 02

25 December 2026 UTC · [Manual checks and safe reply form](manual-checks.md) · [Verification receipt](receipt.json) · [Preflight 01](../preflight-01/README.md) · [Frozen operating guide](../../phase2f3/README.md)

**NO-GO for paid execution.** Local integrity passed. Public model specifications and Standard prices still match. No current project record establishes the dedicated account, effective permissions, billing terms or exclusive use. The operator has entered zero of the eight confirmations in this review.

**Next step**  
Follow [checks A–E](manual-checks.md) privately and record the status of each. Start with the project identity and the existing credential assignment record. If that record is missing, stop there before spending time on console preparation. No screenshots or secret values are required.

This was a verification-only review. It used **0 provider API calls, 0 reservations and US$0**. No credential store, key value, key fragment or clipboard was accessed. No signed-in account page was queried. No live command, setting change, manifest regeneration or prior-artifact edit occurred. The prior limit is 24 requests and US$11 **in total across attempts and resumes**. This review issues no spending permission and does not reset those limits.

## Evidence and decision

The execution fingerprint is `7f6dd7777a8f785c7993a894b265e82867b6a0b0a17b4f4e82bd00b4b02a13a8`.

| Requirement | Method and available evidence | Status | Remaining action | Blocks now |
|---|---|---|---|---|
| Frozen plan and sources | Rechecked the [prior receipt](../preflight-01/check.py), canonical fingerprint, 30 files, 24 scheduled payload hashes and 12 evidence hashes against the [manifest](../../phase2f3/readiness/manifest.json). | Passed | Preserve the exact release. | No |
| Offline controls | [Prior results](../../phase2f3/readiness/verification.json) record 290 checks, 906 validator comparisons with zero disagreements and a successful synthetic resume. Runner and prior receipts remained unchanged. | Prior pass retained | Allow the mandatory verifier to rerun automatically only in a future authorized session. | No |
| Public capabilities and pricing | Checked both official model pages and the Standard price table again. Details below. | Passed publicly | Recheck any later change before execution. | No |
| Project ID, name and ownership | The earlier screenshot shows the intended name. The 16 evaluation and guide documents inspected contained no project ID in the required format. A user-owned credential does not establish the project owner role. | Historical name only | [A](manual-checks.md#a-project-and-owner) · Confirm active project, correct organization, ID, responsible owner and operator access. | Yes |
| Existing credential binding | Earlier local MATCH and prior project screenshot establish past setup. Neither shows current assignment or lack of rotation. | Unverified | [B](manual-checks.md#b-credential-assignment) · Reconcile current non-secret status with the trusted setup record. | Yes |
| Effective project and organization limits | [Phase 2F](../../../../docs/food-rule-assessment-phase-2f.md) recorded prior access. Public listings cannot establish current project permissions. | Historical only | [C](manual-checks.md#c-model-access-and-limits) · Verify both snapshots, applicable permissions and available limits. | Yes |
| Applicable billing and routing | The frozen host and public rates are known. The account agreement, geography, processing premium, tax and spend restrictions are unverified. | Partial | [D](manual-checks.md#d-billing-and-routing) · Confirm no extra charge and adequate access under current terms. | Yes |
| Single-run history and exclusive use | Both designated directories were absent at inspection. Preflight 01 reported no launch. No independent record rules out a launch elsewhere or competing clients. | Local absence confirmed | [E](manual-checks.md#e-usage-and-custody) · Reconcile activity, run custody, authorized operator, machine and competing workloads. | Yes |
| Interactive permission and confirmations | Reviewed the [console implementation](../../phase2f3/runner.py). There is no verification-only path through its eight live prompts. | Deferred | Only the operator may complete them during a separately permitted live session after A–E pass. | Yes |

## The eight operator prompts

These are **meanings and evidence requirements** in the exact order read by the runner. The [frozen guide](../../phase2f3/README.md#operator-confirmations) contains the literal formats. Do not enter any answer during this review.

| # | Console field | Meaning and evidence needed | Readiness |
|---|---|---|---|
| 1 | Permission | An authorized operator selects first start or clean continuation for this exact fingerprint and both cumulative ceilings. The present instruction is verification only. | Operator action deferred |
| 2 | Project ID | The exact non-secret project identifier from A, entered locally. The console checks syntax only. | Missing |
| 3 | Project name | The ID resolves to the active project named **Pantry Evaluation** in the correct organization. | Prior name known, reconfirm A |
| 4 | Binding | The Windows user assignment belongs to the same active dedicated credential, with uninterrupted provenance and adequate permissions. | Missing B |
| 5 | Access | Both pinned snapshots are actually allowed for this project and operator with the required request capabilities. | Public support verified, C pending |
| 6 | Rates | The complete short and long rates, contexts and no-extra-charge condition apply to this account and route. | Public rates verified, D pending |
| 7 | Custody | First start requires verified absence of prior launch. Continuation requires the same original ledger, receipts and a clean boundary. | Neither state established by E |
| 8 | Controls | Project exclusivity, trusted machine, one operator, verified implementation, no competing workload, interception, debugging or outside retries. | Local implementation verified, A–E pending |

**Do not use the live console as a test.** The runner starts a 900-second window before the first console answer and checks expiry again before dispatch. The eighth answer can lead directly to execution. The worker [reserves the slot](../../phase2f3/engine.py) and the console records a dispatch receipt **before** attempting to load the saved credential. A missing or unusable credential can therefore consume a slot and leave a full charge reserved even when no POST occurred. The literal confirmations cannot verify external facts.

## Cost and access checks

Both [GPT-5.5](https://developers.openai.com/api/docs/models/gpt-5.5.md) and [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini.md) list the required snapshots, Chat Completions, structured outputs and reasoning effort none. The 512-token output cap fits their published limits. The frozen request uses default service, the standard host, no storage and no tools. This review did not send a schema or test prompt.

| Snapshot | Context | Standard input / cached input / output per million tokens | Maximum hold per request |
|---|---:|---:|---:|
| `gpt-5.5-2026-04-23` | 1,050,000 | $5 / $0.50 / $30 | $10.52304000 |
| `gpt-5.4-mini-2026-03-17` | 400,000 | $0.75 / $0.075 / $4.50 | $0.30230400 |

Above 272,000 input tokens, GPT-5.5 uses $10 / $1 / $45 for the full request. Mini's separate maximum input is 272,000. Its hold conservatively uses the entire context. [Official Standard rates](https://developers.openai.com/api/docs/pricing.md) agree with the frozen values.

The first slot is GPT-5.5. A 10% processing premium would make its $10.52304 hold **$11.575344**, already above $11. Both model pages describe such a premium for regional processing endpoints. Actual applicability remains unknown. Even a smaller extra fee would contradict the frozen no-extras confirmation. The highest prior debit plus next hold under the earlier historical-input, capped-output simulation was $10.74303525. This projection assumes unchanged historical input counts.

## Resolution under the current boundaries

An operator or project administrator can establish most facts with existing non-secret project records. A public model listing, a past successful run, an empty directory or a typed confirmation cannot replace that evidence. Without trusted evidence linking the unchanged local assignment to the current project, **the binding cannot be independently verified in this scope**. The smallest next step is to locate the original assignment record and current administrator confirmation. If they are insufficient, leave the check unresolved. Any new credential validation method would need separate permission and review. No probe, key replacement, runner edit or limit increase is proposed here.

**No execution prompt is issued.** The appropriate follow-up is the [status-only evidence review](manual-checks.md#status-only-reply). If all independent prerequisites later pass, the operator still needs a valid live authorization and the frozen console procedure. Keep the previous 720-request run separate. No evaluation findings, remediation decisions or production changes follow from this preflight.
