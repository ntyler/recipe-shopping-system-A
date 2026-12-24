"""Private plan overrides must not mutate the account, the catalogue or the real ledger."""
import io
import json
from pathlib import Path

import pytest

from PushShoppingList.services import entitlement_service as access
from PushShoppingList.services import job_service as jobs, job_tasks
from PushShoppingList.services import openai_usage_service as usage
from PushShoppingList.services import openai_model_health
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services.job_runtime_context import job_context
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_user_management import directory, signed_in, post, URL

PATH = "/account/plan-testing"


@pytest.fixture
def owner(rules_app, directory, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "JOBS_DB_PATH", tmp_path / "test-jobs.sqlite3")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_MONTHLY_TOKEN_LIMIT", "20")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_MONTHLY_BUDGET_USD", "1")
    return signed_in(rules_app, "user-a")


def switch(client, plan, mode="normal", **kwargs):
    token = client.get(PATH).json["csrf"]
    response = client.post(PATH, headers={"X-CSRF-Token": token}, json=dict(plan=plan, mode=mode, **kwargs))
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.json["dashboard"]["plan_testing"]


def test_private_and_session_scoped(rules_app, owner):
    initial = owner.get(PATH).json
    assert initial["dashboard"]["plan_testing"]["plan"] == access.UNLIMITED
    assert initial["membership"] is None
    assert set(initial["plans"]) == {access.UNLIMITED, "free", "plus", "pro"}
    for uid in ("user-b", "granted", "configured"):
        client = signed_in(rules_app, uid)
        assert client.get(PATH).status_code == 403
        assert client.post(PATH, json={"plan":access.UNLIMITED}).status_code == 403
        page = client.get("/").get_data(as_text=True)
        assert "planTester" not in page and "plan-testing.js" not in page
    assert owner.post(PATH, json=dict(plan="free")).status_code == 403
    for payload in (dict(plan="bad"), dict(plan=[]), dict(plan="free",mode="custom",used={"imports":-5}),
                    dict(plan=access.UNLIMITED,mode="80"), dict(plan="free",mode="80",limits={"budget":False})):
        assert owner.post(PATH, json=payload, headers={"X-CSRF-Token":initial["csrf"]}).status_code == 400
    assert owner.post(PATH, json={"plan":"free"}, headers={"X-CSRF-Token":initial["csrf"],
                                                           "Origin":"https://other.invalid"}).status_code == 403
    other_login = signed_in(rules_app, "user-a")
    for plan, count in (("free",5), ("plus",50), ("pro",200)):
        assert switch(owner, plan)["meters"]["imports"]["limit"] == count
        assert owner.get(PATH).json["dashboard"]["plan_testing"]["plan"] == plan
        assert owner.get(URL).json["owner"]
        assert other_login.get(PATH).json["dashboard"]["plan_testing"]["plan"] == access.UNLIMITED
    assert not accounts.find_user_by_id("user-a").get("membership")
    assert switch(owner,access.UNLIMITED)["meters"]["imports"]["limit"] is None
    switch(owner,"free")
    owner.post("/auth/logout")
    assert signed_in(rules_app, "user-a").get(PATH).json["dashboard"]["plan_testing"]["plan"] == access.UNLIMITED


def test_real_costs_and_simulations(owner, monkeypatch):
    monkeypatch.setattr(usage, "estimate_openai_billing_costs", lambda *a, **k: {"estimatedCostUsd":2, "billableCostUsd":3})
    usage.record_openai_usage({"usage":{"prompt_tokens":21,"completion_tokens":4,"total_tokens":25}},
                              "mock-test", user_id="user-a")
    real = usage.openai_usage_file_for_user("user-a")
    before = real.read_bytes()
    dashboard = owner.get(PATH).json["dashboard"]
    assert dashboard["monthly_tokens_remaining"] is None and dashboard["monthly_budget_remaining"] is None
    assert dashboard["monthly_budget_label"] == "∞ Unlimited" and not access.ai_exhausted(dashboard)
    assert dashboard["monthly_billable_cost"] == 3 and dashboard["monthly_total_tokens"] == 25
    assert switch(owner,"plus")["meters"]["budget"]["remaining"] == 0
    assert owner.post("/api/recipe/analyze_steps",json={}).status_code == 429
    for mode in ("50","80","90","100","110"):
        state = switch(owner,"pro",mode,limits={"tokens":1000,"budget":50})
        assert state["meters"]["tokens"]["used"] == int(mode)*10
        assert state["meters"]["scans"]["remaining"] == max(0,80-int(mode)*80//100)
    data = dict(tokens=5, budget=0.10, imports=200, scans=80)
    switch(owner,"pro","custom",used=data)
    assert owner.post("/api/jobs/recipe-import",json={"url":"https://example.com/r"}).status_code == 429
    switch(owner,"pro","custom",used=dict(data, imports=199))
    with owner:
        from PushShoppingList.routes.recipe_routes import commit_menu_import_result
        owner.get(PATH)
        items = [dict(ok=True, source_url=f"menu://test/{n}", ingredients=["test"]) for n in range(2)]
        with pytest.raises(access.PlanError, match="Not enough imports"):
            commit_menu_import_result({"recipes": items}, {})
    switch(owner,"pro","custom",used=dict(data,imports=0,tokens=21))
    assert owner.post("/api/jobs/recipe-import",json={"url":"https://example.com/r"}).status_code == 429
    import PushShoppingList.routes.job_routes as uploads
    monkeypatch.setattr(uploads, "save_job_upload", lambda *_: pytest.fail("Staged an upload after quota denial"))
    assert owner.post("/api/jobs/doc-photo-import", data={
        "file": (io.BytesIO(b"mock"), "test.jpg")
    }).status_code == 429
    assert owner.get(PATH).json["dashboard"]["monthly_total_tokens"] == 25
    switch(owner,access.UNLIMITED)
    assert real.read_bytes() == before
    assert "Provider" in openai_model_health.provider_error(type("Error", (), {"code":"insufficient_quota"})())[0]


def test_feature_gates_and_job_isolation(owner, rules_app, monkeypatch):
    import PushShoppingList.routes.job_routes as routes
    monkeypatch.setattr(routes,"enqueue_job",lambda *a,**k:dict(ok=True))
    switch(owner,"free")
    for path in ("/api/recipe/analyze_steps", "/api/meal-plan/shopping/review", "/pdfs/management"):
        r = owner.post(path,json={})
        assert r.status_code == 403 and r.json["code"] == "plan_restriction"
    url = "/api/jobs/recipe-import"
    assert owner.post(url,json={"urls":["https://example.com/a","https://example.com/b"]}).status_code == 403
    r = owner.post(url,json={"url":"https://example.com/a","plan_snapshot":{"plan":access.UNLIMITED}})
    assert r.status_code == 202
    job_id = r.json["job_id"]
    assert access.job_policy(job_id)["plan"] == "free"
    switch(owner,"plus")
    assert owner.post("/api/recipe/analyze_steps",json={}).status_code != 403
    assert owner.post("/pdfs/management",json={}).json.get("code") == "plan_restriction"
    switch(owner,access.UNLIMITED)
    with job_context(job_id=job_id):
        assert access.current_policy()["plan"] == "free"
        assert access.current_policy("user-b") is None
        assert not access.has_unlimited_access()
    scheduled = jobs.create_job("product-matching",user_id="user-a")
    assert access.job_policy(scheduled["id"]) is None
    with owner:
        owner.get(PATH)
        assert not usage.openai_usage_dashboard_for_user({"user_id":"user-b"}).get("plan_testing")
        assert access.job_policy(jobs.create_job("product-matching",user_id="user-b")["id"]) is None
    regular = signed_in(rules_app,"user-b")
    assert regular.post(url,json={"urls":["a","b"]}).status_code == 202


def test_unlimited_ai_checks_and_daily_assessment_cap(owner, monkeypatch):
    from PushShoppingList.services import adaptive_menu_service, recipe_discovery
    from PushShoppingList.services import ingredient_assessment_jobs as assessments
    from PushShoppingList.services import ingredient_assessments as knowledge
    from PushShoppingList.services import openai_throttle_service as throttle

    monkeypatch.setenv("OPENAI_API_KEY", "mock-key-for-checks-only")
    monkeypatch.setattr(knowledge, "AUTO_LIMIT", 0)
    monkeypatch.setattr(throttle, "limiter_is_enabled", lambda *args: False)
    queued = []
    monkeypatch.setattr(assessments, "dispatch", queued.append)
    endpoint = "/api/food_rules/assessments"
    setup = owner.post(endpoint, json=dict(action="settings", enabled=True, consent=True))
    assert setup.json["assessment"]["limit"] is None
    check = dict(action="check", names=["Salsa"])
    assert owner.post(endpoint, json=check).json["jobs"]
    assert len(queued) == 1
    switch(owner, "pro")
    assert owner.get(endpoint).json["assessment"]["limit"] == 0
    assert not owner.post(endpoint, json=dict(check, names=["Bean concentrate"])).json["jobs"]
    switch(owner, "pro", "100")
    with owner:
        owner.get(PATH)
        with pytest.raises(access.PlanError):
            with throttle.throttle_openai_call():
                pytest.fail("Depleted testing plan reached the provider")
        with pytest.raises(recipe_discovery.DiscoveryError):
            recipe_discovery.check_allowance()
        with job_context(job_id=queued[0]["id"]):
            assert access.has_unlimited_access()
            adaptive_menu_service._check_allowance("user-a")
            recipe_discovery.check_allowance()
            with throttle.throttle_openai_call():
                pass


def test_grants_revalidation_and_activity(owner, rules_app, monkeypatch):
    token = owner.get(URL).json["csrf"]
    admin = signed_in(rules_app,"granted")
    assert post(admin,admin.get(URL).json["csrf"],"grant_testing","configured").status_code == 403
    assert post(owner,token,"grant_testing","user-b").status_code == 400
    assert post(owner,token,"grant_testing","granted").status_code == 200
    with admin:
        assert admin.get(PATH).json["dashboard"]["plan_testing"]["plan"] == access.UNLIMITED
        job = jobs.create_job("estimate-per-serving",user_id="granted")
    assert access.job_policy(job["id"])["plan"] == access.UNLIMITED
    switch(admin,"pro","90")
    assert post(owner,token,"revoke_testing","granted").status_code == 200
    assert admin.get(PATH).status_code == 403 and admin.get(URL).status_code == 200
    assert post(owner,token,"grant_testing","granted").status_code == 200
    assert admin.get(PATH).json["dashboard"]["plan_testing"]["plan"] == access.UNLIMITED
    monkeypatch.setattr(job_tasks,"run_estimate_per_serving_job",lambda *a:pytest.fail("Revoked grant executed"))
    assert job_tasks.run_job_task(job["id"])["status"] == "failed"
    assert post(owner,token,"revoke","granted").status_code == 200
    assert admin.get(PATH).status_code == 403
    assert not accounts.find_user_by_id("granted").get("plan_testing_grant")
    labels = {e["action"] for e in owner.get(URL).json["events"]}
    assert {"Plan testing granted","Plan testing revoked","Testing plan changed"} <= labels


def test_plan_testing_browser(owner, rules_app):
    cookie = owner.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "plan_testing.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name":cookie.key, "value":cookie.value})
    assert result["errors"] == []
