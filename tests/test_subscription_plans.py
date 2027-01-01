"""Plan previews use isolated account fixtures. No checkout or external requests."""
import json
from dataclasses import replace
from pathlib import Path

import pytest

from PushShoppingList.services import subscription_service as subscriptions
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services.openai_usage_service import openai_activity_counts
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_store_permissions import sign_in


@pytest.mark.parametrize("membership", [
    None, "pro", {}, {"plan_id": "pro"}, {"status": "expired", "plan_id": "plus"},
    {"status": "active", "plan_id": "unknown"}, {"status": "active", "plan_id": []},
])
def test_unconfirmed_account_does_not_imply_a_subscription(membership):
    user = {"membership": membership, "role": "admin", "is_admin": True, "plan_label": "Pro"}
    assert subscriptions.membership_for_user(user) is None


def test_catalog_is_the_only_source_of_allowances_and_prices(monkeypatch):
    catalog = subscriptions.plan_catalog()
    free, plus, pro = catalog["cards"]
    assert not catalog["show_frequency"]
    assert [c["monthly"] for c in catalog["cards"]] == ["$0", "Pricing coming soon", "Pricing coming soon"]
    assert set(free["included"]) < set(plus["included"]) < set(pro["included"])
    assert "rules" in free["included"] and "profiles" in free["included"]
    assert "planning" in plus["included"] and "planning" not in free["included"]
    assert "bulk" in pro["included"] and "bulk" not in plus["included"]
    assert all(catalog["features"][key].planned for key in ("scans", "planning", "automation"))
    priced = tuple(replace(plan, monthly_cents=199, annual_cents=2000, imports=80)
                   if plan.id != "free" else plan for plan in subscriptions.PLANS)
    monkeypatch.setattr(subscriptions, "PLANS", priced)
    preview = subscriptions.plan_catalog()
    assert preview["show_frequency"]
    assert preview["cards"][1]["monthly"] == "$1.99" and preview["cards"][1]["annual"] == "$20"
    membership = subscriptions.membership_for_user({"membership": {"plan_id": "plus", "status": "active"}})
    assert membership["imports"] == 80


def test_batch_activity_counts_each_recorded_recipe_once():
    records = [{"feature": "recipe-import", "recordType": "app-activity",
                "metadata": {"source": "menu-batch-generation", "recipeUrl": url}}
               for url in ("recipe://one", "recipe://two", "recipe://three")]
    records.append({"feature": "recipe-text-extraction", "recordType": "openai-api", "totalTokens": 2000})
    assert openai_activity_counts(records)["recipe_imports"] == 3


@pytest.mark.parametrize("key,action", [("free", "View Plans"), ("plus", "Compare Plans"), ("pro", "Manage Plan")])
def test_membership_is_account_specific_and_read_only(rules_app, key, action):
    user = accounts.find_user_by_id("user-a")
    user["membership"] = {"plan_id": key, "status": "active", "private_reference": "never-render-this"}
    accounts.save_current_user_record(user)
    client = rules_app.test_client()
    sign_in(client, "user-a")
    page = client.get("/").get_data(as_text=True)
    assert f"<small>{key.title()} Plan</small>" in page
    assert f'class="app-sidebar-promo-action-label">{action}</span>' in page
    assert page.count("plan-tag plan-current") == 1 and "never-render-this" not in page
    assert "Estimated remaining this month" in page
    assert 'id="adminSupportSection"' not in page
    sign_in(client, "user-b")
    page = client.get("/").get_data(as_text=True)
    assert "Explore AI Pantry Plans" in page
    assert "plan-tag plan-current" not in page and "No confirmed membership" in page
    assert not accounts.find_user_by_id("user-b").get("membership")
    assert accounts.find_user_by_id("user-a")["membership"] == user["membership"]


def test_subscription_plans_navigation_and_recommendations(rules_app):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "subscription_plans.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})",
                         {"name": cookie.key, "value": cookie.value})
    assert result["errors"] == []
    assert not accounts.find_user_by_id("user-a").get("membership")


def test_priced_preview_keeps_pro_separate_from_api_billing(rules_app, monkeypatch):
    priced = tuple(replace(plan, monthly_cents=199, annual_cents=2000)
                   if plan.id != "free" else plan for plan in subscriptions.PLANS)
    monkeypatch.setattr(subscriptions, "PLANS", priced)
    monkeypatch.setenv("SHOPPING_APP_OPENAI_PLAN_LABEL", "Example API workspace")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_MONTHLY_BUDGET_USD", "10")
    user = accounts.find_user_by_id("user-a")
    user["membership"] = {"status": "active", "plan_id": "pro"}
    accounts.save_current_user_record(user)
    client = rules_app.test_client()
    sign_in(client, "user-a")
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    result = run_browser(rules_app, """
    const {chromium} = require(process.argv[1]);
    const assert = require("node:assert/strict");
    const cookie = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
    const base = process.argv[2];
    (async () => {
        const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
        try {
            const page = await browser.newPage();
            page.setDefaultTimeout(10000);
            page.setDefaultNavigationTimeout(30000);
            await page.context().addCookies([{...cookie,url:base}]);
            await page.route("**/*", route => {
                const url = new URL(route.request().url());
                if (url.origin !== base || url.pathname === "/static/js/firebase-auth.js")
                    return route.fulfill({contentType:"text/javascript",body:""});
                return route.continue();
            });
            await page.goto(base + "/#subscriptionPlans");
            const pro = page.locator('[data-plan="pro"]');
            await pro.getByText("Current plan").waitFor();
            assert.equal(await pro.locator(".plan-price").innerText(), "$1.99 / month");
            await page.getByRole("radio",{name:"Annual",exact:true}).check();
            assert.equal(await pro.locator(".plan-price").innerText(), "$20 / year");
            await pro.getByRole("link",{name:"View my usage"}).click();
            const usage = page.locator("#settingsUsageBillingPanel");
            await usage.getByText("Example API workspace",{exact:true}).first().waitFor();
            await page.evaluate(() => applyOpenAiUsageDashboard({
                monthly_recipe_import_count:150,monthly_pantry_scan_count:81, monthly_total_tokens:987650
            }));
            const summary = await usage.locator(".membership-summary").innerText();
            assert.ok(summary.includes("Pro Plan") && summary.includes("50 of 200") &&
                      summary.includes("80 monthly pantry scans (planned)"),summary);
            await page.evaluate(() => applyOpenAiUsageDashboard({monthly_recipe_import_count:201}));
            assert.ok((await usage.locator(".membership-summary").innerText()).includes("0 of 200"));
            await usage.locator(".settings-panel-action").click();
            const details = usage.locator("#accountUsageDashboardPanel");
            await details.waitFor();
            await page.evaluate(async () => {
                await refreshOpenAiUsageDashboard();
                applyOpenAiUsageDashboard({
                    plan_label:"Example API workspace", monthly_recipe_import_count:150, monthly_pantry_scan_count:11,
                    monthly_total_tokens:18250, monthly_request_count:175, monthly_prompt_tokens:14250,
                    monthly_completion_tokens:4000, lifetime_total_tokens:76000, last_used_at_label:"Today",
                    monthly_budget_configured:true, monthly_budget_label:"$10.00", monthly_budget_remaining_label:"$3.50",
                    monthly_estimated_cost_label:"$5.00", monthly_billable_cost_label:"$6.50", budget_percent:65,
                    has_usage:true
                });
            });
            assert.equal(await details.locator("[data-openai-usage-budget-meter]").evaluate(el=>el.style.width),"65%");
            assert.equal(await details.locator("[data-openai-usage-budget-badge]").innerText(),"Configured");
            assert.equal(await details.locator(".user-usage-budget-grid strong").count(),4);
            assert.match(await details.innerText(),/18,250 tokens/);
            for (const width of [1440,390,320]) {
                await page.setViewportSize({width, height:1000});
                assert.ok(await usage.evaluate(root=>[root,...root.querySelectorAll(
                    ".user-usage-budget-grid,.user-usage-budget-header,.membership-summary,.usage-metrics"
                )].every(el=>el.scrollWidth<=el.clientWidth+1)), "Budget overflow at " + width);
                const costRows = await details.locator(".user-usage-dashboard-grid article:not(.user-usage-dashboard-card-wide) strong")
                    .evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().top));
                assert.equal(costRows[0], costRows[1], "Costs should align at " + width);
                if (process.env.PROFILE_QA) await page.screenshot({
                    path:process.env.PROFILE_QA + "/usage-member-" + width + ".png", animations:"disabled"
                });
            }
            await details.locator("[data-usage-dashboard-close]").click();
            await usage.locator(".settings-summary-grid").waitFor();
            assert.ok((await usage.locator(".settings-summary-grid").innerText()).includes("$5.00"));
            console.log(JSON.stringify({verified:true}));
        } finally { await browser.close(); }
    })().catch(error => {console.error(error);process.exitCode = 1;});
    """, {"name": cookie.key, "value": cookie.value})
    assert result["verified"]
