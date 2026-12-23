# AI Pantry membership preview

Open **Settings → Account → Plans & Membership** or `/#subscriptionPlans`. The comparison and estimator are read-only. The actions highlight a comparison column or navigate to Usage & Billing. They never create a membership, send a payment request or change feature access.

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

Run `python -m pytest -q tests/test_subscription_plans.py` with the repository's Playwright runtime. The browser tests use isolated accounts and temporary prices. They cover the plan route, history, mobile drawer, keyboard input, thresholds, the billing frequency selector and usage estimates.

## Implementation map

Paths are relative to `PushShoppingList/` except for tests and this guide.

| Area | Files |
| --- | --- |
| New plan catalog | `services/subscription_service.py` |
| Account lookup and page context | `services/user_account_service.py`, `routes/main_routes.py` |
| New comparison page | `templates/sections/subscription_plans.html`, `static/css/subscription-plans.css`, `static/js/subscription-plans.js` |
| Page assets, routing and usage refresh | `templates/index.html`, `static/js/app.js` |
| Navigation and account labels | `templates/includes/app_plan_promo.html`, `templates/includes/settings_navigation.html`, `templates/includes/app_shell_macros.html` |
| Membership and API reporting | `templates/sections/settings_workspace.html`, `templates/sections/user_account.html` |
| New regression coverage | `tests/test_subscription_plans.py`, `tests/browser/subscription_plans.cjs` |
| Updated shell expectations | `tests/test_app_shell_design_system.py` |
| Configuration guide | `docs/subscription-plans.md` |
