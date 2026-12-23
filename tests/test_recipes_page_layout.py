from pathlib import Path

from PushShoppingList.routes import main_routes


ROOT = Path(__file__).resolve().parents[1]


def read_text(relative_path):
    return (ROOT / relative_path).read_text(encoding="utf-8")


def recipes_page_markup():
    template = read_text("PushShoppingList/templates/sections/app_workspaces.html")
    start = template.index('<section id="recipesPage"')
    end = template.index('<section id="menusPage"')
    return template[start:end]


def test_recipes_page_has_a_single_lazy_collection():
    shell = recipes_page_markup()
    library = read_text("PushShoppingList/templates/sections/current_recipe_url_log.html")
    assert 'data-lazy-section="current-recipes"' in shell
    assert "recipe_preview_rows" not in shell
    assert "Manage full collection" not in shell + library
    assert "app-recipes-suggestions-banner" not in shell
    assert library.count("data-library-card") == 1
    assert library.index('class="rl-toolbar"') < library.index('class="rl-grid"')
    assert 'class="rl-pagination"' in library
    assert 'data-action="discover"' in library


def test_recipes_page_preserves_real_actions_and_recipe_metadata():
    library = read_text("PushShoppingList/templates/sections/current_recipe_url_log.html")
    script = read_text("PushShoppingList/static/js/recipe-library.js")
    assert 'onclick="return createNewRecipe(this)"' in library
    assert 'openRecipeEditPageFromMenu(this, event)' in library
    assert 'img.loading = "lazy"' in script
    assert 'img.srcset = row.srcset' in script
    assert 'data-recipe-browse-search' in library
    assert 'data-recipe-favorite' in library
    assert 'toggleRecipeFavorite(this,event)' in library
    assert 'shell.svg_icon("heart")' in library
    assert "data-star" in library
    assert "data-time" in library
    assert "data-energy" in library
    assert 'data-menu="book"' in library
    assert "data-category" in library
    assert "Time TBD" not in library


def test_recipe_preview_link_opens_its_visible_parent_workspace():
    script = read_text("PushShoppingList/static/js/app.js")
    function_start = script.index("function jumpToRecipeViewRecipe")
    function_end = script.index("function jumpToCurrentRecipeLog", function_start)
    jump_function = script[function_start:function_end]

    assert 'document.getElementById("shoppingListsPage")' in jump_function
    assert 'openAppPage("shoppingListsPage", {' in jump_function
    assert 'lazySection: "recipe-view"' in jump_function
    assert 'loadLazySection("recipe-view")' in jump_function


def test_recipes_page_uses_shared_theme_and_responsive_columns():
    css = read_text("PushShoppingList/static/css/recipe-library.css")
    assert "var(--app-surface)" in css
    assert "var(--app-text-strong)" in css
    assert "repeat(auto-fill" in css
    assert "@container library" in css
    assert ".rl-list .rl-grid" in css
    assert ".rl-menu:not(:popover-open)" in css


def test_recipe_collection_breakdown_is_exclusive_and_truthful():
    recipes = [
        {"url": "manual://weeknight-pasta"},
        {"url": "https://example.test/ai-recipe"},
        {"url": "https://example.test/imported-recipe"},
    ]
    records = {
        "manual://weeknight-pasta": {"ai_inferred": True},
        "https://example.test/ai-recipe": {"source_type": "menu_item_inferred"},
        "https://example.test/imported-recipe": {"source_type": "url"},
    }

    assert main_routes.recipe_collection_breakdown(recipes, records) == {
        "created_by_you": 1,
        "ai_inferred": 1,
        "imported": 1,
    }


def test_top_ingredients_count_each_recipe_only_once():
    recipes = [
        {"url": "recipe://one"},
        {"url": "recipe://two"},
    ]
    ingredient_data = {
        "recipe://one": {"ingredients": ["garlic", "Chicken", "garlic"]},
        "recipe://two": {"ingredients": ["Garlic", "tomatoes"]},
    }

    assert main_routes.recipe_top_ingredient_rows(recipes, ingredient_data) == [
        {"name": "Garlic", "recipe_count": 2},
        {"name": "Chicken", "recipe_count": 1},
        {"name": "Tomatoes", "recipe_count": 1},
    ]


def test_recipe_preview_time_adds_units_only_when_missing():
    assert main_routes.recipe_preview_time_label({"total_time": "55"}) == "55 min"
    assert main_routes.recipe_preview_time_label({"cook_time": "1 hr 20 min"}) == "1 hr 20 min"
    assert main_routes.recipe_preview_time_label({}) == "Time TBD"
