# Food Rules in AI Pantry

## Choose a check

Open a recipe and select **AI Tools**. Food Review appears under Ingredients. Expanding the shield or opening the report does not request AI.

| Tool | What it does | New AI usage |
| --- | --- | --- |
| Recheck Food Rules | Applies the selected profiles to the current draft, including alternatives, using available evidence | None |
| Analyze Food Rules with AI | Requests missing or expired eligible ingredient and rule checks after confirmation | Only for new calls |
| Reassess Food Rules with AI | Requests fresh results for eligible checks, including current ones, after confirmation | Yes when requests run |
| Suggest Ingredient Alternatives | Shows local suggestions or requests AI ideas for a chosen ingredient, then screens candidates locally | Only for requested AI suggestions |
| Food Rules Analysis Report | Opens the current breakdown by ingredient and rule | None |
| Food Rules AI Settings | Shows account consent, custom food terms, automatic checks and a daily limit | Opening settings uses none |

Changes to a recipe still require the normal save action. Assessments belong to the account, outside recipe data, history and exported PDFs. No alternative is applied automatically.

## Set up AI analysis

1. Open **AI Tools → Food Rules AI Settings**. The account controls are also available in the personal profile rules editor.
2. Select **Include custom food terms** if you want eligible terms such as citric acid included. Without this permission, AI rule checks cover standard allergen terms and gluten. The local engine checks all active rules in either case.
3. Expand **Automatic checks and limits**. Choose which imports and saved changes can use AI. For manual use only, deselect the import, addition, change and rule activation options. Leave the immediate composition check unchecked to avoid a request when enabling.
4. Select **Enable AI checks** and read the consent notice. If already enabled, use **Save AI settings**.
5. Choose **Analyze Food Rules with AI**. Review the confirmation and open the report when processing finishes.

Automatic composition checks and automatic rule analysis have separate settings. Automatic analysis against active rules requires the **Include rule-by-rule AI analysis** option. Checking newly active rules works on previously analyzed ingredient and cooking contexts. A rule removal triggers no new request. Expiration is evaluated at check time. There is no continuous background scan.

### Review usage before confirming

When you choose a manual analysis, AI Pantry first estimates new requests using your current rules, eligible ingredient names, saved results and work already in progress. This preview uses no AI allowance. A local-only comparison still counts toward local review. The AI progress count uses eligible comparisons.

**Analyze** reuses current checks. **Reassess** requests fresh ones. A composition-only request shows the ingredient counts for that operation. The token estimate shows approximate input and the configured output limit. If prices are available, the dollar estimate assumes that every response uses the full output allowance. Actual usage can change before the job runs.

### Retry an incomplete composition check

If an older check reported “Too many custom terms,” keep your rules and matching terms. In the recipe, open **AI Tools → Food Rules AI Settings → Check missing composition** and confirm the AI usage. Opening the recipe alone won't retry a failed check.

Composition checks group eligible custom matching terms into sets of 40. Several terms can belong to one rule. For example, 49 terms take two AI requests for each batch of ingredients. Each request uses the AI allowance, while each ingredient counts once toward the automatic ingredient limit. The worker saves a new composition result only after all sets for that batch succeed. Rule-by-rule analysis has its own coverage count in the report.

After an interruption, **Check missing composition** can resume validated sets for the same terms and model. **Analyze Food Rules with AI** can resume incomplete rule checks. **Reassess** requests a fresh pass. Opening a report never starts a retry.

For an eligible rule with more than 25 distinct terms, the worker checks the alternatives in parts. The report counts one rule and waits for every part before recording a completed check. If a term isn't eligible for sharing, the entire rule stays local.

Large requests are submitted in pages of up to 600 distinct names. The next page waits for the previous one. Cancellation, a failure, a changed sharing scope or an admission limit can leave checks outstanding. Reopen the report before choosing whether to resume.

## Interpret a result

The report counts each ingredient occurrence, including nested components and alternatives. Repeated occurrences can reuse the same assessment. **Local checks** counts comparisons, while **AI checks** counts comparisons covered by a current AI result. One provider request can cover many comparisons. A completed AI check can still leave the evidence unresolved.

**Distinct ingredients** uses the normalized food identity and available product details. **Local matches** includes direct rule matches and verified product evidence. **Unresolved checks** counts checks that need verification or have a missing requirement. **Eligible AI checks outstanding** counts eligible comparisons without current coverage, including checks awaiting consent, in progress or interrupted.

The older review used local matching and optional ingredient composition information. A generic formulation warning could appear next to the first restriction in the list. Review now groups that uncertainty under the ingredient. A warning about a variable sauce by itself says nothing specific about citric acid.

The report separates local checks from AI coverage. Ten ingredients and seventeen active rules produce 170 local comparisons. Duplicate ingredients can share AI evidence. Expanding an ingredient shows the applicable profile, rule category, result, evidence, AI status and assessment date when available.

- **Confirmed conflict** requires direct or verified evidence. An AI suggestion alone cannot block a product or certify compatibility.
- **Potential conflict** and **cross-contact concern** identify possibilities to investigate. The explanation includes the available evidence.
- **Verification required** and **insufficient information** indicate missing product, preparation, or label details. Check the actual package or ask the source.
- **No identified conflict** describes the evidence available. It does not establish safety.
- **Verified compatible** requires applicable verified evidence.
- **Local only**, **pending**, **expired**, **unavailable** and **AI off** describe AI coverage. Missing checks never count as complete. Previously saved evidence can still appear when automatic checks are off.

Local quantities, purchase reminders, preferences and requirements retain their existing meanings. AI can explain uncertainty about preferences or requirements in the report. It cannot verify nutritional thresholds, certifications, or the exact contents of an unspecified product. Quantitative and unsupported terms remain local. A rule with several matching terms stays local if any term is ineligible.

## Data and cost

Only use food or product names in ingredient, brand and matching-term fields. The rule analysis request contains normalized food, brand and purchase names, selected processing words, recognized culinary context, category and eligible matching terms. It omits profile names, rule labels, health notes, account identifiers, source URLs and recipe prose. Alternatives may also use quantity and unit. AI-generated evidence is unverified. User decisions and recorded answers remain separate.

The existing ingredient assessment worker handles admission, account ownership, allowance checks, cancellation and usage recording. Look for `food-rule-analysis` for pair analysis, `ingredient-assessment` for composition-only work and `food-review-alternatives` for AI substitutes. An automatic ingredient limit controls how many ingredient identities can be admitted over a rolling 24 hours. Several provider calls may be needed for a large rule set. Manual checks still use the normal plan and allowance controls.

The application defaults to 12 ingredients per batch, up to 36 ingredient and rule pairs per structured response, 90 days of reuse and 48 automatic ingredients per day for capped plans. Operators can reduce those defaults using `FOOD_AI_BATCH`, `FOOD_AI_CACHE_DAYS` and `FOOD_AI_DAILY_LIMIT` respectively. Unlimited plans retain their existing exemption unless the user sets a personal cap.

## Follow the selected people through shopping

Recipe discovery and Food Review use the current selection unless you request the entire household. When you assign portions of a meal to different people, each person's review follows their selected ingredients. A shopping list can have a separate pinned audience. Generic shopping rows screen Avoid and Review rules. A specific product can also be checked for requirements and preferences.

Product details and ingredient labels help distinguish pantry batches. An item with a different product identifier, brand, product name, formulation or supplied label may appear on its own line. Review a substitute against its own label.

## Implementation and validation

The [Phase 2C consistency report](food-rule-assessment-phase-2c.md) traces recipient changes, product evidence, usage estimates and validation across application features.

The [Phase 2B assessment report](food-rule-assessment-phase-2b.md) explains how the worker reserves work, recovers partial results and reports coverage. It also includes benchmark results and rollout guidance.

- `services/rule_analysis.py` selects eligible restrictions, constructs the coverage report and reconciles inferences with the shared product evaluator. Profile changes use category and normalized matching terms. Reordering or relabeling identical rules does not invalidate evidence.
- `services/rule_analysis_jobs.py` batches missing checks, validates structured output, rechecks authorization and records usage. A failed chunk stays incomplete. Valid completed chunks can be reused during retry.
- `services/ingredient_assessments.py` adds three tables to the existing per-account SQLite file on a normal write. `analysis_options` stores settings, `rule_analysis` stores scoped findings and `analysis_requests` tracks unfinished checks. Existing tables and verified decisions are preserved. Reading older databases does not require migration.
- Ingredient composition is reusable across contexts. Rule analysis also depends on the recognized cooking context, model, analysis version and freshness. A generic shopping item cannot inherit a restaurant-specific inference without matching context.
- `routes/recipe_routes.py` and `routes/product_routes.py` expose checks and settings through existing endpoints. The shared evaluator supplies shopping, pantry, discovery, meal planning and recipe screens. The full report and manual analysis actions are in the recipe UI.
- Regression coverage lives in `tests/test_rule_analysis.py` and `tests/browser/recipe_food_review.cjs`. Use an isolated test workspace and mocked provider responses. Live model behavior and production charges require separate validation.
