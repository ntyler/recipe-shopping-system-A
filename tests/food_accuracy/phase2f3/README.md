# Phase 2F.3 · Guarded diagnostic runner

[Readiness decision](../../../docs/food-rule-assessment-phase-2f-3.md) · [Final manifest](readiness/manifest.json) · [Offline tests](readiness/verification.json) · [Ordered packets](../phase2f2/readiness/schedule.csv) · [Diagnostic dictionary](../phase2f2/readiness/codes.csv) · [Future authorization draft](authorization-draft.md)

**Offline is the default. No paid run is authorized by these files.** The manifest fingerprint is `7f6dd7777a8f785c7993a894b265e82867b6a0b0a17b4f4e82bd00b4b02a13a8`. Its internal authority flag must remain false. Any change to the bound sources, tests, scope or prices requires a new freeze and new authorization.

## Reproduce without a provider

Run from the repository root in the original Windows account using the existing Python 3.11.9 environment. The second command needs the original public/synthetic evaluation ledger, which it opens read-only. No application startup or credential is needed.

```powershell
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f3/runner.py
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f3/verify.py
```

The first command prints the offline status and exits. The second runs synthetic cases in temporary directories, reconstructs both JSON files and fails on any difference. Expect exit zero and the exact fingerprint above. Preserve the existing evidence on any error. The creation-only verifier option `--freeze-offline` refuses an existing destination. A passing offline suite never confers authority.

## Components and flow

| Component | Responsibility |
|---|---|
| [contract.py](contract.py) | Strict JSON with duplicate-key rejection, canonical hashes, direct file and path checks, immutable receipts and bounded private messages |
| [build.py](build.py) | Loads the unchanged [Phase 2F.2 implementation](../phase2f2/README.md) under the inherited offline audit hook. Rechecks source signatures, packet order and independent cost arithmetic. |
| [runner.py](runner.py) | Default-off console, future operator checks, exact payload verification, single-use dispatch ticket and injectable HTTPS boundary |
| [engine.py](engine.py) | Offline worker, envelope checks, frozen observer, first failure, stop policy, grading and read-only reconciliation |
| [book.py](book.py) | OS writer lock, permanent reservation, separate custody records, chain replay and accounting on every slot |
| [scenarios.py](scenarios.py) and [verify.py](verify.py) | Synthetic transport, regression and fault cases, process competition and clean resume. No API client or saved key is needed. |

1. The future console reconstructs the release by running the offline verifier. Its only paid options require a real Windows terminal and separate operator input. The console passes only path variables to the isolated worker. The earlier network and registry guards remain in that worker.
2. The worker rebuilds the full specification, rechecks historical evidence, locks the fixed journal and verifies identity, every prior receipt and available budget. The user profile, machine, project, simulation flag and fingerprint contribute to the scope digest. The project ID is excluded from diagnostic records.
3. Before every send, the worker durably reserves a slot and full charge. It passes the exact packet to the console over private pipes. The console independently checks order, packet hash, both identities, reservation digest, deadline and stop markers. It writes the exclusive dispatch receipt before the first possible transmission.
4. Only the future authorized console can construct the credential reader. It reads the single Windows user value once per active process at the first reserved slot. No process-level fallback, SDK, proxy configuration, redirects, tools, automatic retry or hidden provider check is used. The endpoint is fixed to HTTPS POST at `api.openai.com/v1/chat/completions`, with certificate and hostname checks, an explicit project header, one connection per packet, no automatic reconnect and a 45-second socket timeout. The console checks the stop markers again after connection setup. The frozen body requests default tier, storage off, no reasoning effort and at most 512 completion tokens.
5. The worker examines bounded reply bytes in memory. An unparseable outer envelope, bad identity, bad usage or diagnostic failure halts the panel. A metered refusal, invalid answer JSON or ordinary classified rejection consumes its slot with no replacement. The original validator remains authoritative. The shadow path never repairs an answer.
6. The worker flushes the result and custody digest and replays the accounts before advancing. Only the five diagnostic properties, slot, chain and payload hashes, usage counts and monetary data go into slot records. It derives grades and safety flags when reading. The console prints only status, counts and amounts. No raw response, exception text, key, header, reasoning or provider ID belongs in a record or report.

## Future preflight procedure

**Only after separate user authorization.** These checks must be current at initial start and every resume. Provider evidence is external to this offline package. A typed confirmation alone proves nothing about access or pricing.

1. Compare the user's explicit authorization with this exact fingerprint, 24 cumulative requests and US$11 total. Check the immutable proposal, verify the operator is on the original machine and account, and reproduce both offline commands. Keep one trusted record of the authorization and run history outside the two runner directories. Never reuse the old Phase 2F allowance.
2. Use current read-only project and account evidence to establish the dedicated **Pantry Evaluation** project, its public project ID, exclusive use and the active project-specific binding of the saved Windows user-level `PANTRY_EVALUATION_KEY`. A matching local string or historical screenshot alone is insufficient. Do not access the clipboard, copy a secret to the terminal, inspect another credential or make API discovery requests. If evidence is insufficient, stop.
3. Confirm actual project access to both exact dated snapshots, the Chat Completions endpoint, strict pair-v1 schema, 512-token output, default tier, contexts and availability. Verify current input, cached input and output prices including the long-input threshold, extra fees, taxes and any project-specific billing conditions. Stop if the manifest's conservative USD bound cannot be established. No model-list, test, warmup, balance, pricing or other extra provider request fits the 24-slot allowance.
4. Confirm the unmodified execution path and exclusive custody. Leave all settings unchanged. If debugging, external HTTP tracing, interception, automatic retries, an untrusted machine or competing use is present, stop. For a first start require positive evidence of no previous start and absence of both directories. For resume require the original two directories, clean verified accounting, no unresolved attempt or terminal marker and the original authorization. Never infer unused authority merely from missing files.
5. Only when all checks pass may the authorized operator append **one** of `--live-start` or `--live-resume` to the first command above. No values, keys or budget overrides go on the command line. This is the paid entry point. It automatically reruns the offline suite before the console questions. A blank answer cancels. The 15-minute approval window begins immediately before operator input. Expiry blocks new dispatch. The user must provide the explicit permission independently. The software cannot authenticate who typed a line.

### Operator confirmations

The console expects these eight non-secret entries in order. Use only the verified public project ID. Never type a credential or provide a confirmation for a fact that was not checked.

| Prompt | Expected value after verification |
|---|---|
| Permission | `START ONE 7f6dd7777a8f785c7993a894b265e82867b6a0b0a17b4f4e82bd00b4b02a13a8 24 REQUESTS TOTAL USD 11 TOTAL`. For an authorized clean resume, replace only START with RESUME. |
| Project ID | Current public ID of the dedicated project beginning with `proj_` |
| Project name | `Pantry Evaluation` |
| Binding | `DEDICATED KEY VERIFIED` |
| Access | `gpt-5.5-2026-04-23 gpt-5.4-mini-2026-03-17` |
| Standard rates and contexts | `STANDARD 5 .50 30 1050000 LONG 272000 10 1 45 MINI .75 .075 4.50 400000 NO EXTRAS` |
| Custody | `NEVER STARTED` for a verified first run or `SAME RUN CLEAN BOUNDARY` for a verified continuation |
| Controls | `ISOLATED EXCLUSIVE VERIFIED` |

Rates are historical USD per million tokens in input, cached input and output order. GPT-5.5 uses the higher prices for the entire request above 272,000 input tokens. Never confirm these numbers if provider terms differ.

## Stop, pause and recovery

The live journal and custody directories would be `pantry-evaluation-2f3-{fingerprint}` and `pantry-evaluation-2f3-custody-{fingerprint}` under the resolved user home. Synthetic tests always use separate temporary roots. Do not initialize, edit, rename, restore or replace accounting files by hand.

* **Emergency stop.** Place an empty `STOP` marker in either live directory. Leave it in place. The guard checks before reservation, before dispatch and again after connection setup. A request already in flight can still finish and incur a charge. Preserve every receipt and issue no further requests.
* **Planned pause.** Place an empty `PAUSE` marker in the journal directory. Wait for a paused exit between completed slots. Read status and verify the clean boundary. Only after confirming continuation under the same authority may the operator remove that pause marker. Never remove a stop or halted marker.
* **Read-only status.** Once a future run exists and the writer has exited, use the command below. It takes the same lock and checks both histories without modifying accounting. A blocked read means the history is unverified. Preserve the evidence. Do not start over.

```powershell
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f3/engine.py --status
```

* **Open reservation or ambiguous delivery.** A reserved slot consumes request capacity permanently. An unconfirmed delivery retains the full hold even if transmission seems unlikely. No repair, cancellation refund, forced continuation, retry, new directory or replacement request is authorized. Once 24 reservations exist there is no continuation.
* **Clean interruption.** Verify the same manifest, scope, all receipts, `completed == reservations`, `unknown == 0`, no open slot, no fatal status, no stop markers and room for the next full hold. Repeat preflight. Resume at the next untouched slot only. The counts and spend limits never reset.

## Future reporting

Reconcile scheduled, reserved, completed, uncertain and untouched counts. Report measured input, output and cached tokens, usage estimate, cumulative guard amount including unresolved holds, and peak exposure separately. Uncertain delivery cannot be called a confirmed send. Report incomplete panels as partial.

Use only the [original grading and blinded review contract](../phase2f2/README.md). Keep event stage, code, field, schema status and normalized decision separate from score and safety. Include coverage, paired counts, normalization changes, grade and safety flags by model and case group. Keep D-current-011 in the headline result and flag its disputed scope. An invalid response or withheld answer earns no clearance. Manual review remains pending in this release. With no approved independent viewing channel, do not reconstruct or store missing explanations. Any false reassurance blocks advancement.
