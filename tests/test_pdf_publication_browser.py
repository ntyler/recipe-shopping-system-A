"""Browser-to-disk regression for an existing, damaged, permanently shared recipe PDF."""

import os
from pathlib import Path

from flask import Response, session

import test_pdf_health as checks
from test_ingredient_image_lightbox import run_browser
from test_pdf_health import BAD, LIBRARY, edit, extract, health, isolate, library, r2, rules_app
from test_recipe_pdf_durability import one_page_text_pdf
from test_recipe_save_backend import seed_recipe


PRINT = extract.write_recipe_page_pdf
TITLE = "Papas a la Huancaína"
URL = "https://fromtherestaurant.com/pisco-mar/menu/9546-Allisonville-Rd/#category=1&menu_item=menu-item-1-Papa_Potatoe_a_la_Huancaina"
OTHER = "https://piscomarindy.com/Menu.html?menu_item=menu-item-1-Papa_Potato_a_la_huancaina"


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
        "title": TITLE, "publicUrl": before[target]["public_url"],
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
