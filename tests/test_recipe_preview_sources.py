"""Browser coverage for the single source draft shared by Preview and the editor."""
import json
import os
from pathlib import Path
from urllib.parse import urlencode

import pytest
from flask import redirect, send_file, session

from PushShoppingList.app import create_app
from PushShoppingList.services import menu_store_service, recipe_edit_service as editor, recipe_extract_service
from test_ingredient_image_lightbox import run_browser
from test_recipe_pdf_durability import one_page_text_pdf
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage, seed_recipe


@pytest.fixture
def preview_sources(monkeypatch, tmp_path):
    menu_options = editor.editable_menu_source_options
    configure_recipe_save_storage(monkeypatch, tmp_path)
    monkeypatch.setattr(editor, "editable_menu_source_options", menu_options)
    monkeypatch.setattr(editor.cloudflare_r2_storage, "has_any_r2_config", lambda: False)
    store = {
        "restaurants": [
            {"id": "pisco", "restaurant_name": "Pisco Mar", "rating": "3", "phone": "3175372025",
             "full_address": "9546 Allisonville Rd, Indianapolis, IN 46250, US",
             "website_url": "https://www.piscomarindy.com/En.html"},
            {"id": "cafe", "restaurant_name": "Garden Cafe"},
        ],
        "menus": [{"id": "menu", "restaurant_id": "pisco", "source_url": "https://www.piscomarindy.com/En.html"}],
        "items": [], "sections": [],
    }
    monkeypatch.setattr(menu_store_service, "MENU_STORE_FILE", tmp_path / "menus.json")
    menu_store_service.save_menu_store(store)
    url = "https://fromtherestaurant.com/pisco-mar/menu/9546-Allisonville-Rd"
    upload_id = "d" * 32
    archive = recipe_extract_service.recipe_archive_pdf_path(url).with_name(f"source-{upload_id}.pdf")
    generated = recipe_extract_service.generated_recipe_pdf_path(url)
    archive.write_bytes(one_page_text_pdf("Pisco Mar menu"))
    generated.write_bytes(one_page_text_pdf(
        "Papas a la Huancaína Ingredients potatoes crema chicken broth Instructions Boil the cubed potatoes in salted water until tender."
    ))
    cover = os.environ.get("AI_PANTRY_SOURCE_TEST_COVER")
    seed_recipe(url, recipe_title="Papas a la Huancaína", servings="4 servings", prep_time="25 min",
                cook_time="30 min", level="Medium", menu_section="APPETIZERS", menu_price_amount="10.40",
                cuisine_tags=["Peruvian"], meal_type="Appetizer", rating=2, main_ingredient="Potatoes",
                description="A classic Peruvian appetizer of tender potatoes served with a creamy, mildly spicy huancaína cheese sauce.",
                restaurant_id="pisco", menu_id="menu", restaurant_name="Pisco Mar",
                menu_item_url=url + "?item=14", source_upload_id=upload_id, source_pdf_path=str(archive), generated_pdf_path=str(generated),
                source_pdf_name="pisco-mar-menu.pdf", generated_pdf_name="papas-a-la-huancaina.pdf",
                generated_cloudflare_pdf_url="https://cdn.example.test/recipe.pdf",
                cover_image={"url": "/static/test-cover.png", "source": "structured_data"} if cover else {},
                ingredients=[{"ingredient": name, "quantity": "1", "unit": "cup"}
                             for name in ("potatoes", "crema", "chicken broth", "yellow onion")],
                equipment=[{"equipment": "large pot"}, {"equipment": "blender"}],
                instructions=[{"instruction": "Boil the cubed potatoes in salted water until tender. Drain and set aside."},
                              {"instruction": "Blend the sauce and pour it over the potatoes."}])
    manual = "manual://recipe/testing-empty-source"
    seed_recipe(manual, recipe_title="Manual Recipe", ingredients=[{"ingredient": "salt"}],
                instructions=[{"instruction": "Season to taste."}], source_pdf_path=str(tmp_path / "missing.pdf"))
    shared = "https://example.test/pisco/soup"
    dish = url + "?section=appetizers&item=" + "a" * 90 + "#soup"
    seed_recipe(shared, recipe_id="shared", recipe_title="Soup", ingredients=[{"ingredient": "salt"}],
                instructions=[{"instruction": "Season to taste."}], restaurant_id="pisco", menu_id="menu",
                restaurant_name="Pisco Mar", document_source_url=dish, menu_item_url=dish,
                source_upload_id=upload_id, source_pdf_path=str(archive),
                source_pdf_name="Pisco-Mar-Restaurant-Menu-Allisonville-Road-Indianapolis-Appetizers-and-Main-Courses.pdf")
    same = "https://example.test/pisco/salad"
    menu = store["menus"][0]["source_url"]
    seed_recipe(same, recipe_id="same", recipe_title="Salad", ingredients=[{"ingredient": "lettuce"}],
                instructions=[{"instruction": "Serve."}], restaurant_id="pisco", menu_id="menu",
                restaurant_name="Pisco Mar", document_source_url=menu, menu_item_url=menu)
    separate = "https://example.test/recipe"
    recipe_pdf = recipe_extract_service.generated_recipe_pdf_path(separate)
    recipe_pdf.write_bytes(one_page_text_pdf("Soup Ingredients salt Instructions Season to taste."))
    seed_recipe(separate, recipe_id="separate", recipe_title="Soup", ingredients=[{"ingredient": "salt"}],
                instructions=[{"instruction": "Season to taste."}], document_source_url=dish,
                menu_item_url=dish.replace("#soup", "#salad"), generated_pdf_path=str(recipe_pdf))
    app = create_app({"TESTING": True})
    if cover:
        app.add_url_rule("/static/test-cover.png", "cover", lambda: send_file(cover))

    @app.get("/start/<kind>")
    def start(kind):
        session["user_id"] = RECIPE_SAVE_TEST_USER_ID
        return redirect("/recipe/edit?" + urlencode({
            "viewer_user_id": RECIPE_SAVE_TEST_USER_ID,
            "url": {"manual": manual, "menu": url, "shared": shared, "separate": separate, "same": same}[kind],
        }))

    return app, url, manual, shared


def test_preview_sources(preview_sources):
    app, url, manual, _ = preview_sources
    script = Path(__file__).with_name("browser") / "recipe_preview_sources.cjs"
    assert run_browser(app, f"require({json.dumps(str(script.resolve()))})", {}) == []
    saved = editor.load_recipe_output(url)
    assert saved["document_source_url"] == "https://example.test/new-source"
    assert saved["source_url"] == url
    assert saved["source_pdf_name"] == "original-menu.pdf"
    assert saved["description"].startswith("Tender potatoes")
    assert menu_store_service.load_menu_store()["restaurants"][0]["restaurant_name"] == "Pisco Mar Kitchen"
    assert editor.load_recipe_output(manual)["document_source_url"] == "https://example.test/by-hand"


def test_direct_restaurant_preview(preview_sources):
    app, url, _, shared = preview_sources
    original = editor.load_recipe_output(url)
    other = editor.load_recipe_output(shared)
    script = Path(__file__).with_name("browser") / "recipe_preview_restaurant.cjs"
    assert run_browser(app, f"require({json.dumps(str(script.resolve()))})", {}) == []
    store = menu_store_service.load_menu_store()
    assert store["restaurants"][0]["restaurant_name"] == "Pisco Mar Centro"
    assert store["restaurants"][1]["restaurant_name"] == "Garden Cafe"
    assert store["menus"][0]["source_url"] == "https://www.piscomarindy.com/En.html"
    for before, key in ((original, url), (other, shared)):
        after = editor.load_recipe_output(key)
        for field in ("restaurant_id", "menu_id", "menu_item_url", "description", "ingredients"):
            assert after.get(field) == before.get(field)
