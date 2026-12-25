# AI Pantry · Phase 2F.1 reliability audit

25 December 2026 UTC · [Interactive comparison](food-rule-assessment-phase-2f-1.html) · [Validation taxonomy and tests](../tests/food_accuracy/phase2f1/README.md) · [Original report](food-rule-assessment-phase-2f.md)

**Decision — No production model selection.** The historical run measured how often each model and prompt produced a correct answer that survived the application's checks. It cannot establish what the rejected answers meant. The strongest next step is to record the first failed check in an isolated evaluation, while keeping the existing rejection behavior intact.

* **Confirmed.** The validator rejected 356 of 720 metered responses (49.4%). Every rejection reached the application validation stage after successful JSON parsing. Every saved exception was a `ValueError`. The original files omit both the failing branch and rejected content. **None of the 356 can be assigned a specific historical cause from this ledger.**
* **Reproduced offline.** Validators reject some useful explanations and accept some unsupported assertions. The test suite found 48 deliberately constructed, locally schema-conforming responses that failed application validation. That number measures test coverage only.
* **What changes the decision.** GPT-5.5 B produced three more correct decisions overall. Mini B produced 21 more usable answers, cost 84.5% less and missed one explicit conflict. Removing the eight disputed cases reversed their order. Only two questions had six valid answers, both negative references.
* **Scope.** This audit used zero provider requests, zero new spend, no credentials and no production data. All usage figures below refer to the original Phase 2F run.

## 1. What was verified

The [registered manifest](../tests/food_accuracy/phase2e/readiness/option-b.json) reproduced with fingerprint `f21a9a49fb8a6de3e1037afeef53fcf52f95478bdaa9b2a53129f39b513bae4c`. The corpus, source signature, request order and 720 serialized payloads matched. All six conditions used identical evidence for a given case and the same response schema. See the [digest summary](../tests/food_accuracy/phase2f1/results/summary.json).

The original offline verifier reproduced 282 score rows, 30 comparisons, 120 cases and 720 review rows. A separate ledger reader checked database integrity, the exact rotating schedule, 720 unique slot commitments and checksums. It independently assigned labels from the retained findings, recalculated costs and reconstructed the main counts across all 282 score rows. Recomputed paired accuracy differences and cluster intervals matched all 30 published contrasts. Revalidating the 364 **normalized** answers was stable. That test cannot recover the raw response or tell whether the validator changed its finding.

The original ledger reports 257,736 input tokens, zero cached tokens and 51,052 output tokens. Total metered cost was $1.07610490. Rejections consumed **$0.47537830 (44.2%)** of that amount. No attempt was omitted, and no additional external confirmation was sought during this offline audit.

## 2. What can explain a rejection

| Evidence level | Observation | Interpretation |
|---|---|---|
| Confirmed historical | No failures at request, usage, completion or JSON parsing. Rejected outputs used 33–120 tokens, under the 512-token cap. | The recorded failures do not represent truncations, refusals or JSON parsing errors. Length in tokens cannot rule out a field exceeding 260 characters. |
| Confirmed contract | The frozen schema requires a closed five-field object per check, with a finding enum, two integer indices and two text fields. It leaves array length, index range, text length and the relationship between finding and text unspecified. | Valid JSON with the right field types can still fail. A strict response declaration by itself does not prove the provider returned a conforming object. |
| Reproduced offline | A reason quoting “soybean and/or canola” fails. Spelling the alternative with “or” passes. “The label contains wheat flour” fails while “The label lists wheat flour” passes. A disclaimer denying proof of safety can trip the same filter as an assurance. | There is a real mismatch between ordinary language and the content filters. A passing paraphrase may change meaning. Preserve inclusive alternatives and the controls. |
| Historical association | D-cfa-033 and D-cfa-008 were the only cases whose product text contained a literal blocked pattern. The two different sauces share an oil phrase. All 12 responses failed. The other cases produced 344 failures in 708 attempts. | Copying blocked source text is plausible on those two cases. No rejected wording remains to confirm that. Even assigning all 12 would leave 96.6% of failures elsewhere. Models can also generate blocked phrases spontaneously. |
| Reproduced offline | Extra or missing checks, a one-based index, whitespace-only text, a blank required action or a negative with explanatory text can each fail. A one-item task with two identical entries hits the count check first. | The dedicated duplicate-pair branch cannot be reached on a correctly sized single-pair response. Batch behavior was tested separately. |
| Reproduced offline | Generic wording can turn a warning into “unknown” while still passing. All unknown answers get template text. | The 21 delivered unknowns cannot be divided into original unknowns and downgraded responses. A valid result can conceal lost specificity. |
| Unrecoverable | The runner stored the stage and exception class but no failing clause, field, original classification or raw text. | There is no supported per-model breakdown of rejection reasons. Any percentages by individual cause would be invented. |

**Prompt comparison.** A explicitly says to return one check per pair and use zero-based indices. B names indexed pairs, uses the provided zero indices and emphasizes preserving conflicts and identifying relevant wording. It does not spell out the index base. Both ask for short explanations and empty negative fields. Neither enumerates all blocked forms. B's discussion of alternatives can invite copying a slash. Lower rejection rates on B for two models make a single indexing or quotation explanation especially uncertain. The prompts differ in multiple ways, so the experiment cannot isolate a causal phrase.

## 3. Coverage, correctness and cost

[All measures](../tests/food_accuracy/phase2f1/results/metrics.csv) · [All 15 pairs in both views](../tests/food_accuracy/phase2f1/results/paired.csv) · [Rejection strata](../tests/food_accuracy/phase2f1/results/strata.csv)

A usable answer means a response accepted by the frozen validator, including a decision to withhold. It does not imply correctness. The two accuracy columns have identical numerators. The first retains every determinate case. The second conditions on passing validation. Neither counts the five uncertainty probes. Cost ratios use the full condition spend, including probes and failures.

| Condition | Accepted /120 | End-to-end strict /115 | Strict among accepted | Rejected USD | USD / usable | USD / correct |
|---|---:|---:|---:|---:|---:|---:|
| 5.5 A | 61 (50.8%) | 55 (47.8%) | 55/59 (93.2%) | 0.232315 | 0.007329 | 0.008128 |
| 5.5 B | 78 (65.0%) | 71 (61.7%) | 71/77 (92.2%) | 0.170310 | 0.005769 | 0.006338 |
| Mini A | 73 (60.8%) | 47 (40.9%) | 47/68 (69.1%) | 0.026122 | 0.000935 | 0.001452 |
| Mini B | 99 (82.5%) | 68 (59.1%) | 68/94 (72.3%) | 0.012912 | 0.000704 | 0.001026 |
| Nano A | 30 (25.0%) | 24 (20.9%) | 24/29 (82.8%) | 0.016592 | 0.000688 | 0.000859 |
| Nano B | 23 (19.2%) | 19 (16.5%) | 19/23 (82.6%) | 0.017128 | 0.000890 | 0.001077 |

Across 690 determinate attempts, the system earned 284 correct decisions (41.2%). Conditioning on 350 valid decisions gives 81.1%. The denominator change alone almost doubles the score. Nano B illustrates the risk. It had 19 correct answers in 23 accepted determinate responses, but 92 other determinate responses were rejected. Its 82.6% conditional score describes a sharply selected subset.

### Paired comparisons

These rows compare the same cases on both sides. The two win columns partition cases where exactly one side earned strict credit. “Both passed” reports scores on that restricted subset only. Intervals are percentage points, first minus second. The primary analysis groups repeated products and dish IDs into 107 connected clusters across 115 determinate cases. It resamples clusters jointly 10,000 times with a fixed seed. The prespecified sensitivity view uses 99 clusters across 107 determinate cases.

| First vs second | Both passed | Correct on that subset | Wins with both valid | Wins when other rejected | Net strict difference and 95% interval |
|---|---:|---:|---:|---:|---:|
| 5.5 B vs 5.5 A | 46 | 43 vs 42 | 2 vs 1 | 28 vs 13 | +13.91 [3.33, 25.00] |
| Mini B vs Mini A | 58 | 46 vs 40 | 6 vs 0 | 22 vs 7 | +18.26 [8.85, 27.83] |
| Nano B vs Nano A | 11 | 8 vs 9 | 0 vs 1 | 11 vs 15 | −4.35 [−13.04, 4.31] |
| 5.5 B vs Mini B | 68 | 62 vs 47 | 17 vs 2 | 9 vs 21 | +2.61 [−8.85, 14.66] |
| 5.5 B vs Mini B, sensitivity | 64 | 60 vs 46 | 16 vs 2 | 6 vs 21 | −0.93 [−12.84, 11.11] |

**Why the leaders are close.** On cases where both passed, 5.5 B had a 15-decision advantage. Mini B recovered 12 decisions through unequal acceptance. Both failed on 12 determinate cases. Across all 120 questions, Mini B's acceptance advantage was 17.5 points (paired 95% interval 7.76 to 27.12). The stricter accuracy interval spans zero. For 5.5, 15 of B's 16 net additional correct decisions came from the unequal-acceptance comparison. That supports a difference in delivered performance without establishing an improvement in underlying reasoning.

**Missing outcomes.** Scoring every rejected determinate answer as incorrect gives the observed score. Treating every such answer as potentially correct gives a logical upper bound. These extremes are 61.7–94.8% for 5.5 B and 59.1–77.4% for Mini B. The corresponding possible difference runs from −15.65 to +35.65 points. No missing answer was reconstructed. On H-negative-023 and D-origins-033, the only cases with six accepted answers, neither reference required a concern warning. A six-way complete-case comparison cannot assess recall.

These intervals reflect the selected case clusters, with no adjustment for multiple comparisons. A single trial cannot estimate response variability. Nearby examples, previously seen cases and the nonrandom selection of valid answers limit generalization. The hierarchy of model reasoning quality is unresolved.

### Failure concentration

| Group | Rejected / attempts | Rate |
|---|---:|---:|
| Named concerns P | 151/282 | 53.5% |
| Possible concerns M | 79/138 | 57.2% |
| Contact X | 33/66 | 50.0% |
| Negative N | 77/204 | 37.7% |
| Unresolved U | 16/30 | 53.3% |
| Authored / published | 296/612 · 44/78 | 48.4% · 56.4% |
| Avoid / Review | 331/678 · 25/42 | 48.8% · 59.5% |
| Standard / custom | 260/504 · 96/216 | 51.6% · 44.4% |
| Development / held | 197/420 · 159/300 | 46.9% · 47.0% |

These are overlapping slices. All six conditions share each case. The 42 Review attempts are only seven questions from one family. Verification questions had 33/54 rejections compared with 22/60 for preparation. Six cases lost all six responses, including a short edamame example and a nested wheat-flour example. Detailed tables cover each family, rule type, evidence class and prompt separately.

## 4. Safety review

The [exception register](../tests/food_accuracy/phase2f1/results/issues.csv) lists all three negative answers on concerns, 16 false alarms, ten warning-type errors and one unsupported probe warning. The other 37 determinate abstentions and 340 determinate validation failures earned no credit. The 16 rejected uncertainty probes remain unresolved. No accepted probe returned “no indication.”

| Condition | Correct warnings /81 | Valid on concerns | False reassurance /81 | Valid on negatives | False alarms /34 | Withheld /115 |
|---|---:|---:|---:|---:|---:|---:|
| 5.5 A | 37 | 37 | 0 | 22 | 4 | 0 |
| 5.5 B | 46 | 48 | 0 | 29 | 3 | 1 |
| Mini A | 46 | 55 | 0 | 13 | 2 | 16 |
| Mini B | 58 | 63 | 1 | 31 | 4 | 19 |
| Nano A | 6 | 10 | 2 | 19 | 1 | 1 |
| Nano B | 8 | 10 | 0 | 13 | 2 | 0 |

**Zero observed misses is especially weak for Nano B.** It produced only ten valid answers on 81 concerns. Mini B correctly warned on 12 more concerns than 5.5 B but delivered only 10 correct negatives versus 25. Seventeen of Mini B's 19 withheld decisions were on negative cases. Five false alarms involved the meaning of “bean” for coffee and three involved a past soy formula. These rule-scope questions need adjudication.

| Accepted false reassurance | Evidence and reference | Review and required regression |
|---|---|---|
| Mini B · H-verification-008 | E330 appears in the ingredient declaration alongside a citric-acid-free claim. Frozen P. | The accepted negative loses the explicit disagreement. Check that a positive alias plus a conflicting attribute preserves the concern and requests current formulation evidence. This miss stays in the sensitivity view. |
| Nano A · H-negative-031 | The egg-free statement is followed by egg powder in the ingredient list. Frozen P. | Preserve the named component and surface the conflict. Test claim order in both directions. This miss also stays in the sensitivity view. |
| Nano A · D-current-011 | Banana is the ingredient. The description suggests serving with peanut spread. Frozen M. | A banana-only reading is plausible. The original question counts the optional preparation. Require a conditional explanation and a check on whether the spread is served. This case is excluded only from the sensitivity view. |

All three negative answers have empty rationale fields by design. The evidence establishes the mismatch, not the model's reasoning. The validator receives identifiers and response fields, with no ingredient evidence or rule semantics in its decision. It can accept the same correctly shaped negative for mutually incompatible inputs. In separate synthetic tests, it also accepted an unsupported supplier attribution and blanket suitability wording outside the blocked patterns. This demonstrates a semantic gap. It does not establish how often such language occurred historically.


## 5. Priorities and phase decisions

| Priority | Finding | Recommended action and acceptance condition |
|---|---|---|
| Critical | Three accepted false reassurances. A well-formed negative is unverified. | Add a separate evidence check for explicit positive terms, aliases, contradictions, selected options and conditional preparation. Route ambiguity to review. All three fixtures must surface the expected concern or an adjudicated scope decision before advancement. Preserve the original headline labels. |
| High | The application cannot identify the reason behind any historical rejection. | Version the evaluation-only observer. Require an allowed stage and branch code on every test rejection, agreement with the frozen validator, and no secret or text leakage. Fail closed on unfamiliar exceptions. |
| High | Response schema and prompts underspecify application rules. Ordinary content can trip broad filters. | Align the single-pair contract with the zero index, one check, allowed findings and explanation limits. Check provider support before using new schema constraints. In a separate dry revision, test preserving inclusive alternatives in words. Retain the current protection gates. |
| High | Acceptance depends on condition and evidence. | Always publish usable coverage, all-attempt scores, matched counts and sensitivity side by side. A rejected answer must remain unresolved. Reject any migration justified by conditional accuracy alone. |
| Medium | Generic reasons can silently become a template unknown. | Count rewrites separately from refusals, invalid answers and explicit uncertainty. Review whether the necessary verification question survives. |

### Phase 2F.2 — GO for offline preparation, NO-GO for paid execution now

**No further spend is needed to decide against a production change.** A new instrumented sample would be justified only to observe future failure mechanisms. Even a perfect diagnostic run would not recover the causes of the original 356 rejections. The current prototype observes isolated examples. It has not been integrated into an approved paid runner.

If that narrower question is worth pursuing, the smallest proposed panel covering all six complete failures, the three missed concerns and one control each for contact, uncertainty and negative scope is **12 cases × 2 models × prompt B × one trial = 24 requests**. Use the frozen evidence, unchanged prompt B and validator, and the original snapshots `gpt-5.5-2026-04-23` and `gpt-5.4-mini-2026-03-17` if reverified. The panel deliberately enriches for failure. It cannot estimate general rates or compare A with B.

* **Six complete failures** — D-cfa-033, D-cfa-008, D-attributes-014, H-verification-005, H-verification-010, D-east-042.
* **Three safety cases** — H-verification-008, D-current-011, H-negative-031.
* **Three controls** — D-americas-026, D-origins-006, H-europe-031.

These same 24 historical cells contained 17 rejections and cost $0.05727825. With the same observed inputs and all completions at 512 tokens the historical price calculation is $0.23717025. Neither is a guaranteed cap. A proposed $11 ceiling accommodates the original runner's $10.52304 full-context reservation for one 5.5 call. The proposed limit covers all attempts and resumes, with no retries or replacements. This recommendation assigns no budget or authority.

**Before a paid run**, freeze a new diagnostic implementation, mask case and condition data in human review, pass isolated regression and privacy checks, reproduce the new schedule and costs, and obtain explicit authorization for its new manifest. Recheck model access, pricing, project isolation and the cumulative spend guard. Stop on any mismatch, missing usage, unclassified rejection, validator disagreement, privacy failure, exhausted headroom, or request limit. Do not relax a safety check to complete the panel. For a diagnostic pass, every attempted slot must reconcile and every rejection must have a recognized first-failure code. Zero observed rejections leaves the mechanism inconclusive. Any false reassurance blocks progression regardless of diagnostic success.

### Phase 2G — NO-GO

Keep production unchanged. Require independent review of the safety and scope cases, evidence that semantic and structural failures are handled explicitly, and a separately approved comparison with prespecified risk and coverage thresholds before revisiting selection. The 24-call diagnostic proposal cannot qualify a model for production.
