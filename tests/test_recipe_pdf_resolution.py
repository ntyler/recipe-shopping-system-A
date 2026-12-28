"""Preview, publication, cache and reviewed bulk updates share the same saved inputs."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import json

import pytest
from flask import g

from PushShoppingList.services import cookbook_service as books
from PushShoppingList.services import pdf_publication_jobs as worker
from PushShoppingList.services import recipe_preview_service as preview, recipe_print_data as inputs
from test_pdf_background import isolated_jobs, submission, wait
from test_pdf_health import (URL, BAD, RECIPE, damaged, isolate, library, rules_app,
                             edit, mock_cloud, row_for)
from test_pdf_publication import ENDPOINT, post
from test_ingredient_image_lightbox import run_browser


def cookbook(url, **fields):
    return {"cookbooks": [{"name": "Dinner", "recipes": [
        {"url": url + "?other", "name": "Soup", "cuisine": "Italian"},
        {"url": url, "name": "Soup", "meal_type": "Dinner", "cuisine": "Mexican",
         "custom_categories": ["Hearty Meals"], "main_ingredient": "Chicken", **fields}
    ]}]}


@pytest.mark.parametrize("duration,label", [("0 min", ""), ("0", ""), ("5", "5 min"),
                                            ("1 hr 5 min", "1 hr 5 min")])
def test_print_metrics(duration, label):
    assert inputs.metric("inactive_time", duration) == label
    assert inputs.metric("servings", "4") == "4 servings"
    assert inputs.metric("servings", "1") == "1 serving"
    assert inputs.metric("servings", "4 bowls") == "4 bowls"


def test_real_editor_categories_and_saved_pdf_match(rules_app, monkeypatch, tmp_path):
    saved = {**RECIPE, "cuisine": "Unknown", "meal_type": "", "custom_categories": [],
             "main_ingredient": "", "prep_time": "15", "inactive_time": "0 min", "servings": "4"}
    original = deepcopy(saved)
    monkeypatch.setattr(books, "load_cookbooks_raw_payload", lambda: cookbook(URL))
    monkeypatch.setattr(edit, "load_recipe_output", lambda url: saved)
    calls = []
    def capture(url, response, resolved):
        calls.append(response["recipe"])
        return BytesIO(b"example"), "Soup"
    monkeypatch.setattr(preview, "_render_pdf", capture)
    with rules_app.test_request_context("/"):
        g.session_identity_validated = True
        g.authenticated_user_id = "user-a"
        categories = books.recipe_category_metadata_for_editor(URL, saved)
        draft = {key: categories[key] for key in books.COOKBOOK_CATEGORY_ALL_FIELDS}
        draft.update(course=draft["meal_type"], cuisine_tags=[draft["cuisine"]])
        preview.create_recipe_preview_pdf({"url": URL, "recipe": draft})
        preview.render_saved_recipe_pdf(URL, saved, tmp_path / "shared.pdf")
        assert saved == original
        for key in ("course", "cuisine", "main_ingredient", "custom_tags", "ingredients", "servings"):
            assert calls[0][key] == calls[1][key]
        assert calls[1]["cuisine"] == "Mexican"
        assert calls[1]["custom_tags"] == "Hearty Meals"
        preview.create_recipe_preview_pdf({"url": URL, "recipe": {"cuisine_tags": []}})
        assert not calls[-1]["cuisine"]
        assert not inputs.resolve({**saved, "owner_user_id": "user-b"})["cuisine"]
        assert inputs.resolve({**saved, "category_metadata_sources": {"meal_type": "user_selected"}})["meal_type"] == ""
        with pytest.raises(preview.RecipePreviewError):
            preview.prepare_recipe_preview({"url": URL, "recipe": draft}, saved=saved, publishing=True)


def test_library_indexes_catalog_once_and_does_not_cache_across_scans(rules_app, monkeypatch):
    reads = []
    def catalog():
        reads.append(True)
        return cookbook(URL, cuisine="Italian" if len(reads) > 1 else "Mexican")
    monkeypatch.setattr(books, "load_cookbooks_raw_payload", catalog)
    with rules_app.test_request_context("/"):
        g.session_identity_validated = True
        g.authenticated_user_id = "user-a"
        with inputs.indexed_cookbooks():
            for _ in range(10):
                assert inputs.resolve(RECIPE)["cuisine"] == "Mexican"
            assert not inputs.resolve({**RECIPE, "source_url": URL + "?absent"})["cuisine"]
        assert len(reads) == 1
        assert inputs.resolve(RECIPE)["cuisine"] == "Italian"


def test_cookbook_changes_invalidate_published_pdf_and_approval(
        damaged, library, rules_app, isolated_jobs, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    book = cookbook(URL)
    monkeypatch.setattr(books, "load_cookbooks_raw_payload", lambda: book)
    first = post(library, url=URL).json
    assert first["ok"]
    assert post(library, plan="outdated").json["counts"]["current"] == 1
    book["cookbooks"][0]["recipes"][1]["cuisine"] = "French"
    assert row_for(library)["cloud_state"] == "outdated"
    scan = post(library, plan="outdated").json
    assert scan["counts"]["outdated"] == 1 and cloud["uploads"] == 1
    headers, _ = submission(library, rules_app)
    def enqueue(plan):
        item = plan["items"][0]
        return library.post(ENDPOINT, headers=headers, json={"id": item["id"], "approval": item["approval"]})
    book["cookbooks"][0]["recipes"][1]["cuisine"] = "Thai"
    assert enqueue(scan).status_code == 409
    result = enqueue(post(library, plan="outdated").json)
    assert result.status_code == 202, result.json
    job = wait(library, headers, result.json["job"]["id"])
    assert job["status"] == "completed", job
    assert job["publication"]["public_url"] == first["public_url"]
    assert post(library, plan="outdated").json["items"] == []


def test_worker_detects_category_edit_during_render(damaged, library, rules_app, isolated_jobs, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    book = cookbook(URL)
    monkeypatch.setattr(books, "load_cookbooks_raw_payload", lambda: book)
    render = worker.publication.repairs.render
    def race(*args):
        render(*args)
        book["cookbooks"][0]["recipes"][1]["custom_categories"] = ["Changed"]
    monkeypatch.setattr(worker.publication.repairs, "render", race)
    headers, body = submission(library, rules_app)
    response = library.post(ENDPOINT + "/settings", headers=headers, json=body)
    assert response.status_code == 202
    assert wait(library, headers, response.json["job"]["id"])["status"] == "failed"
    assert damaged.read_bytes() == BAD and cloud["uploads"] == 0


def test_failed_render_keeps_verified_copy_and_can_be_retried(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    first = post(library, url=URL).json
    assert first["ok"]
    monkeypatch.setattr(books, "load_cookbooks_raw_payload", lambda: cookbook(URL))
    def regenerate():
        item, = post(library, plan="outdated").json["items"]
        return post(library, id=item["id"], approval=item["approval"])
    def fail(*args):
        raise worker.publication.Conflict("Rendering failed")
    with monkeypatch.context() as stopped:
        stopped.setattr(worker.publication.repairs, "render", fail)
        assert regenerate().status_code == 409
    assert cloud["uploads"] == 1 and cloud["data"] == damaged.read_bytes()
    assert regenerate().json["public_url"] == first["public_url"]
    assert post(library, plan="outdated").json["counts"]["current"] == 1


def test_reviewed_pdf_browser(damaged, library, rules_app, isolated_jobs, monkeypatch):
    mock_cloud(rules_app, damaged, monkeypatch, BAD)
    assert post(library, url=URL).json["ok"]
    monkeypatch.setattr(books, "load_cookbooks_raw_payload", lambda: cookbook(URL))
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "pdf_resolution.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value})
    assert result["errors"] == []
    assert post(library, plan="outdated").json["counts"]["current"] == 1
