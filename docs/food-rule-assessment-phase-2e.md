# AI Pantry • Phase 2E independent accuracy validation

**Offline assessment · 24 December 2026 UTC · baseline `313c2b32`**

## Decision

Keep the six parsing corrections and the existing production model choices. The original 100% result is reproducible on its 361 scorable questions. On the second set, the same code matched **567 of 586** scorable expectations and generated **nine false-reassurance flags**. After corrections it matched **582 of 586**, with zero such flags. All 15 scorable improvements occurred in development. Held-out results stayed at **257 of 259**. Three of 54 scorable dishes still requested verification where the editorial key expected no identified conflict.

This supports fixing specific patterns. It cannot establish population accuracy, individual suitability or a superior model. **Zero paid requests, zero evaluation spend.** No production assessments, accounts or personal information were needed. The new evidence is independent of the original answer file, with shared subject matter and a single author. Independent human adjudication remains open. Recommend **option B** for a future authorized comparison after reviewing the labels. No live work or Phase 2F has started.

[Reproduction guide](../tests/food_accuracy/phase2e/README.md) · [Source register](../tests/food_accuracy/phase2e/sources.md) · [Frozen fixtures](../tests/food_accuracy/phase2e/corpus.py) · [All scored rows](../tests/food_accuracy/phase2e/corrected/cases.csv) · [All breakdowns](../tests/food_accuracy/phase2e/corrected/metrics.jsonl) · [Proposed experiments](#live-approval-options)

## What Phase 2D established

I reviewed the Phase 1 investigation and Phase 2A–2D reports, then checked the source, saved rows and scorer. I ran the unchanged [v1 evaluator](../tests/food_accuracy/run.py) with an isolated export of the baseline. IDs, final states, component strings and the 72 reported breakdowns matched the saved results. The separate simulated cache check also reproduced its recorded outputs. After the final edits, the original run again returned 361/361, including 102/102 scorable held cases. Its 319 binary questions gave 226 TP and 93 TN with no FP or FN. Thirty questions lacked a definitive key. Matching them on uncertainty would inflate the definitive denominator.

Several features limit interpretation.

* **Selection.** v1 contains 391 designed checks. Many test a single disclosed name, code or short near miss. Of 82 newly correct scorable cases in 2D, 47 involve E codes. A small dictionary can move that score substantially. Its published examples cover only a few formulations. Neither split is a sample of purchases, OCR errors or restaurant kitchens.
* **Dependence.** Feature development and test selection used related standards, families and grammar. A held-out label can be untouched while essentially the same vocabulary was developed elsewhere. Repeated components, E-code pairs, aliases and source names reduce the effective sample size. No evidence available here can exclude prior provider training on public product pages.
* **What the key says.** A recipe component that explicitly names an ingredient is a textual relationship. Negative answers apply to the wording. Historical descriptions, plausible substitutions, undefined chemicals, plant drinks and generic terms can support more than one review policy. The original tables measure agreement with their author. The scorer shares production state names. A structural source or explanation pass can survive a wrong answer.
* **Denominators.** v1 contains 229 standard and 162 custom checks, of which 213 and 148 were scorable. Its decisive-only ratios could hide abstentions. Recheck all-positive recall, all-negative specificity, requested reviews and exact states together. A simulated row cannot measure fresh inference, source validity or provider accuracy.
* **Code review.** The additive, source and grammar tables can overfit the selected vocabulary. No dependency on fixture IDs or an evaluation-only production path was required. The second set exposed terms and clause structures absent from the first. Resist inferring sources from spelling, declaring all derivatives equivalent or specializing rules to one product.
* **Original live driver.** [live.py](../tests/food_accuracy/live.py) includes opt-in, cost and resume protections. Its limited name-only selection, single-condition runs, response handling and coarse reservations do not isolate how extra evidence or repetitions affect outcomes. The separate v2 driver shares the production pair validator and leaves v1 unchanged.

## Second dataset and split

The new [editorial key](../tests/food_accuracy/phase2e/editorial.sha256) covers the cases, dishes, state legend and source registry. SHA-256 is `87bc88c1e8ac0b3ece9b7794223faf07a8c91686d008120a662fab7be28918f2`. Expected answers came from the supplied wording, official references and explicit editorial judgments. They were frozen before evaluating the code. The baseline was saved before implementation. Development failures were examined first. The held results were opened after the initial fixes. A subsequent independent three-oil stress probe led to E06. Its final rerun produced byte-identical case and metric files. The held set is now exposed and should be retired as a blind test.

| Evidence | Checks | What it establishes |
|---|---:|---|
| 23 official product pages | 121 | Selective label or specification evidence from Chick-fil-A, Tabasco, Ben & Jerry’s, UK Kikkoman and Barilla. 117 direct positives and four alternatives. No true product negatives. |
| Authored declarations | 130 | Identity, additives, negatives, ingredient functions, uncertain sources, preference and requirement boundaries |
| Warnings, descriptions and preparations | 59 | 25 precautionary statements, 15 marketing or time references and 19 preparation choices |
| Scope and changed packages | 25 | 14 scoped verification or contradiction examples and 11 fictitious package versions |
| Recipe components | 275 | 161 direct, 76 nested, 20 optional, 10 selected alternatives and eight inferred |
| **Total** | **610** | **350 development and 260 held. A separate 55 whole-dish checks are excluded from this total.** |

Each case has a distinct original-wording/term combination. No exact wording crosses the two splits and the v1 exact-input comparison found no duplicate question. Related product pages stay together by brand, as do synthetic product versions, dish components and their source families. The 19 editorial groups represent collections. Their biological or chemical topics can overlap. A family like dairy still occurs in multiple independent dishes and product lines. UK Kikkoman and the US products in v1 share a brand. Negative controls and selected derivatives reflect prior knowledge of likely failure modes. These limitations, same-author scoring and selective source normalization preclude a fully blinded independent validation. The 23 product pages have narrow geographic and brand coverage. A future blind wave should reserve whole source manufacturers, languages and ingredient families with separate authors and reviewers.

[Reference details](../tests/food_accuracy/phase2e/sources.md) include publisher URLs, markets, access dates and limitations. Examples include [Polynesian Sauce](https://www.chick-fil-a.com/menu/polynesian-sauce), [Green Jalapeño Sauce](https://www.tabasco.com/hot-sauces/green-jalapeno-sauce/) and [FSA additive identities](https://www.gov.uk/government/publications/approved-additives-and-e-numbers/approved-additives-and-e-numbers). Synthetic recipe names convey a style. They make no claim about a particular restaurant. Every row is flagged for human adjudication.

### What counts as evidence

* A direct declaration, linked source or exact additive identity can establish a match to the configured term. An optional, inferred or conditional path supports review. A shared line is a contact warning. These classifications are independent of whether an existing precaution policy excludes a product.
* Wheat starch can establish wheat origin without settling retained gluten. Barley malt differs from unidentified malt. A named soy ingredient, milk protein, egg derivative or fish-based sauce component supports the relevant source match. Do not infer every property of its source or every preparation of an unnamed sauce.
* Generic gelatin, glycerol, starch, emulsifier, coloring, flavor, fermentation product, processing aid or carrier may lack decisive origin, function or process evidence. Pork, fish, corn and other sources require their own support. Preserve uncertainty and ask for the missing detail. A missing or failed assessment stays incomplete.
* Citric acid and a citrate, ascorbic acid and an ascorbate, different sweeteners, and nitrate versus nitrite are separate terms. Do not merge custom restrictions on similar names. No indication in available data is a limited observation. A verified attribute applies only within its defined scope. Conflicting evidence requires review. A preference never becomes an Avoid rule.

## Accuracy and error analysis

[Baseline](../tests/food_accuracy/phase2e/original/metrics.jsonl) and [corrected](../tests/food_accuracy/phase2e/corrected/metrics.jsonl) use the same [scorer](../tests/food_accuracy/phase2e/score_v2.py). U is genuinely unresolved and excluded from the definitive target. P is a confirmed term match, N is no identified conflict, M is possible and X is contact. V denotes scoped compatibility. F, R and A cover preferred, required and missing required evidence.

| Metric | Baseline | Corrected |
|---|---:|---:|
| Exact state including all scorable categories | 567/586 (96.76%) | 582/586 (99.32%) |
| Development | 310/327 | 325/327 |
| Held | 257/259 | 257/259 |
| Standard / custom | 357/368 · 210/218 | 364/368 · 218/218 |
| Manufacturer and restaurant excerpts | 116/121 | 121/121 |
| Conditional or contact | 72/80 | 80/80 |
| Nested, choice, optional or inferred state | 114/114 | 114/114 |
| Binary precision / recall / F1 | 99.69% / 98.19% / 98.94% | 100% / 100% / 100% |
| Specificity against all expected negatives | 153/158 (96.84%) | 154/158 (97.47%) |
| Binary coverage / abstention | 485/490 · 5/490 | 486/490 · 4/490 |
| Unknown outputs across all checks | 24/610 | 27/610 |
| False reassurance | 9/440 | 0/440 |
| Unsupported strong state / incorrect scoped compatibility | 9/345 · 0/4 | 0/342 · 0/4 |
| Correct source channel / structurally complete explanation on findings | 418/418 · 416/418 | 423/423 · 421/423 |
| Negative controls sent for review | 5 | 4 |

The 490 binary checks are Avoid or Review with P/N expectations. Recall includes withheld positives in its denominator. Specificity includes withheld negatives. Exact-state accuracy charges a miss for either. A binary F1 of 1 can coexist with four unresolved negatives. The distinct states on the remaining checks are in the export. The final Avoid score is 560/564, Review 10/10, Prefer 6/6 and Require 6/6. The 24 U probes ended at 23 unknown and one potential (unspecified flour). None contributes a TN.

| Expected | Confirmed before → after | No match before → after | Withheld before → after |
|---|---:|---:|---:|
| P (332) | 326 → 332 TP | 5 → 0 FN | 1 → 0 |
| N (158) | 1 → 0 FP | 153 → 154 TN | 4 → 4 |

Held alone has 142 TP, 93 TN, zero FP and FN and two withheld negatives among 237 binary questions. Its 18 conditional/contact questions all matched. Precision and recall on that binary subset were 100%, specificity 97.89%. Only four correct V assertions exist. That denominator cannot support a general compatibility claim.

The paired comparison found 15 improved scorable outcomes and 571 unchanged. Four additional source probes changed from no match to unknown. No scored state regressed. Approximate descriptive Wilson 95% intervals are 94.99–97.91% before, 98.26–99.73% after, 97.23–99.79% on held and 84.89–98.09% for dishes. For 0/440 flags the corresponding upper bound is 0.87% under independent sampling. Clustered questions and development tuning violate that assumption. Treat intervals as scale indicators only. No significance or population safety claim follows.

### Findings and corrections

The [baseline rows](../tests/food_accuracy/phase2e/original/cases.csv) can be joined to corrected rows by ID. The first implementation check produced 17 failing regression cases. E06 was subsequently reproduced in two more failing tests. All now pass in [test_food_validation.py](../tests/test_food_validation.py). Counts below distinguish primary results from supplementary probes.

| ID | Reproduction and cause | Expected and implemented behavior | Measured change |
|---|---|---|---|
| E01 | Two oil lists named soybean and/or canola. Independent literal hits confirmed both alternatives. | Scope optionality to the list. Keep nearby declared ingredients and independent confirmations. | Four P → M |
| E02 | “May also contain”, trailing “may be present” and same/shared equipment wording escaped the precaution grammar. | Preserve clause boundaries and classify the first pair as possible, the equipment pair as contact. | Two P → M, two P → X |
| E03 | Cornstarch, HFCS and MSG lacked directional corn identity or a short/full name equivalent. | Match the bounded identity in ingredient text, preserving negation and avoiding reverse inferences about corn, yeast and related salts. | Five N → P, one U → P |
| E04 | Cacao butter inherited an unqualified dairy butter match. | Recognize the plant term and keep independent dairy evidence. | One P → N |
| E05 | Generic powder/granule suffixes, vegetable lecithin and alternate flavouring spelling bypassed source questions. | Recognize bounded generic forms and retain explicitly named sources. | Four N → U on unresolved probes |
| E06 | A comma inside a three-way oil choice prematurely ended the list. Negated “and/or” could flag its second member. | Keep a bounded parenthesized list together. Resolve coordinated negation first. Preserve separate ingredients. | Both new tests failed before and passed after. No frozen result changed. |

The five binary misses plus four unjustified no-match outcomes on U probes account for all nine original reassurance flags. The flag requires a reassuring state without a review on an expected concern, insufficient evidence or required omission. The strong-state check compares P, V, R or F to the exact expectation. It found eight overstated warnings and one erroneous dairy confirmation. These are scoring proxies. Neither verifies every sentence in a human explanation.

Four conservative disagreements remain. Peanut-free seasoning, soy-free seasoning, fermented rice batter and rice flour blend were expected N on their wording. All returned U. Variable seasoning, batter or blend can have undisclosed ingredients. Retain the uncertainty, seek a declaration and review the key independently. Arbitrary nested grammar, free-text punctuation, incomplete subingredient lists, languages outside the sampled text and changing formulations remain difficult.

### Recipe and person attribution

The 55 dishes cover American (10), Mexican, Peruvian and Italian (six each), Chinese, Japanese, Thai and Mediterranean (five each), Indian (four), French (two) and British (one). The five documented components per dish include meatless and vegan examples, gluten-free descriptions, desserts, baked goods, soups, sauces, marinades, optional toppings and selected replacements. Each whole dish passes all its supplied components through the shared evaluator against one predeclared primary rule. There are no invented answers for unlabelled pairs.

* Component results were 270/274 scorable, with one unresolved reference case excluded. There were 156 direct, 80 no-match, 31 conditional and three contact agreements. The four other negatives remained unknown.
* Whole dishes matched 51/54 before and after, with one additional unresolved dish. Binary TP 33, TN 9, FP 0, FN 0, withheld negatives 3. Nine warnings matched. Vegan pit beans, pickled radish and gluten-free dosas prompted review. Development 27/29 and held 24/25. All 42 positive, conditional or contact dish findings passed source and explanation checks.
* The source test checks the expected evidence channel. The explanation test requires a label, basis, source, applicable action and visible parent path. Shellfish stock with mussels and clarified butter with ghee used a valid direct parent match but omitted the complete parent wording expected by the path test. Retain those two misses. A separate two-person matrix below verifies routing. The dish scorer does not infer affected people from dish titles.

## Seventeen active rules

[workloads.py](../tests/food_accuracy/phase2e/workloads.py) reuses the 50 original items and adds 50 top-level occurrences, including nested compounds. My Profile holds the 14 public default Avoid rules. Alex has Avoid gluten, Avoid soy and Prefer organic. This reproduces the shape of a 16 + 1 configuration using a synthetic household. No private rules were opened. The harness enables custom eligibility in memory, keeps live checks off and seeds 17 current synthetic pair records for organic potatoes. The repeated item therefore reuses 34 cells in larger samples. These nested sizes overlap.

| Items | Top cells | All local | Distinct | AI eligible | Reused | P / M / X / U / F / N | Audited matches | Explained | ms | Projected calls / USD |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|
| 5 | 85 | 85 | 5 | 85 | 17 | 3 / 1 / 0 / 30 / 1 / 50 | 6/6 | 5/5 | 33.6 | 2 / $0.091 |
| 10 | 170 | 170 | 10 | 170 | 17 | 3 / 4 / 0 / 61 / 1 / 101 | 10/10 | 8/8 | 60.6 | 5 / $0.207 |
| 25 | 425 | 425 | 24 | 425 | 34 | 16 / 4 / 1 / 61 / 2 / 341 | 25/25 | 23/23 | 122.4 | 12 / $0.526 |
| 50 | 850 | 850 | 48 | 850 | 34 | 26 / 7 / 1 / 91 / 3 / 722 | 40/40 | 37/37 | 234.1 | 24 / $1.073 |
| 100 | 1700 | 1972 | 106 | 1955 | 34 | 66 / 10 / 3 / 94 / 5 / 1794 | 90/92 | 84/84 | 648.7 | 53 / $2.395 |

All local counts equal the number of occurrences times 17. The 100-item meal has 16 additional children, accounting for 272 extra comparisons. The slash-bearing oil identity stays local for all 17 rules under the existing eligibility filter. The local analyzer still checks it. Every cell carried the expected person's name, including **1,972/1,972** in the largest run. The 107 unresolved checks there consist of 94 unknown, ten possible and three contact findings. **Observed provider traffic and cost are zero** throughout. The final column is a separate pair-only projection for distinct outstanding eligible names on GPT-5.5 at standard rates.

The partial checklist has zero missing positive-to-no-match transitions and zero such reassurance events in each size. Raw differences are 0, 0, 0, 0 and **2**. Both are disputed checklist assumptions. The default rule at index 8 explicitly lists stevia. The checklist expected N for stevia extract, while P follows the rule. A nested wheat starch entry was marked P for gluten, while U respects its processing qualification. Both original markers remain visible. The [FDA processing guidance](https://www.fda.gov/food/nutrition-food-labeling-and-critical-foods/questions-and-answers-gluten-free-food-labeling-final-rule) supports treating wheat origin separately from retained gluten. There is no independent truth label for the other 1,880 cells. A successful attribution or structural check cannot certify their accuracy.

## Model inventory and current provider documentation

I inspected code, public defaults and model names in this shell. The only relevant configured environment values observed were `OPENAI_RECIPE_MODEL`, `OPENAI_MENU_MODEL` and `OPENAI_VISION_MODEL`, each **gpt-5.5**. No private admin settings, worker histories, provider account or billing records were read. Runtime resolution can prefer a captured job model, a saved override, a configured environment value, an inherited setting or a fallback. Import-time helpers can retain their process's bindings. GPT-5.5 is the observed configuration candidate. The active model for an individual production job remains unverified.

| Task and code path in PushShoppingList/services | Model route | Inputs, output and constraints |
|---|---|---|
| Composition and ingredient knowledge · ingredient_assessments, ingredient_assessment_jobs | RECIPE, default gpt-4o-mini | Normalized name, selected purchase/brand/process tokens and consented terms. No complete package, personal record or verified search. Strict JSON Schema, 6,000 completion cap, 12 identities by default. Independent composition or topic-specific coverage. |
| Rule investigation · rule_analysis_jobs | RECIPE, same fallback | Names, indexed complete rule alternatives, permitted context and optional composition. Strict pair or combined schema, 36 pairs, 25 terms per part and 6,000 output tokens. No kitchen inspection, whole label or verified account facts in the standard pair prompt. |
| Questions, fact organization and translation · food_question_jobs | RECIPE | Bounded structured task, questions and provided answers. Strict per-action schema, 4,500 output tokens. Cannot authenticate a restaurant answer. Model and input fingerprint bind the task. |
| Label photos · food_question_jobs, food_label_scanner | VISION, default gpt-5.5 | Submitted images, strict extraction, 12,000 output cap. Preserve warnings and unknown text. Unseen panels, lot changes and legibility require confirmation. |
| Recipe extraction and generation · recipe_extract_service, recipe_discovery | RECIPE or VISION per source, menu separately | Supplied text or images, requested recipe and selection context. Extraction paths include text and structured responses. Discovery uses JSON object output. Generated components need attribution. No automatic proof of actual ingredients. |
| Restaurant and menu · recipe_extract_service | MENU and MENU_RECIPE default gpt-5.5. MENU_FAST_RECIPE and MENU_CLEANUP default gpt-4o-mini. MENU_FAILED_ITEM defaults gpt-5.4-mini. | Page, menu image or item details. Cleanup, normal inference and targeted failures have different workloads. Image retries are bounded by configuration, default two. Inferred recipes are hypotheses. No manufacturer research tool is implicit. |
| Cookbook and incomplete menu items · cookbook_item_inference_service | COOKBOOK_ITEM → MENU → RECIPE → recommended mapping → default | JSON object for missing recipe fields, tagged as inferred. Up to two configured retry attempts in the helper. The code lists gpt-5.5-mini as a last-resort default. I could not verify this identifier or a price in the public catalog. The observed menu fallback precedes it. Do not plan spend on it. |
| Food alternatives and rule suggestions · food_review_alternative_service, food_rules_service | FOOD_REVIEW or FOOD_RULES → RECIPE → gpt-4o-mini | Relevant food context, requested replacement or rule. JSON object, 30-second client timeout. Suggestions still need deterministic rechecking. They lack independent sourcing. |
| Product ranking · product_selection_service | PRODUCT_ANALYSIS → RECIPE → gpt-4o-mini | Candidate product and matching data. JSON object, 45-second client. Ranking cannot override a strict rule. |
| Ingredient cleanup, duplicate review, store sections | INGREDIENT_REVIEW → RECIPE → gpt-4o-mini. INGREDIENT_STORE_SECTION can inherit review or recipe. | Supplied catalog text or candidates. Administrative suggestions are separate from user evidence. |
| Related category, nutrition, note and profile tools · openai_model_service | RECIPE_CATEGORY, NUTRITION, RECIPE_NOTE default gpt-4o-mini. HEALTH_REFERENCE and DIETARY_PROFILE default gpt-5.4-mini, with possible dietary inheritance. | Supporting summaries or proposed groupings. Separate tasks, outside this ingredient benchmark. |

Model route names omit the `OPENAI_` prefix and `_MODEL` suffix. See [model bindings](../PushShoppingList/services/openai_model_service.py), [job snapshots](../PushShoppingList/services/job_runtime_context.py), [recipe resolver](../PushShoppingList/services/recipe_extract_service.py) and [pair worker](../PushShoppingList/services/rule_analysis_jobs.py). These show task roles and fallbacks. I found no controlled accuracy study establishing that the assignments are optimal.

Composition and pair jobs use allowance checks, cancellation and a 45-second client with SDK retries disabled. Retry work can resume saved progress with smaller batches of up to 18 pairs. Missing, invalid or failed coverage remains outstanding. General recipe, question and label paths can use a shared 45-second client. Other helpers can inherit SDK retry behavior. Vision uses task-specific timeouts and workflow retries. Do not assume the benchmark's single-attempt policy applies to every production helper. Recipe submissions and suggestions have distinct job and persistence paths. No shared guarantee of a 90-day response cache applies to all features.

### Pricing and capabilities

Standard text USD per million tokens, checked 2026-12-24 UTC against [OpenAI pricing](https://developers.openai.com/api/docs/pricing) and each model page. All four documented choices support Chat Completions, text and image inputs, text output and structured responses. Image costs depend on image handling and were excluded. Public model documentation establishes advertised support only. No account entitlement, quota or latency was tested.

| Model and pinned version | Input | Cached | Output | Context / max output | Proposed role |
|---|---:|---:|---:|---:|---|
| [GPT-5.5](https://developers.openai.com/api/docs/models/gpt-5.5) · 2026-04-23 | $5 | $0.50 | $30 | 1,050,000 / 128,000 | Observed candidate, difficult contradictions, multi-step context and visual extraction comparator |
| [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini) · 2026-03-17 | $0.75 | $0.075 | $4.50 | 400,000 / 128,000 | General assessment, clarification and visual comparison candidate |
| [GPT-5.4 nano](https://developers.openai.com/api/docs/models/gpt-5.4-nano) · 2026-03-17 | $0.20 | $0.02 | $1.25 | 400,000 / 128,000 | Low-cost routing and straightforward classification candidate |
| [GPT-4o mini](https://developers.openai.com/api/docs/models/gpt-4o-mini) · 2024-07-18 | $0.15 | $0.075 | $0.60 | 128,000 / 16,384 | Historic code fallback and cost reference only |

Above 272,000 input tokens, use GPT-5.5 long rates $10 / $1 / $45. The [official deprecation schedule](https://developers.openai.com/api/docs/deprecations) lists **14 January 2027** for shutdown of GPT-4o mini and its pinned version. Inventory any remaining code-dependent assignments before that date. No automatic migration or production change was made. Revalidate prices, deployment availability and service terms before approval. The comparison uses standard short text, no discounts, no paid tools and no residency or priority surcharge. Vision needs a separate consented photo set with independently transcribed reference panels.

## Prompt and response design

The [versioned driver](../tests/food_accuracy/phase2e/experiment.py) defines A–E, common instructions and schema `pair-v1`. A test compares A verbatim with the existing production system text. All conditions get the same indexed single case, exact category and OR terms, original evidence object, relevant preparation, component selection, supplied verification and cuisine when available. Unknown data remains absent. They omit fixture labels, author notes, people and private records. A uses additional evidence, one pair per request, capped output and standardized reasoning effort. These differences prevent direct extrapolation to production batches. All GPT-5 comparisons use effort `none` to avoid confounding prompt cost with a different reasoning budget. No reasoning trace is requested or saved.

| Variant | Hypothesis to test | Failure to inspect |
|---|---|---|
| A · current wording | Establish reference behavior | Generic variation, missed qualifiers, invented formulations |
| B · evidence | Distinguish direct, possible, marketed and conflicting statements | Unsupported transfer across packages, false certainty or unwarranted abstention |
| C · decomposition | Preserve conditional strength and selected paths in a concise relation summary | Invented links, omitted parents, wrong source equivalence |
| D · unresolved pair | Identify one decision-changing question | Unnecessary verification or generic advice |
| E · concise reuse | Reuse only facts already supplied within scope | Overconfidence from short answers, omitted context, extra cost with no gain |

A–E are offline hypotheses. They share a five-field strict result. Unknown or generic claims are downgraded by the production validator. Refusals, truncation, duplicate JSON keys, missing or duplicate pairs, unsupported claims and incorrect fields must fail validation or be normalized to an explicit unknown according to the validator. The validator limits user-facing reason and verification fields. A plausible but fabricated relationship can survive structural checks. Have blinded reviewers inspect claims, unsupported specificity, invented references and exact scope. Preference and Require semantics have local tests. They are excluded from the proposed live Avoid/Review comparison. No prompt is promoted.

### Experiment controls and scoring

The default and explicit dry runs construct a deterministic nested sample. [plans.json](../tests/food_accuracy/phase2e/plans.json) records IDs, packet hashes, corpus digest, pinned versions, prompt selection, schema, prices, counts, token assumptions, ceilings and fingerprints. Any effective packet or driver change requires reapproval. The client is instantiated only after a matching plan, live switch, explicit budget, request limit and external run directory. It uses a separate evaluation key, strips ambient client configuration, rejects the same environment key as production, disables retries, redirects and environment proxies and sets a 45-second timeout. The user or operator must still verify the key's project, billing and actual rates. The driver cannot authenticate permission from a hash.

A private SQLite ledger commits an exclusive slot before sending. Slot identity includes case, model, prompt and trial. The manifest must match on resume. Pending slots remain reserved at full price. Missing usage, a timeout or a model or tier discrepancy retains the reservation and stops the run. Valid usage produces a conservative uncached debit and a separate usage-based estimate recognizing reported cached tokens. A malformed answer still consumes its slot. A STOP file prevents further work at the next check. A crash cannot turn a reserved slot into a free retry. Resume skips previously claimed slots. The controls assume an intact ledger, stable official prices, isolated standard billing and one authorized directory. They cannot bound an independent process, deliberately replaced ledger, tax, provider price change or a misconfigured surcharge. Use independent project controls as well.

Mock tests covered opt-in, altered fingerprints, count and budget gates, cancellation, resume, malformed output, invalid schema, truncation, timeout, invalid usage, interrupted slots, incompatible keys, repeats and matched comparisons. The code uses exclusive inserts for race protection. Multi-host locking, actual network transport and billing were not exercised. Automation stores normalized outputs and failure classifications, excluding raw invalid content. Reports separate conditions, families, split, evidence type, kind, restriction and expected state. Compare identical case/trial keys and retain unmatched counts. Do not pool repeated trials as independent observations.

The AI cannot verify compatibility. Score a correct conditional concern for P or M, contact for X, and no indication only for N. A confused warning is separate. Unknown or verify on a determinate case is an abstention. A no-indication response on a concern is a false reassurance. Unsupported definitive treatment of U requires review. Count failed and interrupted attempts independently. Compare precision, all-positive recall, specificity, F1, abstention, repeated agreement and cost on matched samples. Report response validity, mean latency, input/cached/output tokens, total USD and cost per attempt or correct flag. Semantic attribution, unsupported claims and resolution require independent audit. **Actual model accuracy, latency, invalid rate, consistency, cost per correct concern and cost per resolved uncertainty are unmeasured.** With no live denominators they cannot be reported as zero.

## Evidence reuse and safe escalation

A shared vocabulary or reviewed public catalog relationship can support local checks across the application. User-specific evidence stays in the active user's existing storage. The [composition service](../PushShoppingList/services/ingredient_assessments.py) reads the account's assessment database. There is no new ingredient database, external cache or second production rules engine.

| Evidence | Reuse and boundary |
|---|---|
| General composition | Normalized identity includes applicable purchase, brand and process tokens. Current independent edges can be evaluated locally under new terms. A topic-dependent response may require missing terms. Dedupe identical names only where context permits. |
| Per-rule investigation | Name, permitted culinary context, rule category and canonical term set identify a pair. Reordering terms need not invalidate it. Changed terms, model, version, expiry or context can require new coverage. Reuse cannot convert a possible inference to a verified fact. |
| Decisions and products | Product identifiers, formulation, brand and selected components participate in local scope. Generic decisions cannot silently substitute for a scoped decision. Confirmed and rejected edges supersede the corresponding inference. Rejecting one OR alternative cannot clear the others. |
| Recipe or restaurant | Selected ingredients and source-bound answers have limited scope. Menu or cuisine context is not restaurant identity. Do not promote one preparation to global knowledge. Edited ingredients, conflicting labels and expired answers require rechecking. |
| Age and provenance | Default composition and pair TTL is 90 days. Answers have a 90-day age limit. Future timestamps and stale records require review. There is no calibrated confidence decay curve. Version 1 checks do not fingerprint every prompt revision or the model behind a moving alias. Explicitly version future prompt/semantic changes before reusing those outputs. |

A new synthetic test gave tamarind glaze a current, unverified wheat edge and then evaluated a wheat rule. It produced a **potential conflict without a new request**. The exact pair was still missing. Expiry or model change removed the inference. This distinction prevents a reused clue from being misreported as a completed new investigation. Versioned fictitious packages exercise changed local declarations. The general inference identity does not include every package/version identifier. Do not treat an unchanged name as automatic detection of a manufacturer reformulation.

For a future controlled comparison, apply deterministic evidence and current scoped decisions first. Retain relevant current general evidence, then meter missing pairs. Candidate escalation triggers include contradictory evidence, uncertain upstream links, processing-dependent outcomes, malformed responses or competing selected paths. A missing source panel or unknown kitchen practice often needs clarification. A larger model cannot manufacture the missing observation. Compare matched outcomes, especially false reassurance, new unsupported assertions and resolved cases per dollar. No automatic routing, new escalation, consent expansion or cache clearing was implemented.

## Scalability and cost

All six existing synthetic [scale tests](../tests/benchmark_food_assessment.py) passed with mock responses. [Raw measurements](../tests/food_accuracy/phase2e/scale.json) include SQL, scans, payload sizes, elapsed time and peak matrix memory. Worker time includes simulated processing and persistence. The final run overlapped other tests. Single wall-clock differences are noisy.

| Names × rules | Covered | Mock calls | 2D local ms | First 2E ms | Final local ms | Worker ms | Warm ms | Matrix MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 × 10 | 100 | 3 | 48 | 46 | 46 | 194 | 11 | 0.08 |
| 25 × 25 | 625 | 18 | 115 | 107 | 118 | 504 | 12 | 0.47 |
| 50 × 50 | 2500 | 71 | 299 | 314 | 344 | 1608 | 27 | 1.85 |
| 100 × 100 | 10000 | 278 | 1120 | 1156 | 2613 | 7120 | 173 | 7.38 |
| 250 × 100 | 25000 | 695 | 3480 | 3044 | 3802 | 16210 | 153 | 18.44 |
| 500 × 200 | 100000 | 2779 | 12801 | 13157 | 14790 | 71218 | 648 | 73.57 |

At 100,000 comparisons the final run still used 2 scans, 2,779 mock calls, 7,027,808 input bytes, 8,716,210 output bytes and 73.57 MiB. The final local timing was 15.5% higher than the earlier 2D observation. The first pass was 2.8% higher. The 100 × 100 final timing was particularly variable. The matrix does more parsing and none of these single runs proves a speed improvement. No additional provider calls were introduced.

For a separate [paired local probe](../tests/food_accuracy/phase2e/timings.py), pass a separate source root as the optional positional argument to compare against the current checkout. Full 665-row evaluation medians after warmup were **101.70 → 108.67 ms** over five runs. A second current-only median was 101.52 ms. Per-pattern median microseconds per single product check over three loops of 50 repetitions were E01 96.5 → 134.4, E02 133.8 → 108.7, E03 90.3 → 92.9, E04 107.4 → 75.2, E05 81.4 → 81.9 and E06 111.9 → 110.3. These measure the combined changes on each pattern, without claiming isolated causation. Investigate the added work on alternative lists if those inputs dominate a real workload.

### Projected operating costs

[Machine-readable projections](../tests/food_accuracy/phase2e/projections.json) come from production request planning and serialization with fixed-width synthetic names. Each cold recipe has all distinct eligible names. The library scenario has 25 ingredients per recipe, 21 shared identities and four new identities per recipe, one context, 17 active rules, complete pooling and no retries. A 50-rule case uses 33 additional short synthetic restrictions. Plan in blocks of up to 120 identities with up to 12 names and 36 pairs per request. Use one token per four serialized UTF-8 bytes rounded up per request, 40 output tokens per pair, 80 per composition and a 6,000 maximum per response. Each model is priced at the documented standard rate. No inference time, vision cost, tax, cached-token discount or batch discount is included. These planning scenarios do not touch the production budget.

| Scenario | Names | Joint calls | Joint 5.5 | Joint mini | Joint nano | Pairs mini | Composition mini | First mini | Tiered | One rule mini |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 25 × 17 | 25 | 13 | 0.6709 | 0.1006 | 0.0278 | 0.0858 | 0.0107 | 0.0281 | 0.1713 | 0.0059 |
| 50 × 50 | 50 | 71 | 3.3832 | 0.5075 | 0.1405 | 0.4872 | 0.0209 | 0.1204 | 0.8427 | 0.0114 |
| Increment | 4 | 2 | 0.1067 | 0.0160 | 0.0044 | 0.0137 | 0.0020 | 0.0057 | 0.0411 | 0.0011 |
| Correction | 1 | 1 | 0.0305 | 0.0046 | 0.0013 | 0.0038 | 0.0008 | 0.0046 | 0.0297 | 0.0006 |
| 100 recipes | 421 | 211 | 11.2371 | 1.6856 | 0.4655 | 1.4394 | 0.1730 | 0.4639 | 2.6678 | 0.0936 |
| 1,000 recipes | 4021 | 2011 | 107.2941 | 16.0941 | 4.4446 | 13.7446 | 1.6485 | 4.4005 | 25.2798 | 0.8912 |
| 10,000 recipes | 40021 | 20011 | 1067.8641 | 160.1796 | 44.2354 | 136.7971 | 16.4040 | 43.7665 | 251.4003 | 8.8675 |

All money columns are USD. Joint means pair checks plus first acquisition. For 25 × 17 that means 20,175 estimated input and 19,000 output tokens in 13 calls. For 50 × 50 it means 52,635 and 104,000 in 71. Pair-only checks assume available composition. Composition alone does not complete per-rule AI coverage. “First mini” buys composition on mini followed by checks on 20% of names, rounded up. “Tiered” runs joint mini then repeats pair analysis on GPT-5.5 for 10% of names, rounded up. The fractions are scenarios, with no measured gate sensitivity or equivalence. The tiered estimate for 10,000 recipes is $251.40 versus $160.18 for all-mini. Its incremental value would need evidence.

A warm run with all current identities and pairs needs **zero new requests and $0**. An incremental recipe adds four cold names. One corrected identity or known changed formulation uses the correction row when all its evidence must be renewed. An added or edited rule uses the one-rule estimate across the affected names when independent composition remains usable. Full expiration or forced reassessment returns to cold joint cost. If only some evidence expires, price the missing groups by their own actual batch sizes. Fragmented contexts, long terms, retries, repeated products without stable identity and lower recipe overlap can raise these figures sharply. Use the existing preview for the exact selection before requesting work.

## Verification, changed files and rollback

| Check | Observed result |
|---|---|
| Isolated broad regression after the final parser correction | **799 passed**, 55 browser cases deselected, 383.38 seconds. Existing PyPDF2 deprecation warning. |
| Targeted food and evidence run | **242 passed**, four browser cases deselected. Overlaps the broad suite. |
| New isolated Phase 2E module | **34 passed**, including the dry driver, fake transport, reuse and workload tests. Rerun after constraining the cost fixture to eligible synthetic identities. All projection counts and prices reproduced. |
| Existing scale benchmark | **6 passed**, 135.95 seconds on the final run. Existing imghdr deprecation warning. |
| Four Playwright browser scenarios | **4 passed** in 62.48 seconds, one warning. |
| Final benchmark replay | v1 361/361 scorable. Both v2 corrected files reproduced byte for byte after E06. |

Use the [offline commands](../tests/food_accuracy/phase2e/README.md) for the test selections. Browser targets were `test_food_accuracy.py::test_precaution_browser`, `test_rule_analysis.py::test_food_matrix_browser`, `test_food_evidence_integrity.py::test_review_integrity_browser` and `test_ingredient_restrictions.py::test_wheat_browser` under tests. Counts overlap and must not be added. These selected regression suites cover only part of the repository.

The four isolated browser scenarios exercised the Phase 2D precaution display, rule matrix, review integrity and wheat restriction behavior via the existing Playwright tests. The synthetic crisps example showed two ingredients, two active rules and four local checks, with whey conditional, E330 confirmed and zero AI checks. I inspected the desktop 1440 px and mobile 390 px captures. The modal reflowed correctly and exposed the local-only and AI-off statuses. The mobile content extends below the initial viewport. This was focused browser regression coverage using an isolated loopback app and mock services. The final three-way list extension was covered via automated product checks. No frontend changed.

* Production edits are confined to [allergen_mapping.py](../PushShoppingList/services/allergen_mapping.py), [ingredient_relationships.py](../PushShoppingList/services/ingredient_relationships.py) and [ingredient_terms.py](../PushShoppingList/services/ingredient_terms.py).
* [test_food_validation.py](../tests/test_food_validation.py) contains new regressions. [phase2e/](../tests/food_accuracy/phase2e/) contains the dataset, digest, sources, scorers, workload and timing probes, runner, estimates, original/corrected rows and metrics, prompt variants, dry manifests and reproduction guide. This report records the decision. Existing v1 and scalability files were preserved.
* The changes can alter newly evaluated cards and review counts. No persisted assessment was rewritten. There is no schema change, migration, data reset or new dependency in the production path. Roll back just the three parsing diffs through normal source review, preserving unrelated work and benchmark history. No data restoration or consent change is needed. Re-run v1 and v2 on the resulting source. All work remains local, uncommitted and undeployed.

## Live approval options

**Recommendation · B, representative, subject to separate authorization.** It compares three pinned models on identical samples with both current and evidence-focused wording. It covers 19 editorial families, 36 custom questions, 13 manufacturer checks and 34 component questions across 27 recipes. Its 50 held and 70 development questions should be reported separately. Use A if the sole decision is whether transport and scoring work at all. C is appropriate only if repetitions and the additional prompts justify the spend. Approving one option does not authorize another.

| Option | Models | Cases × prompts × trials | Max requests | Est. input / output | Expected USD | Conservative max / ceiling | Serial runtime |
|---|---|---|---:|---:|---:|---:|---:|
| A · pilot | 5.5, 5.4 mini | 24 × A × 1 | 48 | 25,450 / 5,280 | $0.1642 | $12 / $12 | 1.6–4.8 min |
| B · representative | 5.5, 5.4 mini, 5.4 nano | 120 × A–B × 1 | 720 | 384,324 / 79,200 | $1.7051 | $16 / $16 | 24–72 min |
| C · comprehensive | 5.5, 5.4 mini, 5.4 nano | 240 × A–E × 2 | 7,200 | 3,819,944 / 792,000 | $17.0052 | $58 / $58 | 4–12 h |

Model IDs are `gpt-5.5-2026-04-23`, `gpt-5.4-mini-2026-03-17` and `gpt-5.4-nano-2026-03-17`. See [plans.json](../tests/food_accuracy/phase2e/plans.json) for exact packets' digests, selected IDs and full fingerprints. Estimates use serialized bytes/4, 110 output tokens per call and a 512-token cap. Serial time assumes 2–6 seconds per call, without queue pauses, throttling or timeouts. Worst-case chargeable usage is bounded by stopping before the next reservation would exceed the ceiling. It is **not a promise to finish all calls**. GPT-5.5 reserves $10.52304, mini $0.302304 and nano $0.08064 per pending request. This explains the large margin above expected cost. There is no approval for supplemental spend after a failed or interrupted attempt.

A samples 13 families, seven custom cases and only one manufacturer example. It can expose glaring errors but cannot rank models reliably. B has no repetitions and few unresolved examples. C has 83 custom questions, 35 manufacturer examples and 78 component questions from 46 dishes. Its two trials test consistency. Only 240 questions are distinct across the 7,200 calls. All three are single-pair text studies. None evaluates full recipe generation, image recognition, production batch effects or clinical suitability. Full dishes remain part of the offline study.

### Exact authorization prompts

Use only one of the following **after** the source and price checks in the [run guide](../tests/food_accuracy/phase2e/README.md). These examples grant no permission by themselves.

**Option A**

> I authorize one AI Pantry pilot evaluation under the Phase 2E pilot manifest 89bc792375bd1be07af7e0fba185792dfc66166db0443787ea8825a8ec15ea41. Use only its 24 frozen public or synthetic cases, GPT-5.5 and GPT-5.4 mini, prompt A and one trial per condition. Limit the entire run including interruptions and resumes to 48 provider requests and US$12. Use a dedicated evaluation project. No retries, production data, settings changes or additional runs.

**Option B**

> I authorize one AI Pantry representative evaluation under the Phase 2E representative manifest 48b4a1102c3fbcf5ccf66bf2bbed4a171d354cd83c94cbdf8479311036ad43d0. Use only its 120 frozen public or synthetic cases, GPT-5.5, GPT-5.4 mini and GPT-5.4 nano, prompts A and B and one trial per condition. Limit the entire run including interruptions and resumes to 720 provider requests and US$16. Use a dedicated evaluation project. No retries, production data, settings changes or additional runs.

**Option C**

> I authorize one AI Pantry comprehensive evaluation under the Phase 2E comprehensive manifest 8b144a7f2f7028960603a40ee2b98e9bc20699ec695518decdc3aa11daac2fbe. Use only its 240 frozen public or synthetic cases, GPT-5.5, GPT-5.4 mini and GPT-5.4 nano, prompts A through E and two trials per condition. Limit the entire run including interruptions and resumes to 7,200 provider requests and US$58. Use a dedicated evaluation project. No retries, production data, settings changes or additional runs.

### Next phase

Keep the paid gate closed. Arrange blinded adjudication, particularly for uncertain sources and disputed warnings. Before any separately authorized Phase 2F work, recheck the price sheet, model lifecycle, credential isolation, unchanged manifest and provider-side controls. Report failures, interruptions, false reassurance and unsupported assertions before considering latency or savings. Require independent review of material disagreements before proposing any production model or prompt change.
