# AI Pantry Phase 2C · Food Rules across the application

## Executive summary

**748 selected regression cases and six scale workloads passed.** The 100,000-comparison run estimated 2,779 calls in 333 ms, executed 2,779 simulated calls and queued zero new calls on an unchanged repeat. The scheduling and evaluation changes were tested locally against disposable accounts.

Starting revision `8229afc1` includes Phase 2B. The most consequential inconsistencies appeared when a feature reconstructed an ingredient or recipe from a smaller representation. For example, the meal planner combined the people and ingredients of two portions before checking either person. A person assigned rice could receive a warning about somebody else's wheat. The new code keeps recipient assignments until the review is complete and still combines quantities for shopping.

Saved discovery now has the same source and cooking context as Food Review. Private product details survive planning and pantry normalization. A decision about one alternative no longer hides an inference about an entire list of alternatives. Changing Shopping for in another tab refreshes the profile heading, mounted pantry cards and current list markers. The manual AI usage preview uses the same admission, retry and batching logic as the worker.

The work uses the account database and extends the evaluation services and job flow described in [Phase 2B](food-rule-assessment-phase-2b.md). No schema changes were needed. Findings below refer to synthetic local reproductions. This investigation did not evaluate model accuracy or establish food compatibility.

## Architecture before the changes

```mermaid
flowchart TD
    P[Shopping for and profile assignments] --> R[Effective food rules]
    R --> E[Shared product evaluator]
    K[(Account knowledge and decisions)] --> E
    F[Saved source and preparation] --> V[Food Review] --> E
    F --> D[Discovery display fields] --> E
    M[Meal portions and ingredient bundles] --> A[Batch-wide people and purchases] --> E
    B[Pantry product] --> N[Normalized name and limited identifiers] --> E
    S[Manual confirmation] --> Q[Reserve and queue] --> W[Plan batches and execute]
    W --> K
```

## Architecture after the changes

```mermaid
flowchart TD
    P[Shopping for] --> H[Household and active assignments]
    L[Explicit portions or pinned list] --> H
    H --> R[Effective categories and matching terms]
    F[Recipe source and selected components] --> D[Scoped discovery and recipe review]
    M[Meal snapshots] --> A[Private components by portion]
    A --> V[Review assigned portions]
    A --> T[Combine shopping quantities]
    T --> S[Review with destination list rules]
    B[Identified pantry batches and labels] --> E[Shared product evaluator]
    R --> E
    D --> E
    V --> E
    S --> E
    K[(Account evidence and decisions)] --> E
    E --> U[Feature-specific findings]
    I[Read-only manual preview] --> Q[Shared eligibility and batch planning]
    C[Confirmed submission] --> Q
    Q --> I
    Q -->|Authorized job only| W[Worker validates and publishes]
    W --> K
```

## End-to-end behavior

```mermaid
sequenceDiagram
    participant A as Profile editor
    participant H as Household service
    participant B as Another open tab
    participant E as Local evaluator
    A->>H: Select people with the current revision
    H->>H: Validate membership and persist selection
    H-->>A: Saved
    A-->>B: Food rules changed
    B->>H: Request current heading and list pin
    B->>E: Recheck mounted rows using account evidence
    E-->>B: Current markers only
    B->>B: Update warnings and keep search and form state
    Note over H,E: Opted-in rule activation may schedule new keys on save
    Note over B,E: Reading markers requests no AI
```

```mermaid
sequenceDiagram
    participant U as Recipe editor
    participant S as Scheduler
    participant D as Account database
    participant W as Batch planner and worker
    U->>S: Preview a manual operation and scope
    S->>D: Read current evidence, claims and retry checkpoints
    S->>W: Plan remaining batches locally
    W-->>U: Request count and estimated token volume
    alt Cancel
        U->>U: Keep the estimate visible
    else Confirm
        U->>S: Submit with sharing scope and confirmation
        S->>D: Recheck and reserve under write lock
        S->>W: Dispatch admitted work
        W->>W: Check authority and allowance for each request
        W->>D: Commit validated results or partial progress
        U->>D: Reload current coverage through Food Review
    end
```

## Feature inventory and consistency matrix

Paths are relative to `PushShoppingList`. Unqualified Python modules are in `services` unless identified as routes. The evaluator is `services/product_food_checks.py:evaluate_product`. It follows `ingredient_relationships.assess`, scoped user decisions, source answers and `rule_analysis.reconcile`. Unless noted, the active selection is resolved by `personal_profiles.Household.merged/effective` and `food_rules_service.load_food_rules`. Read-only projections reuse the current account snapshot. A new request reads the current state. Only eligible active keys are counted as AI coverage.

| Surface and entry point | People, inputs and evaluation | Result, refresh and inference |
|---|---|---|
| Individual, family and household configuration · `routes/product_routes.py:personal_profiles`, `personal_profiles.py:handle` | Revisioned selection, assignments, inheritance and overrides. Active family roster, linked owner and archived members determine recipients. | Profile header and attributed conflicts. Selection changes publish invalidation. New rule jobs require prior opt-in. |
| Food Rules & Health · `food_profiles_service.py`, `condition_restrictions.py`, `condition_auto_links.py`, `dietary_preferences.py` | Profile rows, active IDs, linked restrictions and independent rules determine eligible terms. Label editing and category changes are distinct. | Saved settings drive reevaluation. Guided suggestion and reference research are separate explicit workflows. A condition name alone is not sent to the ingredient worker. |
| Draft rule tester · `routes/product_routes.py:test_food_rule_preview` | One supplied rule and sample. No selected profile edit or persistence. | Local outcome, term and source. |
| Saved library, cookbooks, favorites and reapply · `routes/main_routes.py:recipe_food_rule_status`, `apply_food_rules_to_saved_recipe`, `food_review_scope` | Current recipients, saved source, selected bundle and alternative counts through `recipe_food_review.summary`. | Rebuild markers on projection. Library bulk composition is optional and requires confirmation. Reapplying checks leaves saved recipe content intact. |
| Saved discovery, filtering and ranking · `mobile_recipe_cards`, `recipe_discovery.local_search`, `discovery_matches.RecipeMatches` | Current recipients or explicitly requested entire household. Saved selections, source fingerprint and recognized context. Compare ingredients together and apply availability and search filters separately. | Card conflicts, reviews, preference count, stock and swaps. Reproject on rule changes. Displayed profile tags and text search terms are descriptive metadata. |
| AI recipe ideas, recommendations and generated drafts · `recipe_discovery.generate/project/apply_draft` | Reproject generated ingredients against current recipients. A title match cannot confer a saved source's private answers. Pantry substitutions also screen the revised recipe. | Generation is a separate AI action. Reopening a result uses local matching. Import may schedule checks under saved settings. |
| Import, menu extraction and recipe creation · `recipe_extract_service.py`, `routes/recipe_routes.py:_menu_recipe_food_review_status`, `recipe_edit_service.save_recipe_output` | Extracted text and inferred components remain subject to local evaluation. Menu summary uses selected ingredients and shopping warnings. | Extraction can use AI. Successful saves enter `ingredient_assessment_jobs.on_import` under configured import, addition, change and freshness settings. |
| Full editor and Quick Edit · `check_draft_ingredients`, `/api/recipe_preview/food-review`, `recipe_food_review.check_components` | Current recipients, draft cooking fields, original source or draft scope, nested components, optional items and product identifiers. | Recheck after input changes. Keep unsaved edits local. A manual check or authorized save can request AI. |
| Food Review and Analysis Report · `recipe_food_review.preview/inspect_item`, `rule_analysis.matrix`, `ingredient-assessments.js` | Same local projection for inline rows and report cells. Source-specific and product-specific evidence remain separate. | Each occurrence counts locally. Distinct eligible requests drive preflight. Complete AI coverage can coexist with unresolved findings. Opening and expanding the report make no provider calls. |
| Alternatives · `recipe_food_review.suggestions`, `food_review_alternative_service.suggest_food_review_alternatives`, `discovery_matches.py` | Check authored alternatives, pantry candidates and proposed swaps. Alternatives do not enter the selected bundle without a selection. | Suggestions can invoke AI explicitly. Returned candidates still receive local checks. No automatic replacement. |
| Meal schedule, prep and shopping review · `meal_plan_service.meal_ingredient_snapshot`, `meal_plan_shopping_service._source_requirements/_review_people` | Retain scheduled ingredient snapshots and serving basis. Explicit member portions take priority where personal profiles exist. Unassigned portions use Shopping for. | Reevaluate warnings before adding. Review token includes contributions and findings. No AI call for quantity aggregation. |
| Current list and store view · `routes/main_routes.py:shopping_views_context/recipe_view_section` | Pin for the current list or current selection. Merge planner evidence privately by purchase group. Generic rows screen Avoid and Review. | Recompute markers on load and on rule notifications. Show purchase quantities without revealing component identifiers. |
| Named lists · `meal_plan_shopping_service._list_detail` | Named-list pin or current selection. Combine the components of included contributions. | Reevaluate on detail request. List checkmarks remain separate from verification. |
| Product search, ranking and selection · `product_selection_service.rank_product_candidates/recheck_personal_choices`, `food_rules_service.annotate_product_food_rules` | Shopping destination rules. Candidate ingredients, warnings, attributes and serving data go through local product checks. | Hard eligibility controls selection even after AI ranking. Recheck personal choices on use. Incomplete label information stays visible. |
| Pantry and replacement shopping · `pantry_service.normalize_pantry_item/add_or_increment_pantry_item`, `pantry_workspace_data`, `pantry_cleanup._commit_shopping` | Inventory uses current recipients. Replacement shopping uses destination rules. Separate products and label versions keep separate batch identities. | Marker-only refresh avoids running maintenance or clearing the active form. Replacement checks are local. |
| Pasted labels and barcodes · `personal_profiles.Household.check_label` | Resolve local barcode, UPC or GTIN, then evaluate the available or supplied label for each recipient. | A barcode alone is not evidence of composition. No remote lookup or AI on this path. |
| Photo labels and questions · `food_label_scanner.checks/handle`, `food_questions.describe`, `food_answers.evidence` | Profile-specific concerns, accepted scan terms, dated facts, photo references, recipe source and preparation. | Explicit scan or question generation can invoke AI. Check accepted evidence locally on reuse. Partial, disputed and expired answers retain uncertainty. |
| Export, print and PDF · `recipe_preview_service.build_recipe_preview_pdf_html/render_saved_recipe_pdf`, `recipe_pdf_settings.py` | Render saved recipe content and selected print options. The interactive recipient matrix and private answer history stay outside the recipe export. | No new evaluation job for printing. Historical files are not regenerated on profile changes. |
| Background jobs · `ingredient_assessment_jobs.schedule/run_assessment`, `rule_analysis_jobs.run` | Account, consent, model, normalized name, authorized terms and cooking context. Resume still-valid work. | Atomic reservation, allowance checks, retries by request, validation before publication. Reuse completed pairs. Cancellation cannot undo an already sent request. |

## Findings and verification

Each row identifies an observable defect or a requested addition. All locations below are under `PushShoppingList`. Severity describes the potential impact of the discrepancy. Confidence describes the reproduction, independently of whether a provider might infer something different.

| ID · severity · confidence | Location and reproduction | Observed behavior and impact | Expected behavior, correction and final verification |
|---|---|---|---|
| C-01 · High · High | `routes/main_routes.py:mobile_recipe_cards`, `services/recipe_discovery.py:_food_match`. Save grilled Thai bouillon and analyze that context. Reopen through local search. | The matcher used an empty cooking context. A context-specific inference could disappear or a different result could be selected. | Feed the allowlisted saved context into discovery. The matcher and preview now use the same key. Repeated navigation adds zero calls. Fixed. |
| C-02 · High · High | Same entry points. Record a source-specific ingredient disclosure about rice, then search the saved recipe. | Review detected the conflict while the saved card omitted it. | Propagate the private source fingerprint internally, keep generated drafts unbound and expose neither the private ID nor the fingerprint on result cards. Tested with a same-name generic item. Fixed. |
| C-03 · High · High | `services/meal_plan_shopping_service.py:_source_requirements/_review_people`. Assign rice to one person and wheat to another in the same batch. Reverse the assignments. | The union of recipients was applied to every bundle. An unrelated person received the wheat warning. | Associate each component with the recipients of its portion and evaluate only their bundle. Retain totals, owner links and the fallback for unassigned meals. Both directions pass. Fixed. |
| C-04 · High · High | `_source_requirements` and `_list_detail`. Confirm an ingredient in one version of a salsa, then shop for the original, a different UPC and a new version. | The private contribution omitted identifiers and version. The original lost its decision scope, with a risk of using generic evidence instead. | Preserve the shared evidence fields including nested choices. Only the original matches the decision and identifiers stay out of the returned named-list quantities. Fixed. |
| C-05 · High · High | `routes/main_routes.py:shopping_views_context`, `current_shopping_quantity_sources`. Add a blend containing wheat to the current list from a plan. | Only the name remained at the warning check. Named lists had the private composition, but current-list warnings could omit the conflict. | Pass the private components separately by purchase group to the local check. Both initial and refresh projections flag the blend. Public sources contain no UPC. Fixed. |
| C-06 · High · High | `services/pantry_service.py:normalize_pantry_item/add_or_increment_pantry_item`. Increment stock under one ingredient name with a new identifier, a different formulation or no identifier. | Normalization dropped several product fields. The merge path allowed incompatible batches, risking the wrong product evidence. | Preserve product fields and split identity, brand, product-name or label mismatches. Existing matching batches still increment normally. Identity and pantry suites pass. Fixed. |
| C-07 · High · High | `pantry_service.py` and `personal_profiles.py:check_label`. Save a local UPC with a label containing wheat. Look it up without pasting more text. | Lookup returned no label. Storage had discarded the text. | Normalize supplied ingredient text or a statement into the supported ingredient field. The barcode check and pantry marker now agree. No label is fabricated for an unknown code. Fixed. |
| C-08 · High · High | `services/rule_analysis.py:reconcile/matrix`. Reject soy for a combined citric-acid-or-soy rule with a possible citric acid finding. | The first decision suppressed the entire rule inference and its report details. | Suppress the combined inference only when every term is accounted for. The independent concern remains a review, never an automatic block. Fixed. |
| C-09 · Medium · High | `static/js/personal-profiles.js`, `pantry-workspace.js`, `routes/main_routes.py`. Change Shopping for in a second tab while searching pantry for wheat. | The original heading and warning remained stale. The earlier browser run timed out waiting for the new heading. | Refresh heading and visible markers using current account data. Version checks reject stale replies. The browser test verifies warning removal, restoration and the retained search. The list endpoint also passed server-side checks. Fixed for these surfaces. |
| C-10 · Medium · High | `_review_people`. Review 500 contributions to the same recipe and person. | The profile and recipe metadata were each resolved 500 times. | Cache both inside one review only. Each resolves once, and the next review sees edits. Timings below. Fixed. |
| C-11 · Medium · High | `static/js/ingredient-assessments.js:matrixView`. Include local-only comparisons. | Overall and per-row AI counts used all local comparisons as the denominator. This could suggest that an unauthorized check was still owed. | Use eligible pairs for AI progress. Keep total local checks and label local-only counts separately. Existing coverage and rendered matrix checks pass. Fixed. |
| C-12 · Medium · High | `routes/recipe_routes.py:food_assessments`, `ingredient_assessment_jobs.py`, `rule_analysis_jobs.py`. Request a manual check on a cold, partial or warm account. | Previously the user could see the ingredient count but could not tell how many requests remained. | Added a read-only preview and confirmation summary. Cold, warm, pending, partial, forced, newly added, paginated and unpriced cases are covered. Implemented. |
| C-13 · Medium · High | `ingredient_assessment_jobs.schedule`. Preview against a composition-only database from before rule analysis. | The first preview implementation tried to read tables that did not yet exist and returned 503. | Detect available tables on the read-only connection. A synthetic legacy account previews both operations without modifying the database. Fixed during implementation. |
| C-14 · Low · High | `tests/test_meal_planner.py`. Run the desktop control inventory assertion against the starting templates. | It expected the Use Soon heading and data loop in `app_workspaces.html`. Those elements already lived in `ai_pantry.html` at the starting revision. | Preserve both content assertions in the template that renders them. Leave the unrelated workspace checks intact. The rerun passes. Test repaired. |

### Rule propagation, decisions and deliberate differences

- **Shopping for** determines the default audience. The household expands to active members. A meal with explicit recipients, a pinned shopping list and an explicit whole-household discovery request can intentionally have different audiences. Selecting an empty profile must not reactivate a former person's restrictions.
- **Food Rules & Health** supplies active category and term sets. Identical sets can be checked once with individual attribution retained. Reordering and renaming do not require new evidence. A new or edited term set changes the analysis key. Removing or disabling the rule removes it from the current projection. Stored facts remain available when the same eligible key is reactivated within its freshness period. Condition links and independent manual assignments are covered by the health regression tests.
- **Avoid** can block confirmed presence. **Review** can require attention without a prohibition. **Require** can remain unmet or unknown. **Prefer** affects preference indications. Purchase attributes such as certification are checked where product data is available. Generic list markers intentionally check Avoid and Review. Product selection also checks requirements. Contradictory requirements remain configuration issues with separate recipient attribution.
- **Identity and provenance** follow the selected option and its nested ingredients. General knowledge can follow canonical names across recipes. Product decisions use exact preparation, selected components and identifiers. Recorded answers also need the same source. A brand or product name is not proof of formulation. Explicit declarations and conflicting or incomplete information take priority over a reassuring inference.
- **Unknown and absence** are separate. A missing panel, incomplete scan, unresolved formulation, conflicting disclosure or expired answer requires rechecking. A verified exception cannot silently erase an explicit warning. Acknowledging a finding does not edit the underlying rule. User confirmations, rejections and restores use the existing scoped decision table. The recorded answer and photo workflows retain their own provenance.
- **Historical behavior** is intentional. Planning uses the ingredient quantities and options captured for the meal. Changing a recipe does not rewrite prior allocations. Newly captured plans and redisplayed warnings use the available snapshot. Older batches without component membership retain the original batch-level fallback. No missing history was invented.

### Duplicate logic review

| Concern | Decision |
|---|---|
| Household audience and rule activation | Retain `Household.merged` for attribution and `effective` for product-safe records. Cache only within a single meal review. |
| Ingredient matching and explanation severity | Keep the shared product evaluator, relationship evidence ranking and context-aware reconciliation. Preserve the recipe-specific treatment of purchase-only checks and configuration conflicts. |
| Discovery versus recipe review | Keep whole-recipe ranking and ingredient-by-ingredient review separate. Share the source fingerprint, cooking context and selected options. |
| Shopping views | A single `_list_food_status` projects the initial list and the marker-only update. The private components do not enter public quantity records. |
| Label images versus pasted labels | Preserve scan-specific photo references, quality and acceptance logic. Both use the current household. Reviewed label facts enter the existing answer flow. |
| Cache, eligibility and retries | The scheduler reads the same claims and freshness conditions for a preview and a submission. Worker and preview share request fields, group keys, offsets, composition chunks and the rule planner. No second job store or prediction model was added. |
| Exports and global search | Text search, tags, recipe PDFs and print settings have different purposes from recipient-specific evaluation. No private rule matrix was added to these outputs. |

## AI usage preview and controls

The browser sends `action=preflight` and the requested operation to the existing assessments endpoint. It uses at most 600 distinct names per page and binds requests to the displayed sharing policy. The server checks the account, consent, allowed terms, culinary scope, current cache, pending work, retry checkpoints and queue capacity. It opens the assessment store read-only. An estimate creates no job, reserves no slot and records no usage. Confirmation remains a separate operation. Settings or eligible key changes can require reopening the report.

For rule analysis the confirmation lists distinct names, active rules, total comparisons, eligible pairs, current results, pending work, outstanding work and estimated provider requests. Reassessing can request current results again. Composition-only checks show their own pending, current and requested counts. Simple locally known ingredients can need no composition call. The browser sums page estimates. The scheduler checks the actual queue and allowance on submission. The worker checks authority and usage again before sending. Queue contention, newly completed jobs and changed permissions can affect the final count.

Input tokens use serialized messages and schema bytes divided by four, rounded up per request. Output uses the configured maximum of 6,000 tokens per request as a high-output scenario. The model and feature pricing function uses existing configuration. A dollar amount is omitted when reliable input and output rates are absent. The estimate is neither a guaranteed ceiling nor a bill. Model output length, pricing, routing, caching and actual processing can differ. Tests inject synthetic rates and confirm that unconfigured pricing produces no dollar amount.

The ordinary defaults remain 12 names and 36 pairs per provider batch, 25 alternatives per long-rule part, and 40 custom terms per composition set. Smaller operator settings and retry limits still apply. Plan limits remain separate from automatic daily admission. Other AI features, including import, recipe generation, label transcription, question generation, alternatives and product ranking, retain their own triggers and usage controls. This preview covers the manual ingredient and rule assessment actions.

## Performance and scalability

The phase comparison uses the six original synthetic workloads, an isolated account and a simulated structured response. Phase 2B times are from the previous report. The new test also asserts that every cold request count equals its preflight estimate, every pair is persisted and a repeat analysis queues zero new work. The preflight does one read of the pair history and creates no job. The following timings are milliseconds. Each arrow runs from Phase 2B to Phase 2C.

| Names × rules | Covered | Estimated and actual calls | Preflight | Local review | Mock worker | Warm scheduling | Matrix MiB |
|---|---:|---:|---:|---:|---:|---:|---:|
| 10 × 10 | 100 | 3 | 12 | 46 → 44 | 265 → 175 | 10 → 11 | 0.08 |
| 25 × 25 | 625 | 18 | 15 | 123 → 96 | 707 → 529 | 14 → 12 | 0.47 |
| 50 × 50 | 2500 | 71 | 21 | 398 → 318 | 1723 → 1443 | 32 → 23 | 1.85 |
| 100 × 100 | 10000 | 278 | 36 | 1699 → 1363 | 8419 → 5890 | 305 → 159 | 7.38 |
| 250 × 100 | 25000 | 695 | 67 | 4427 → 2997 | 21516 → 15173 | 255 → 144 | 18.44 |
| 500 × 200 | 100000 | 2779 | 333 | 14322 → 12353 | 70282 → 66605 | 557 → 558 | 73.57 |

The provider call count and full worker comparison scan count are unchanged at all six sizes. The application still builds a full matrix. The 500 × 200 run measured 146035 assessment database statements and two unfiltered pair reads across the post-preview workload. Memory is an estimate of the retained Python object graph. These single Windows runs overlapped other checks. Small differences in either direction do not establish a speedup or regression. The worker measurement excludes provider latency, transport, queue polling, billing and progress writes.

### Repeated meal review

An isolated timing probe called `_review_people` with one saved URL, one recipient and one repeated wheat line. It counted Household.effective and load_recipe_output_metadata invocations. Both runs produced the same deduplicated warning. The committed regression changes the rule between two calls to catch accidental long-lived caching.

| Contributions | Before ms | After ms | Effective rule resolutions | Saved metadata reads |
|---:|---:|---:|---:|---:|
| 5 | 18.38 | 8.73 | 5 → 1 | 5 → 1 |
| 50 | 139.74 | 31.81 | 50 → 1 | 50 → 1 |
| 500 | 1266.17 | 238.52 | 500 → 1 | 500 → 1 |

### Report rendering

The paging scenario also exercises the actual matrix renderer at 390 × 844 using compact synthetic cells. The test times opening through the first layout and then expanding one ingredient. Chromium heap measurements bracket synthetic object creation and rendering with garbage collection before each scenario. The measured delta includes fixture objects. It excludes renderer process memory, full network payloads, real explanation lengths and server computation.

| Names × rules | Open ms | First expansion ms | Approximate JS heap change MiB | Rule cells mounted |
|---|---:|---:|---:|---:|
| 10 × 10 | 72 | 6 | 0.14 | 10 |
| 100 × 100 | 65 | 7 | 1.06 | 100 |
| 500 × 200 | 133 | 16 | 7.50 | 200 |

All summaries remained accessible and fit the dialog width. The largest report created 500 summaries and only 200 detailed cells after the first expansion. Opening every row would still increase memory. The backend materialization and browser payload remain scaling limits.

## Regression and browser evidence

| Required scenario | Evidence and observed result |
|---|---|
| A · Household change | `test_household_changes_across_saved_recipe_editor_discovery_and_pinned_list` switches between an empty member, owner, both and everyone. The list pin survives. The pantry browser case updates a second tab without losing the search. |
| B · New restriction | The account preflight case adds soy after three checks. Exactly one new pair and three current pairs remain. Earlier tests cover relabeling, deactivation and repeated saves. |
| C · Product substitution | The salsa test changes UPC and formulation independently. Pantry identity tests cover six product fields and an unidentified incoming batch. Named list output contains no source UPC. |
| D · Ingredient substitution | The saved selection test switches between water and a broth bundle containing wheat. Discovery, selected recipe summary and the planned snapshot agree. The current-list test verifies nested composition after purchase grouping. |
| E · Conflicting profiles | One person requires gluten while another avoids it. Both names appear in the configuration issue. The blocked ingredient remains attributed to its owner. |
| F · Incomplete knowledge | Unverified bouillon, partial labels, contradictory and expired answers, missing barcodes, generic estimates and incomplete worker replies remain reviewable. |
| G · Seventeen rules | The fixture includes 16 Avoid rules and one Prefer rule. There are 17 local comparisons for one occurrence, 16 screening warnings, and a separate AI denominator. The product evaluator, editor, discovery and shopping projections are checked independently. |
| H · Interruption and change | Redelivery rejects an obsolete added key while the original nine checks remain reusable. A separate interrupted long rule resumes two remaining requests out of three. Phase 2B tests cover cancellation, concurrent jobs, queue pressure and partial redelivery. This is a simulated restart. |
| I · Repeated navigation | Repeated preview and saved discovery reuse the original single request. Opening an analysis report and cancelling a usage preview create no provider work. Tests cover local shopping and pantry reads separately. |
| J · Account isolation | A second account cannot use the first account's job or evidence. Disabled previews fail and changed sharing scopes return 409. Profile, scan and PDF preference suites cover private records. |

### Browser validation

The Browser plugin was unavailable. The existing pytest and Playwright runner launched headless Chromium on Windows with a loopback Flask app, isolated cookies and intercepted external requests. Tests used `/#aiPantrySection`, `/#currentRecipeUrlLogCard` and `/recipe/edit?viewer_user_id=user-a&url=…#recipe-preview` on a temporary port. The editor and pantry runs include desktop 1440 × 900 and mobile 390 × 844. The pantry layout scenario also covers 320, 768 and 1440 pixel widths. Light and dark themes were exercised.

| Check | Observed result |
|---|---|
| Page identity and usable content | Expected route, title, recipe heading, controls, pantry cards and report rows rendered. |
| Runtime and console | No blocking application overlay or uncaught page error in the selected flows. The matrix and two-tab tests checked warning and error logs. |
| Manual assessment | Open AI Tools, recheck, open the report, launch Analyze, dismiss the estimate and verify that the only submission was preflight. Confirm the next attempt and inspect nine completed checks with unresolved concerns still visible. |
| Mobile positioning | The initial estimate extended behind the fixed navigation at the captured position. Centering the estimate on dismissal and checking its lower bound on mobile corrected the view. |
| Two tabs | A second same-origin page changed the selection via the profile endpoint and emitted the application's change notification. The first page removed the warning for Sam, restored it for the household and retained the search. Separate switcher scenarios exercised the actual picker. |
| Additional workflows | Editor alternatives, wheat conflicts, multi-page cancellation, bulk reapply, interrupted composition, pantry selection and navigation, discovery, profile switching, label scans and food questions passed. |

Screenshot evidence is kept outside source control in the local Phase 2C capture folder. Representative files include `fr-preflight-desktop.png`, `fr-preflight-mobile.png`, `fr-matrix-dark.png`, `fr-matrix-mobile.png`, `fr-pantry-before.png` and `fr-pantry-household.png`. They show disposable test data.

### Test environment and reproduction

The regression groups below count separate test cases once. Some were rerun after fixes. Browser cases were excluded from the backend counts and selected scenarios were run separately. Scale workloads are separate from the regression counts.

| Selected group | Passed |
|---|---:|
| Food Rules, profiles, questions, ingredient assessments, Phase 2A and 2B regressions, Phase 2C backend tests, pantry, shopping, meal planning, discovery and targeted product ranking | 508 |
| Health conditions, assignments, automatic links, verification and allergen mapping | 218 |
| Targeted PDF preferences, document preparation and failed-export preservation | 4 |
| Distinct Chromium browser scenarios | 18 |
| **Distinct selected regressions** | **748** |
| Opt-in scale workloads | 6 |

Tests used Python 3.11 and the existing dependencies. A temporary copy held the application, test code, fixtures, the desktop inventory document and synthetic accounts. Direct backend network access and writes outside the test root were blocked. The browser runner was permitted to launch the local browser and connect to the disposable loopback server. The initial broader run lacked an account and the inventory document. Rerunning with both restored eliminated those fixture errors. The remaining template assertion is documented in C-14. Python emitted an existing deprecation warning for `imghdr`.

For a focused reproduction in a disposable checkout with the project's test dependencies and Playwright configured, use the following commands. The wider meal-planner route fixture requires a synthetic user in the isolated account store. The tests do not require a real provider key.

```powershell
python -m pytest -q tests/test_food_rule_consistency.py tests/test_food_assessment_efficiency.py tests/test_food_evidence_integrity.py
python -m pytest -q tests/test_recipe_discovery.py tests/test_meal_plan_shopping.py tests/test_pantry_service.py tests/test_personal_profiles.py
python -m pytest -s -q tests/test_rule_analysis.py::test_food_matrix_browser tests/test_food_assessment_efficiency.py::test_paged_assessment_browser
python -m pytest -s -q tests/benchmark_food_assessment.py
```

## Files changed

| Files | Purpose |
|---|---|
| [main_routes.py](../PushShoppingList/routes/main_routes.py) and [recipe_routes.py](../PushShoppingList/routes/recipe_routes.py) | Internal saved-card scope, initial list evaluation, marker-only endpoints and preflight submission. |
| [recipe_discovery.py](../PushShoppingList/services/recipe_discovery.py) and [rule_analysis.py](../PushShoppingList/services/rule_analysis.py) | Restore saved context and avoid suppressing an entire multi-term finding for one decision. |
| [meal_plan_shopping_service.py](../PushShoppingList/services/meal_plan_shopping_service.py) and [pantry_service.py](../PushShoppingList/services/pantry_service.py) | Preserve component evidence, portion recipients, product identifiers and supplied label text. |
| [ingredient_assessment_jobs.py](../PushShoppingList/services/ingredient_assessment_jobs.py) and [rule_analysis_jobs.py](../PushShoppingList/services/rule_analysis_jobs.py) | Read-only scheduling preview and shared request planning, including partial recovery. |
| [ingredient-assessments.js](../PushShoppingList/static/js/ingredient-assessments.js) and [app.css](../PushShoppingList/static/css/app.css) | Eligible progress denominators, usage summary and mobile text wrapping. |
| [personal-profiles.js](../PushShoppingList/static/js/personal-profiles.js), [pantry-workspace.js](../PushShoppingList/static/js/pantry-workspace.js) and [app_header.html](../PushShoppingList/templates/includes/app_header.html) | Refresh current profile and mounted markers after notifications. Update the profile asset version. |
| [test_food_rule_consistency.py](../tests/test_food_rule_consistency.py), [test_food_assessment_efficiency.py](../tests/test_food_assessment_efficiency.py), [recipe_food_review.cjs](../tests/browser/recipe_food_review.cjs) and [benchmark_food_assessment.py](../tests/benchmark_food_assessment.py) | Cross-feature regressions, browser measurements, preview counts and interaction checks. |
| [test_meal_planner.py](../tests/test_meal_planner.py) | Check the pantry heading and data loop in the template that contains them. |
| [Food Rules guide](food-rule-analysis.md) and this report | Explain the changes and how to verify them. |

## Compatibility, rollback and remaining limitations

- No live user records, settings or job queues were used. No paid requests, production changes, migrations, deployments, commits or pushes were made. No dependency was added.
- Release the matching routes, templates, browser assets and worker code together. Preserve the existing assessment database and account files. Old composition-only accounts can preview without an upgrade. Existing records with no component assignments retain the legacy recipient fallback.
- To roll back, let admitted work finish or cancel it using the existing control, then restore the Phase 2B versions of the listed application files and matching static assets. Preserve the account data and new contribution fields. The prior implementation ignores new recipient detail and may discard newer product fields on subsequent pantry normalization. There is no database downgrade step.
- A recipe or product without distinguishing information cannot be precisely identified. Existing batches or saved lists that already lost information cannot be reconstructed from their names. More conservative merging may result in separate inventory lines for products that look similar. Renaming a pantry entry remains an edit of that batch. A different purchased product should have its own identity.
- Cross-tab notifications are best effort. Server-side projection still controls current data. The tests did not simulate a suspended device, another physical browser or a lost notification. Historical exports and open named-list details are snapshots and require reopening for fresh results. The shopping marker endpoint was tested directly. The browser test focused on the pantry and header path.
- The six scale cases use single-term rules and synthetic responses. The full matrix still scales with ingredient occurrences times active rules. No live provider accuracy, billed token usage, production load, multi-host queue behavior or physical mobile device was measured. Browser measurements cover Chromium only. The selected regressions are not the entire repository test suite.
- Remaining hypotheses include response-size pressure from long explanations and real-device memory limits when many report rows are expanded. Neither was established in these tests.

## Recommended Phase 2D

Prioritize an independently reviewed evaluation set for ingredient inference and product identity. Include incomplete labels, uncertain or contradictory evidence, multiple formulations, multi-term rules, household conflicts and recipe-specific context. Measure missed concerns, false positives, unsupported certainty and attribution mistakes separately. Compare the deterministic baseline and cached evidence first. Before a live evaluation, agree on the test data and spending limit. No Phase 2D work was started.
