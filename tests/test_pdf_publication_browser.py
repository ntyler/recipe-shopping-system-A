"""Browser-to-disk regression for an existing, damaged, permanently shared recipe PDF."""

import json
import os
import base64
from contextlib import closing
from pathlib import Path

import pytest
from threading import Event
from PushShoppingList.services import job_service, job_queue_service


@pytest.fixture(autouse=True)
def local_pdf_queue(tmp_path, monkeypatch, rules_app):
    monkeypatch.setattr("PushShoppingList.services.feedback_service.FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr("PushShoppingList.services.notification_service.SHOPPING_READS", tmp_path / "read.json")
    monkeypatch.setattr(job_service, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    monkeypatch.setattr(job_queue_service, "redis_url_configured", lambda: False)
    monkeypatch.setattr("PushShoppingList.app.create_app", lambda: rules_app)

from flask import Response, session

from PushShoppingList.services import pdf_publication_service as publication
import test_pdf_health as checks
from test_ingredient_image_lightbox import run_browser
from test_pdf_health import BAD, LIBRARY, edit, extract, health, isolate, library, r2, rules_app
from test_recipe_pdf_durability import one_page_text_pdf
from test_recipe_save_backend import seed_recipe


PRINT = extract.write_recipe_page_pdf
TITLE = "Papas a la Huancaína"
URL = "https://fromtherestaurant.com/pisco-mar/menu/9546-Allisonville-Rd/#category=1&menu_item=menu-item-1-Papa_Potatoe_a_la_Huancaina"
OTHER = "https://piscomarindy.com/Menu.html?menu_item=menu-item-1-Papa_Potato_a_la_huancaina"


@pytest.mark.skipif(os.environ.get("AI_PANTRY_TEST_PDF") != "1", reason="Requires the real PDF renderer")
def test_published_pdf_matches_preview(library, rules_app, monkeypatch, tmp_path):
    pdfium = pytest.importorskip("pypdfium2")
    from PIL import Image, ImageChops
    from io import BytesIO

    monkeypatch.setattr(checks, "URL", URL)
    monkeypatch.setattr(extract, "RAW_FOLDER", tmp_path)
    monkeypatch.setattr(r2, "has_required_r2_config", lambda: True)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = Path(edit.recipe_pdf_path(URL, health.GENERATED))
        path.write_bytes(BAD)
        picture = BytesIO()
        if os.environ.get("AI_PANTRY_TEST_DISH"):
            picture.write(Path(os.environ["AI_PANTRY_TEST_DISH"]).read_bytes())
        else:
            Image.new("RGB", (240, 240), "#edbe34").save(picture, format="WEBP")
        image = "data:image/webp;base64," + base64.b64encode(picture.getvalue()).decode()
        seed_recipe(URL, recipe_title=TITLE, generated_pdf_path=str(path),
                    cover_image={"src": image}, favorite=True, rating=2, recipe_notes=["Serve chilled."],
                    description="A classic Peruvian appetizer of tender potatoes served with a creamy, mildly spicy huancaína cheese sauce.",
                    ingredients=[
                        {"quantity":"4", "unit":"piece", "size":"medium", "ingredient":"potatoes",
                         "source_text":"4 medium potatoes", "original_is_default":True, "substitutions":[
                             {"quantity":"4", "unit":"piece", "size":"medium", "ingredient":"sweet potatoes",
                              "alternative_id":"sweet", "option_type":"substitution"}]},
                        {"quantity":"1", "unit":"cup", "ingredient":"crema"},
                        {"quantity":"2", "unit":"cup", "ingredient":"chicken broth",
                         "source_text":"2 cups chicken broth", "original_is_default":True, "substitutions":[
                             {"quantity":"2", "unit":"cup", "ingredient":"vegetable broth",
                              "alternative_id":"vegetable", "option_type":"substitution"}]},
                        {"quantity":"1", "unit":"piece", "size":"medium", "ingredient":"yellow onion"},
                        {"quantity":"2", "unit":"tablespoons", "ingredient":"olive oil"},
                        {"ingredient":"seasoning", "recipe_ingredient_id":"spices", "default_option_id":"blend",
                         "substitutions":[
                             {"ingredient":name, "quantity":"1", "unit":"teaspoon", "alternative_id":"blend",
                              "alternative_label":"cumin + salt", "option_type":"original", "alternative_component_order":i}
                             for i, name in enumerate(["cumin", "salt"])
                         ] + [{"ingredient":"spice mix", "quantity":"2", "unit":"teaspoon",
                               "alternative_id":"mix", "option_type":"recipe_choice"}]}],
                    equipment=[{"equipment": "large pot"}, {"equipment": "blender"}],
                    instructions=[{"instruction": line} for line in (
                        "Boil the cubed potatoes until tender.", "Cook the onion in olive oil.",
                        "Blend the sauce until smooth.", "Serve the potatoes with the sauce.")],
                    servings="4 servings", prep_time="25 min", cook_time="30 min", total_time="55 min",
                    nutrition={"calories": "659 kcal"}, cuisine_tags=["Peruvian"])
    cloud = checks.mock_cloud(rules_app, path, monkeypatch, BAD)
    documents = []

    def render(url, html, source, destination, **kwargs):
        PRINT(url, html, source, destination, **kwargs)
        documents.append(destination.read_bytes())

    monkeypatch.setattr(extract, "write_recipe_page_pdf", render)

    @rules_app.get("/test-shared-pdf")
    def shared():
        return Response(cloud["data"], mimetype="application/pdf")

    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "pdf_settings.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {
        "cookie": {"name": cookie.key, "value": cookie.value}, "recipe": URL,
        "publicUrl": next(r["public_url"] for r in library.get(LIBRARY).json["pdfs"] if r["recipe"] == URL),
    }, timeout=480)  # Seven real renders plus publication and preview checks.
    assert not result["errors"]
    assert len(documents) == 7 and cloud["uploads"] == 4
    assert path.read_bytes() == cloud["data"] == documents[-1]
    pages, texts = [], []
    for content in documents:
        with closing(pdfium.PdfDocument(content)) as pdf:
            texts.append(" ".join(" ".join(page.get_textpage().get_text_range().split()) for page in pdf))
            pages.append([page.render(scale=1.2).to_pil().convert("RGB") for page in pdf])
    if os.getenv("RECIPE_PDF_QA"):
        for name, images in zip(("preview", "published", "with-options", "with-options-published", "updated"), pages[2:]):
            images[0].save(Path(os.environ["RECIPE_PDF_QA"]) / f"recipe-{name}.png")
        for name, content in (("selected",documents[3]), ("substitutes",documents[5])):
            (Path(os.environ["RECIPE_PDF_QA"]) / f"ingredients-{name}.pdf").write_bytes(content)
    assert all("Print substitutes" not in text for text in texts)
    assert "Serve chilled." in texts[0] and "2/5" in texts[0] and "Nutrition" in texts[0]
    assert all("Serve chilled." not in text and "8 servings" in text for text in texts[2:])
    assert "2/5" in texts[3] and "3/5" in texts[-1]
    assert "4 medium potatoes" not in texts[3] and "2 cups chicken broth" not in texts[3]
    assert "Nutrition" in texts[3] and "Nutrition" not in texts[-1]
    for text in texts[2:6]:
        compact = "".join(text.split()).lower()
        assert compact.count("4cupschickenbroth") == compact.count("8mediumpotatoes") == 1
        assert "2cupscrema" in compact and "2mediumyellowonions" in compact
    assert "vegetable broth" not in texts[3] and "sweet potatoes" not in texts[3]
    assert "or vegetable broth" in texts[5] and "or sweet potatoes" in texts[5]
    for index, text in enumerate(texts):
        compact = "".join(text.split()).lower()
        assert ("cumin+salt" in compact) == (index < 4)
        if index >= 4:
            assert "bundle" not in compact and "standardingredient" not in compact
            assert "2teaspoonscumin" in compact and "2teaspoonssalt" in compact
    for index in (0, 2, 4):
        assert texts[index] == texts[index + 1]
        assert len(pages[index]) == len(pages[index + 1])
        for preview, published in zip(pages[index], pages[index + 1]):
            assert preview.size == published.size
            assert not ImageChops.difference(preview, published).getbbox()


def test_preview_replaces_error_in_existing_library_tab(library, rules_app, monkeypatch, tmp_path):
    monkeypatch.setenv("RECIPE_PDF_TEMP_DIR", str(tmp_path))
    monkeypatch.setattr(extract, "RAW_FOLDER", tmp_path)
    monkeypatch.setattr(r2, "has_required_r2_config", lambda: True)
    original = one_page_text_pdf("Original restaurant page")
    separate = one_page_text_pdf("Different menu recipe")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        source = Path(edit.recipe_pdf_path(URL, health.SOURCE))
        generated = Path(edit.recipe_pdf_path(URL, health.GENERATED))
        private = Path(edit.recipe_pdf_path(OTHER, health.GENERATED))
        source.write_bytes(original)
        generated.write_bytes(BAD)
        private.write_bytes(separate)
        recipe = seed_recipe(
            URL, recipe_title=TITLE, source_pdf_path=str(source), generated_pdf_path=str(generated),
            servings="4 servings", recipe_notes=["Private chef note"],
            ingredients=[{"ingredient": item, "quantity": "1"} for item in (
                "medium potatoes", "cream", "chicken broth", "yellow onion", "butter",
                "black pepper", "salt", "cheese", "yellow pepper")],
            instructions=[{"instruction": line} for line in (
                "Boil the potatoes.", "Cook the onion.", "Blend the sauce.", "Serve warm.")],
        )
        seed_recipe(OTHER, recipe_id="another-recipe", recipe_title=TITLE, generated_pdf_path=str(private))
        key = edit.stable_recipe_pdf_r2_object_key(URL, health.SOURCE)
        assert edit.save_recipe_pdf_storage_metadata(
            URL, {"object_key": key, "public_url": checks.BASE + "/" + key}, source, health.SOURCE
        )["ok"]

    # Reuse the conditional-write R2 double with this restaurant's legacy object key.
    monkeypatch.setattr(checks, "URL", URL)
    cloud = checks.mock_cloud(rules_app, generated, monkeypatch, BAD)
    public_reads = []

    def read_public():
        public_reads.append(cloud["data"])
        return cloud["data"]

    checks.public_stub(monkeypatch, 200, read_public)

    started, release = Event(), Event()
    upload = publication.repairs.upload

    def slow_upload(*args, **kwargs):
        started.set()
        assert release.wait(45)
        return upload(*args, **kwargs)

    monkeypatch.setattr(publication.repairs, "upload", slow_upload)

    @rules_app.get("/test-upload-wait")
    def wait_for_upload():
        return "uploading" if started.wait(45) else "not started"

    @rules_app.post("/test-upload-release")
    def release_upload():
        release.set()
        return "ok"

    @rules_app.get("/test-public-pdf")
    def public_pdf():
        return Response(cloud["data"], mimetype="application/pdf")

    renders = []

    def render(url, html, source_path, dest, **kwargs):
        renders.append(url)
        assert "Private chef note" not in html
        if os.environ.get("AI_PANTRY_TEST_PDF") == "1":
            return PRINT(url, html, source_path, dest, **kwargs)
        dest.write_bytes(one_page_text_pdf("Papas a la Huancaina. Ingredients: medium potatoes. Boil the potatoes."))

    monkeypatch.setattr(extract, "write_recipe_page_pdf", render)

    def rows():
        return {(r["recipe"], r["kind"]): r for r in library.get(LIBRARY).json["pdfs"]
                if r["recipe"] in {URL, OTHER}}

    target = (URL, health.GENERATED)
    assert checks.scan(library, rows()[target])["status"] == "invalid"
    public_reads.clear()
    before = rows()
    assert len(before) == 3 and before[target]["cloud_state"] == "failed"
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "pdf_publication.cjs"
    result = run_browser(rules_app, scenario.read_text(encoding="utf-8"), {
        "cookie": {"name": cookie.key, "value": cookie.value}, "recipe": URL,
        "title": TITLE, "other": OTHER, "publicUrl": before[target]["public_url"],
    })
    assert result["errors"] == []
    assert renders == [URL] and cloud["uploads"] == 1
    assert generated.read_bytes() == cloud["data"] != BAD
    assert public_reads and public_reads[-1] == cloud["data"]
    assert extract.validate_generated_recipe_pdf(generated, recipe, require_recipe_evidence=True)["ok"]
    assert source.read_bytes() == original and private.read_bytes() == separate
    after = rows()
    assert {key: r["id"] for key, r in before.items()} == {key: r["id"] for key, r in after.items()}
    assert after[target]["public_url"] == before[target]["public_url"]
    assert after[target]["cloud_state"] == "synced"
    assert after[target]["health"]["status"] == "healthy"
    for key in ((URL, health.SOURCE), (OTHER, health.GENERATED)):
        assert after[key] == before[key]


def test_corn_spoon_bread_saved_pdf_reuse(library, rules_app, monkeypatch, tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    recipe = json.loads(fixture.read_text(encoding="utf-8"))
    url = recipe["source_url"]
    monkeypatch.setattr(checks, "URL", url)
    monkeypatch.setattr(r2, "has_required_r2_config", lambda: True)
    monkeypatch.setattr(extract, "RAW_FOLDER", tmp_path)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = Path(edit.recipe_pdf_path(url, health.GENERATED))
        seed_recipe(url, recipe_title=recipe["recipe_title"], ingredients=recipe["ingredients"][:4],
                    instructions=[{"instruction": "Mix the ingredients."}, {"instruction": "Bake until golden."}],
                    equipment=[{"equipment": "mixing bowl"}], generated_pdf_path=str(path),
                    description="Corn spoon bread with a tender center.", servings="12 servings",
                    prep_time="5 min", cook_time="40 min", total_time="45 min", level="Easy")

    def document(amount):
        return one_page_text_pdf(f"Corn Spoon Bread. Ingredients: {amount} cup yellow cornmeal, "
                                 "all-purpose flour, sugar, baking powder. Mix the ingredients. Bake until golden.")

    path.write_bytes(document("3/4"))
    cloud = checks.mock_cloud(rules_app, path, monkeypatch, path.read_bytes())
    renders = []

    def render(pdf, saved, dest):
        amount = saved["ingredients"][0]["quantity"]
        renders.append(amount)
        dest.write_bytes(document(amount))

    monkeypatch.setattr(publication.repairs, "render", render)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        initial = publication.execute(checks.USER, url=url)
        assert initial["cached"]
    renders.clear()
    opened = []

    @rules_app.get("/test-corn-pdf")
    def serve_copy():
        opened.append((path.stat().st_mtime_ns, cloud["data"]))
        return Response(cloud["data"], mimetype="application/pdf")

    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "pdf_reuse.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {
        "cookie": {"name": cookie.key, "value": cookie.value}, "recipe": url, "publicUrl": initial["public_url"],
    })
    assert result["errors"] == []
    assert renders == ["1/2"] and cloud["uploads"] == 1
    # Five regular opens, two with a draft and one after saving but before Update PDF.
    assert len(opened) == 9 and len(set(opened[:8])) == 1
    assert opened[0][1] == document("3/4") and opened[-1][1] == document("1/2")
    assert opened[0][0] != opened[-1][0]
