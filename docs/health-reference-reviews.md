# Health Conditions Master Library reference reviews

Administrators can open **Settings → Master Data Management → Health Conditions** and click a reference count. Choose **Review with AI** for one source or **Review All with AI** for the open condition. Only public library fields belong here. The provider receives the article text and the condition's name, type, description, category, aliases and abbreviations.

**Review with AI** displays citation details as soon as the server reads the article. The content check then compares the public condition fields with numbered passages from that article. A **Partially reviewed** result can include usable metadata even when the model is unavailable or a finding lacks evidence.

- **Reference metadata** shows how each value was detected. The title comes from the article heading, structured headline, social title or page title. A full review can also match a title to a secondary heading. The approved domain or source metadata identifies the publisher.
- Empty fields with supported suggestions start checked. Matching fields show as verified. A different value appears beside the current one and starts unchecked. **Select missing** selects only empty metadata fields. **Clear all** clears every selection.
- Expand a finding or use **View Supporting Evidence** to see the original passages, section and link. The four checks cover relevance, condition name, description and category. Suggested changes have their own citations. **Technical diagnostics** and **Review history** show the source fingerprint, model, version, attempt count and field-specific issues.
- **Verified** covers direct wording and supported paraphrases. Expand a field to see its claims, original passages and next step. **Additional evidence needed** marks a gap in support. Older reviews can label partial support **Indirectly supported**. **Conflicting information** flags opposing evidence. **Not applicable** marks an empty field with nothing to compare.
- A general article can establish **Condition relevance** through an explicit relationship. For example, a list identifying eggs as an allergen supports relevance to Egg Allergy. **Condition name** needs the name, an existing alias or an abbreviation in the text for direct support. A list alone gives indirect support for the name. An unrelated mention in a recipe supplies neither.
- **Verification error** marks a processing issue such as an invalid citation. **Retry Failed Checks** preserves valid findings for the same source, condition, draft, model and review version. **Run Fresh Review** requests a new assessment. Use a more specific reference for a missing fact.
- **Apply Missing Metadata** or **Apply Selected Changes** adds only selected values to the draft. Before accepting, the server checks the source again without another model call. **Keep All Current Values** declines the proposed changes. **Apply Changes** transfers edits to the row. **Save** publishes that row. Cancelling leaves the audit history intact.
- The publisher's review date may be a year, month or day. Only explicit review dates qualify. A visible month such as October 2020 stays `2020-10` even if an internal timestamp includes the first day. A missing or conflicting date stays blank.
- The AI timestamp records a successful analysis. Administrators maintain their own review dates separately.
- Educational dietary excerpts stay attached to the reference. They have no effect on shopping rules or product selection.
- The checker reads public, direct HTTPS pages. It accepts HTML and plain text up to 2 MB. Reviews use up to 24,000 characters and 256 passages. A warning indicates omitted text. Version 8 stores only cited passages. Earlier reports and draft decisions remain available in history. Use **Run Fresh Review** to reassess an older result.

## Combined assessment in version 8

Select a status in the References column to open the combined assessment. Expand any check to see its claims and the supporting or conflicting passages from each source. The reference count still opens the individual reference editor. The status filter includes combined results, and metadata, overdue and administrator filters still use the individual references.

**Fully Verified** means the attached references together cover all required content. The heading identifies the saved record or the unsaved draft. The table labels pending edits as a draft until you save the row. Administrator review dates and suggested metadata changes remain separate.

| Display | Meaning |
| --- | --- |
| Fully supporting reference | This article establishes all required claims on its own. |
| Contributing evidence | This article supports some claims and other attached articles cover the rest. |
| Verified across references | The field is complete using evidence from the attached articles. |
| Verified elsewhere | Another attached article confirms this claim. Choose **View Source 2** or another numbered source to open its citation. |
| Partially supporting reference | This article provides evidence and the combined review still has open checks. |
| No supporting evidence | The article supplies no usable evidence for this record. |

Open **Reference coverage details** to compare the claims supported here with those confirmed elsewhere. The original article findings remain in **Review history**. Removing a source recalculates coverage and restores any unresolved warnings.

**Additional evidence needed** lists outstanding details. **Find supporting references** opens the search confirmation. Choose **Review Suggested Reference** to inspect a proposal. It counts only after **Add to Draft & Validate** succeeds. **Apply Changes** updates the table draft, and **Save** publishes the row.

- The server rebuilds the assessment from attached references on each request. Reading it does not fetch articles or call the model. The assessment covers condition relevance, name, description and category. Every required claim needs support. A partially reviewed article can contribute individual claims. Silence in another article leaves that support intact. Explicit contradictions take priority.
- Each citation belongs to a single review, article fingerprint and passage position. Duplicate destinations contribute once. The server excludes stale reviews and checks for narrower population or stage qualifiers. Some qualifiers or unfamiliar phrases can still require human review. Administrator dates, optional enhancements and missing source metadata remain separate from the content decision.
- **Revalidate with AI** previews the model, estimated first-pass cost and maximum calls. It checks attached URLs, reuses current results when the article fingerprint matches and reviews changed, older, incomplete or new references. A technical problem has a separate status. Older reports remain available in review history.
- For example, the [NIDDK overview](https://www.niddk.nih.gov/health-information/kidney-disease/chronic-kidney-disease-ckd) can support the findings in the test description while leaving duration unresolved. The [clinical evaluation page](https://www.niddk.nih.gov/health-information/professionals/clinical-tools-patient-management/kidney-disease/identify-manage-patients/evaluate-ckd) supplies a duration criterion followed by a list. The validator checks the introduction together with the relevant list items and preserves the comparison sign, number, unit and exact wording. Explicit numeric claims require matching precision. The word in the condition name alone is insufficient.

### When the model misses a duration

If a model leaves a duration unconfirmed, the server checks the article for an explicit statement about the same finding. It can also match a diagnostic introduction to its list item, table row, or immediately following paragraph. The check requires a relevant, complete article with valid citations. It excludes unrelated time periods, narrower populations, tentative language and conflicting evidence. It never infers persistence from the name of a condition.

**Duration verified independently** identifies a match found by the server. Expand the citation to see the wording and passage IDs. Technical diagnostics retain the earlier verdict and identify the claim the server confirmed. Any other gaps remain open. The combined assessment counts the new evidence only after you add the source to the draft.

## Optional reference search

Search can follow related article links on the same approved publisher site, even without a configured index. Each review retains up to 12 relevant links. During a search, the server can refresh up to two older articles to find links. It prioritizes pages that can resolve the remaining claims. A link or search snippet alone never counts as evidence.

To extend the search, configure `HEALTH_REFERENCE_DISCOVERY_INDEXES` with up to two direct HTTPS publisher index pages or `HEALTH_REFERENCE_DISCOVERY_URLS` with up to 100 article URLs. Separate URLs with commas or whitespace. Only approved NIH, MedlinePlus, CDC and FDA links qualify. An example is [NIDDK's patient identification and management index](https://www.niddk.nih.gov/health-information/professionals/clinical-tools-patient-management/kidney-disease/identify-manage-patients). For Windows startup through `start_app.bat`, use a process environment variable or a `set HEALTH_REFERENCE_DISCOVERY_INDEXES=...` line in your private `local_env.bat`. Restart the server after changing the environment. **Add Reference** remains available for manual entry.

1. When a review has unresolved claims and an open slot, choose **Find Supporting References** and confirm the cost preview. The server reads up to five candidate pages and runs the review pipeline for up to the configured article limit, stopping early when one covers all gaps. It sends no private reference notes to a search service.
2. Check the proposed title, publisher, review date if available, URL, resolved claims and original passages. Search results alone cannot verify a claim. An unavailable, conflicting or unrelated page cannot become a suggestion.
3. **Dismiss** records the decision. **Add to Draft & Validate** checks the article again and reuses the matching review without another model call. Suggestions expire after 30 minutes and are bound to the administrator, draft, sources, model, configuration and review version. The review database retains the original proposal and decision.
4. Review the metadata on the new card. **Apply Changes** transfers the draft to the table. **Save** publishes it. Neither search nor acceptance changes the saved references, review dates, or dietary rules on its own.

The search keeps up to two eligible suggestions. Newer searches of different URLs do not hide a still-valid suggestion. Only the latest result for each URL is eligible. A pending suggestion from the previous validator can use stored citations to recover a missed duration without a new model call. On approval the server fetches the full article again, verifies the fingerprint and passages, and checks for opposing evidence. Revalidation of an attached, unchanged article can also use this local check. The original review stays in history.

When there are no suggestions, the message distinguishes a search with no matching evidence from a relevant but inconclusive article, conflicting evidence, or a check that could not finish. Search covers only eligible related links and configured sources.

### Verification settings

Open **Settings → AI Model Management → Health condition verification**. Changes apply to future reviews. The primary model remains in the **Health Condition Reference Review** row. The following controls have a separate save button.

- Choose one or two attempts per article. Two is the default. A malformed response gets priority for a repair. If the response is valid but the cited passages miss strong evidence elsewhere in the article, the remaining attempt can independently assess the disputed fields. The second reader receives the original passages without the first verdict. The server validates the new citations and retains the earlier findings if the attempt fails.
- To use a different model on a second attempt, select a higher-ranked model with structured output support from the account catalog, enable the checkbox and save. If unavailable, refresh the catalog. Escalation defaults to off. **Request Second Opinion** is available for eligible remaining disagreements and asks for confirmation for one additional call. A missing fact by itself does not trigger a second opinion.
- Automatic search defaults to off. Enabling it lets a review started in the editor search for missing evidence after budget confirmation. Choose one or two additional articles per search. The default is two. For one reference with both limits set to two, the combined maximum is six calls. A search requires a gap and an available reference slot. It cannot accept suggestions, edit the saved library or start further searches. Scheduled reviews and batches do not start automatic searches.
- Prices are estimates. The preview includes the model for a second attempt when enabled. Each scheduled attempt reserves against the actual model used. The existing monthly limits apply to scheduled calls.

## How each article is checked

Version 8, validator revision 5, uses claim format 3. The server supplies each claim ID and label. The model returns one evidence type and a list of passage IDs for each claim. The server builds the field's citation list from those claims, checks the evidence and writes the explanation. Technical diagnostics show the model's assessment, the server's decision and the estimated cost per attempt when pricing is available.

Earlier responses sometimes omitted a claim's citations from a separate field list. The server can rebuild that list when it validates an older response. Every supplied ID must still belong to the same article and version. Diagnostics show the original and reconciled lists. Rebuilding a list alone cannot verify a claim. **Additional evidence needed** means the source leaves a gap. **Verification error** means a check could not finish.

Saved reviews stay in history. **Retry Failed Checks** can preserve successful checks from revision 4 or 5 when the draft, model, URL, article fingerprint and saved passages still match. **Revalidate with AI** runs the current checks on earlier partial results. Both actions can incur model charges.

The [Crohn’s overview](https://www.niddk.nih.gov/health-information/digestive-diseases/crohns-disease) and [Definition & Facts](https://www.niddk.nih.gov/health-information/digestive-diseases/crohns-disease/definition-facts) illustrate why a second page can matter. A general description of inflammation and an anatomy list cannot establish a specific classification and distribution. A passage about the same condition saying it may affect any part can support “can affect different parts” of the same structure. The reverse inference is too strong. Qualifiers, negation, and changes of subject still matter.

The server splits a description into up to eight claims, each with an ID that stays the same across attempts for the same field and draft. If the split exceeds that limit, the entire field is checked together. Each response must account for every ID exactly once. Supported, partially supported and contradicted claims require citations. Claims with insufficient evidence use an empty list. The server checks the source URL, fingerprint, passage position, subject, relationship and qualifications before it generates the displayed explanation.

The review opens unresolved findings first. Expand a verified description to see the claims and their citations. The server allows up to three citations per claim and eight distinct passages per field. A passage shared by several claims counts once toward the field limit. The Celiac Disease regression covers a definition and an effect in one sentence, with the trigger in the next sentence. All three claims can use the same passage. When the article changes subjects, the reviewer must establish the link again.

**Revalidate with AI** runs the updated checks on earlier incomplete, partial or conflicting v8 reviews even if the article has stayed the same. Prior reviews remain in history. For a pending v8 suggestion rejected solely for excess relevance or category citations, the server can recheck those fields against an independently verified heading and description. It requires the original supported verdicts, verifies the retained passages, records the local checks in diagnostics and keeps the usual expiry and approval checks.

- A reference can establish a category by describing an affected organ or system or by directly explaining how the condition affects it. Category terms help locate candidate passages. A keyword, risk factor list, related reading or mention of a complication alone is insufficient.
- A sentence about inability to perform a normal function can support impairment. An explicit denial is evaluated separately. Qualifiers such as duration or severity need their own evidence.
- A condition name by itself cannot establish how long an impairment lasts. In the kidney disease regression example, the supplied definition supports damage and reduced function. A second passage specifying duration completes the description.
- These conservative checks can miss unfamiliar paraphrases or ambiguous sentence structure. Inspect the original before accepting changes.

## Batch and monitoring controls

**Review References with AI** previews the scope and cost before starting a manual batch. Only saved active conditions are eligible. Choose **Metadata only** for source extraction without AI charges, **Content validation only** for the educational checks, or **Complete review** for both. The scope can target missing titles, publishers, source dates, any missing metadata or failed content checks. Metadata filters use saved values. Single-stage checks retain pending suggestions from the other stage only for an unchanged draft and article. A single background batch processes one reference at a time. Closing the dialog leaves the job running. Cancel stops after the current request. Reopen the dialog to view progress or preview a retry of failed items. An interrupted server process leaves completed results intact. A batch with no progress for 15 minutes is marked interrupted. Use the filters to start a new batch for remaining work.

In **Automatic monitoring**, choose intervals and spending limits, enable scheduled reviews and save. The defaults are 7 days between link checks, 30 days between content comparisons, 90 days between full assessments and 40 scheduled AI calls per UTC month. The server checks for due work at startup and hourly while running through `app.py` or `start_app.bat`. In a separate WSGI deployment, arrange an hourly invocation of `health_reference_monitor.tick()` in the configured application environment. The scheduling administrator must retain admin access.

Monitoring starts disabled. The first scheduled run includes unreviewed sources. Unchanged content comparisons skip AI. The monthly call count and optional USD limit apply only to scheduled calls. Dollar limits reserve a conservative estimate based on input bytes, output limit and configured rates before each attempt. Reservations remain for the month, including failed calls. Missing rates pause dollar-limited AI calls. Batch previews use a typical 6,500 input tokens and 1,100 output tokens per reference when pricing is available. This estimates one pass. A repair attempt may add cost and consumes a separate scheduled call and budget reservation. Actual provider charges can vary.

## Configuration and storage

- Set the existing `OPENAI_API_KEY` on the server. In **AI Model Management**, choose a model that supports structured output under **Health Condition Reference Review**. The default for `OPENAI_HEALTH_REFERENCE_MODEL` is `gpt-5.4-mini`. An administrator override takes precedence.
- The usage service reads per-model USD input and output prices from `SHOPPING_APP_OPENAI_MODEL_RATES_JSON` or the existing `SHOPPING_APP_OPENAI_INPUT_COST_PER_1M_TOKENS` and `SHOPPING_APP_OPENAI_OUTPUT_COST_PER_1M_TOKENS` settings.
- Schema version 1 initializes automatically in `health_reference_reviews.sqlite3`, beside `health_condition_library.json`. Back up both files together while the server is stopped. The database contains administrator review history, evidence excerpts, decisions, hashes, batch progress, monitoring settings and budget reservations. It excludes full webpages. The editor displays the 30 most recent events for each reference.
- Existing condition IDs, reference URL lists and manual dates remain valid. The optional `source_date` and `dietary` fields live in administrator-only reference metadata. No manual conversion is needed.
