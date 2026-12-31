"""Private, login-scoped plan testing. A missing policy means existing customer behavior."""
import json
import math
import sqlite3
import time
from contextlib import closing, contextmanager

from flask import current_app, g, has_request_context, session

from . import subscription_service as catalog
from . import user_account_service as accounts
from .job_runtime_context import current_job_id

UNLIMITED = "admin_unlimited"
LABEL = "Admin Unlimited"
SWITCH = "plan_test_changed"
GRANT = "plan_test_granted"
REVOKE = "plan_test_revoked"
METERS = ("tokens", "budget", "imports", "scans")
PRESETS = ("normal", "50", "80", "90", "100", "110", "custom")


class PlanError(Exception):
    def __init__(self, message, status=403):
        super().__init__(message)
        self.status = status


def capability(user):
    """Only call with the account registry record, never a public DTO or request payload."""
    from .admin_support_service import active_admin
    if not active_admin(user):
        return None
    if accounts.can_manage_admin_access(user):
        return "owner"
    return user.get("plan_testing_grant") or None


def plans():
    return {UNLIMITED: LABEL, **{p.id: p.name for p in catalog.PLANS}}


def validate_settings(data):
    if not isinstance(data, dict) or not isinstance(data.get("plan"), str) or data["plan"] not in plans():
        raise PlanError("Choose an available plan.", 400)
    plan = data["plan"]
    mode = data.get("mode", "normal")
    if mode not in PRESETS or (plan == UNLIMITED and mode != "normal"):
        raise PlanError("Choose a customer plan to simulate usage.", 400)
    settings = dict(plan=plan, mode=mode)
    if mode == "normal":
        return settings
    for field, allowed in (("limits", ("tokens", "budget")), ("used", METERS if mode == "custom" else ())):
        values = data.get(field, {})
        if not isinstance(values, dict) or any(key not in allowed for key in values):
            raise PlanError("Invalid simulation settings.", 400)
        settings[field] = {}
        for key in allowed:
            value = values.get(key)
            if value is None and field == "limits":
                continue
            if (type(value) not in (int, float) or not 0 <= value <= 10**12
                    or (field == "limits" and value == 0)
                    or (key != "budget" and value != int(value))
                    or (key == "budget" and value != round(value, 2))):
                raise PlanError("Check the simulated amounts and limits.", 400)
            settings[field][key] = value
    return settings


@contextmanager
def _sessions():
    # No plan or usage values in cookies. The opaque login ID is revoked on logout.
    path = accounts.USERS_FILE.with_suffix(".plan-tests.sqlite3")
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS testing (
            login TEXT PRIMARY KEY, owner TEXT, grant_id TEXT, settings TEXT, expires REAL)""")
        yield db


def _login():
    return session.get("_login_id") if has_request_context() and not session.get("is_guest") else None


def end_session():
    if _login() and accounts.USERS_FILE.with_suffix(".plan-tests.sqlite3").exists():
        with _sessions() as db:
            db.execute("DELETE FROM testing WHERE login=?", (_login(),))


def _for_login(user):
    grant = capability(user)
    if not grant:
        return None
    uid = user["user_id"]
    settings = dict(plan=UNLIMITED, mode="normal")
    if _login() and accounts.USERS_FILE.with_suffix(".plan-tests.sqlite3").exists():
        with _sessions() as db:
            row = db.execute("SELECT settings FROM testing WHERE login=? AND owner=? AND grant_id=? AND expires>?",
                             (_login(), uid, grant, time.time())).fetchone()
        if row:
            settings = validate_settings(json.loads(row[0]))
    return dict(settings, owner=uid, grant=grant)


def _audit_label(settings):
    name = plans()[settings["plan"]]
    mode = settings["mode"]
    if mode == "normal":
        return name
    return f"{name} (custom simulation)" if mode == "custom" else f"{name} ({mode}% simulated)"


def change_plan(data):
    from .admin_support_service import record_support_access
    user = accounts.current_user()
    grant = capability(user)
    if not grant or not _login():
        raise PlanError("Plan testing access is required.")
    settings = validate_settings(data)
    expires = time.time() + current_app.permanent_session_lifetime.total_seconds()
    previous = current_policy(user["user_id"])
    with _sessions() as db:
        db.execute("DELETE FROM testing WHERE expires<=? OR login=?", (time.time(), _login()))
        if settings["plan"] != UNLIMITED:
            db.execute("INSERT INTO testing VALUES (?,?,?,?,?)",
                       (_login(), user["user_id"], grant, json.dumps(settings), expires))
        record_support_access(user, user, "", action=SWITCH, change=(_audit_label(previous), _audit_label(settings)))
    g.plan_policy = dict(settings, owner=user["user_id"], grant=grant)


def job_policy(job_id):
    from .job_service import jobs_connection
    with jobs_connection() as db:
        row = db.execute("SELECT user_id, plan_snapshot FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row or not row["plan_snapshot"]:
        return None
    policy = json.loads(row["plan_snapshot"])
    if (row["user_id"] != policy["owner"] or not policy["grant"]
            or capability(accounts.find_user_by_id(row["user_id"])) != policy["grant"]):
        raise PlanError("Plan testing access changed. Start a new request.")
    validate_settings(policy)
    return policy


def current_policy(user_id=None):
    if current_job_id():
        policy = job_policy(current_job_id())
    elif _login() and session.get("user_id"):
        if not hasattr(g, "plan_policy"):
            g.plan_policy = _for_login(g.plan_account if hasattr(g, "plan_account") else accounts.current_user())
        policy = g.plan_policy
    else:
        return None
    if policy and (user_id is None or policy["owner"] == user_id):
        return policy
    return None


def has_unlimited_access():
    policy = current_policy()
    return bool(policy and policy["plan"] == UNLIMITED)


def features(plan):
    catalog_data = catalog.plan_catalog()
    included = (catalog_data["features"] if plan == UNLIMITED else
                next(c["included"] for c in catalog_data["cards"] if c["plan"].id == plan))
    return [key for key in included if not catalog_data["features"][key].planned]


def simulated_limits():
    from .openai_usage_service import env_int, env_float
    return dict(tokens=max(1, env_int("SHOPPING_APP_TEST_TOKEN_LIMIT") or
                           env_int("SHOPPING_APP_OPENAI_MONTHLY_TOKEN_LIMIT") or 100000),
                budget=max(0.01, env_float("SHOPPING_APP_TEST_BUDGET_USD") or
                           env_float("SHOPPING_APP_OPENAI_MONTHLY_BUDGET_USD") or 10))


def allowances(policy, dashboard):
    """Normal mode uses the existing monthly ledger. Simulations are fixed test snapshots."""
    limits = dict.fromkeys(METERS)
    used = dict(tokens=dashboard["monthly_total_tokens"], budget=dashboard["monthly_billable_cost"]
                if dashboard["monthly_billable_cost"] is not None else dashboard["monthly_estimated_cost"] or 0,
                imports=dashboard["monthly_recipe_import_count"], scans=0)
    if policy["plan"] != UNLIMITED:
        plan = next(p for p in catalog.PLANS if p.id == policy["plan"])
        limits.update(imports=plan.imports, scans=plan.scans,
                      tokens=dashboard["monthly_token_limit"], budget=dashboard["monthly_budget_usd"])
        if policy["mode"] != "normal":
            limits.update(simulated_limits())
            limits.update(policy["limits"])
            if policy["mode"] == "custom":
                used = policy["used"]
            else:
                percentage = int(policy["mode"])
                used = {k: (round(v * percentage / 100, 2) if k == "budget" else
                            math.ceil(v * percentage / 100) if percentage > 100 else v * percentage // 100)
                        for k, v in limits.items()}
    return {k: dict(limit=v, used=used[k], remaining=None if v is None else max(0, v - used[k]))
            for k, v in limits.items()}


def apply_policy(dashboard, uid):
    """Keep all real measurements intact. Replace only the limits used by consumers."""
    from .openai_usage_service import number_label, money_label, percent_used
    policy = current_policy(uid)
    if not policy:
        return dashboard
    meters = allowances(policy, dashboard)
    unlimited = policy["plan"] == UNLIMITED
    for key, limit_key, remaining_key, pct, fmt in (
        ("tokens", "monthly_token_limit", "monthly_tokens_remaining", "limit_percent", number_label),
        ("budget", "monthly_budget_usd", "monthly_budget_remaining", "budget_percent", money_label),
    ):
        meter = meters[key]
        limit = meter["limit"]
        label = "∞ Unlimited" if unlimited else "Not set"
        dashboard[limit_key] = limit
        dashboard["monthly_budget_label" if key == "budget" else limit_key + "_label"] = fmt(limit) if limit is not None else label
        dashboard[remaining_key] = meter["remaining"]
        dashboard[remaining_key + "_label"] = fmt(meter["remaining"]) if limit is not None else label
        dashboard[pct] = percent_used(meter["used"], limit) if limit is not None else None
    dashboard.update(monthly_budget_configured=meters["budget"]["limit"] is not None,
                     plan_testing=dict(plan=policy["plan"], label=plans()[policy["plan"]],
                                       mode=policy["mode"], meters=meters, features=features(policy["plan"])))
    return dashboard


def ai_exhausted(dashboard):
    return any(isinstance(dashboard.get(k), (int, float)) and dashboard[k] <= 0
               for k in ("monthly_tokens_remaining", "monthly_budget_remaining"))


def enforce(policy, feature=None, *, ai=False, imports=0, scans=0):
    """Only test sessions enforce proposed tiers. Existing customer checks stay in place."""
    if not policy or policy["plan"] == UNLIMITED:
        return
    if feature and feature not in features(policy["plan"]):
        title = catalog.plan_catalog()["features"][feature].label
        raise PlanError(f"{title} is unavailable while testing {plans()[policy['plan']]}. Switch plans to continue.")
    if not (ai or imports or scans):
        return
    from .openai_usage_service import openai_usage_dashboard_for_user
    dashboard = openai_usage_dashboard_for_user({"user_id": policy["owner"]})
    meters = dashboard["plan_testing"]["meters"]
    for key, count in (("imports", imports), ("scans", scans)):
        if count > meters[key]["remaining"]:
            raise PlanError(f"Not enough {key} remaining. Check your testing plan.", 429)
    if ai and ai_exhausted(dashboard):
        raise PlanError("AI allowance reached. Check your testing plan.", 429)


def check_job(policy, kind, payload, count):
    if not policy or policy["plan"] == UNLIMITED:
        return
    if kind in ("recipe-import", "doc-photo-import", "menu-import", "menu-generate-recipes"):
        mode = str(payload.get("import_mode") or payload.get("extraction_mode") or "").lower()
        menu = kind.startswith("menu-") or (kind == "doc-photo-import" and mode in ("menu", "menu_extract", "menu-extract"))
        urls = payload.get("urls")
        count = max(1, int(count or 0), len(urls) if isinstance(urls, list) else 0)
        enforce(policy, "menus" if menu else "bulk" if count > 1 else "imports", ai=True, imports=count)
    elif kind == "dish-images":
        enforce(policy, "tools", ai=True, imports=max(1, int(count or 0)))
    elif kind == "menu-deferred-heavy-tasks":
        enforce(policy, "menus", ai=True)
    elif kind in ("recipe-discovery", "estimate-per-serving", "recipe-category-decision",
                  "cookbook-infer-missing-details"):
        enforce(policy, "suggestions" if kind == "recipe-discovery" else "tools", ai=True)
    elif kind in ("ingredient-assessment", "food-question", "product-matching"):
        enforce(policy, ai=True)


def check_endpoint(endpoint):
    if not endpoint:
        return
    name = endpoint.split(".")[-1]
    if name in {"meal_plan_shopping_review_route", "meal_plan_shopping_add_route"}:
        enforce(current_policy(), "grocery")
    elif name in {"manage_pdfs", "pdf_health_route", "api_upload_recipe_pdfs_to_cloudflare_route"}:
        enforce(current_policy(), "pdf")
    elif name in {"menu_import_preview_route", "menu_import_generate_route", "menu_import_recipe_estimate_route"}:
        enforce(current_policy(), "menus", ai=True)
    elif name in {"api_recipe_preview_generate_image", "generate_cookbook_cover_route"}:
        # The preview service checks AI usage only for the hosted provider.
        enforce(current_policy(), "tools")
    elif name in {"api_recipe_analyze_steps", "api_recipe_infer_missing_details_route",
                  "api_recipe_review_store_sections_route", "api_recipe_regenerate_ingredients_route",
                  "api_recipe_regenerate_notes_route", "api_recipe_regenerate_description_route",
                  "api_recipe_nutrition_estimate_route", "api_recipe_category_decision_route",
                  "api_recipe_step_image_route", "api_recipe_ingredient_image_route", "api_recipe_equipment_image_route",
                  "api_generate_recipe_cover_image_route",
                  "api_estimate_per_serving_route", "api_menu_recipe_estimate_per_serving_route",
                  "infer_cookbook_missing_details_route"}:
        enforce(current_policy(), "tools", ai=True)
    elif name == "api_generate_recipe_from_image_route":
        enforce(current_policy(), ai=True, imports=1)
    elif name in {"api_describe_recipe_image_route",
                  "generate_pantry_item_image_route", "api_suggest_food_rules_route"}:
        enforce(current_policy(), ai=True)
