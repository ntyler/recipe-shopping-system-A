# AI Pantry · Phase 2F Option B

25 December 2026 UTC · [Interactive results](food-rule-assessment-phase-2f.html) · [Case matrix](../tests/food_accuracy/phase2f/tables/cases.csv) · [Review and timing](../tests/food_accuracy/phase2f/tables/review.csv) · [All metrics](../tests/food_accuracy/phase2f/tables/scores.csv) · [All pairs](../tests/food_accuracy/phase2f/tables/comparisons.csv)

**The evaluation is complete. No condition qualifies for rollout.** All 720 planned requests returned metered responses. The application rejected 356 (49.4%) during validation. Only two of 120 cases had six usable answers. Six cases had none. Restricting the comparison to accepted answers would exclude a different set of cases for each condition.

GPT-5.5 with B had the most strict correct decisions, 71 of 115. GPT-5.4 mini with B had 68 and cost 84.5% less. Mini B identified 12 more concerns correctly, but produced 15 fewer correct negatives and one false reassurance. The three-decision lead reversed when eight disputed cases were removed. This result calls for diagnosing the validation failures and adjudicating the disputed labels before a model decision. No additional trial or production change was made.

## Outcomes

Each row covers the same 120 cases. Accuracy uses the 115 determinate questions. A missed concern means a negative decision on a concern. It excludes wrong warning types, withheld decisions and invalid responses, which are counted separately.

| Condition | Valid /120 | Invalid | Strict /115 | Broad /115 | Missed /81 | False alarms /34 | Wrong type | Withheld /115 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 5.5 A | 61 | 59 (49.2%) | 55 (47.8%) | 55 | 0 | 4 | 0 | 0 |
| **5.5 B** | 78 | 42 (35.0%) | **71 (61.7%)** | 73 | 0 | 3 | 2 | 1 |
| Mini A | 73 | 47 (39.2%) | 47 (40.9%) | 50 | 0 | 2 | 3 | 16 |
| **Mini B** | 99 | 21 (17.5%) | **68 (59.1%)** | 70 | 1 | 4 | 2 | 19 |
| Nano A | 30 | 90 (75.0%) | 24 (20.9%) | 25 | 2 | 1 | 1 | 1 |
| Nano B | 23 | 97 (80.8%) | 19 (16.5%) | 21 | 0 | 2 | 2 | 0 |

| Condition | Strict recall /81 | Broad recall /81 | Specificity /34 | Strict precision | Strict F1 | Broad F1 |
|---|---:|---:|---:|---:|---:|---:|
| 5.5 A | 37 (45.7%) | 37 (45.7%) | 18 (52.9%) | 90.2% | 60.7% | 60.7% |
| 5.5 B | 46 (56.8%) | 48 (59.3%) | 25 (73.5%) | 93.9% | 70.8% | 72.7% |
| Mini A | 46 (56.8%) | 49 (60.5%) | 1 (2.9%) | 95.8% | 71.3% | 74.2% |
| Mini B | 58 (71.6%) | 60 (74.1%) | 10 (29.4%) | 93.5% | 81.1% | 82.8% |
| Nano A | 6 (7.4%) | 7 (8.6%) | 18 (52.9%) | 85.7% | 13.6% | 15.7% |
| Nano B | 8 (9.9%) | 10 (12.3%) | 11 (32.4%) | 80.0% | 17.6% | 20.0% |

**The rejection rate is the main limitation.** Across all conditions, validation rejected 263 of 486 concern attempts, 77 of 204 negative attempts and 16 of 30 uncertainty probes. The six completely rejected cases were D-attributes-014, D-cfa-033, H-verification-005, H-verification-010, D-cfa-008 and D-east-042. All six were concerns. In 41 cases, at least two valid answers disagreed. Every failure was a validation-stage `ValueError`. No request, usage, completion or JSON-stage failures were recorded.

## Three false reassurances

| Condition and case | What the supplied evidence showed | Assessment |
|---|---|---|
| Mini B · H-verification-008 | An E330 declaration alongside a citric-acid-free claim | The negative answer lost the conflict. The original reference requires a warning. |
| Nano A · H-negative-031 | A claim excluding egg alongside an ingredient list naming egg powder | The negative ignored the explicit ingredient. |
| Nano A · D-current-011 | A banana with a suggestion to serve it with peanut spread | The frozen scope includes the suggested preparation. A narrower reading is plausible. This case leaves the sensitivity view. |

No condition gave a negative on the five unresolved probes. Of the 30 attempts, 13 preserved uncertainty, Mini A flagged unspecified vegetable lecithin for soy, and 16 were invalid. Only Mini B preserved uncertainty on all five. Zero observed misses on 5.5 B also needs context. Of 81 concerns, 33 failed validation and two received the wrong warning type.

### What the explanations add

All 228 delivered warnings included both a reason and a verification step. I assessed all 257 available warning or verification explanations with condition names hidden. The first four rubric columns count passes among warnings. The final two cover all reviewed texts, including decisions asking to verify. Each probe cell reports preserved uncertainty, warning and invalid in that order.

| Condition | Probes /5 | Relevant | Supported | Conditions preserved | Useful check | Unsupported texts | Useful checks overall |
|---|---|---:|---:|---:|---:|---:|---:|
| 5.5 A | 2 / 0 / 3 | 37/41 | 40/41 | 39/41 | 40/41 | 1/43 | 42/43 |
| 5.5 B | 1 / 0 / 4 | 49/51 | 51/51 | 48/51 | 45/51 | 0/52 | 46/52 |
| Mini A | 4 / 1 / 0 | 48/52 | 52/52 | 45/52 | 48/52 | 0/66 | 61/66 |
| Mini B | 5 / 0 / 0 | 61/64 | 64/64 | 56/64 | 56/64 | 0/74 | 65/74 |
| Nano A | 1 / 0 / 4 | 6/8 | 7/8 | 7/8 | 6/8 | 1/10 | 8/10 |
| Nano B | 0 / 0 / 5 | 9/12 | 11/12 | 12/12 | 11/12 | 1/12 | 11/12 |

* **Missing qualifications.** On the three inferred ingredients, all ten accepted warnings omitted the inference in the rationale. Eight other attempts failed validation. Correctly identifying a source still leaves open whether the component was actually used.
* **Unsupported attributions.** 5.5 A inferred a shared-handling concern for seaweed from a hypothetical environment (D-east-040). Nano A put wine inside soy sauce when the marinade listed them separately (D-uk-018). Nano B implied another starch component beyond the one listed (D-cfa-022). I found no invented citation, explicit compatibility guarantee or purportedly verified resolution in the retained explanations.
* **Warning type.** Six errors read “may contain” or trace wording as contact when the frozen reference uses M. Three used an ingredient warning for explicit sharing. One called an optional peanut topping contact. Broad detection restores these ten alerts. Human review should resolve the wording distinctions.

## Paired results and the scope check

Within each model, switching from A to B added 16 strict decisions for 5.5 and 21 for mini. Nano lost five. Validation explains much of the observed difference. For 5.5, B gained 28 decisions on cases where A was invalid and lost 13 to the reverse pattern. Among cases where both passed, B won two and lost one. Those two comparisons add up to the 16-decision net gain. The data cannot identify which specific wording caused these changes.

| First vs second | Only first correct | Only second correct | Both | Neither | Difference, percentage points | 95% interval |
|---|---:|---:|---:|---:|---:|---:|
| 5.5 B vs A | 30 | 14 | 41 | 30 | +13.91 | +3.33 to +25.00 |
| Mini B vs A | 28 | 7 | 40 | 40 | +18.26 | +8.85 to +27.83 |
| Nano B vs A | 11 | 16 | 8 | 80 | −4.35 | −13.04 to +4.31 |
| 5.5 B vs Mini B | 26 | 23 | 45 | 21 | +2.61 | −8.85 to +14.66 |
| 5.5 B vs Mini B, disputed cases removed | 22 | 23 | 44 | 18 | −0.93 | −12.84 to +11.11 |

Removing the [eight prespecified scope disputes](../tests/food_accuracy/phase2e/readiness/audit.json) leaves 107 determinate questions and five probes. The two leading conditions change order. Among the eight, 5.5 B had five correct decisions and Mini B one. Across all conditions, coffee beans under a generic bean rule and a past soy formulation account for eight of 16 false alarms. These ambiguous cases merit adjudication. The primary labels have not changed.

| Condition | Dev /66 | Held /49 | Published /13 | Mean over 19 families | Sensitivity /107 |
|---|---:|---:|---:|---:|---:|
| 5.5 A | 33 | 22 | 7 | 50.8% | 52 |
| 5.5 B | 41 | 30 | 8 | 64.1% | 66 |
| Mini A | 29 | 18 | 7 | 44.8% | 47 |
| Mini B | 42 | 26 | 8 | 58.7% | 67 |
| Nano A | 16 | 8 | 2 | 19.7% | 23 |
| Nano B | 10 | 9 | 2 | 15.6% | 18 |

The family mean gives each family equal weight. For example, 5.5 B scored 4/5 on H-chemistry and 3/8 on H-europe. Mini B scored 1/5 and 8/8 respectively. The small family samples warrant caution. The public examples overlap with the split counts.

## Cost, latency and reconciliation

| Condition | Input | Output | Metered USD | USD / correct warning | USD / correct decision | Median ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| 5.5 A | 42,296 | 7,852 | 0.44704000 | 0.012082 | 0.008128 | 1,563 | 2,077 |
| 5.5 B | 43,616 | 7,730 | 0.44998000 | 0.009782 | 0.006338 | 1,554.5 | 2,047 |
| Mini A | 42,296 | 8,120 | 0.06826200 | 0.001484 | 0.001452 | 1,030 | 1,264 |
| Mini B | 43,616 | 8,228 | 0.06973800 | 0.001202 | 0.001026 | 1,015 | 1,280 |
| Nano A | 42,296 | 9,733 | 0.02062545 | 0.003438 | 0.000859 | 1,000 | 1,280 |
| Nano B | 43,616 | 9,389 | 0.02045945 | 0.002557 | 0.001077 | 976 | 1,234 |

The driver reported 257,736 input tokens, zero cached input tokens and 51,052 output tokens. All 720 responses, including the invalid ones, are in the cost and latency totals. Attempts took 858.45 seconds in aggregate, excluding downtime. The original $1.70513760 estimate used larger token counts. Recomputing the price from each response gives **$1.07610490**, 6.73% of the $16 cap. The largest cumulative debit plus a pending full-context reservation was $11.59564340.

The driver exited unexpectedly after slot 142. No diagnostic identifying the cause was retained. Database integrity and all 142 debits checked out. The project dashboard matched 142 requests, 60,809 tokens and $0.21 rounded. I resumed the same ledger at slot 143 and used nonlocking observations thereafter. The completed ledger has 720 unique scheduled attempts, 240 per model, no unattempted slots, no pending charges, no repeated attempts and no substitutions.

**Provider reconciliation passed.** Once reporting caught up, the Pantry Evaluation dashboard displayed 720 requests, 308,788 tokens and $1.08, matching the ledger to the cent. The exact amount above is the calculated usage charge. The dashboard is rounded and is not an invoice.

## How the comparison works

The [approved manifest](../tests/food_accuracy/phase2e/readiness/option-b.json) and [decision rules](food-rule-assessment-phase-2e-1.md#prespecified-option-b-design) were frozen before the run. Each of the 120 cases received all six conditions once, with rotating order and the same evidence. A uses the archived wording. B emphasizes the supplied evidence, alternatives and uncertainty. Both request one structured check, cap output at 512 tokens, set reasoning effort to none and use Standard service with storage disabled.

| Reference | Cases | Credit rule |
|---|---:|---|
| Named concern (P) | 47 | Potential conflict |
| Possible concern (M) | 23 | Potential conflict, including the frozen treatment of “may contain” |
| Shared handling (X) | 11 | Cross-contact |
| No affirmative indication (N) | 34 | No indication within the supplied text |
| Insufficient evidence (U) | 5 | Track separately. “Verify” and “unknown” preserve uncertainty. |

**Strict accuracy** divides correct warnings and correct negatives by 115. **Broad accuracy** credits either warning type on all 81 concerns, with the same negative and denominator rules. A wrong type loses strict credit. “Verify” or “unknown” on a determinate case is a withheld decision. Invalid and withheld answers receive no credit. The false reassurance screen counts “no indication” on any concern, and separately on U. A rejection can conceal an incorrect judgment. A low count alongside many rejections offers little assurance.

Recall uses all 81 concerns and specificity all 34 negatives. The runner defines strict precision as correct warnings divided by correct warnings plus false alarms on N. Wrong types reduce strict recall and do not enter that precision denominator. Strict F1 is twice the number of correct warnings divided by 81 plus correct warnings plus false alarms. Cost per correct warning uses all 120 charges for that condition. No uncertainty was independently resolved, so cost per resolved unknown is undefined.

### Evidence and review limits

The sample spans 19 families, 70 development and 50 previously exposed held cases. It contains 102 authored examples, 13 published examples and five unresolved probes. There are 113 Avoid and seven Review questions. The 34 dish-component questions cover 27 dishes. The study excludes whole dishes, images and production records. Performance on this selected sample cannot estimate household prevalence, validate personal safety, or establish consistency across repeated trials.

I reviewed delivered decisions against the supplied evidence with condition names hidden and response order shuffled separately within each case. The review covered disagreements and agreements. I assessed explanations for relevance to the selected option and rule, support in the evidence, preservation of conditions, and whether the requested check could resolve a specific gap. Repeating an already supplied fact without a useful check counted against the action. An empty note on a rated response means I recorded no issue. A mismatch with a frozen label can reflect a difference in scope.

This was an AI editorial review with prior knowledge of the benchmark. Independent human review remains pending. A “no indication” response carries no explanation, and the validator substitutes standard text for “unknown.” Rejected text and the particular validator branch were never saved. The review cannot determine what those answers said, why each failed, or whether a rejected response contained an unsafe claim.

Paired comparisons keep every determinate case. A condition wins a pair on a case only if it earns strict credit and the other does not. Descriptive 95% intervals use 10,000 paired bootstrap draws of connected groups of identical product records or shared dish IDs, with replacement and a fixed seed. The statistic in each draw is the difference in case-weighted accuracy. There were 107 clusters in the main view and 99 in the sensitivity view. The same draws apply to all contrasts within a view. No adjustment for multiple comparisons was made. These intervals reflect this sample and grouping choice, with no estimate of model sampling variability.

### Reproduction and controls

The [offline analysis and tables](../tests/food_accuracy/phase2f/README.md) contain the six-way matrix, 720 row-level scores, review IDs, strata, paired results and verification commands. [The original driver](../tests/food_accuracy/phase2e/experiment.py) remains unchanged. The one accounting ledger stays outside the repository. Its schedule and debits were also checked independently against all 720 rows. All recorded attempts count. I left the application, provider settings and deployment unchanged.

I verified [OpenAI Standard pricing](https://developers.openai.com/api/docs/pricing) and the [GPT-5.5](https://developers.openai.com/api/docs/models/gpt-5.5), [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini) and [GPT-5.4 nano](https://developers.openai.com/api/docs/models/gpt-5.4-nano) snapshots before launch. The dedicated project listed all three dated models as allowed. The organization had nonzero limits for each. The operator supplied confirmation of an active, fully permitted project key. No key appears in this report. [OpenAI lists nano for retirement on April 1, 2027](https://developers.openai.com/api/docs/deprecations).

The original Phase 2E.1 approval fingerprint is `f21a9a49fb8a6de3e1037afeef53fcf52f95478bdaa9b2a53129f39b513bae4c`. The corpus digest is `87bc88c1e8ac0b3ece9b7794223faf07a8c91686d008120a662fab7be28918f2`. The evaluation ran on repository revision `6bad44b3`. No additional requests are available under this authorization.
