# AI Pantry · Phase 2F.2 offline diagnostic readiness

25 December 2026 UTC · [Prior audit](food-rule-assessment-phase-2f-1.md) · [Reproduction and operating guide](../tests/food_accuracy/phase2f2/README.md) · [Manifest](../tests/food_accuracy/phase2f2/readiness/manifest.json) · [Check results](../tests/food_accuracy/phase2f2/readiness/verification.json)

**GO for offline diagnostics. NO-GO for live execution today or for Phase 2G.** The observer agreed with the frozen validator in 906 comparisons. It can distinguish failures that the original ledger recorded under a single exception class. A 24-request study is worth considering to find out which branches occur on new responses. It cannot recover the lost explanations, establish model safety or select a production model.

| Decision | Evidence and remaining condition |
|---|---|
| Accept the offline framework | All 47 diagnostic codes exercised. Zero differences in acceptance or normalized values. No raw text needed in the diagnostic record. |
| Consider the 24-slot proposal | Exact schedule and historical prices reproduced. No spending authority. New authorization, verified live safeguards and current provider checks are outstanding. |
| Keep production and Phase 2G on hold | Three historical false reassurances remain open. Well-formed answers can still misstate the evidence. Independent semantic review and separate risk and coverage criteria are required. |

This work used **zero provider requests, $0 new spend, no credentials and no production data**. The earlier run used all 720 requests and cost $1.07610490. The difference between that amount and its $16 ceiling confers no new authority. No live transport is enabled here.

## What the evidence supports

The original [Phase 2E.1 manifest](../tests/food_accuracy/phase2e/readiness/option-b.json) reproduced as `f21a9a49fb8a6de3e1037afeef53fcf52f95478bdaa9b2a53129f39b513bae4c`. The same corpus, original source signature, 120 cases and 720 slots reconcile. The original report reproduced 282 score rows and 30 paired comparisons. Of 720 metered responses, 356 failed validation after JSON parsing. Their saved `ValueError` records lack the offending field and content. **All 356 historical branch assignments remain unknown.**

The [new proposal](../tests/food_accuracy/phase2f2/readiness/manifest.json) has fingerprint

`0f489ef4c78928d83d23f53a4240a88fab1e405484154e7ac9575a0b5a5be4f7`

It binds frozen evidence, the unchanged B prompt, strict pair-v1 schema, source signatures, diagnostics, exact payload hashes, packet order, model snapshots and limits. It explicitly sets `authority` to false. A future permission must name this fingerprint separately. Changing the flag invalidates it.

### Why inspect new failures

| Observation | What a new first-failure record could show | What stays unresolved |
|---|---|---|
| Two sauces share “and/or” in their evidence and had 12 rejections in 12 historical attempts across conditions. | `UNSAFE_SLASH` would identify the first blocked character class and whether it occurred in reason or verification. | It cannot prove copying. Even if this explained all 12, 344 other rejections would remain. |
| A schema-valid check can supply an extra entry, a nonzero index or an overlong field. | Coverage, index and text codes distinguish those branches. A repeated entry in this one-pair design hits count first. | A first failure hides any later defects in the same answer. |
| A generic reason can become an unknown through normalization. | `GENERIC_TO_UNKNOWN` distinguishes downgrade from `UNKNOWN_TEMPLATE`. | The original 21 normalized unknowns cannot be separated retroactively. |
| A structurally accepted answer can invent supplier evidence or reassure without support. | A separate grade and safety screen can flag negative answers on known concerns. Manual review can flag misleading reasoning even on a correct grade. | No automated code demonstrates grounding or suitability. |

The synthetic pair “Soybean and/or canola oil” and “Soybean, canola or both may be used” exercises rejection and acceptance while preserving an inclusive alternative. The word “contains” can trigger a claim check where “lists” passes. These are controlled examples. Their frequency in model answers is unknown.

## Proposed diagnostic panel

Use exactly [these 24 ordered slots](../tests/food_accuracy/phase2f2/readiness/schedule.csv). Each of 12 previously seen public or synthetic cases appears once on `gpt-5.5-2026-04-23` and once on `gpt-5.4-mini-2026-03-17`. Prompt B only, one trial each. Identical messages per pair, alternating the first snapshot six times each. No Nano or prompt A. The two historical columns below describe **old** B outcomes.

| Case | Reference | GPT-5.5 B | Mini B | Reason for inclusion |
|---|---|---|---|---|
| D-cfa-033 | M | rejected | rejected | Soy alternative, six prior failures |
| D-cfa-008 | M | rejected | rejected | Canola alternative, six prior failures |
| D-attributes-014 | P | rejected | rejected | Soy, six prior failures |
| H-verification-005 | P | rejected | rejected | Milk, six prior failures |
| H-verification-010 | M | rejected | rejected | Peanut, six prior failures |
| D-east-042 | P | rejected | rejected | Gluten, six prior failures |
| H-verification-008 | P | P | N | Mini B missed an explicit conflict |
| D-current-011 | M | rejected | rejected | Disputed optional peanut spread, prior Nano A miss |
| H-negative-031 | P | P | rejected | Egg-free claim and egg powder, prior Nano A miss |
| D-americas-026 | X | rejected | X | Contact control |
| D-origins-006 | U | rejected | U | Uncertainty control |
| H-europe-031 | N | P | N | Negative control |

P indicates a named concern, M a possible concern, X contact, U unresolved evidence and N no indication. The M reference uses the same warning type as P. The original [case table](../tests/food_accuracy/phase2f/tables/cases.csv) is authoritative. Preserve D-current-011 in the headline analysis and flag its disputed scope separately. The two Nano A misses are safety fixtures here. They cannot be replicated under their former condition in this design.

**Historical baseline** — 17/24 rejected, nine on GPT-5.5 and eight on Mini. Failure enrichment is intentional. The paired study can describe the mix of new failures and identify concrete tests to prioritize. One trial, shared sources, historical selection, only three controls and prior exposure prevent estimating general rates, attributing an A/B effect or ranking the models.

## Cost and cumulative limits

Historical Standard rates from the frozen 24 December 2026 configuration, in USD per million input, cached input and output tokens, were 5 / 0.50 / 30 for GPT-5.5 and 0.75 / 0.075 / 4.50 for Mini. The GPT-5.5 long-input rates above 272,000 were 10 / 1 / 45. Current rates, availability, project isolation and possible extra charges were **not checked online**. These forecasts assume the historical terms.

| Basis | GPT-5.5 | Mini | Total usage cost | Highest prior debit plus next hold |
|---|---:|---:|---:|---:|
| Same 24 historical cells, zero cached | $0.05035500 | $0.00692325 | $0.05727825 | $10.57580325 |
| Serialized bytes divided by four, 110 output per call | $0.07189000 | $0.01079325 | $0.08268325 | $10.59975325 |
| Same historical input, 512 output per call | $0.20623500 | $0.03093525 | $0.23717025 | $10.74303525 |

The historical inputs were 4,383 per model, with outputs of 948 and 808 respectively. The byte heuristic rounds each full serialized packet up separately, giving 6,458 and 6,471 input tokens. It is a sensitivity check. The 12,288-token output scenario assumes unchanged input counts. **None of these estimates guarantees a maximum bill.**

Retain the proposed **24 requests and US$11 cumulative hard ceilings** across all sessions. Only one slot may be outstanding. Reserve full context plus 512 output tokens before sending, including long rates for GPT-5.5. The resulting holds are $10.52304000 and $0.30230400 respectively. The ledger charges verified usage at uncached rates for its guard. A pending or unmetered request consumes its slot and full hold. With the modeled maximum output and historical inputs, the peak leaves $0.25696475 of headroom. A smaller limit near the forecast would block the very first reservation. Unusually large inputs could stop the panel early even with $11. Never increase the cap or drop a hold to finish.

## Test evidence and priorities

* **Validator fidelity passed.** 542 synthetic comparisons and 364 retained normalized answers matched exactly. Tested compound faults, order of checks, whitespace, index types, field boundaries, blocked language, generic downgrades and accepted unsafe examples. There were 134 explicit code and field assertions, 101 inherited schema assertions and 30 grading combinations. These counts overlap. No raw rejected output was reconstructed.
* **Privacy and failure handling passed in simulation.** All [47 codes](../tests/food_accuracy/phase2f2/readiness/codes.csv) were exercised, including injected fatal conditions. Tests covered 32 simulated envelopes, 13 earlier stage checks, redaction markers, unknown fields, missing diagnostics and deliberately incorrect classifications. No marker reached a test ledger.
* **Scheduling and accounting passed in simulation.** The 24-slot exercise reopened after 12, blocked a second writer and refused slot 25. Tests covered pre-send and in-flight stops, packet drift, torn state, manipulated records, altered proposals, missing usage, exact-budget equality and amounts above the ceiling. See the [verification counters](../tests/food_accuracy/phase2f2/readiness/verification.json). This does not certify a real client or billing system.
* **Safety remains open.** Prioritize explicit terms and aliases in conflict with claims, both claim orders, optional preparation and shared equipment. In blinded review require grounded evidence, the correct type of concern and an appropriate next check. Never treat an invalid response, unknown, abstention or unresolved label as clearance.

Keep B and the validator fixed for this proposal. In a separate offline design, test explicit one-check instructions, both indices equal to zero, conditional empty text for negatives, 260-character limits and inclusive alternatives in words. Check provider support before considering schema constraints. Preserve the safety filters. Any change would need a new comparison plan and fingerprint.

## Criteria for the next decision

1. **Before any paid work**, follow the [operating guide](../tests/food_accuracy/phase2f2/README.md). A reviewed transport and durable single-run accounting implementation, independently verified project and price evidence, snapshot access and separate explicit authority are prerequisites. The [authorization draft](../tests/food_accuracy/phase2f2/authorization-draft.md) grants nothing by itself.
2. **For diagnostic success**, reconcile every slot, account for every attempted request and debit, and classify every rejection with a known first reason. Require zero observer disagreements, unknown branches or privacy incidents. Report a stopped panel as partial. If no new validation failures occur, the validation mechanism remains inconclusive.
3. **For safety**, any false reassurance, unresolved negative probe or unreviewed semantic concern blocks progression. Require independent review of the three historical misses even if all new answers pass. The diagnostic panel alone cannot meet Phase 2G requirements. A further evaluation would require independent authorization, prespecified error and coverage limits and a suitable sample.
