"""Offline end-to-end menu tests with real jobs, recipe storage and account notifications."""
from io import BytesIO

from flask import session
from PIL import Image
import pytest

from PushShoppingList.routes import recipe_routes, job_routes
from PushShoppingList.services import dish_photos, pdf_publication_service as publication
from PushShoppingList.services import recipe_edit_service as edit, recipe_extract_service as extract
from PushShoppingList.services import job_service as jobs, job_tasks
from test_import_completion import BOOK, VEL, imports, recipe_client, rules_app, submit, vel_import


@pytest.fixture
def automatic(vel_import, monkeypatch):
    monkeypatch.delenv("IMPORT_MENU_URL_AUTO_ENRICH", raising=False)
    calls = []
    photo = BytesIO()
    Image.new("RGB", (110, 100), "green").save(photo, format="JPEG")

    def infer(batch, **kwargs):
        dishes = [entry["menu_item"] for entry in batch]
        calls.extend(("recipe", dish["item_name"]) for dish in dishes)
        return dict(ok=True, items={dish["menu_item_id"]: dict(
            predicted_ingredients=["1 cup broth"], predicted_instructions=["Heat the broth."],
            servings=1) for dish in dishes}, model="test", model_source="test")

    def nutrition(saved):
        assert saved["ingredients"] and saved["instructions"]
        calls.append(("nutrition", saved["recipe_title"]))
        return dict(ok=True, nutrition=[{"key": "Calories", "value": "55 kcal"},
                                        {"key": "Serving size", "value": "1 cup"}], model="test")

    def image(payload):
        assert not payload["overwrite"]
        url = payload["url"]
        saved = edit.load_recipe_output(url)
        calls.append(("image", saved["recipe_title"]))
        return edit.save_generated_recipe_cover_image(
            url, saved, photo.getvalue(), "Soup", "local_comfyui_image", "comfyui")

    def publish(url):
        saved = edit.load_recipe_output(url)
        assert saved["ingredients"] and saved["instructions"] and saved["cover_image"]
        assert recipe_routes._has_per_serving_estimate(saved["nutrition"])
        assert not jobs_finished()
        calls.append(("pdf", saved["recipe_title"]))
        return {"ok": True, "public_url": "https://example.test/new.pdf"}

    def jobs_finished():
        from PushShoppingList.services import import_result_service
        return any(row["status"] == "completed" and row["job_type"] == "menu-import"
                   for row in import_result_service.finished_imports("user-a"))

    monkeypatch.setattr(extract, "infer_menu_item_recipe_batch", infer)
    monkeypatch.setattr(recipe_routes, "estimate_recipe_nutrition", nutrition)
    monkeypatch.setattr(edit, "generate_recipe_cover_image", image)
    monkeypatch.setattr(publication, "background", publish)
    monkeypatch.setattr(dish_photos, "download", lambda link, **k: photo.getvalue() if "MIT123" in link else None)
    return calls


def test_automatic_import_preserves_photos_and_alerts_once(vel_import, automatic, rules_app, monkeypatch):
    source = [{"menu": {"menuId": "MEN123", "enMenuTitle": "Soup"}, "itemList": [
        {"menuItemId": "MIT123", "menuItemData": {"enItemTitle": "Miso Soup", "hasImage": "Y"}},
        {"menuItemId": "MIT456", "menuItemData": {"enItemTitle": "Seafood Pho", "hasImage": "N"}}]}]
    sections = extract.parse_cartana_menu_sections(source, VEL)
    monkeypatch.setattr(extract, "extract_menu_sections_from_url", lambda *a, **k: dict(ok=True, sections=sections))
    job = submit(vel_import, [VEL])
    data = job["result_payload"]
    assert job["import_summary"]["outcome"] == "success", (job["warning_messages"], automatic)
    assert data["recipe_inference_completed"] == data["nutrition_completed"] == data["pdfs_completed"] == 2
    assert data["images_generated"] == data["photo_count"] == 1
    assert [dish for stage, dish in automatic if stage == "image"] == ["Seafood Pho"]
    assert [dish for stage, dish in automatic if stage == "pdf"] == ["Miso Soup", "Seafood Pho"]
    inbox = vel_import.get("/api/notifications").json
    notice, = inbox["recent"]
    assert notice["job"] == job["id"] and notice["unread"] and notice["cookbook_id"] == BOOK
    assert "2 PDFs published" in notice["subject"] and not inbox["activity"]
    before = list(automatic)
    assert submit(vel_import, [VEL])["import_summary"]["outcome"] == "duplicates"
    assert automatic == before
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for url in data["recipe_urls"]:
            saved = edit.load_recipe_output(url)
            assert saved["cover_image"] and saved["instructions"] and saved["ingredients"]
            assert saved["recipe_status"] == "generated" and not saved["needs_ai_recipe"]


def test_partial_publication_retries_only_failed_dish(vel_import, automatic, monkeypatch):
    attempts = []

    def publish(url):
        attempts.append(url)
        return {"ok": True, "public_url": "" if len(attempts) == 1 else "https://example.test/dish.pdf"}

    monkeypatch.setattr(publication, "background", publish)
    job = submit(vel_import, [VEL])
    assert job["import_summary"]["outcome"] == "partial", job["warning_messages"]
    assert job["failed_items"] == 1 and len(attempts) == 2, job["warning_messages"]
    assert job["result_payload"]["failed_recipe_items"][0]["stage"] == "PDF"
    assert "partially" in vel_import.get("/api/notifications").json["recent"][0]["title"]
    before = list(automatic)
    reply = vel_import.post("/api/jobs/" + job["id"] + "/retry", headers={"X-Requested-With": "fetch"})
    assert reply.status_code == 202
    assert reply.json["job"]["import_summary"]["outcome"] == "success", reply.json["job"]["warning_messages"]
    assert len(attempts) == 3 and attempts[-1] == attempts[0] and automatic == before


def test_opt_out_does_not_run_ai_or_publish(automatic, vel_import):
    job = vel_import.post("/api/jobs/menu-import", json=dict(urls=[VEL], cookbook_id=BOOK,
        auto_generate_recipes=False, generate_dish_images=False, _retry_dishes=["https://example.test/private"]),
        headers={"X-Requested-With": "fetch"}).json["job"]
    assert job["import_summary"]["saved"] == 2 and not automatic
    assert not jobs.get_job(job["id"])["input_payload"].get("_retry_dishes")


def test_automatic_bell_in_browser(automatic, vel_import, rules_app, monkeypatch):
    from test_import_completion import test_vel_import_in_browser
    test_vel_import_in_browser(vel_import, rules_app, "automatic-bell", monkeypatch)
    assert sum(step == "pdf" for step, _ in automatic) == 2


def test_menu_upload_uses_existing_recipe_then_publishes(automatic, vel_import, monkeypatch, rules_app):
    monkeypatch.setattr(job_routes, "save_job_upload", lambda _: __file__)
    def process(job_id, **kwargs):
        job = jobs.start_job(job_id)
        job_tasks.run_doc_photo_import_job(job_id, job["input_payload"])
        return {"ok": True}

    def upload(file):
        url = "https://example.test/file?menu_item=soup"
        saved = dict(recipe_title="Miso Soup", ingredients=[dict(ingredient="broth", quantity="1", unit="cup")],
                     instructions=["Heat broth."],
                     source_type="menu_item_inferred", source_url=url, recipe_status="generated")
        extract.save_extracted_recipe_json(url, saved)
        result = extract.build_extract_result(url, saved, "menu_extract")
        assert result["ingredients"] == ["broth"]
        return dict(ok=True, recipes=[result], source_url="menu://upload")

    monkeypatch.setattr(job_routes, "enqueue_job", process)
    monkeypatch.setattr(recipe_routes, "extract_menu_recipes_from_upload", upload)
    monkeypatch.setattr(recipe_routes, "apply_imported_recipe_category_routine", lambda *args: {"ok": True})
    monkeypatch.setattr(recipe_routes, "run_generated_recipe_pdf_creation",
                        lambda *args, **kwargs: pytest.fail("Published before saving nutrition and images"))
    response = vel_import.post("/api/jobs/doc-photo-import", data=dict(import_mode="menu_extract",
        cookbook_id=BOOK, file=(BytesIO(b"Soup"), "menu.txt")), headers={"X-Requested-With": "fetch"})
    assert response.status_code == 202
    job = response.json["job"]
    assert job["import_summary"]["outcome"] == "success", job["warning_messages"]
    assert [stage for stage, _ in automatic] == ["nutrition", "image", "pdf"]
    assert job["result_payload"]["pdfs_completed"] == 1
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output(job["result_payload"]["recipe_urls"][0])
        item = recipe["ingredients"][0]
        assert (item["quantity"], item["unit"], item["ingredient"]) == ("1", "cup", "broth")


def test_selected_items_do_not_import_whole_menu(automatic, vel_import, monkeypatch):
    from PushShoppingList.routes import menu_routes
    from PushShoppingList.services import menu_store_service
    detail = {"menu": {"id": "sample", "cookbook_id": BOOK, "source_url": VEL}, "sections": [
        {"section_name": "Soup", "items": [{"id": "a", "item_name": "Miso Soup"},
                                             {"id": "b", "item_name": "Seafood Pho"}]}]}
    monkeypatch.setattr(menu_routes, "get_menu", lambda key: detail)
    monkeypatch.setattr(menu_store_service, "get_menu", lambda key: detail)
    response = vel_import.post("/menu-import/generate", json=dict(menu_id="sample", menu_item_ids=["b"]),
                               headers={"X-Requested-With": "fetch", "Accept": "application/json"})
    assert response.status_code == 202, response.get_data(as_text=True)[:300]
    job = response.json["job"]
    assert job["import_summary"]["saved"] == 1, job["warning_messages"]
    assert automatic == [(stage, "Seafood Pho") for stage in ("recipe","nutrition","image","pdf")]


def test_incomplete_recipe_does_not_publish_a_blank_pdf(automatic, vel_import, monkeypatch):
    def missing_steps(batch, **kwargs):
        return dict(ok=True, items={item["menu_item"]["menu_item_id"]: {
            "predicted_ingredients": ["1 cup broth"], "predicted_instructions": []
        } for item in batch})
    monkeypatch.setattr(extract, "infer_menu_item_recipe_batch", missing_steps)
    job = submit(vel_import, [VEL])
    assert job["import_summary"]["outcome"] == "partial"
    assert job["failed_items"] == 2 and not automatic
    assert job["result_payload"]["incomplete_stages"] == ["Recipe"]


def test_cancel_after_image_stops_before_publication(automatic, vel_import, monkeypatch):
    from PushShoppingList.services import import_activity
    image = edit.generate_recipe_cover_image
    def cancel(payload):
        result = image(payload)
        task, = import_activity.active_tasks("user-a")
        jobs.cancel_job(task["id"])
        return result
    def process(job_id, **kwargs):
        jobs.start_job(job_id)
        job_tasks.run_job_task(job_id)
        return {"ok": True}
    monkeypatch.setattr(job_routes, "enqueue_job", process)
    monkeypatch.setattr(edit, "generate_recipe_cover_image", cancel)
    job = submit(vel_import, [VEL])
    assert job["import_summary"]["outcome"] == "cancelled"
    assert [step for step, _ in automatic].count("image") == 1
    assert all(step != "pdf" for step, _ in automatic)
