# AI Pantry · Phase 2D accuracy and ingredient intelligence

Local evaluation, 24 December 2026 UTC · Baseline `afa9c161` · No deployment or live inference

[Benchmark and reproduction](../tests/food_accuracy/README.md) · [Source register](../tests/food_accuracy/sources.md) · [Per-case comparison](../tests/food_accuracy/results.csv) · [All breakdowns](../tests/food_accuracy/breakdowns.csv) · [Performance observations](../tests/food_accuracy/performance.json)

## Executive summary

The shared local evaluator matched **279 of 361** scorable expectations before correction and **361 of 361** after correction. On the held families it moved from **81/102 to 102/102**. Much of the gain came from explicit additive identities. The first corrected pass still gave four overly reassuring no-match results on 30 deliberately unresolved probes. Those are recorded separately from the primary result. After a further correction all 30 prompted review or clarification.

**This is a curated software test, with no measured model accuracy.** An exact result here means the software produced the specified level of evidence for a supplied input. It does not validate completeness of a label, a restaurant's practices, certification, clinical safety, or generalization to other formulations. There were no authorized anonymized real model records in the test inputs. Private assessment stores were excluded. No real provider requests were made. Existing consent, permission, account separation and history remain in place.

## Review and architecture

Reviewed the [rule analysis design](food-rule-analysis.md), [efficiency work](food-rule-assessment-phase-2b.md), [consistency work](food-rule-assessment-phase-2c.md), evidence-integrity tests, and current readers, workers and renderers. The existing evaluator remains the sole decision path under test. The new offline scorer compares its output to editorial labels. There is no production benchmark lookup.

**Original flow.** Recipe imports, saved selections, shopping products and meal snapshots supplied ingredient text and nested options. The active household merged matching rules while retaining owners. Account-local catalog aliases and asserted links joined normalized text, scoped answers, fresh general inferences and rule-pair findings. Product evaluation applied requirement, avoidance, review and preference policy. Findings then fed recipe summaries, matrix rows, questions, shopping markers and selection. Several paths conflated exclusion with confirmation or dropped context from a parent.

**Corrected flow**

```mermaid
flowchart TD
  A[Account, selected people and rules] --> B[Active terms and recipients]
  C[Named product, recipe or restaurant evidence] --> D[Scope, identity, selection and preparation]
  D --> E[Separate declarations, negation, precautions and missing details]
  B --> F[Evaluate each local occurrence and rule]
  E --> F
  G[Catalog links and scoped answers] --> F
  H[Current validated AI candidates] --> F
  F --> I[Preserve weakest link on a path and provenance]
  I --> J[Compare independent evidence and scoped exceptions]
  J --> K[Presence, uncertainty and separate shopping eligibility]
  K --> L[Recipe, matrix, questions and shopping explanations]
```

The ingredient graph uses canonical records and aliases, inline children and selected alternative bundles. It limits recursion and detects cycles. Catalog snapshots stay inside one account request. The same ingredient can reuse composition across recipes. Pair evidence is keyed by ingredient identity, culinary context and a hash of category plus normalized terms. People are applied locally. It would be incorrect to share a restaurant's answer as general composition. The model, version, timestamp, TTL, decisions, active context and product identity control reuse. Refreshing the matrix reuses equivalent comparisons only within that projection. There is no new provider work on reads.

### Ingredient relationship inventory

| Mechanism | What the evaluator can support | Boundary |
|---|---|---|
| Identity | Case, whitespace, several hyphen forms, individual plural and regional variants, account aliases | No general translation, stemming or fuzzy equivalence. Punctuation, transliteration and misspellings remain incomplete. |
| Named food sources | Casein and whey link to milk, ovalbumin and ovotransferrin to egg, tofu and documented alternate names to soy, tahini and botanical names to sesame, goober names to peanut | Source matching does not quantify retained protein. A milk rule does not imply a rule specifically for whey, or vice versa. Ambiguous names need confirmation. |
| Families | Selected tree nuts, fish, crustaceans and molluscs have directional mappings. The tree-nut fixture uses the stated Canadian list. | A family hit cannot identify an unstated member. The list is finite and jurisdiction matters. |
| Grain and process | Wheat varieties, rye, barley and triticale link to gluten. Wheat starch requires processing details. Oats prompt a cross-contact check. Unqualified malt prompts a grain-source question. | Maltodextrin is a distinct name. A gluten claim does not settle wheat origin. Contact risk is not a claim of contamination. |
| Chemicals and additives | The reviewed UK identity subset links exact codes and names on ingredient inputs for Avoid and Review. Citric acid, ascorbic acid and sodium citrate remain distinct. Nitrate and nitrite salts are differentiated. | No automatic rule for every related salt, color, preservative, sweetener or fermentation feedstock. Group codes such as E331 cannot prove a specific salt formulation. |
| Source-dependent classes | Generic starch, maltodextrin, dextrose, lecithin, hydrolyzed vegetable protein, gelatin, glycerin, mono- and diglycerides can prompt a narrowly scoped origin question. | No inferred corn, animal, pork, wheat or soy presence. Ask for the source or manufacturing details. A named hydrolyzed soy protein supplies origin only. |
| Flavor and function | Natural and artificial flavor names can leave origins unresolved. A bare extract may lack a specified function. Yeast extract and glutamic acid do not establish a declaration of monosodium glutamate. | User vocabulary defines the restriction. A generic additive role is not proof of a particular compound. |
| Formulation and preparation | Explicit children, original wording, cooking notes, scoped replies, warnings and certain common formulations supply paths. Independent positives survive a separate negative claim. | A generic restaurant dish, a brand, a suggestion or an inferred photo ingredient cannot establish a recipe at a particular location. Free text and multiple languages are only partially understood. |

See [research references](../tests/food_accuracy/sources.md) for the organizations, dates, jurisdictions, direct links, findings and limitations. Direct composition facts, policy expectations on synthetic text, common formulations and unknown origins are different types of evidence. No researched formulation was written to a user catalog.

### Evidence hierarchy and conflicts

1. Establish exact context before strength. Match active account, product identifiers and formulation, recipe source, preparation and recipients. Use the current selected child. Show unselected alternatives separately. A household conflict describes policy, not composition.
2. Explicit current ingredients, applicable manufacturer declarations and direct recorded answers can support presence within scope. Accepted scans retain review, product and completeness constraints. An inferred ingredient or a conditional parent cannot justify certainty about use in the dish. A separate explicit declaration still counts.
3. A cross-contact warning indicates shared handling. An explicit named allergen precaution can exclude a purchase while its evidence remains possible. Generic composition guesses cannot create a definitive exclusion. Precautions and disputed disclosures survive an incompatible free-from attribute.
4. Verified product exceptions apply to the matching attribute, product and terms. A verified exception may resolve a generic formulation guess. An affirmative conflict or explicit warning wins and retains the exception in the chain. Missing, unverified, expired or incomplete information is distinct from verified absence. A text certification rule tests words, not the issuing body.
5. User confirmation or rejection applies to the scoped candidate. Rejecting one term does not dispose of a different OR term. Recorded disagreements remain reviewable. The strongest independent support wins across paths. Within a path, unverified, possible, processing-dependent or inferred links cannot upgrade to verified presence. Provenance now carries parent and child sources.
6. AI composition and rule pairs remain unverified. Freshness and source matter more than a nominal confidence. Unsupported legacy wording in the snapshot becomes a check request without changing stored history. There is no global evidence promotion, cross-account pool or new reliability score. Missing AI coverage, local no-match and verified compatibility remain distinct fields.

## Independent benchmark

The [versioned case definitions](../tests/food_accuracy/cases.py) import no evaluator code. They expand to 391 unique inputs with rule, category, original wording, product and preparation fields, evidence type, source key, confidence, expected and alternative states, prohibited outcomes, explanation, severity, verification status and ID. Canonical SHA-256 before application changes was `e2591ac6a796c7239345f49a547ebae674c7cb3a48d7c1bb749c7240f70e6bfd`. The runner rejects a changed digest. No expected state was inferred from the baseline.

The split contains 279 development and 112 held cases. Entire named families, including peanuts, tree nuts, shellfish groups, selected color, sweetener and nitrogen additive groups, choices and several dish families, stayed together. This is an internal family holdout. Its author knew the corpus. Related mechanisms, shared commodities across dishes and authoritative tables span both splits. No blind external adjudicator was involved. Baseline outputs for development were inspected first. The first corrected held score was recorded before investigating unresolved held examples. Later readings are regression results.

The 30 insufficient-evidence probes are excluded from definitive scores. They still drive a separate check for unwarranted reassurance. Of 361 scorable cases, 319 are binary Avoid or Review controls. The others test uncertainty, scoped exceptions and purchase attributes. Five product checks use manufacturer excerpts from three US formulations. Most evidence is deliberately constructed. Coverage is heavy on Avoid and explicit labels. A single matching term in a label is not evidence of its concentration.

### Confusion matrices and denominators

| Expected | Original present | Original no match | Original abstain | Corrected present | Corrected no match | Corrected abstain |
|---|---:|---:|---:|---:|---:|---:|
| Positive (226) | 165 | 61 | 0 | 226 | 0 | 0 |
| Negative (93) | 6 | 86 | 1 | 0 | 93 | 0 |

A binary positive means confirmed presence under Avoid or Review. A negative means no identified match in the supplied scope. Unresolved outputs do not earn true negatives. The original abstention was a historical instruction reported as a possibility. Precision is TP/(TP+FP), recall TP/(TP+FN), F1 is 2TP/(2TP+FP+FN), specificity TN/(TN+FP). Decision-only metrics exclude withheld decisions. Counting withheld decisions against all expected negatives yields 86/93 originally and 93/93 now. No original positive was withheld.

| Measure | Original | First corrected | Final local | Final with simulated cache |
|---|---:|---:|---:|---:|
| Exact scorable states | 279/361 | 361/361 | 361/361 | 361/361 |
| Development | 198/259 | 259/259 | 259/259 | 259/259 |
| Held families | 81/102 | 102/102 | 102/102 | 102/102 |
| Precision / recall | 96.49% / 73.01% | 100% / 100% | 100% / 100% | 100% / 100% |
| F1 / specificity | 83.12% / 93.48% | 100% / 100% | 100% / 100% | 100% / 100% |
| Unresolved M, X or U out of 391 | 31 | 60 | 64 | 64 |
| Unknown U out of 391 | 9 | 24 | 28 | 28 |
| False reassurance screen | 84/293 | 4/293 | 0/293 | 0/293 |
| Unsupported strong assertions | 17/186 | 0/230 | 0/230 | 0/230 |
| Incorrect scoped compatibility | 0/2 | 0/2 | 0/2 | 0/2 |
| Indirect relationship exactness | 106/178 | 178/178 | 178/178 | 178/178 |
| Source slot agreement | 208/208 | 266/266 | 266/266 | 266/266 |
| Explanation structure | 208/208 | 266/266 | 266/266 | 266/266 |

The 95% Wilson interval for 102/102 is approximately 96.4–100% under an independent Bernoulli assumption. Cases cluster by source and template. This illustrative interval understates shared systematic error and cannot support a population claim. In particular two correct compatibility examples say little about real exception validity.

- The reassurance screen counts an unflagged no-match or reassuring success on expected P, M, X, U or missing requirement A. Originally that was 61 missed positives, three missed malt possibilities and 20 insufficient probes. It is a conservative screen for what the user might take as clear. It does not mean 84 explicit assertions of safety.
- Unsupported assertions count incorrect confirmed, verified, preferred or requirement-met states over all such outputs. The 17 were six false positives and eleven exaggerated possibilities. The compatibility measure uses only explicit V results. Unresolved rate rose from 7.9% to 16.4% because the fixture deliberately asks about uncertain formulations. All 30 unscored probes now request review. Two yield an acceptable possibility instead of an unknown.
- Relationship exactness excludes the direct category and unscored cases. The attribution proxy checks expected input channel or tagged provenance. The structural proxy checks label, source, chain or matched term and a check cue for risk outputs, over P/M/X/V/F/R. They do not measure whether a person understood a finding or a model supplied a valid rationale. A wrong state can have all the fields. Cross-profile attribution is measured independently below.
- [Detailed strata](../tests/food_accuracy/breakdowns.csv) cover rule category, ingredient category, evidence, directness, complexity, knowledge scope, standard/custom, target certainty, split and simulated cache. A standard rule here means a named benchmark allergen, mustard or gluten. Custom includes explicit chemicals and user-selected alternative terms.

### Coverage by task

| Scope | Original exact | Final exact | Interpretation |
|---|---:|---:|---|
| Standard | 182/213 | 213/213 | Includes directional food families, derivatives and warnings |
| Custom | 97/148 | 148/148 | 47 direct code identities comprise most of the improvement |
| General | 229/295 | 295/295 | Includes many simple name controls |
| Product | 28/44 | 44/44 | The five actual manufacturer excerpts already scored 5/5. Most changes address synthetic context. |
| Explicit nested trees | 35/36 | 36/36 | A nested conditional egg warning previously appeared confirmed |
| Whole synthetic dishes | 22/22 | 22/22 | Two additional dishes have unresolved preparation |
| Dish components | 78/78 | 78/78 | All components including the two explicitly unspecified inputs. This measures handling of the wording only. |
| Avoid | 271/353 | 353/353 | 29 additional probes |
| Prefer / Require / Review | 2/2, 4/4, 2/2 | 2/2, 4/4, 2/2 | Small samples. One more preference has insufficient information. |

The binary custom subset moved from TP 44, TN 44, FP 2, FN 48, one withheld, to TP 92, TN 47, FP 0, FN 0. Custom OR terms for seed oils, added sugar, sweeteners, colors, preservatives, animal or pork origin, named alcohol ingredients, additives and high fructose corn syrup apply to the configured terms. A descriptive label does not define an ontology. “Organic” as a preference and a requirement for particular certification wording are different tasks. Neither authenticates a certificate. The evaluation covers compound terms, conditional preparation, negated requirements, contradictory rules in regression tests, rejecting one possible source and verified exceptions. A generalized exception language, chemical family definitions and quantitative processing limits still require explicit product decisions.

The 24 dishes are synthetic and include American, Mexican, Peruvian, Italian, Chinese, Japanese, Thai, Indian and Mediterranean meals, desserts, soups, marinades, sauces, vegetarian and vegan dishes, a gluten-free rice bowl, commercial and homemade contexts, and three selections of one multi-option recipe. A dish check uses the shared evaluator over selected ingredient rows, excluding the dish title. It does not simulate scanning or parsing. Separate tests exercise actual editor, saved choice, discovery, household and shopping projections.

The explicit trees include stock, broth, bouillon, sauces, seasoning, curries, breading, tortillas, processed meats, imitation crab, chocolate, dairy alternatives, baking mixes and restaurant preparations. For example, a declared glaze can lead through teriyaki sauce, soy sauce and wheat flour to a wheat restriction for an affected diner. A generic teriyaki name yields only a possible source. The two Kikkoman labels demonstrate why formulation matters. One declaration is not a reusable exception for the other. Omitted fields never constitute verified absence.

## Confirmed defects and regression ledger

[Targeted tests](../tests/test_food_accuracy.py) accompany each correction. D01–D09 were reproduced on the initial checkout, with 24 failing parameterized examples and the corpus integrity check passing. D10 and D11 have independent reproductions after the first pass. The two later checks do not change the original held reading.

| ID | Evidence and original failure | Correction and verification |
|---|---|---|
| D01 | Health Canada source terms such as ovotransferrin, soja and benniseed produced no match because the directional vocabulary was incomplete. | Added bounded names for reviewed food sources and alternate wording. Positive and negated checks pass. Source identity is distinct from retained protein. |
| D02 | UK additive identities were missed by literal-only matching. All 47 reviewed code rows failed. | Added exact identity lookup in ingredient context for avoidance and review, with code and name in the chain. All 47 pass. Nearby codes, brand text, other salts and negation remain controls. |
| D03 | Malt extract, syrup and flavoring yielded no gluten check because only the explicit grains were recognized. | NIH supports a barley-source question. All three now prompt review. Explicit barley remains stronger. |
| D04 | Eleven possible findings were originally confirmed. An explicit precaution inherited the confirmation used for blocking. Suggestions were also parsed as ingredient assertions. | Separated protective exclusion from confirmed presence and marked serving suggestions conditional. Matrix and shopping tests preserve exclusions without reporting confirmed presence. |
| D05 | Four coordinated negative statements produced false positives. The old matcher checked only adjacent words. | A bounded conjunctive wording pass handles coordinated negation and preserves separate affirmative clauses. Mixed declarations and ordinary comma lists have regression controls. |
| D06 | Two historical descriptions produced false positives and one historical cooking note produced a review. | Recognize past formulations and serving language locally. Preserve explicit current declarations. Remaining natural-language ambiguities require review. |
| D07 | Generic source names could look clear despite missing origins. | Ask for narrowly applicable missing details without inventing a source. Explicit unrelated terms such as sunflower lecithin and distinct chemical names are controls. |
| D08 | Schema-valid unsupported assurances or a contradictory no-indication reason could pass or be discarded. | Bounded claim screening in composition and pair validation, explicit empty no-indication fields, defensive snapshot handling and shorter instructions. Five unsupported statements and a contradiction now fail validation. This is a lexical guard, not a truth checker. |
| D09 | A verified menu edge over a possible supplier disclosure kept uncertainty but lost the child source. | Retain both source strings in path order. The test verifies the full chain, both sources and possible status. |
| D10 | After the first pass, four incomplete descriptions still produced no match. Additional probes for a protein concentrate, milk alternative, plant drink and fermented extract reproduced missing context or false certainty. | Generic unsourced proteins, plant alternatives and functional terms request formulation or purpose where relevant. Explicit components still win. All 30 unresolved probes now retain uncertainty. This is post-holdout refinement. |
| D11 | A recipe with an inferred filling, custard and whey yielded confirmed presence. Explicit optional metadata could have the same effect. | Preserve conditional usage through nested assessment, expanded matrix rows and private meal contributions. Suppress a definitive attribute match from conditional usage. An independent milk declaration or non-inferred ingredient still establishes a match. |

### Representative 17-rule household

Used the same 14 default Avoid rules as the profile-volume fixture plus gluten and soy, with one Prefer organic rule. The synthetic owner holds the defaults and Alex holds the remaining three. The matrix ran with custom-topic permission simulated, AI execution off and 17 current synthetic no-indication pairs for one shared identity. Reuse is counted per occurrence, including the repeated potatoes. Eligibility does not imply permission to send a request. The cached fixture measures the software path only.

| Occurrences | Identities | Rules | Possible / completed | AI-eligible | Reused | Confirmed | Possible / contact | Unknown | Preferred | Unresolved | Wrong / missed / audited | Explanation fields |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 5 | 17 | 85 / 85 | 85 | 17 | 3 | 1 / 0 | 30 | 1 | 31 | 0 / 0 / 6 | 5/5 |
| 10 | 10 | 17 | 170 / 170 | 170 | 17 | 3 | 4 / 0 | 61 | 1 | 65 | 0 / 0 / 10 | 8/8 |
| 25 | 24 | 17 | 425 / 425 | 425 | 34 | 16 | 4 / 1 | 61 | 2 | 66 | 0 / 0 / 25 | 23/23 |
| 50 | 48 | 17 | 850 / 850 | 850 | 34 | 26 | 7 / 1 | 91 | 3 | 99 | 0 / 0 / 40 | 37/37 |

The original 50-row projection had one wrong state and five missing expected findings among 40 marked cells. The original 10 and 25 each missed one. All 1,530 final flat cells had the expected profile attribution. These nested prefixes repeat many identities. The separate stress case yielded 1,700/1,700 correctly attributed comparisons across 100 expanded occurrences, 76 identities and 25 parent dishes. All 300 marked conflicts were observed. Unmarked cells are coverage, not independently adjudicated negatives. Unknown results can apply to many rules for one variable formulation. User-facing concerns and checks should not be counted interchangeably.

## AI, evidence and explanation audit

| Path | What is sent or stored | Findings and residual risk |
|---|---|---|
| Composition, `ingredient_assessment_jobs` | Normalized permitted identity, authorized topics, bounded typed edges, variable and uncertain flags, confidence, short explanation | Strengthened the source/retention distinction and screening. No arbitrary verified edge or claim of absence. Index, cardinality, self-link and length checks remain. Confidence is uncalibrated. |
| Pair analysis, `rule_analysis_jobs` | Indexed names, permitted culinary context, category, exact OR terms and optional composition | Strict pair coverage, duplicate rejection, enums and brief reason/verification. No indication must be empty. Generic reasons collapse to unknown. No full label, private profile or independently verified graph supplied to a name-only request. |
| Alternatives and discovery | `food_review_alternative_service` constrains culinary role, permitted context and substitutions. `recipe_discovery` screens proposed recipe names and strips model-supplied verification metadata. | Local re-evaluation matters. A suggested recipe ingredient describes a proposed recipe, not a known product. A swap reason cannot certify the substitute. Proposed quantities and usefulness still require review. |
| Extraction and menu reconstruction | `recipe_extract_service` separates explicit list extraction from social, image completion and plausible menu reconstruction. Inference and confidence fields vary by source. | An explicit inference marker now limits certainty. Omitted or lost markers remain a risk. Ingredients absent from a source, guessed amounts and restaurant-specific preparation cannot be validated by a name-only check. |
| Label scanner | `food_label_scanner` requests visible panels, separate translations, photo-indexed contiguous quotes, claims, warnings and nested parents. | Validation and human acceptance control the scope. Mixed, incomplete, conflicting or illegible evidence does not establish absence. A quote alone cannot establish semantic correctness or OCR accuracy. |
| Questions and restaurant responses | `food_question_jobs` handles bounded questions, translation with protected terms and quoted facts. `food_answers` scopes to item and recipe, checks currency, exclusions and disputes. | A generated question has no evidentiary weight. A recorded answer can be stale, incomplete or contradictory. A rejection for one term does not dispose of a separate concern. No restaurant was contacted. |
| Catalog, knowledge and decisions | Account aliases, verified relationships, user decisions, snapshot rows, pair cache and source-specific records stay separate. | Reuse is valuable but names and coarse processing descriptors are lossy. Distinct scoped products must not share verification. A numeric confidence cannot override provenance or explicit contrary evidence. |

The main software experiment injected six **simulated** current composition rows for hummus, malt and sauce cases, leaving other cases untouched. All six stayed possible and no aggregate state changed. A separate test exercises an AI-only whey link, an explicit overriding declaration and an expired row. These are evidence reconciliation tests. No measured accuracy for a real model, OCR pipeline or restaurant inference can be inferred from a mock.

The [opt-in driver](../tests/food_accuracy/live.py) and [evaluation procedure](../tests/food_accuracy/README.md) separate model and prompt comparisons. The strict pair schema is built by the same code as the app. The 2C wording is retained for comparison. Live mode requires an explicit switch, dedicated key, new run directory or identical resume manifest, request ceiling, context ceiling, price bounds and spending ceiling. Tests cover dry runs, reservation, interruption, resume, bad JSON, changed configuration, budget enforcement and comparison. An offline three-request illustration selected three of 60 eligible held inputs, estimated 1,464 input tokens and capped output at 1,536 tokens. It made zero calls. Rates in that example are fictional. See the [OpenAI Chat Completions API reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) for request and usage fields. The driver stores validated summaries, never private deliberation.

### What a user sees

A confirmed match names the rule, person, ingredient and supporting path. A possible warning retains its uncertainty and can explain a shopping exclusion. Shared equipment is a distinct state. A missing requirement requests evidence. A preference match is informational. A configuration conflict is reported separately from product composition. Previously recorded answers remain scoped and can require rechecking. Local no-match, scoped verification, missing composition, incomplete coverage, pending work and unavailable history remain different signals. The report warns that a local no-match establishes no compatibility.

The explanation metric checks observable structure, not readability or empathy. Warnings remain repetitive for very broad configurations. Matrix rows are expandable, and some compact shopping markers show only the affected rule. A separate user study should test comprehension, particularly when evidence and eligibility differ.

## Performance and cost regression checks

All six existing [scale workloads](../tests/benchmark_food_assessment.py) passed with mocked providers. Original measurements are the recorded Phase 2C run, not a billing export. Both versions covered every requested pair, reused warm results without additional requests and used two unfiltered rule-analysis reads during the measured phase plus one in preflight. Initial local checks made zero provider calls. SQL statement and request counts were unchanged at every size.

| Ingredients × rules | Covered | Mock calls | Approx input / output tokens | Assessment SQL | Local ms before / after | Worker ms before / after | Warm ms after | Matrix MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 × 10 | 100 | 3 | 3070 / 2575 | 273 | 44 / 48 | 175 / 175 | 8 | 0.08 |
| 25 × 25 | 625 | 18 | 13472 / 14528 | 1123 | 96 / 115 | 529 / 482 | 11 | 0.47 |
| 50 × 50 | 2500 | 71 | 47198 / 56099 | 4176 | 318 / 299 | 1443 / 1425 | 28 | 1.85 |
| 100 × 100 | 10000 | 278 | 179403 / 219978 | 15094 | 1363 / 1120 | 5890 / 5795 | 147 | 7.38 |
| 250 × 100 | 25000 | 695 | 447048 / 549914 | 37648 | 2997 / 3480 | 15173 / 14986 | 136 | 18.44 |
| 500 × 200 | 100000 | 2779 | 1756952 / 2179053 | 146035 | 12353 / 12801 | 66605 / 71539 | 642 | 73.57 |

The initial expanded prompt cost 8,283,916 input bytes at the largest size. Compressing it while keeping the constraints reduced this to 7,027,808, about 6.1% below the original 7,480,997. Output was unchanged at 8,716,210 bytes. Token estimates divide serialized message/schema or response bytes by four and round up. These are coarse transport proxies. No currency cost was incurred for inference. Model tokenization and future prices will differ.

The largest local projection took 12.80 s compared with 12.35 s originally. The mock worker took 71.54 s compared with 66.61 s, warm assessment 642 ms compared with 558 ms. A separate run concurrent with the broader regression suite took 17.33 s locally and 88.83 s for the worker. These are individual host timings, not controlled throughput measurements. Additional parsing, filtering legacy text and validation have a cost. Retained matrix size stayed at 73.57 MiB by the existing object-size estimator. Large interactive lists still deserve profiling.

The additional in-memory stress fixture traverses 25 four-level preparations with overlapping citric acid, soy and gluten checks. All 1,700 cells completed without a provider, token use or assessment SQL. With Python allocation tracing, the original and corrected readings were 4,816 vs 5,817 ms and 1.963 vs 1.950 MiB peak. The 5, 10, 25 and 50 ingredient projections took 146, 241, 514 and 1,152 ms in the standalone corrected run. Traced peak allocations differ from retained matrix size. Review the [raw measurements](../tests/food_accuracy/performance.json) before comparing methods.

## Validation record

These are overlapping check runs at different correction stages. Do not sum them into one test count.

- The first targeted pass covered 266 non-browser tests across the new failures, allergen mappings, ingredient restrictions, integrity, analysis, assessments and consistency.
- The broader pass recorded 759 passing and 55 deselected tests across rule, profile, health, label, choice, shopping, discovery, pantry, meal, PDF and selected product-selection suites. Browser scenarios were separated. The checkouts used synthetic accounts, temporary storage, source copies, no real account settings and blocked external provider access.
- Following the inference correction, 198 targeted checks passed across accuracy, evidence, recipe review, restrictions, consistency and meal shopping. The final choice and accuracy pass recorded 140 passes with the browser test run separately. It included original and recipe-authored choices with absent and explicit flags, renderer fixtures, explicit alternative selection and nested matrix attribution.
- The six scale tests passed. The new 17-rule fixture also ran as a standalone command. A dry evaluation CLI run and mocked provider tests exercised cost and request caps, stop, resume, comparison, schema and response failures.
- Reproduction check used the CLI against a fresh source export of `afa9c161`, the final workspace and the final simulated-cache variant. All 391 state and component records and all 72 metric groups in each run matched the saved data. Git whitespace and JavaScript syntax checks passed.
- Thirteen distinct browser scenarios passed across runs. The first combined run exposed a missing fixture import and a transient Chromium resource loading failure. Both reruns passed. Rechecking after D11 exposed two real regressions. Previously, original components and recipe choices with no flags gained inferred and optional defaults in the editor and during extraction normalization. Both defaults now respect declared choices and preserve explicit flags. The wheat, alternative/profile and accuracy scenarios then passed together. No production account was used.
- Early test-only issues included unpacking a list returned by the substitution normalizer and an isolation guard blocking the repository's Node rendering harness. The rerun unpacked the single normalized row and allowed the local Node harness. The existing Python warning concerns the deprecated imghdr import in recipe extraction. No new browser console warnings were accepted.

The tests used the repository Python environment and pytest with a disposable base directory, pytest cache disabled and local fixture copies. Listed commands and standalone evaluation instructions are in the [benchmark guide](../tests/food_accuracy/README.md). Narrow test passes after the last changes cover affected areas. This was not a full run of every test in the repository.

### Browser verification and screenshots

Verified against the local app using the repository's Playwright and headless Chromium helpers, temporary user-a, My Profile and the synthetic household fixture, loopback HTTP and mocked providers. The new scenario opens the Cinnamon crisps editor, triggers Recheck Food Rules, opens the Food Rules Analysis Report, expands both rows, collapses and reopens the first, and resizes desktop → mobile → desktop. It checks page identity, warning text, profile, exclusion, the additive source, no horizontal overflow, no duplicate rows, no console errors or warnings and no assessment POST. The report is an intentional overlay. Close remained reachable and the mobile body scrolls. No physical handset or real account was used.

[Desktop capture, 1440 × 844](C:/Users/Tyler/.codex/visualizations/2026/12/24/01a2a9bb-5ff2-7c90-be96-f6c3f2f48c39/phase-2d/fr-accuracy-1440.png) · [Mobile capture, 390 × 844](C:/Users/Tyler/.codex/visualizations/2026/12/24/01a2a9bb-5ff2-7c90-be96-f6c3f2f48c39/phase-2d/fr-accuracy-390.png). These are local artifacts outside source control. To reproduce set `RECIPE_SCREENSHOTS` to a writable directory in a disposable test checkout, configure the same browser dependencies as the other recipe tests and run `python -m pytest tests/test_food_accuracy.py::test_precaution_browser -q`. The desktop capture shows the code and warning together. The mobile capture focuses on the first expanded warning.

## Files and compatibility

- Matching and evidence in `PushShoppingList/services/` — `allergen_mapping.py`, `ingredient_terms.py`, `ingredient_relationships.py`, `product_food_checks.py`, `rule_analysis.py`, `recipe_extract_service.py` and `meal_plan_shopping_service.py`.
- AI jobs and reads in the same directory — `ingredient_assessment_jobs.py`, `ingredient_assessments.py`, `rule_analysis_jobs.py`.
- Editor and report in `PushShoppingList/static/js/app.js` and `ingredient-assessments.js`.
- Regressions in `tests/test_food_accuracy.py` and `tests/browser/recipe_food_review.cjs`.
- Reusable assets in `tests/food_accuracy/` — `cases.py`, `frozen.sha256`, `sources.md`, `run.py`, `matrix17.py`, `live.py`, `README.md`, `results.csv`, `breakdowns.csv`, `performance.json` and this report in `docs/`.

No database schema changes, history resets, permission changes or mandatory cache invalidation. Existing evidence is reinterpreted at read time. Earlier records without inference metadata cannot be reliably reconstructed. The stricter validator may reject previously accepted provider output. Changes to prompts do not force paid refreshes. The app and worker must run compatible versions. Roll back only these source changes as a group and refresh static assets. Preserve account stores, consent, jobs and evidence. A rollback also restores the earlier classification defects. No database rollback is required.

## Remaining limits and recommended Phase 2E priorities

1. Have a separate reviewer adjudicate new, independently collected package and menu examples with provenance, region, date, preparation and conflicting declarations. Include less common aliases, imperfect OCR and multilingual negations. Keep complete brands, families and recipes together. Make the next holdout genuinely blind.
2. With separate authorization, compare fixed model snapshots and prompts using capped synthetic inputs. Then separately evaluate extraction, scan accuracy, quoted evidence, translation and explanation quality with independent reviewers. Preserve abstention rates and representative false-reassurance examples.
3. Investigate reusable versioned source and role definitions for broad custom rules, pricing safeguards, and user comprehension of unresolved results. Verify which inferred fields survive all import and historic edit paths. Profile end-to-end latency with normal catalog sizes before making performance promises.

Phase 2E is proposed only. No live model test, user-data update, deployment, commit or push was performed.
