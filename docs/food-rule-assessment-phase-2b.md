# AI Pantry Phase 2B assessment report

The implementation keeps the existing assessment services, per-account SQLite database, job system and usage recorder. It changes how work is reserved, batched, published and reported. The comparison point was local commit `438c0625`. No schema migration or live inference was required.

## What was reproduced

The Phase 1 investigation supplied the following topics for Phase 2B. The earlier prompt does not contain the numbered findings register, so this report identifies the remaining work by observed behavior. Phase 2A findings FR-05, FR-06, FR-07, FR-10, FR-11, FR-13 and FR-15 remain regression requirements.

| Phase 1 topic | Evidence on the starting revision | Correction |
|---|---|---|
| Pending work across contexts | Queuing Thai and grilled checks for broth admitted only the first context | Reserve rule work by name, culinary context and normalized rule. Share the general composition reservation |
| Pending work after a rule change | Adding soy during a three-rule job scheduled no new check | Admit just the additional rule while overlapping jobs run |
| Changes during inference | A removed rule could still be published. A queued composition check could send newly selected terms | Bind the request to its model and authorized inputs. Check again before calling and publishing |
| Term limits | A 57-term rule was excluded by the 25-term cutoff | Check all eligible alternatives in parts and publish one logical assessment |
| Partial failure | Retrying a failed second composition batch repeated the successful first one | Resume validated composition sets and long-rule parts. Keep earlier complete evidence available |
| Request packing | A cold 25 by 25 matrix produced 25 requests, each with 25 comparisons | Choose batch sizes by the fewest requests, breaking ties by repeated names |
| Database growth | Rebuilding the assessment snapshot between calls repeatedly decoded previously completed rows | Use targeted reservation reads and short write transactions between calls |
| Queue saturation | A request could receive the ID of another food's job when the queue was full | Return only overlapping jobs and an explicit deferred count |
| Coverage and limits | Occurrences, distinct products, eligible work and actual calls were difficult to distinguish. A single interactive request could exceed 600 names | Report separate measures and submit distinct names one page at a time |

Nine of the first thirteen new checks failed on the original code, including assertions for previously absent reporting fields. Concurrent identical claims already deduplicated, and existing consent and cancellation protections also passed. The broader tests preserve those behaviors. The historical error involving too many custom terms was already handled by the 40-term composition batches and their retry interface.

## How assessments flow

```mermaid
flowchart TD
    A[Shopping for] --> B[Active rules and recipients]
    H[Food Rules and Health] --> B
    R[Recipe and selected alternatives] --> I[Canonical food and local product identity]
    I --> L[Local evaluator]
    B --> L
    D[(Account evidence and decisions)] --> L
    L --> M[Food Review and analysis report]
    B --> S[Consented analysis or opted-in save]
    I --> S
    S --> Q[Check eligibility, cache and pending work]
    D --> Q
    Q --> J[Existing job queue]
    J --> W[Validate scope, allowance and batch]
    W --> P[Provider]
    P --> V[Validate response and recheck authority]
    V --> D
```

```mermaid
sequenceDiagram
    participant U as Recipe UI
    participant A as Assessment service
    participant D as Account database
    participant W as Worker
    participant P as Provider
    U->>A: Open or recheck the draft
    A->>D: Read available evidence
    A-->>U: Current local findings and coverage
    U->>A: Confirm Analyze or Reassess
    A->>D: Reserve missing or requested work atomically
    alt All current or already pending
        A-->>U: Reuse counts or matching jobs
    else Admitted work
        A->>W: Queue scoped job
        loop Each bounded batch
            W->>D: Check consent, job ownership and current scope
            W->>P: Submit authorized terms after allowance check
            P-->>W: Return structured response
            W->>W: Record usage and validate exact coverage
            alt Valid response and still authorized
                W->>D: Commit finished results or partial checkpoint
            else Interrupted, invalid or superseded
                W->>D: Release remaining claims with incomplete status
            end
        end
        U->>A: Refresh current draft and profile
        A-->>U: Reconciled evidence and remaining gaps
    end
```

## Cache and recovery rules

- **General composition** uses the account's canonical food name, relevant purchase name, brand and processing words. The model, assessment version and expiry determine freshness. General knowledge can be reused across contexts. A rule-specific inference never becomes a verified product fact.
- **Product evidence** keeps the existing local scope for identifiers, formulation, preparation and selected children. The worker does not send UPCs or private corrections. A formulation change can invalidate product evidence while retaining unverified general knowledge. Exact duplicate rows in one report share an evaluation. Different notes, child selections, product fields and preparations remain distinct.
- **Rule checks** use the normalized name, allowlisted culinary context, category and sorted distinct normalized terms within one account. Renaming or reordering a rule preserves coverage. Changing the category or term set changes the key. Source-specific answers, profile names and rule labels remain local. The current selection determines which evidence is shown.
- **Scheduling** retains the rolling automatic limit, job admission policy, manual confirmation and allowance checks. A 30-minute reservation is renewed during productive work. Unchanged reads and local rechecks do not schedule AI. Pending rule work can run in distinct contexts while one job owns reusable composition. A different job can join a pending scope without duplicating it.
- **Batching** uses up to 600 distinct names per browser page, 12 names per default provider batch, 36 pair results and a 12,000-byte budget for grouped rule specifications. The provider output cap remains 6,000 tokens and the parser rejects responses above 48,000 characters. Operator limits still apply. The planner optimizes groups with the same missing rules and composition needs. An explicit incremental retry uses smaller pair batches. A provider response can still exceed its limit when explanations are long.
- **Partial work** uses the existing request records. Successful batches survive failures. For a long OR-rule each part has at most 25 distinct terms. When every part is valid, the strongest reported concern is retained, with the oldest part's timestamp. A rule with any unauthorized term stays local. The short alternative-suggestion prompt retains its existing 25-term restriction. All candidates still undergo local checks.
- **Recovery** preserves the original model, version and validated prefix when work resumes. An explicit refresh asks for new evidence. A timeout, rate limit, invalid or duplicate response, missing pair, cancellation, or authority change stops the affected job. No new automatic retry loop was added. Active evidence is written only after validation. Pending records are durable across process restarts. If a job cannot resume, its reservation expires and the user can retry. The queue and assessment databases are separate, so a crash after sending a request but before committing the reply may require a repeat call.

## Metrics

| Measure | Meaning |
|---|---|
| Active rules | Effective rule rows for the current selection after household merging and activation |
| Occurrences | Ingredient rows evaluated, including alternative and nested rows represented in the matrix |
| Distinct ingredients | Unique nonempty normalized names and local product scopes in the matrix |
| Local checks | All evaluated occurrence and rule combinations. An empty result does not establish safety |
| Local matches | A confirmed presence, block, met requirement, preference match or verified compatibility |
| Unresolved | Nondecisive checks marked review, unknown or missing. These can overlap completed AI checks |
| Eligible AI checks | Occurrence and rule combinations that support AI under current term permissions |
| AI assessed | Eligible comparisons backed by a current validated response with no outstanding retry marker |
| Pending, failed, stale, missing, off, unavailable | Mutually exclusive coverage states for eligible checks without a current completion |
| Local only | Unsupported, private or unauthorized comparisons. They remain in the local total |
| Reused, pending and queued pairs | Scheduling counts on distinct normalized names and rule keys. These counts can be lower than occurrence counts |
| Deferred | Distinct names left out by admission or changed settings. They remain outstanding |
| Provider requests | Application attempts at the throttled provider boundary, available in job progress and results. Billing uses the existing provider usage recorder |

The 17-rule regression still evaluates 16 Avoid rules and one Prefer rule locally. Its 16 ingredient concerns are a separate measure. The tests also cover Require and Review rules, shared profiles, combined households, nested alternatives, distinct formulations and private term exclusion.

## Benchmark results

The largest cold run covered all 100,000 comparisons. It used **2,779 simulated requests**, down from 3,000 (7.4% fewer). Removing repeated full-history reads and packing requests reduced mock worker time from 1099.7 seconds to 70.3 seconds. The estimated input volume fell 58.1%. Output still scales with the number of checks. A second unchanged run reused every current pair and queued **zero** additional calls at every size.

Values run from the baseline to Phase 2B. The workload is distinct synthetic ingredients × eligible single-term rules. Each case had the same number of covered pairs in both runs.

| Workload | Pairs covered | Mock calls | Calls avoided | Local review ms | Cold worker ms | Warm scheduling ms |
|---|---:|---:|---:|---:|---:|---:|
| 10 × 10 | 100 | 4 → 3 | 1 | 49 → 46 | 247 → 265 | 11 → 10 |
| 25 × 25 | 625 | 25 → 18 | 7 | 145 → 123 | 868 → 707 | 16 → 14 |
| 50 × 50 | 2,500 | 100 → 71 | 29 | 513 → 398 | 3,634 → 1,723 | 25 → 32 |
| 100 × 100 | 10,000 | 300 → 278 | 22 | 2,051 → 1,699 | 19,439 → 8,419 | 68 → 305 |
| 250 × 100 | 25,000 | 750 → 695 | 55 | 5,369 → 4,427 | 80,585 → 21,516 | 170 → 255 |
| 500 × 200 | 100,000 | 3,000 → 2,779 | 221 | 24,206 → 14,322 | 1,099,703 → 70,282 | 584 → 557 |

| Workload | SQL statements | Full pair scans | Matrix MiB | Est. input tokens | Est. output tokens | Est. USD |
|---|---:|---:|---:|---:|---:|---:|
| 10 × 10 | 341 → 273 | 6 → 2 | 0.08 | 4,970 → 3,101 | 2,587 → 2,575 | $0.0023 → $0.0020 |
| 25 × 25 | 1,595 → 1,123 | 27 → 2 | 0.47 | 37,166 → 14,036 | 14,731 → 14,527 | $0.0144 → $0.0108 |
| 50 × 50 | 5,945 → 4,176 | 102 → 2 | 1.85 | 139,758 → 49,927 | 56,675 → 56,098 | $0.0550 → $0.0411 |
| 100 × 100 | 19,945 → 15,094 | 302 → 2 | 7.38 | 453,493 → 190,445 | 222,150 → 219,978 | $0.2013 → $0.1606 |
| 250 × 100 | 49,795 → 37,648 | 752 → 2 | 18.44 | 1,133,855 → 474,701 | 555,375 → 549,913 | $0.5033 → $0.4012 |
| 500 × 200 | 196,045 → 146,035 | 3,002 → 2 | 73.57 | 4,458,960 → 1,870,249 | 2,199,000 → 2,179,053 | $1.9882 → $1.5880 |

The 10 × 10 cold worker took 18 ms longer. Warm scheduling also took longer in some runs. The cache still reads existing rows, and the worker validates scope and consent around each request. Large-job throughput and correctness improved, while the full matrix remains a memory cost.

### Measurement method and interpretation

Each case used a fresh temporary account, synthetic ingredient names and equally sized lists of custom Avoid rules. The matrix was measured before generation. A manual cold analysis then used the real planner, SQLite reservations, structured-response validator, persistence and cache checks. The repeat was an unchanged Analyze request. The benchmark asserts full persisted coverage and zero new jobs on repeat. It uses the same authenticated request context as the application after identity validation.

Timings are single observations on Windows during other test runs. Local time includes profile resolution, report construction and deterministic findings. Cold time includes admission, execution and persistence with mocked provider and billing, excluding queue transport, progress writes and cancellation polling. Warm time measures the repeat scheduling check. SQLite counts include statements traced in the assessment database across the whole case, including setup queries and transaction statements. Full scans count unfiltered reads of the rule-analysis table. Matrix memory estimates reachable Python objects, counting shared references once. It was unchanged to the reported precision. Process peak memory and browser heap were not measured.

The cost model divides serialized UTF-8 bytes by four as a rough token proxy. Input includes chat messages and the response schema. Output uses compact synthetic findings with short explanations. Real tokenization, caching, output lengths, account routing and rates can differ. The reference is the isolated default GPT-4o mini, using [OpenAI’s published prices](https://developers.openai.com/api/docs/models/gpt-4o-mini) of $0.15 per million input tokens and $0.60 per million output tokens. OpenAI marks that model deprecated. This comparison does not change the configured model. The modeled cost reduction for the largest case is 20.1%. No charges were incurred.

The other regression fixtures exercise repeated names, overlapping rules, account isolation, multiple cooking contexts, mixed rule categories, nested ingredients, different products, term batching, missing or duplicate responses, concurrent clients and interrupted work. Those functional tests are separate from the single-term timing comparison.

## Code and verification

| Path | Responsibility in this revision |
|---|---|
| [ingredient_assessment_jobs.py](../PushShoppingList/services/ingredient_assessment_jobs.py) | Reserve requests under the SQLite write lock, share general composition, track usage attempts, recheck authorizations, and resume custom-term sets |
| [ingredient_assessments.py](../PushShoppingList/services/ingredient_assessments.py) | Account-scoped worker reads, request expiry, per-pair state, authorization fingerprint, and lightweight evidence lookup |
| [rule_analysis_jobs.py](../PushShoppingList/services/rule_analysis_jobs.py) | Plan rectangular batches, split long alternatives, merge validated parts, and checkpoint completed batches. Omit the composition prompt from checks-only requests |
| [rule_analysis.py](../PushShoppingList/services/rule_analysis.py) | Compute eligibility, reuse exact local inputs, and report separate coverage measures |
| [ingredient_option_service.py](../PushShoppingList/services/ingredient_option_service.py) | Read canonical ingredient names without deep-copying nested ingredient data |
| [food_review_alternative_service.py](../PushShoppingList/services/food_review_alternative_service.py) | Keep the single-call suggestion prompt within its prior term policy |
| [recipe_routes.py](../PushShoppingList/routes/recipe_routes.py) | Validate scope changes between pages and return job and scheduling counts |
| [ingredient-assessments.js](../PushShoppingList/static/js/ingredient-assessments.js) | Page requests sequentially, stop on interruptions, and present coverage and progress |
| [food-rule-analysis.md](food-rule-analysis.md) | Explain coverage, consent and retries to users |
| [test_food_assessment_efficiency.py](../tests/test_food_assessment_efficiency.py) and [recipe_food_review.cjs](../tests/browser/recipe_food_review.cjs) | Exercise concurrency, changed permissions, interrupted jobs, oversized rules, invalid replies, report rendering and page cancellation |
| [benchmark_food_assessment.py](../tests/benchmark_food_assessment.py) | Reproducible synthetic workloads with mocked providers and measured SQLite operations |

The isolated Windows runs used Python 3.11, pytest and Playwright Chromium. Each copied the application and test fixtures to a disposable workspace. Backend networking was blocked. Browser tests served a temporary app on loopback with external requests intercepted. No paid requests, user-data migrations, deployments, commits or pushes were performed.

| Regression group | Passing cases |
|---|---:|
| Original food rules, ingredient checks, personal profiles, recipe reviews and question workflows | 234 |
| Health conditions, assignments, verification and allergen mapping | 218 |
| Phase 2A evidence integrity | 62 |
| Recipe saving, shopping, recipe discovery and product selection | 122 |
| Targeted preview rendering | 10 |
| New Phase 2B backend cases | 23 |
| Browser scenarios including the new 601-name case | 12 |
| **Distinct selected regression cases** | **681** |

The six scale tests are separate. Suite counts exclude browser tests executed separately and do not double count reruns. One existing test caught a planning tie that repeated seven new ingredients 19 times. The planner now breaks equal-call ties by fewer repeated names and passes that regression. A restart simulation caught a request count that reset within a partially completed ingredient. Job progress now checkpoints after each validated batch. The paging browser mock initially intercepted a background GET and now handles only submissions.

### Reproducing the checks

Run the focused tests in a disposable checkout using the repository's test dependencies. The benchmark is opt-in. For a baseline comparison, use the same benchmark fixture against the starting code. It replaces the AI transport, billing recorder, progress writes and queue polling. Its account database remains real and temporary.

```powershell
python -m pytest -q tests/test_food_assessment_efficiency.py tests/test_food_evidence_integrity.py tests/test_rule_analysis.py tests/test_ingredient_assessments.py
python -m pytest -s -q tests/benchmark_food_assessment.py
```

## Limits, rollout and rollback

- The full report still materializes a cell per occurrence and rule. Memory use grows with the product of those counts. A large, cold assessment can still involve thousands of requests. The queue cap and spending controls can defer or interrupt it.
- Model quality, real provider latency, actual billable tokens, network failures and distributed multi-host scheduling were not measured. The CPU and database comparison includes local mock transport only. A simulated process interrupt tested re-entry from a fresh request context. The tests do not constitute a live infrastructure restart.
- Product or recipe changes can invalidate specific evidence while previously requested, still-authorized general work finishes. Results are projected only through current rule, name, context, age and evidence checks. Two products without distinguishing input fields cannot be reliably separated.
- Roll out matching worker and web versions together. Drain or cancel older in-flight assessment jobs before switching versions. A worker that cannot establish the original scope declines that job. Use incremental analysis to request remaining checks.
- Roll back the listed application and browser changes together after draining pending work. The prior revision can read completed assessments, rule pairs, settings and user decisions. It does not understand the new reservation keys or resume the new partial checkpoints. Preserve the account files. No database downgrade or data deletion is needed.

## Recommended Phase 2C

Trace a fixed set of saved and unsaved recipes through discovery, meal plans, pantry, shopping, labels and the recipe editor. Compare selected people, active rule identities, evidence provenance, actual findings and explanations across surfaces. Preserve purchase-only checks and other intentional differences. Include large-report rendering and a preflight request estimate for unusually large manual jobs in the review. No Phase 2C implementation is included here.
