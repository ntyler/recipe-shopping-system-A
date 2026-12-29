"""Regression coverage for Recipe Preview's integrated reading layout."""
import json
from pathlib import Path

from PushShoppingList.services import recipe_edit_service, recipe_preview_service, recipe_url_service
from test_recipe_preview_quick_edit import run_quick_edit


def test_related_previews_only_rank_viewers_own_saved_urls(monkeypatch):
    urls = ["https://example.test/" + name for name in ("self", "one", "two", "none", "other", "missing")]
    records = {
        recipe_url_service.normalize_recipe_url_key(url): {
            "source_url": url, "recipe_title": str(index), "cuisine_tags": ["Peruvian"] if index != 3 else [],
            "custom_tags": ["Spicy"] if index in (2, 4) else [],
            "recipe_notes": ["Private data"], "favorite": index == 2,
        } for index, url in enumerate(urls[:-1])
    }
    monkeypatch.setattr(recipe_edit_service, "recipe_output_index", lambda: records)
    monkeypatch.setattr(recipe_url_service, "load_recipe_urls_for_owner",
                        lambda user_id: urls[:4] + [urls[1], urls[5]] if user_id == "viewer" else [urls[4]])
    view = {"tags": ["peruvian", "Spicy"]}
    result = recipe_preview_service.related_previews(urls[0], view, "viewer")
    assert [row["url"] for row in result] == [urls[2], urls[1]]
    assert [row["favorite"] for row in result] == [True, False]
    assert all(set(row) == {"title", "url", "matches", "image", "time", "favorite"} for row in result)
    assert not recipe_preview_service.related_previews(urls[0], view, "")
    assert not recipe_preview_service.related_previews(urls[0], {"tags": []}, "viewer")


def test_preview_reading_responsive_interactions(monkeypatch, tmp_path):
    script = Path(__file__).resolve().parent / "browser" / "recipe_reading.cjs"
    scenario = f"await require({json.dumps(str(script))})({{page, preview, render, click, base, snapshot, draft}});"
    run_quick_edit(monkeypatch, tmp_path, scenario, nutrition={"protein": "6 g", "calories": "100 kcal"})


def test_preview_meal_plan_dialog(monkeypatch, tmp_path):
    script = Path(__file__).parent / "browser" / "recipe_meal_plan.cjs"
    run_quick_edit(monkeypatch, tmp_path, script.read_text(encoding="utf-8"),
                   recipe_title="Aguadito de Pollo", direct_preview=True, servings="4 servings",
                   cover_image={"url": "/static/meal-preview.png", "source": "structured_data"})


def test_related_recipe_cards(monkeypatch, tmp_path):
    script = Path(__file__).parent / "browser" / "recipe_related.cjs"
    run_quick_edit(monkeypatch, tmp_path, script.read_text(encoding="utf-8"),
                   recipe_title="Aguadito de Pollo", direct_preview=True, has_touch=True)


def test_manual_recipe_links(monkeypatch, tmp_path):
    import test_recipe_preview_quick_edit as quick
    from test_recipe_save_backend import seed_recipe, RECIPE_SAVE_TEST_USER_ID

    ingredients = [{"ingredient": "chicken thighs", "quantity": 2, "unit": "pieces"}]
    monkeypatch.setattr(quick, "seed_recipe", lambda url, **data:
                        seed_recipe(url, main_ingredient="Chicken", cuisine="Peruvian", **data))

    def library():
        saved = ["https://example.test/quick-edit"]
        for i, name in enumerate(("Caldo de Gallina", "Pollo Saltado", "Parihuela", "Aji de Gallina")):
            saved.append(f"https://example.test/link-{i}")
            seed_recipe(saved[-1], recipe_id=f"stable-{i}", recipe_title=name, rating=4,
                        meal_type="Dinner", cuisine="Peruvian", cookbook_name="Pisco Mar",
                        ingredients=ingredients, main_ingredient="Chicken",
                        prep_time="10 min", cook_time="20 min",
                        cover_image={"url": f"/static/links-{i}.png"})
        monkeypatch.setattr(recipe_url_service, "load_recipe_urls_for_owner",
                            lambda user_id: saved if user_id == RECIPE_SAVE_TEST_USER_ID else [])

    script = Path(__file__).parent / "browser" / "recipe_links.cjs"
    run_quick_edit(monkeypatch, tmp_path, script.read_text(encoding="utf-8"),
                   recipe_title="Aguadito de Pollo", direct_preview=True, has_touch=True,
                   cover_image={"url": "/static/links-cover.png"}, setup_masters=library,
                   ingredients=ingredients)

