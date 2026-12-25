# Food Rule Assessment in Recipe Preview

Open the shield beside **Ingredients** or choose **AI Tools → Food Rule Assessment**. Recipe Preview and Quick Edit share one assessment. The ingredient list stays in place. Click a row's status to go directly to its checks. Opening the assessment reads the current preview without starting an AI check.

| Goal | Where to go |
| --- | --- |
| See which ingredients need attention | **Overview**. The shield counts each selected ingredient occurrence once if it has a confirmed or possible concern. Preferences, technical failures and uncertain composition have separate indicators. |
| Compare a rule across ingredients | **Comparison Matrix**. Filter by status, rule type, ingredient or rule and select a cell for its evidence. |
| Inspect an alternative or a nested ingredient | **Overview → Alternatives & components**. Expand a bundle in the preview to see each contribution. |
| Check a label or ask a question | Open an ingredient's details for composition, decisions, shopping reminders and ingredient questions. **Verification Details** includes the recipe-wide question action. |
| Change a choice | Open the ingredient's details and choose **Edit & explore alternatives**. Only this step enters Quick Edit. |
| Update the current draft with local evidence | **Recheck** uses the current Shopping for selection and saved evidence. It makes no provider request. |
| Request new AI results | **Analyze with AI** uses the existing plan for missing or expired checks. **Retry incomplete checks** targets failed checks. Both require preflight and confirmation. |
| Check coverage or request a full refresh | Open **More assessment options** (•••). **Reassess all with AI** and the composition actions retain separate confirmations. Coverage can include alternatives and nested components. The matrix counts selected ingredients against all active rules. |
| Manage account preferences | **Settings → Rules & Automation → Food Rule Assessment Settings**. The link in the assessment opens Settings in a separate tab so the draft stays open. |

## Diagnosis

The previous worker's strict validation ran on a whole response before any pair in that response could be published. One malformed choice could discard all its valid siblings. The job then released outstanding reservations with a common error. The ingredient evaluator could incorporate a composition failure as generic uncertainty, and the old preview displayed it repeatedly as a reason to review an ingredient.

A synthetic invalid check reproduced that failure path. The historical fixed message identifies a validation stage. It cannot distinguish the rejected field, index, text, or finding. Missing and duplicate coverage, refusal, truncation, decoding failure, quota errors and local save failures have separate paths in the current worker. No private historical output was used to infer a more specific cause.

## Architecture

```mermaid
flowchart TD
    S[Shopping for] --> H[Account household and active assignments]
    D[Recipe draft and selected options] --> P[Recipe preview projection]
    H --> M[Occurrence by rule matrix]
    P --> M
    L[Scoped saved recipes and product declarations] --> E[Existing product and relationship evaluator]
    C[Actor-scoped catalog and source answers] --> E
    M --> E
    B[Bounded local comparison cache] <--> E
    A[(Account SQLite assessments and claims)] --> E
    E --> V[Validate cell identities and classify evidence]
    V --> U[Shield, ingredient details and workspace]
    U -->|Explicit AI action| F[Sharing policy, preflight and confirmation]
    F --> J[Existing job admission and leases]
    J --> W[Scoped worker and structured batches]
    W --> O[OpenAI chat completion]
    O --> R[Envelope and component validation]
    R -->|Valid results and remaining reservations| A
```

## Assessment sequence

```mermaid
sequenceDiagram
    actor User
    participant UI as Recipe Preview
    participant Server as Preview and household
    participant Eval as Local evaluator
    participant Store as Scoped caches and claims
    participant Worker as Assessment worker
    participant API as OpenAI
    UI->>Server: Request draft projection with food review
    Server->>Server: Resolve authorized records and chosen occurrences
    Server->>Store: Read current answers, decisions, cached findings and jobs
    loop Each distinct evidence input and rule
        Server->>Eval: Check declarations, relationships and linked composition
        Eval-->>Server: Evidence and independent processing state
    end
    Server->>Server: Verify complete row and column coverage
    Server-->>UI: Matrix, counts and eligible unresolved keys
    User->>UI: Open shield or ingredient
    UI->>UI: Browse and filter existing results
    opt Explicit analysis or targeted retry
        UI->>Server: Request usage estimate for selected subset
        Server-->>UI: Authorized estimate
        User->>UI: Confirm usage
        UI->>Server: Submit with scope token
        Server->>Store: Recheck policy and reserve unclaimed work
        Server->>Worker: Dispatch scoped job
        Worker->>Worker: Verify owner, consent, active rules, model and leases
        Worker->>API: Send bounded indexed data and strict schema
        API-->>Worker: Structured completion or technical failure
        Worker->>Worker: Reject unsafe envelopes and validate individual components
        Worker->>Store: Commit valid findings and retain incomplete claims
        UI->>Server: Refresh current projection after progress
        Server-->>UI: New coverage and updated evidence
    end
```

The provider branch was exercised with a mock. The preview and assessment tests used isolated temporary accounts.

## Data contracts and scope

- Each active authored rule has a column. A shared assignment appears once, while two separate records with identical terms have distinct identifiers. Dietary profiles enable linked records, independent records remain active and manual pauses take priority. Account ownership and sharing come from the existing server-side household. Settings filters have no effect.
- The recipe fingerprint, requirement, option and component position identify an occurrence. The row position joins to the original preview item for quantity, unit, preparation, original text and selected product fields. Ingredient normalization is separate from occurrence identity. The column identifies the rule type, label and non-health dietary group. Cells carry the column ID, dietary status, explanation, source, evidence chain, matched terms or potential constituents, verification steps, assessment method, AI coverage and processing state.
- Direct declaration or documented composition can establish a conflict. A possible formulation or an unverified AI inference can raise a concern. A precautionary declaration stays uncertain. The local evaluator remains authoritative. A missing sourcing preference stays unverified. The renderer supports not applicable, but the current rule model has no per-food exclusion scope that would justify assigning it by inference.
- Explicit `linked_recipe_url` and `subrecipe_url` references use the same local account-scoped loader as Recipe Preview. No name-based guessing or external URL fetching occurs. The projection memoizes saved reads per URL, bounds traversal and reports unresolved links as missing composition. The parent evidence is rebuilt on the next projection, including Recheck. Existing inline components and substitutions continue to use the selected bundle.
- The manual Analyze path sends only a subset of server-permitted keys. Every alternative in a rule must be authorized. Custom-term consent, privacy checks and ingredient admissibility remain in force. Turning off AI clears custom-term consent under existing settings behavior. Labels, household names, medical context and private notes are excluded from provider prompts. The full matrix itself stays in the private projection.

## Read-only coverage checks

1. In **Settings → Rules & Automation**, compare **Shopping for**, **Applies to** and **Activation**. Active means independent or linked to an enabled dietary profile, with manual pauses and recipient exclusions removed. The selected people must intersect the remaining recipients.
2. In **Recipe Preview → Ingredients → shield → Comparison Matrix**, reset the view filters to see every selected row and active rule record. An independent local finding can exist without an AI entry.
3. Open **Food Rule Assessment Settings** under **Rules & Automation** to read the AI state and **Include custom food terms**. No change, save or analysis is needed. In Recipe Preview, **Food Rule Assessment → More assessment options** distinguishes local-only, off, missing, pending, assessed, expired and unavailable coverage. Individual checks show coverage in their details. The local-only label does not disclose which test rejected a particular term.

The server groups AI work by category and normalized, distinct, sorted matching terms. A rule must have terms. Every alternative must be gluten, a mapped allergen topic, or a permitted custom term with custom sharing enabled. Custom terms must be 2–60 characters, at most five words, using word characters, spaces, apostrophes, ampersands or number signs. The filter rejects nutrient-quantity patterns. Longer lists of alternatives use batches. A single ineligible alternative keeps the whole rule local.

Each ingredient identity must also be nonempty and pass the food-text filter. The filter checks length (120 characters), restricted characters and phrases, personal and health vocabulary, health classification, web addresses and long digit sequences. Its implementation is in `ingredient_assessments.clean`, `rule_analysis.permitted`, `custom_term` and `specifications`. A rule can be eligible while AI is off. Scheduling separately requires an active actor, enabled AI, available storage and valid scope. It also accounts for existing work, fresh results, allowances and queue limits. A count of one eligible rule alone cannot identify a particular exclusion.

## Provider contract

The worker in `PushShoppingList/services/rule_analysis_jobs.py` uses the existing OpenAI client, model resolver, usage recording and throttling. Its system prompt treats input as untrusted food data, specifies the exact batch dimensions, preserves inclusive alternatives, distinguishes avoid, review, require and prefer, and asks for specific conditional mechanisms and verification steps. It forbids invented declarations, certifications and safety claims.

The client factory in `recipe_extract_service.get_openai_client` takes `OPENAI_API_KEY` from the server process environment. The model resolver uses `OPENAI_RECIPE_MODEL`. The request sets `store=False` and a 6,000 completion-token ceiling. These are source-level configuration names and limits. No live key or configuration was inspected.

The strict `ingredient_rule_checks` JSON Schema requires one check for every zero-based ingredient and rule index combination. Every object has exactly the following fields.

| Field | Contract |
| --- | --- |
| ingredient, rule | Integer local indices within the requested batch |
| finding | no_indication, potential_conflict, cross_contact, verify or unknown |
| reason, verify | Strings of at most 260 characters, with restricted-text and unsupported-claim filters |

For `no_indication`, both strings must be empty. The server writes the explanation from the ingredient and rule. Actionable findings require both fields. Generic reasoning is downgraded to unknown. Optional composition work uses the existing separate `assessments` array. A refused, truncated or undecodable response cannot be salvaged. For a valid envelope, the worker independently validates unique index pairs and composition rows. A duplicated identifier invalidates all copies of that identifier. Multi-part OR rules remain unpublished until all parts validate.

The maximum normal batch is 36 pairs and 12 names, subject to the configured lower limit and byte budget. Large term sets split into groups of 25. Retry mode reduces the pair and name limits. Each confirmed attempt has a bounded plan and no unapproved repair loop. An interrupted job retains outstanding work for a later confirmed retry.

## Persistence and performance

No new database schema, migration, provider or background service is required. Existing per-account SQLite tables retain composition, evidence decisions, rule findings and remaining claims. Rule analysis version 2 makes previous prompt results stale. AI inferences reuse the normalized identity, allowed culinary context and category plus normalized alternatives within the account, with model, version and age checks. User- and product-specific evidence is reconciled locally on each projection.

The bounded process cache holds up to 8,192 local comparisons. Its keys include actor, selection, rule definition, expanded ingredient, catalog, context, consent, model and engine versions. Mutable AI history, claims, decisions and source answers bypass cross-request local memoization. Per-projection reuse and the existing SQLite inference cache still apply. Identical work is shared without collapsing displayed occurrences.

## Verification and limitations

The synthetic recipe generated 10 selected rows, 17 rule columns and 170 unique checks. Local evidence yielded 0 confirmed conflicts, 5 possible conflicts on 3 ingredients, 127 no-evident-conflict results, 28 insufficient-information results and 10 unverified preferences. These are fixture observations. They do not establish the composition of any real product.

| Synthetic cold workload | Matrix time on the test host |
| --- | ---: |
| 10 × 17 | 0.029 s |
| 50 × 30 | 0.173 s |
| 100 × 50 | 0.581 s |

Timings cover the local matrix function on synthetic inputs, excluding browser rendering, network latency and provider time. Incremental tests check one added rule and one edited row. The failure tests cover rejection, duplicate indices, truncation, restricted text, rollback, partial publication and targeted retry. Browser checks use the actual Flask preview with temporary account data and blocked external browser requests. The supplementary full-width matrix screenshot widens the capture surface only, keeping the native cell dimensions.

The formulation and language vocabulary is finite. Product-specific declarations, supplied recipe links and actual preparation still matter. Inferred relationships cannot establish absence, certification or medical suitability. No live-provider result, production latency, paid evaluation or private account outcome was verified.

## Changed files

| Area | Files |
| --- | --- |
| Server integration | `PushShoppingList/app.py`, `PushShoppingList/routes/recipe_routes.py`, `PushShoppingList/templates/layouts/app_layout.html` |
| Projection and scope under `PushShoppingList/services` | `personal_profiles.py`, `recipe_food_review.py`, `rule_analysis.py`, `assessment_matrix.py` |
| Evidence and jobs in the same services directory | `food_answers.py`, `ingredient_assessments.py`, `ingredient_relationships.py`, `ingredient_terms.py`, `ingredient_assessment_jobs.py`, `rule_analysis_jobs.py` |
| Preview under `PushShoppingList/static` | `js/app.js`, `js/ingredient-assessments.js`, `js/recipe-preview-review.js`, `js/food-rule-workspace.js`, `css/food-rule-workspace.css` |
| Regression coverage under `tests` | `test_food_rule_workspace.py`, `test_food_assessment_efficiency.py`, `test_rule_analysis_failures.py`, `browser/food_rule_workspace.cjs`, `browser/recipe_food_review.cjs` |
| Documentation | `docs/food-rule-workspace.md` |
