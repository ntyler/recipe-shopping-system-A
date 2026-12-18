# Health Conditions Master Library reference reviews

Administrators can open **Settings → Master Data Management → Health Conditions** and click a reference count. Choose **Review with AI** for one source or **Review All with AI** for the open condition. Only public library fields belong here. The provider receives the article text and the condition's name, type, description, category, aliases and abbreviations.

Expand each check to read its evidence. **View Changes** lets you edit and select individual suggestions. **Select metadata** selects the available title, publisher and source date. Applying a selection records a draft decision and rejects unchecked items. **Dismiss** records a rejection. **Apply Changes** transfers edits to the row. **Save** publishes that row. Cancelling edits leaves the audit history intact. If the draft changed, run another check before applying old suggestions.

- The publisher's review date may be a year, month or day. A missing date stays blank.
- The AI timestamp records a successful analysis. Administrators maintain their own review dates separately.
- Educational dietary excerpts stay attached to the reference. They have no effect on shopping rules or product selection.
- The checker reads public, direct HTTPS pages. It accepts HTML and plain text up to 2 MB and flags articles whose analysis was limited to the first 24,000 characters. A matching quote shows where the text appeared. Check the original page to judge its meaning.

## Batch and monitoring controls

**Review References with AI** previews the scope and cost before starting a manual batch. Only saved active conditions are eligible. A single background batch processes one reference at a time. Closing the dialog leaves the job running. Cancel stops after the current request. Reopen the dialog to view progress or preview a retry of failed items. An interrupted server process leaves completed results intact. A batch with no progress for 15 minutes is marked interrupted. Use the filters to start a new batch for remaining work.

In **Automatic monitoring**, choose intervals and spending limits, enable scheduled reviews and save. The defaults are 7 days between link checks, 30 days between content comparisons, 90 days between full assessments and 40 scheduled AI calls per UTC month. The server checks for due work at startup and hourly while running through `app.py` or `start_app.bat`. In a separate WSGI deployment, arrange an hourly invocation of `health_reference_monitor.tick()` in the configured application environment. The scheduling administrator must retain admin access.

Monitoring starts disabled. The first scheduled run includes unreviewed sources. Unchanged content comparisons skip AI. The monthly call count and optional USD limit apply only to scheduled calls. Dollar limits reserve a conservative estimate based on input bytes, output limit and configured rates before each attempt. Reservations remain for the month, including failed calls. Missing rates pause dollar-limited AI calls. Batch previews use a typical 6,500 input tokens and 1,100 output tokens per reference when pricing is available. Actual provider charges can vary.

## Configuration and storage

- Set the existing `OPENAI_API_KEY` on the server. In **AI Model Management**, choose a model that supports structured output under **Health Condition Reference Review**. The default for `OPENAI_HEALTH_REFERENCE_MODEL` is `gpt-5.4-mini`. An administrator override takes precedence.
- The usage service reads per-model USD input and output prices from `SHOPPING_APP_OPENAI_MODEL_RATES_JSON` or the existing `SHOPPING_APP_OPENAI_INPUT_COST_PER_1M_TOKENS` and `SHOPPING_APP_OPENAI_OUTPUT_COST_PER_1M_TOKENS` settings.
- Schema version 1 initializes automatically in `health_reference_reviews.sqlite3`, beside `health_condition_library.json`. Back up both files together while the server is stopped. The database contains administrator review history, evidence excerpts, decisions, hashes, batch progress, monitoring settings and budget reservations. It excludes full webpages. The editor displays the 30 most recent events for each reference.
- Existing condition IDs, reference URL lists and manual dates remain valid. The optional `source_date` and `dietary` fields live in administrator-only reference metadata. No manual conversion is needed.
