# AI Pantry membership preview and administrator testing

Open **Settings → Account → Plans & Membership** or `/#subscriptionPlans`. The comparison and estimator are read-only. The actions highlight a comparison column or navigate to Usage & Billing. They never create a membership, send a payment request or change feature access.

## Administrator testing

The main administrator starts each login in **Admin Unlimited**. Open **Settings → Plans & Membership → Administrator Testing Mode**. Choose Free, Plus or Pro under **Test application as**, then choose **Apply testing plan**. Keep the administrator role and continue using the same workspace. The badge in the top bar identifies the current mode. Use **Restore Admin Unlimited** in the badge menu or on the settings page to leave testing.

* Each signed-in session has its own selection. Tabs sharing a login share the selection. A separate browser login starts in Admin Unlimited. Switching leaves the account membership, other accounts, billing and saved content unchanged. Real actions still modify the workspace and can incur provider charges.
* To delegate access, the main administrator opens **Settings → User Management**, chooses an active administrator's actions menu and selects **Grant plan testing**. Supply a reason. **Revoke plan testing** removes this access. Removing administrator access also removes the grant. The activity log records grants, revocations and plan changes. Regular users and guests cannot activate testing.
* Admin Unlimited removes application plan caps on tokens, spend, imports and automatic ingredient assessments. AI calls continue to respect provider quotas, model context and response sizes, resource protection, privacy choices and the application's existing authorization checks. Planned features remain unavailable.
* Customer test modes apply the catalog's available features and monthly import counts. For example, Free keeps saved recipe search available, Plus enables AI discovery and grocery lists from meal plans, and Pro includes bulk imports, menu imports and bulk PDF tools. Role requirements still apply. Existing customer memberships remain a preview.
* In **Normal usage**, test modes use the recorded monthly activity and the application's configured token and budget limits (`SHOPPING_APP_OPENAI_MONTHLY_TOKEN_LIMIT` and `SHOPPING_APP_OPENAI_MONTHLY_BUDGET_USD`). An unconfigured AI limit stays unset. Import counts are estimates from retained history. The checks do not reserve future batch usage.
* For a repeatable test, expand **Simulate usage & limits**. Choose 50%, 80%, 90%, 100%, 110% or custom usage. Set the token and USD limits and apply. The starting limits come from `SHOPPING_APP_TEST_TOKEN_LIMIT` and `SHOPPING_APP_TEST_BUDGET_USD`, then the configured monthly limits, then 100,000 tokens and $10 for simulation only. The catalog supplies import and scan limits. Scan counts are illustrative until a dedicated pantry scan meter exists.
* Simulations are fixed snapshots. Applying one makes no provider requests. **Reset simulated usage** returns to recorded activity on the same tier. **Usage & Billing** separates the testing allowance from actual activity. Real provider usage continues to be recorded even when the test display shows a different amount.

### Session and job behavior

The server checks active administrator access and the current grant on each request. The testing selection lives in a private SQLite file beside the user registry, keyed by login, account and grant. It expires after the configured session lifetime or clears on sign-out. Servers sharing the registry should share this storage. Keep it outside public assets.

Jobs submitted under a test plan retain a server-generated snapshot in the jobs database. Switching plans affects new work. Workers check the job owner and grant again before execution. A revoked grant cannot be reused by an older job after regranting. Work without an authorized submission, including unrelated scheduled work, receives no testing privileges. Deploy the application and workers together for the additive jobs schema change.

## Configuration

Edit `PushShoppingList/services/subscription_service.py` and restart the server after changes.

* `PLANS` lists plans in order from the least to most inclusive. Set `imports` and `scans` to proposed monthly counts. Set `recommended=True` on the featured plan. A user's best fit is calculated separately in the browser from their estimates and selected features.
* `monthly_cents` and `annual_cents` are whole USD cents for each full period. Use `None` for an unpublished price. The frequency selector appears when both prices exist for every plan. Adding prices only changes the preview.
* `FEATURE_GROUPS` controls the comparison. Each feature's `starts_at` identifies the first tier with that feature. Higher tiers inherit it. Use `planned=True` until a tool is available. The cards refer to features by ID through `highlights`.
* To add a tier later, add its plan and feature entries, then review the sidebar promotion and responsive column count. Keep stable plan IDs independent of display names.

## Membership and usage

The signed-in account can supply an optional server-owned `membership` record such as `{"plan_id":"plus","status":"active"}`. Only a recognized active plan is displayed. Missing, inactive or malformed data gets a neutral label. No default record is written. Administrator roles, guest access and the OpenAI workspace name are independent of membership.

The comparison uses a calendar month beginning at 00:00 UTC on the first day. Usage & Billing estimates remaining imports from the existing activity report and floors the remaining count at zero. It preserves the separate OpenAI API cost and activity report.

* The import routes and menu batch jobs record individual recipe activity. The existing usage report falls back to legacy extraction records when no explicit import events exist. Its retained history is bounded, so historical counts may be incomplete.
* The API activity report classifies multiple photo, scan and pantry operations together. It cannot measure distinct AI pantry photo scans. The plan preview labels this feature as planned and skips subtracting those API events from its allowance. Receipt uploads are separate.
* Automatic AI meal planning and advanced cookbook automation are planned. The current meal calendar, grocery lists from selected meals, recipe discovery and bulk PDF tools continue to operate as before.

## Before paid memberships

Verify cost per successful action. Record one durable event per completed recipe or scan, including batch members, with an identifier to prevent counting retries twice. Reconcile the new counts against real workflows before enabling limits. Test billing events and cancellation in an isolated payment environment. Keep saved content and food protections accessible on every tier and avoid automatic overage charges.

## Tests

Run `python -m pytest -q tests/test_subscription_plans.py tests/test_plan_testing.py` with the repository's Playwright runtime. The browser tests use isolated accounts and temporary prices. They cover the plan route, history, mobile drawer, keyboard input, thresholds, the billing frequency selector and usage estimates.

## Implementation map

Paths are relative to `PushShoppingList/` except for tests and this guide.

| Area | Files |
| --- | --- |
| Administrator controls | `templates/sections/plan_testing.html`, `static/js/plan-testing.js`, `static/css/plan-testing.css`, `templates/includes/app_header.html` |
| Testing policy and grants | `services/entitlement_service.py`, `routes/account_routes.py`, `services/admin_support_service.py`, `services/user_management_service.py` |
| Job policy and AI accounting | `services/job_service.py`, `services/job_tasks.py`, `services/openai_usage_service.py`, `services/openai_throttle_service.py` |
| Administrator regression coverage | `tests/test_plan_testing.py`, `tests/browser/plan_testing.cjs` |
| Plan catalog | `services/subscription_service.py` |
| Account lookup and page context | `services/user_account_service.py`, `routes/main_routes.py` |
| New comparison page | `templates/sections/subscription_plans.html`, `static/css/subscription-plans.css`, `static/js/subscription-plans.js` |
| Page assets, routing and usage refresh | `templates/index.html`, `static/js/app.js` |
| Navigation and account labels | `templates/includes/app_plan_promo.html`, `templates/includes/settings_navigation.html`, `templates/includes/app_shell_macros.html` |
| Membership and API reporting | `templates/sections/settings_workspace.html`, `templates/sections/user_account.html` |
| New regression coverage | `tests/test_subscription_plans.py`, `tests/browser/subscription_plans.cjs` |
| Updated shell expectations | `tests/test_app_shell_design_system.py` |
| Configuration guide | `docs/subscription-plans.md` |
