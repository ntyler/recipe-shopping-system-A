import json
from pathlib import Path
from types import SimpleNamespace

from PushShoppingList.services import openai_usage_service
from PushShoppingList.services import storage_service


ROOT = Path(__file__).resolve().parents[1]


class FakeUsage:
    prompt_tokens = 100
    completion_tokens = 50
    total_tokens = 150


class FakeResponse:
    usage = FakeUsage()
    model = "gpt-test"


class FakeNoTokenResponse:
    usage = {}
    model = "image-test"


def test_openai_usage_records_response_tokens_and_dashboard_totals(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "user-123")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_MONTHLY_TOKEN_LIMIT", "300")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_MONTHLY_BUDGET_USD", "10")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_INPUT_COST_PER_1M_TOKENS", "5")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_OUTPUT_COST_PER_1M_TOKENS", "15")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_PLAN_LABEL", "Kitchen Test Plan")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_BILLING_TYPE_LABEL", "API Usage Billing")

    record = openai_usage_service.record_openai_usage(
        FakeResponse(),
        "recipe-text-extraction",
        metadata={"source": "pytest"},
    )

    assert record["userId"] == "user-123"
    assert record["feature"] == "recipe-text-extraction"
    assert record["model"] == "gpt-test"
    assert record["promptTokens"] == 100
    assert record["completionTokens"] == 50
    assert record["totalTokens"] == 150
    assert record["estimatedCostUsd"] == 0.00125
    assert record["rawCostUsd"] == 0.00125
    assert record["billableCostUsd"] == 0.00125
    assert record["billingCurrency"] == "USD"
    assert record["pricingSource"] == "default"
    assert record["inputCostPer1MTokens"] == 5.0
    assert record["outputCostPer1MTokens"] == 15.0
    assert record["fixedFeatureCostUsd"] is None
    assert record["markupPercent"] == 0
    assert record["metadata"] == {"source": "pytest"}

    dashboard = openai_usage_service.openai_usage_dashboard_for_user({"user_id": "user-123"})

    assert dashboard["has_usage"] is True
    assert dashboard["plan_label"] == "Kitchen Test Plan"
    assert dashboard["billing_type_label"] == "API Usage Billing"
    assert dashboard["subscription_label"] == "API Usage Billing"
    assert dashboard["monthly_token_limit_label"] == "300"
    assert dashboard["monthly_total_tokens"] == 150
    assert dashboard["monthly_prompt_tokens"] == 100
    assert dashboard["monthly_completion_tokens"] == 50
    assert dashboard["monthly_request_count"] == 1
    assert dashboard["monthly_tokens_remaining_label"] == "150"
    assert dashboard["limit_percent"] == 50.0
    assert dashboard["monthly_estimated_cost_label"] == "$0.0013"
    assert dashboard["monthly_billable_cost_label"] == "$0.0013"
    assert dashboard["monthly_budget_label"] == "$10.0000"
    assert dashboard["monthly_budget_remaining_label"] == "$9.9987"
    assert dashboard["monthly_recipe_import_count"] == 1
    assert dashboard["monthly_pantry_scan_count"] == 0
    assert dashboard["monthly_product_search_count"] == 0
    assert dashboard["monthly_generated_image_count"] == 0
    assert dashboard["lifetime_total_tokens"] == 150
    assert dashboard["last_used_at_label"] != "Not recorded yet"
    assert "tracks only OpenAI API usage" in dashboard["tracking_note"]
    assert "ChatGPT website/app subscription usage is separate" in dashboard["tracking_note"]


def test_openai_usage_dashboard_defaults_when_no_tokens_are_recorded(tmp_path, monkeypatch):
    usage_file = tmp_path / "openai_usage.json"
    monkeypatch.setattr(openai_usage_service, "OPENAI_USAGE_FILE", usage_file)
    monkeypatch.delenv("SHOPPING_APP_OPENAI_MONTHLY_TOKEN_LIMIT", raising=False)
    monkeypatch.delenv("SHOPPING_APP_OPENAI_MONTHLY_BUDGET_USD", raising=False)

    dashboard = openai_usage_service.openai_usage_dashboard_for_user()

    assert dashboard["has_usage"] is False
    assert dashboard["monthly_token_limit_label"] == "Not set"
    assert dashboard["monthly_tokens_remaining_label"] == "No limit set"
    assert dashboard["monthly_budget_label"] == "Not set"
    assert dashboard["monthly_budget_remaining_label"] == "No budget set"
    assert dashboard["monthly_estimated_cost_label"] == "Not available yet"
    assert dashboard["monthly_billable_cost_label"] == "Not available yet"
    assert dashboard["monthly_total_tokens"] == 0
    assert dashboard["monthly_request_count"] == 0
    assert dashboard["monthly_recipe_import_count"] == 0
    assert dashboard["monthly_pantry_scan_count"] == 0
    assert dashboard["monthly_product_search_count"] == 0
    assert dashboard["monthly_generated_image_count"] == 0
    assert dashboard["last_used_at_label"] == "Not recorded yet"
    assert "No OpenAI API usage has been recorded for this app yet." in dashboard["empty_state_message"]


def test_openai_usage_does_not_write_anonymous_usage_file(tmp_path, monkeypatch):
    usage_file = tmp_path / "openai_usage.json"
    monkeypatch.setattr(openai_usage_service, "OPENAI_USAGE_FILE", usage_file)
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "")

    record = openai_usage_service.record_openai_usage(FakeResponse(), "anonymous-test")

    assert record is None
    assert not usage_file.exists()


def test_openai_usage_can_record_for_explicit_user_from_worker_thread(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "")

    record = openai_usage_service.record_openai_usage(
        FakeResponse(),
        "threaded-product-test",
        user_id="thread-user",
    )

    usage_file = tmp_path / "users" / "thread-user" / "openai_usage.json"
    dashboard = openai_usage_service.openai_usage_dashboard_for_user({"user_id": "thread-user"})

    assert record["userId"] == "thread-user"
    assert usage_file.exists()
    assert dashboard["monthly_total_tokens"] == 150
    assert dashboard["monthly_request_count"] == 1


def test_recipe_import_activity_counts_without_inflating_api_usage(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "user-123")

    record = openai_usage_service.record_app_activity(
        "recipe-import",
        metadata={
            "source": "api-url",
            "recipeUrl": "https://example.com/recipe",
            "ingredientCount": 8,
        },
    )
    dashboard = openai_usage_service.openai_usage_dashboard_for_user({"user_id": "user-123"})

    assert record["recordType"] == "app-activity"
    assert record["feature"] == "recipe-import"
    assert record["totalTokens"] == 0
    assert record["metadata"]["ingredientCount"] == 8
    assert dashboard["monthly_recipe_import_count"] == 1
    assert dashboard["monthly_request_count"] == 0
    assert dashboard["monthly_total_tokens"] == 0
    assert dashboard["monthly_estimated_cost_label"] == "Not available yet"
    assert dashboard["monthly_billable_cost_label"] == "Not available yet"
    assert dashboard["has_usage"] is False
    assert dashboard["has_activity"] is True
    assert dashboard["last_used_at_label"] == "Not recorded yet"


def test_openai_usage_dashboard_counts_user_friendly_activity_groups(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "user-123")

    for feature in [
        "recipe-text-extraction",
        "pantry-photo-scan",
        "product-page-analysis",
        "recipe-step-image",
    ]:
        openai_usage_service.record_openai_usage(FakeResponse(), feature)

    dashboard = openai_usage_service.openai_usage_dashboard_for_user({"user_id": "user-123"})

    assert dashboard["monthly_recipe_import_count"] == 1
    assert dashboard["monthly_pantry_scan_count"] == 1
    assert dashboard["monthly_product_search_count"] == 1
    assert dashboard["monthly_generated_image_count"] == 1


def test_openai_usage_dashboard_prices_legacy_token_records_with_current_rates(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_INPUT_COST_PER_1M_TOKENS", "5")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_OUTPUT_COST_PER_1M_TOKENS", "15")
    usage_file = tmp_path / "users" / "user-123" / "openai_usage.json"
    usage_file.parent.mkdir(parents=True)
    usage_file.write_text(
        json.dumps({
            "records": [
                {
                    "createdAt": openai_usage_service.now_iso(),
                    "month": openai_usage_service.current_month_key(),
                    "userId": "user-123",
                    "feature": "recipe-text-extraction",
                    "model": "gpt-test",
                    "promptTokens": 100,
                    "completionTokens": 50,
                    "totalTokens": 150,
                }
            ]
        }),
        encoding="utf-8",
    )

    dashboard = openai_usage_service.openai_usage_dashboard_for_user({"user_id": "user-123"})

    assert dashboard["monthly_total_tokens"] == 150
    assert dashboard["monthly_estimated_cost_label"] == "$0.0013"
    assert dashboard["monthly_billable_cost_label"] == "$0.0013"
    assert dashboard["pricing_note"] == ""


def test_openai_usage_dashboard_explains_missing_pricing_for_recorded_tokens(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "user-123")
    monkeypatch.delenv("SHOPPING_APP_OPENAI_INPUT_COST_PER_1M_TOKENS", raising=False)
    monkeypatch.delenv("SHOPPING_APP_OPENAI_OUTPUT_COST_PER_1M_TOKENS", raising=False)
    monkeypatch.delenv("SHOPPING_APP_OPENAI_MODEL_RATES_JSON", raising=False)
    monkeypatch.delenv("SHOPPING_APP_OPENAI_FEATURE_COSTS_JSON", raising=False)

    openai_usage_service.record_openai_usage(FakeResponse(), "recipe-text-extraction")

    dashboard = openai_usage_service.openai_usage_dashboard_for_user({"user_id": "user-123"})

    assert dashboard["monthly_total_tokens"] == 150
    assert dashboard["monthly_estimated_cost_label"] == "Pricing not configured"
    assert dashboard["monthly_billable_cost_label"] == "Pricing not configured"
    assert dashboard["pricing_note"] == "Configure OpenAI API pricing rates to calculate Estimated API Cost and Billable AI Cost."


def test_openai_usage_records_billable_ledger_with_model_rates_fixed_cost_and_markup(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "user-123")
    monkeypatch.setenv(
        "SHOPPING_APP_OPENAI_MODEL_RATES_JSON",
        json.dumps({
            "gpt-test": {
                "inputCostPer1MTokens": 10,
                "outputCostPer1MTokens": 20,
                "billableMarkupPercent": 25,
            }
        }),
    )
    monkeypatch.setenv(
        "SHOPPING_APP_OPENAI_FEATURE_COSTS_JSON",
        json.dumps({
            "recipe-step-image": {
                "fixedCostUsd": 0.02,
            }
        }),
    )
    monkeypatch.setenv("SHOPPING_APP_OPENAI_MONTHLY_BUDGET_USD", "1")

    record = openai_usage_service.record_openai_usage(
        FakeResponse(),
        "recipe-step-image",
    )
    dashboard = openai_usage_service.openai_usage_dashboard_for_user({"user_id": "user-123"})

    assert record["pricingSource"] == "model+feature"
    assert record["inputCostPer1MTokens"] == 10.0
    assert record["outputCostPer1MTokens"] == 20.0
    assert record["fixedFeatureCostUsd"] == 0.02
    assert record["markupPercent"] == 25.0
    assert record["estimatedCostUsd"] == 0.022
    assert record["rawCostUsd"] == 0.022
    assert record["billableCostUsd"] == 0.0275
    assert dashboard["monthly_estimated_cost_label"] == "$0.0220"
    assert dashboard["monthly_billable_cost_label"] == "$0.0275"
    assert dashboard["monthly_budget_remaining_label"] == "$0.9725"
    assert dashboard["monthly_generated_image_count"] == 1
    assert "Billable AI Cost uses this app's configured pricing ledger" in dashboard["tracking_note"]


def test_openai_usage_records_fixed_feature_cost_without_token_usage(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "user-123")
    monkeypatch.setenv(
        "SHOPPING_APP_OPENAI_FEATURE_COSTS_JSON",
        json.dumps({
            "recipe-step-image": 0.04,
        }),
    )

    record = openai_usage_service.record_openai_usage(
        FakeNoTokenResponse(),
        "recipe-step-image",
    )
    dashboard = openai_usage_service.openai_usage_dashboard_for_user({"user_id": "user-123"})

    assert record["totalTokens"] == 0
    assert record["pricingSource"] == "feature"
    assert record["estimatedCostUsd"] == 0.04
    assert record["billableCostUsd"] == 0.04
    assert dashboard["monthly_request_count"] == 1
    assert dashboard["monthly_estimated_cost_label"] == "$0.0400"
    assert dashboard["monthly_billable_cost_label"] == "$0.0400"
    assert dashboard["monthly_generated_image_count"] == 1


def test_openai_usage_tracking_is_wired_to_app_openai_call_sites():
    expected_features = {
        "address-completion",
        "audio-transcription",
        "social-video-audio-image-extraction",
        "video-recipe-pdf-extraction",
        "recipe-text-extraction",
        "generate_recipe_from_image",
        "recipe-file-extraction",
        "product-page-analysis",
        "rendered-html-product-reasoning",
        "store-product-ranking",
        "final-product-selection",
        "food-rules",
        "ingredient-text-review",
        "food-review-alternatives",
        "recipe-quantity-scaling",
        "nutrition-estimate",
        "recipe-note-feedback",
        "recipe-step-image",
    }
    source_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in [
            ROOT / "PushShoppingList/routes/main_routes.py",
            ROOT / "PushShoppingList/routes/recipe_routes.py",
            ROOT / "PushShoppingList/services/recipe_extract_service.py",
            ROOT / "PushShoppingList/services/product_selection_service.py",
            ROOT / "PushShoppingList/services/food_rules_service.py",
            ROOT / "PushShoppingList/services/ingredient_text_review_service.py",
            ROOT / "PushShoppingList/services/food_review_alternative_service.py",
            ROOT / "PushShoppingList/services/recipe_quantity_service.py",
            ROOT / "PushShoppingList/services/recipe_edit_service.py",
        ]
    )

    for feature in expected_features:
        assert f'"{feature}"' in source_text

    assert '"recipe-import"' in source_text


def test_vision_usage_tracks_the_saved_model_and_request_action(tmp_path, monkeypatch):
    from PushShoppingList.services import openai_model_service, recipe_extract_service
    from test_openai_model_service import ADMIN_USER, configure_model_files

    configure_model_files(monkeypatch, tmp_path, ["gpt-5.4-mini"])
    result = openai_model_service.update_openai_model_settings_for_admin(
        ADMIN_USER, {"action": "save", "model_OPENAI_VISION_MODEL": "gpt-5.4-mini"}
    )
    assert result["ok"]
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(openai_usage_service, "active_user_id", lambda: "vision-user")
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test")
    monkeypatch.setattr(recipe_extract_service, "openai_vision_client", lambda: object())
    monkeypatch.setattr(recipe_extract_service, "normalize_image_bytes_for_openai",
                        lambda *args, **kwargs: (b"test", "image/jpeg", {}))

    def respond(client, payload, **kwargs):
        assert payload["model"] == "gpt-5.4-mini"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Recipe"))], usage=FakeUsage())

    monkeypatch.setattr(recipe_extract_service, "throttled_chat_completion", respond)
    image = tmp_path / "upload.jpg"
    image.write_bytes(b"test")
    assert recipe_extract_service.send_image_prompt_to_openai("Read recipe", image, "image/jpeg") == "Recipe"
    path = openai_usage_service.openai_usage_file_for_user("vision-user")
    record, = openai_usage_service.load_openai_usage_payload(path, user_id="vision-user")["records"]
    assert record["model"] == "gpt-5.4-mini"
    assert record["feature"] == "generate_recipe_from_image"
    # Historical records still use the original label.
    assert openai_usage_service.openai_activity_counts([{"feature": "recipe-image-extraction"}])["recipe_imports"] == 1
