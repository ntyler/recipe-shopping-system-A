from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PushShoppingList.routes import recipe_routes
from PushShoppingList.services import cookbook_service


ROOT = Path(__file__).resolve().parents[1]


def test_find_or_create_cookbook_reuses_existing_name():
    with TemporaryDirectory() as temp_dir, patch.object(
        cookbook_service,
        "COOKBOOKS_FILE",
        Path(temp_dir) / "cookbooks.json",
    ):
        first = cookbook_service.find_or_create_cookbook("Nates Special Book")
        second = cookbook_service.find_or_create_cookbook("  nates   special book  ")

        data = cookbook_service.load_cookbooks()
        matching = [
            cookbook
            for cookbook in data["cookbooks"]
            if cookbook_service.normalize_text(cookbook["name"]) == "nates special book"
        ]

        assert first["id"] == second["id"]
        assert len(matching) == 1


def test_import_assignment_saves_recipe_to_selected_cookbook():
    with TemporaryDirectory() as temp_dir, patch.object(
        cookbook_service,
        "COOKBOOKS_FILE",
        Path(temp_dir) / "cookbooks.json",
    ):
        cookbook = cookbook_service.find_or_create_cookbook("Nates Special Book")

        recipe_routes.save_import_cookbook_assignment(
            "https://example.com/tacos",
            {
                "display_name": "Black Bean Tacos",
                "ingredients": ["black beans", "tortillas"],
                "servings": "4 servings",
                "level": "Easy",
                "total_time": "30 min",
                "prep_time": "10 min",
                "inactive_time": "0 min",
                "cook_time": "20 min",
            },
            cookbook,
        )

        data = cookbook_service.load_cookbooks()
        target = next(item for item in data["cookbooks"] if item["id"] == cookbook["id"])

        assert len(target["recipes"]) == 1
        assert target["recipes"][0]["name"] == "Black Bean Tacos"
        assert target["recipes"][0]["servings"] == "4 servings"
        assert target["recipes"][0]["base_servings"] == "4 servings"
        assert target["recipes"][0]["level"] == "Easy"
        assert target["recipes"][0]["total_time"] == "30 min"
        assert target["recipes"][0]["prep_time"] == "10 min"
        assert target["recipes"][0]["inactive_time"] == "0 min"
        assert target["recipes"][0]["cook_time"] == "20 min"
        assert target["recipes"][0]["sections"]["INGREDIENTS"][0]["name"] == "black beans"
        assert target["recipes"][0]["menu_section"] == "Miscellaneous"


def test_import_assignment_preserves_menu_metadata_in_cookbook_row():
    with TemporaryDirectory() as temp_dir, patch.object(
        cookbook_service,
        "COOKBOOKS_FILE",
        Path(temp_dir) / "cookbooks.json",
    ):
        cookbook = cookbook_service.find_or_create_cookbook("Menu Import")

        recipe_routes.save_import_cookbook_assignment(
            "https://example.com/menu?menu_item=lomo",
            {
                "display_name": "Lomo Saltado",
                "menu_section": "SALTADOS",
                "menu_section_id": "section-006",
                "menu_item_id": "section-006-item-001",
                "menu_item_name": "Lomo Saltado",
                "menu_price": "$18.00",
                "menu_order_url": "https://example.com/menu?menu_item_id=section-006-item-001",
                "parent_menu_snapshot_id": "snapshot-1",
                "source_type": "menu_item_inferred",
                "source_import_type": "menu_url_import",
                "ai_inferred": True,
                "needs_ai_recipe": True,
            },
            cookbook,
        )

        data = cookbook_service.load_cookbooks()
        target = next(item for item in data["cookbooks"] if item["id"] == cookbook["id"])
        row = target["recipes"][0]

        assert row["menu_section"] == "SALTADOS"
        assert row["section_name"] == "SALTADOS"
        assert row["menu_section_id"] == "section-006"
        assert row["menu_item_id"] == "section-006-item-001"
        assert row["menu_item_name"] == "Lomo Saltado"
        assert row["menu_price"] == "$18.00"
        assert row["menu_order_url"] == "https://example.com/menu?menu_item_id=section-006-item-001"
        assert row["parent_menu_snapshot_id"] == "snapshot-1"
        assert row["source_type"] == "menu_item_inferred"
        assert row["source_import_type"] == "menu_url_import"
        assert row["ai_inferred"] is True
        assert row["needs_ai_recipe"] is True


def test_import_cookbook_selector_static_hooks_are_present():
    template = (ROOT / "PushShoppingList/templates/sections/enter_recipe_links.html").read_text(encoding="utf-8")
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")
    css = (ROOT / "PushShoppingList/static/css/app.css").read_text(encoding="utf-8")
    routes = (ROOT / "PushShoppingList/routes/recipe_routes.py").read_text(encoding="utf-8")

    assert "Save extracted recipes to cookbook:" in template
    assert "data-import-cookbook-selector" in template
    assert "Create New Cookbook" in template
    assert "Remove cookbook assignment" in template
    assert 'id="customMenuBuilderImportForm"' in template
    assert 'onsubmit="prepareImportCookbookDestination()"' in template
    assert ".recipe-import-cookbook-select.recipe-edit-row-menu-btn span" in css
    assert ".recipe-import-cookbook-select.recipe-edit-row-menu-btn::before" in css
    assert 'formData.set("cookbook_id", destination.cookbookId || "")' in script
    assert 'cookbook_id: destination.cookbookId || ""' in script
    assert "bindImportCookbookSelector()" in script
    assert "selected_import_cookbook_from_json(data)" in routes
    assert "save_import_cookbook_assignment(url, result, cookbook)" in routes


def test_import_buttons_match_edit_items_button_size():
    css = (ROOT / "PushShoppingList/static/css/app.css").read_text(encoding="utf-8")

    import_button_block = css[
        css.index(".recipe-import-actions .extract-btn,"):
        css.index(".recipe-import-action-url { order: 1; }")
    ]

    assert "height: 32px;" in import_button_block
    assert "min-height: 32px;" in import_button_block
    assert "padding: 2px 12px;" in import_button_block
    assert "line-height: 1.1;" in import_button_block
    assert "min-height: 52px" not in import_button_block
    assert "@media (max-width: 650px)" in import_button_block
    assert ".recipe-import-actions {\n                grid-template-columns: 1fr;\n            }" in import_button_block


def test_enter_recipe_links_has_four_independent_import_actions():
    template = (ROOT / "PushShoppingList/templates/sections/enter_recipe_links.html").read_text(encoding="utf-8")
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")
    css = (ROOT / "PushShoppingList/static/css/app.css").read_text(encoding="utf-8")

    assert "{% set can_import_menus = current_user and current_user.is_admin %}" in template
    assert "Import Recipe URLs" in template
    assert "Import Doc / Photo" in template
    assert "Import Recipe URLs (Menu Extract)" in template
    assert "Import Doc / Photo (Menu Extract)" in template
    assert 'data-extraction-mode="menu_extract"' in template
    assert "{% if can_import_menus %}" in template
    assert 'title="Admin only"' in template
    assert "openRecipeMediaUpload('menu_extract')" in template
    assert 'formData.set("import_mode", normalizedImportMode)' in script
    assert 'extraction_mode: extractionMode' in script
    assert "grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));" in css
    assert ".recipe-import-actions .extract-btn:disabled" in css
    assert ".recipe-import-action-url-menu { order: 3; }" in css
    assert ".recipe-import-action-upload-menu { order: 4; }" in css


def test_menu_recipe_progress_checklist_static_hooks_are_present():
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")
    css = (ROOT / "PushShoppingList/static/css/app.css").read_text(encoding="utf-8")
    routes = (ROOT / "PushShoppingList/routes/recipe_routes.py").read_text(encoding="utf-8")

    assert "MENU_RECIPE_CHECKLIST_GROUPS" in script
    assert "menu-recipe-completion-check" in script
    assert "checkbox.readOnly = true" in script
    assert 'checkbox.disabled = true' in script
    assert "/api/jobs/estimate-per-serving" in script
    assert "runMenuRecipeServingBasisEstimate" in script
    assert "function menuFailureRecordsFromJob" in script
    assert "function menuRecipeFailureSummary" in script
    assert "bulk-progress-failure-flag" in script
    assert "menu-recipe-progress-failure-flag" in script
    assert ".menu-recipe-progress-card" in css
    assert ".menu-recipe-check-badge" in css
    assert ".bulk-progress-failure-flag" in css
    assert ".menu-recipe-progress-failure-flag" in css
    assert "set_url_menu_recipes" in routes
    assert "update_menu_recipe_step" in routes
    assert "menu_recipe_progress_callback" in routes


def test_cookbook_infer_button_runs_full_loading_routine():
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")
    routes = (ROOT / "PushShoppingList/routes/job_routes.py").read_text(encoding="utf-8")
    worker = (ROOT / "PushShoppingList/services/job_tasks.py").read_text(encoding="utf-8")

    assert "/api/jobs/cookbook-infer-missing-details" in script
    assert "showCookbookRoutineLoadingOverlay" in script
    assert "Estimate per serving basis" in script
    assert "Have ChatGPT Decide All" in script
    assert "cookbookRoutineJobsPanel" in script
    assert "cookbookRoutineJobsList" in script
    assert "function refreshCookbookRoutineJobs" in script
    assert "fetch(\"/api/jobs/recent?limit=25\"" in script
    assert "function renderCookbookRoutineJobRow" in script
    assert "Current recipe:" in script
    assert "renderJobCurrentRecipe(job)" in script
    assert "function cookbookRoutineCurrentRecipeDetail" in script
    assert "current_recipe_detail" in script
    assert "updateCookbookRoutineStep(\"details\", active ? \"running\" : \"waiting\", active ? \"Running\" : \"Waiting\", active ? detailsCurrentDetail : \"\")" in script
    assert "refreshCookbookRoutineJobs({ currentJobId: startData.job_id, currentJob: job });" in script
    assert "start_cookbook_infer_missing_details_job_route" in routes
    assert "\"recipe_names\": recipe_names" in routes
    assert "run_cookbook_infer_missing_details_job" in worker
    assert "progress_callback=update_inference_recipe_progress" in worker
    assert "cookbook_recipe_progress_payload(" in worker
    assert "estimate_recipe_nutrition(recipe)" in worker
    assert 'trigger_source="cookbook_infer:all"' in worker
    assert "Saving predicted recipe for" in worker
    assert "Loading recipe fields for PDF" in worker


def test_menu_import_progress_overlay_shows_model_env_var_reference():
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")
    template = (ROOT / "PushShoppingList/templates/sections/extraction_overlay.html").read_text(encoding="utf-8")
    css = (ROOT / "PushShoppingList/static/css/app.css").read_text(encoding="utf-8")

    assert "function formatJobModelReference(job)" in script
    assert "function appendJobModelReference(message, job)" in script
    assert 'pieces.push(`${model ? "via " : "env "}${envVar}`);' in script
    assert "message = appendJobModelReference(message, job);" in script
    assert "const runningSummary = job && job.current_step" in script
    assert "function menuImportActivityFromJob(job, isMenuExtract)" in script
    assert "function renderMenuImportActivityPanel(progress)" in script
    assert "progress_source: \"job\"" in script
    assert "defer_refresh: Boolean(options.deferRefresh)" in script
    assert "renderMenuImportActivityPanel(progress)" in script
    assert "function followMenuImportJobChain(startingJob, fallbackUrls = [])" in script
    assert "menuImportActivityPanel" in template
    assert "Live Menu Activity" in template
    assert ".menu-import-activity-panel" in css


def test_job_activity_can_reopen_import_progress_overlay():
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")

    assert "function openJobActivityImportProgress(jobId)" in script
    assert "function reopenImportProgressFromJob(jobId)" in script
    assert "function jobPopupRecipeUrl(job)" in script
    assert "function jobCanOpenRecipePopup(job)" in script
    assert "function openJobActivityRecipePopup(jobId)" in script
    assert "function openJobActivityRecipePopupAsync(jobId)" in script
    assert '"doc-photo-import", "estimate-per-serving", "create-recipe-pdf"' in script
    assert "jobCanOpenRecipePopup(job)" in script
    assert "openJobActivityRecipePopup" in script
    assert "window.location.assign(recipeEditPageUrl(recipeUrl));" in script
    assert "function menuEnrichmentRecipeUrls(job)" in script
    assert "function menuEnrichmentAlreadyQueuedForJob(job)" in script
    assert "function jobBlocksMenuEnrichmentAction(job)" in script
    assert '["queued", "running", "cancel_requested", "completed"].includes(status)' in script
    assert "function menuImportFollowupBlocksEnrichment(job)" in script
    assert "function jobCanStartMenuEnrichment(job)" in script
    assert "function startMenuEnrichmentJobFromJobActivity(jobId, button, enrichmentMode = \"fast\", options = {})" in script
    assert "function startMenuEnrichmentFromJobActivity(jobId, button, enrichmentMode = \"fast\")" in script
    assert "function startMenuOllamaSupportFromJobActivity(jobId, button)" in script
    assert "Open Popup" in script
    assert "Generate Fast Recipes" in script
    assert "Generate Full Recipes" in script
    assert "Generate Full Recipes (Ollama support)" in script
    assert "waitForCompletion: false" in script
    assert 'menu_enrichment_mode: enrichmentMode' in script
    assert "/api/jobs/menu-generate-recipes-ollama" in script
    assert "payload.ai_provider = options.aiProvider" in script
    assert "payload.ollama_support = true" in script
    assert "sourceJobId: jobId" in script
    assert 'source_job_id: options.sourceJobId || ""' in script
    assert "model=<strong>" in script
    assert "provider=<strong>" in script
    assert "batch_size=<strong>" in script
    assert "workers=<strong>" in script
    assert "completed_items=<strong>" in script
    assert "saving_items=<strong>" in script
    assert "OpenAI fallback count: <strong>" in script
    assert "!menuImportFollowupBlocksEnrichment(job)" in script
    assert "&& jobBlocksMenuEnrichmentAction(candidate)" in script
    assert "hiddenExtractJobId = null" in script
    assert "renderExtractionProgress(importJobToExtractionProgress(job, urls, isMenuExtract, {" in script
    assert "followMenuImportJobChain(finishedJob, urls)" not in script
    assert "Menu basic import complete" in script
    assert '"menu-import": "Import Menu URL / Basic Import"' in script
    assert '"menu-generate-recipes": "Generate Menu Recipes / Background Enrichment"' in script
    assert '"menu-deferred-heavy-tasks": "Menu Nutrition / Categories / Background Enrichment"' in script
    assert "\"menu-import\", \"recipe-import\", \"menu-generate-recipes\", \"menu-deferred-heavy-tasks\"" in script


def test_job_activity_section_has_clear_collapse_control():
    template = (ROOT / "PushShoppingList/templates/sections/job_activity.html").read_text(encoding="utf-8")
    css = (ROOT / "PushShoppingList/static/css/app.css").read_text(encoding="utf-8")
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")

    collapse_index = template.index('data-collapse-content="job-activity"')
    refresh_index = template.index("job-activity-refresh")
    clear_index = template.index("job-activity-clear")

    assert 'class="job-activity-header recipe-url-log-header' in template
    assert 'class="card-collapse-toggle recipe-url-log-toggle job-activity-toggle"' in template
    assert 'class="cookbooks-header-title recipe-url-log-header-title"' in template
    assert 'data-collapse-toggle="job-activity"' in template
    assert 'data-collapse-mobile-default="collapsed"' in template
    assert "job_activity_account_panel|default(false)" in template
    assert "user-job-activity-panel" in template
    assert "data-job-activity-close" in template
    assert "closeJobActivityPanel()" in template
    assert "card-collapse-switch" not in template
    assert refresh_index > collapse_index
    assert clear_index > refresh_index
    assert 'data-job-activity-clear' in template
    assert "clearJobActivityLog(this)" in template
    assert 'data-job-activity-item-filter' in template
    assert '<option value="all">All</option>' in template
    assert '<option value="passed">Passed</option>' in template
    assert '<option value="failed">Failed</option>' in template
    assert "data-job-activity-date-from" in template
    assert "data-job-activity-date-to" in template
    assert "clearJobActivityDateFilter()" in template
    assert '"job-activity",' in script
    assert "function openJobActivityPanel()" in script
    assert "function closeJobActivityPanel()" in script
    assert "function clearJobActivityLog" in script
    assert "function jobCanClearActivity" in script
    assert "clearButton.disabled = clearableCount === 0" in script
    assert "finished or stopping job" in script
    assert "Running and queued jobs cannot be cleared yet" in script
    assert "function setJobActivityItemFilter" in script
    assert "function setJobActivityDateFilter" in script
    assert "function clearJobActivityDateFilter" in script
    assert "function jobPassesDateFilter" in script
    assert "function jobActivityDateRangeForJob" in script
    assert "jobRange.end < jobActivityDateFrom" in script
    assert "jobRange.start > jobActivityDateTo" in script
    assert "function jobPassesItemFilter" in script
    assert "function menuItemDisplayNameFromUrl" in script
    assert "function renderJobFailureSummary" in script
    assert "function renderJobPassedSummary" in script
    assert "function formatJobDurationSeconds" in script
    assert "function renderJobDuration" in script
    assert "Ran before cancel" in script
    assert "function formatJobActivityDateTime" in script
    assert "function renderJobActivityTimestamps" in script
    assert "Pending worker stop" in script
    assert "job-activity-enrichment-action" in script
    assert "function jobCanResumeMenuGeneration" in script
    assert "function resumeJobActivityJob" in script
    assert "/resume" in script
    assert "job-activity-resume-action" in script
    assert "${workerHtml}" in script
    assert "Worker: <strong>" in script
    assert "Not assigned yet" in script
    assert "menuEnrichmentAlreadyQueuedForJob(job)" in script
    assert "${timestampHtml}" in script
    assert "Initiated" in script
    assert "Finished" in script
    assert "job-activity-failure-card" in script
    assert "job-activity-source-failed" in script
    assert "job-activity-duration" in script
    assert "job-activity-timestamps" in script
    assert "job-activity-passed-card" in script
    assert ".job-activity-failures" in css
    assert ".job-activity-filters" in css
    assert ".job-activity-filter-field" in css
    assert ".job-activity-item-filter" in css
    assert ".job-activity-date-filters" in css
    assert ".job-activity-passed-items" in css
    assert ".job-activity-source-failed" in css
    assert ".job-activity-duration" in css
    assert ".job-activity-timestamps" in css
    assert ".job-activity-cancel_requested .job-activity-status" in css
    assert ".job-activity-timestamp" in css
    assert ".job-activity-enrichment-action" in css
    assert ".job-activity-resume-action" in css
    assert 'method: "DELETE"' in script
    assert ".job-activity-toolbar" in css
    assert ".job-activity-clear" in css
    assert ".job-activity-current-recipe" in css
    assert ".cookbook-routine-jobs-panel" in css
    assert ".cookbook-routine-job-recipe" in css
    assert "#jobActivitySection > .job-activity-header" in css


def test_import_progress_wait_does_not_timeout_long_menu_jobs():
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")

    assert "const IMPORT_JOB_COMPLETION_TIMEOUT_MS = 0;" in script
    assert "Object.prototype.hasOwnProperty.call(options, \"timeoutMs\")" in script
    assert "timeoutMs: IMPORT_JOB_COMPLETION_TIMEOUT_MS" in script


def test_menu_recipe_progress_payload_uses_boolean_checklist_and_skipped_review(monkeypatch):
    monkeypatch.setattr(
        recipe_routes,
        "load_food_rules",
        lambda: {
            "require": [],
            "avoid": [{"label": "no peanuts", "terms": ["peanut"]}],
        },
    )

    payload = recipe_routes.menu_recipe_progress_payload({
        "ok": True,
        "source_url": "https://example.com/menu?menu_item=spring-roll",
        "display_name": "Spring Roll",
        "menu_section": "Kitchen Appetizers",
        "menu_description": "Crispy veggie roll.",
        "ingredients": ["carrot", "cellophane noodle"],
        "equipment": [{"name": "skillet"}],
        "instructions": [{"instruction": "Fry until crisp."}],
        "nutrition": [{"key": "calories", "value": "180"}],
    })

    assert payload["recipe_name"] == "Spring Roll"
    assert payload["menu_section"] == "Kitchen Appetizers"
    assert payload["checklist"]["recipe_extracted"] is True
    assert payload["checklist"]["recipe_information"] is True
    assert payload["checklist"]["ingredients"] is True
    assert payload["checklist"]["equipment"] is True
    assert payload["checklist"]["instructions"] is True
    assert payload["checklist"]["nutrition"] is True
    assert payload["checklist"]["food_review_applied"] is False
    assert payload["checklist"]["estimate_per_serving"] is False
    assert all(isinstance(value, bool) for value in payload["checklist"].values())
    assert payload["messages"]["food_review_applied"] == "Skipped - no matching rule"
    assert payload["messages"]["estimate_per_serving"] == "Ready to run"


def test_menu_recipe_progress_payload_checks_food_review_only_when_rule_matches(monkeypatch):
    monkeypatch.setattr(
        recipe_routes,
        "load_food_rules",
        lambda: {
            "require": [],
            "avoid": [{"label": "no peanuts", "terms": ["peanut"]}],
        },
    )

    payload = recipe_routes.menu_recipe_progress_payload({
        "ok": True,
        "source_url": "https://example.com/menu?menu_item=satay",
        "display_name": "Satay",
        "ingredients": ["peanut sauce", "chicken"],
    })

    assert payload["checklist"]["food_review_applied"] is True
    assert payload["messages"]["food_review_applied"] == "Applied - 1 matching rule"


def test_menu_import_category_routine_only_runs_for_new_recipes(monkeypatch):
    existing_url = "https://example.com/menu?menu_item=menu-item-1-existing"
    new_url = "https://example.com/menu?menu_item=menu-item-2-new"
    categorized = []
    saved = []
    estimated = []
    progress_updates = []

    monkeypatch.setattr(recipe_routes, "load_recipe_urls", lambda: [existing_url])
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr(recipe_routes, "save_ingredients_for_recipe", lambda url, ingredients, result: saved.append(url))
    monkeypatch.setattr(recipe_routes, "save_recipe_url_name", lambda url, name: None)
    monkeypatch.setattr(recipe_routes, "add_recipe_urls", lambda urls: None)
    monkeypatch.setattr(
        recipe_routes,
        "save_import_cookbook_assignment",
        lambda url, result, cookbook: {"cookbook_id": cookbook["id"], "cookbook_name": cookbook["name"]},
    )
    monkeypatch.setattr(
        recipe_routes,
        "apply_imported_recipe_category_routine",
        lambda url, result, assignment: categorized.append(url) or {"ok": True, "status": "updated"},
    )
    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        lambda url, result: estimated.append(url) or {"ok": True, "recipe_url": url, "already_complete": True},
    )
    monkeypatch.setattr(
        recipe_routes,
        "create_source_url_pdf",
        lambda url: {"ok": True, "recipe_url": url},
    )
    monkeypatch.setattr(
        recipe_routes,
        "run_generated_recipe_pdf_creation",
        lambda url, context="test": {"ok": True, "pdf_path": f"{url}.pdf"},
    )
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(recipe_routes, "sort_ingredients", lambda: None)

    result = recipe_routes.commit_menu_import_result(
        {
            "ok": True,
            "menu_extract": True,
            "recipes": [
                {
                    "ok": True,
                    "source_url": existing_url,
                    "display_name": "Existing",
                    "ingredients": ["tomato"],
                    "equipment": [{"name": "pan"}],
                    "instructions": [{"instruction": "Cook."}],
                    "nutrition": [{"key": "calories", "value": "50"}],
                },
                {
                    "ok": True,
                    "source_url": new_url,
                    "display_name": "New",
                    "ingredients": ["basil"],
                    "equipment": [{"name": "bowl"}],
                    "instructions": [{"instruction": "Mix."}],
                    "nutrition": [{"key": "calories", "value": "40"}],
                },
            ],
        },
        {"id": "cookbook-1", "name": "Dinner"},
        context="test-menu-import",
        menu_recipe_progress_callback=progress_updates.append,
    )

    assert result["ok"] is True
    assert result["created_count"] == 1
    assert result["committed_count"] == 2
    assert result["created_recipe_urls"] == [new_url]
    assert result["pdfs_generated"] == 1
    assert saved == [existing_url, new_url]
    assert categorized == [new_url]
    assert estimated == []
    assert result["serving_basis_statuses"] == [{
        "ok": False,
        "recipe_url": new_url,
        "status": "manual_ready",
        "error": "",
    }]
    assert len(progress_updates) == 1
    assert progress_updates[0][0]["checklist"]["recipe_extracted"] is True
    assert progress_updates[0][0]["checklist"]["estimate_per_serving"] is False
