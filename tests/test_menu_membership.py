"""Menu dish cards use saved recipes and the same cart and schedules as Cookbooks."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import session

from PushShoppingList.routes import menu_routes
from PushShoppingList.services import cookbook_service as books, menu_store_service as menus, recipe_edit_service as editor
from PushShoppingList.services import recipe_library_cart, recipe_library_plan, recipe_url_service as urls
from PushShoppingList.services import shopping_list_service as shopping
from PushShoppingList.services.recipe_extract_service import menu_item_source_url
from test_cookbook_membership import URLS, collection, library, recipe_client, reviewed, rules_app, scheduled_library
from test_ingredient_image_lightbox import run_browser
from test_ingredient_options import buttermilk_requirement
from test_recipe_library_cart import change

API = "/api/menus/membership?viewer_user_id="
LINKS = "/menus/lunch?view=recipe-links&viewer_user_id="
SOURCE = "https://example.com/lunch"


def staged_url(item, menu="lunch"):
    return menu_item_source_url(SOURCE, "Lemon tart", 0, menu_id=menu, menu_item_id=item, menu_section_id="dessert")


def save_dish(url, **extra):
    editor.save_recipe_output(url, dict(source_url=url, recipe_title="Lemon tart", servings="2",
                                        ingredients=[dict(ingredient="lemon", unit="piece", quantity="1")],
                                        instructions=["Slice the lemon."], **extra))
    urls.add_recipe_urls([url])


@pytest.fixture
def dishes(collection, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        names = ["Papas a la Huancaína", "Potato salad", "Potato salad", "Garden salad",
                 "Garden salad", "Lemon tart", "Chocolate tart", "Caramel tart"]
        links = [*URLS[:4], URLS[3] + "/", "", "", "https://example.com/menu-only"]
        menus.save_menu_store({
            "restaurants": [dict(id="cafe", restaurant_name="Test Cafe")],
            "menus": [dict(id="lunch", menu_title="Lunch", restaurant_id="cafe", source_url=SOURCE,
                           source_type="imported_menu")],
            "sections": [dict(menu_id="lunch", id=key, section_name=name, display_order=i)
                         for i, (key, name) in enumerate([("s", "Starters"), ("dessert", "Desserts")])],
            "items": [dict(menu_id="lunch", id=f"i{i}", display_order=i, menu_section_id="s" if i < 4 else "dessert",
                           item_name=name, recipe_url=links[i], menu_price=f"${10+i}.50", is_spicy=i == 0,
                           menu_description="Tender potatoes in a creamy sauce." if i == 0 else "",
                           menu_order_url=f"https://example.com/order{i}") for i, name in enumerate(names)],
        })
        editor.save_recipe_output(URLS[0], dict(editor.load_recipe_output_metadata(URLS[0]), ai_inferred=True))
        save_dish(links[-1], needs_ai_recipe=True, recipe_status="stub")
        save_dish(staged_url("i5", menu="another"))
        link = staged_url("i6")
        save_dish(link, source_type="menu_item_inferred")
        editor.save_recipe_output(link, dict(editor.load_recipe_output_metadata(link),
                                             ingredients=[buttermilk_requirement()]))
        shopping.save_recipe_option_selections(link, {"ingredient-buttermilk": "milk-lemon"})
    # Keep the real submission, progress template and re-entry flow. No external AI or PDF work.
    def generate(source, sections, **kwargs):
        selected = [dish["menu_item_id"] for section in sections for dish in section["items"]]
        assert selected == ["i5"]
        return {"recipes": [dict(ok=True, source_url=staged_url("i5"), recipe_title="Lemon tart")]}

    def commit(result, cookbook, **kwargs):
        link = result["recipes"][0]["source_url"]
        save_dish(link)
        return {"ok": True, "committed_recipe_urls": [link], "committed_count": 1}

    monkeypatch.setattr(menu_routes, "require_admin_for_menu_import", lambda **_: None)
    monkeypatch.setattr(menu_routes, "build_menu_extract_result_from_items", generate)
    monkeypatch.setattr(menu_routes, "commit_menu_import_result", commit)
    return collection


def test_menu_membership_scope_and_projection(dishes, rules_app, monkeypatch):
    data = dict(urls=URLS[:4] + [URLS[0] + "/", staged_url("i6"), "https://example.com/menu-only"])
    assert dishes.post(API + "user-b", json=data).status_code == 403
    assert dishes.post(API + "user-a", json={"urls": [URLS[0]] * 25}).status_code == 400
    assert dishes.get(LINKS + "user-b").status_code == 403
    links = dishes.get(LINKS + "user-a")
    assert links.cache_control.private and links.cache_control.no_store
    assert links.json["links"]["i4"] == URLS[3]
    assert "i5" not in links.json["links"]
    assert links.json["links"]["i6"] == staged_url("i6")
    cart = Mock(wraps=recipe_library_cart.status)
    plan = Mock(wraps=recipe_library_plan.membership)
    monkeypatch.setattr(recipe_library_cart, "status", cart)
    monkeypatch.setattr(recipe_library_plan, "membership", plan)
    response = dishes.post(API + "user-a", json=data)
    assert response.cache_control.private and response.cache_control.no_store
    values = response.json["recipes"]
    assert values[URLS[0]] == values[URLS[0] + "/"]
    assert values[URLS[0]]["ai_inferred"] and values[staged_url("i6")]["ai_inferred"]
    assert not values[URLS[1]]["ai_inferred"]
    assert values[staged_url("i6")]["has_ingredients"]
    assert values["https://example.com/menu-only"] is None
    assert values[URLS[3]]["cart"]["quantity"] == 1.5
    assert len(cart.call_args.args[0]) == 5
    cart.assert_called_once()
    plan.assert_called_once()
    assert b"Pack extra sauce" not in response.data and b"potatoes" not in response.data
    other = rules_app.test_client()
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert not any(other.post(API + "user-b", json=data).json["recipes"].values())
    assert other.get(LINKS + "user-b").status_code == 404


def test_import_links_require_a_unique_identity(dishes, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        catalog = books.load_cookbooks()
        recipe = next(item for book in catalog["cookbooks"] for item in book["recipes"]
                      if item["url"] == URLS[5])
        recipe.update(menu_id="lunch", menu_item_id="i5")
        books.save_cookbooks(catalog)
    assert dishes.get(LINKS + "user-a").json["links"]["i5"] == URLS[5]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        save_dish(staged_url("i5"))
        save_dish(staged_url("i3"))
    links = dishes.get(LINKS + "user-a").json["links"]
    assert "i5" not in links  # Two distinct saved recipes claim the same dish.
    assert links["i3"] == URLS[3]  # An explicit recipe link takes priority.


@pytest.mark.parametrize("flags", [dict(owner_user_id="user-b"), dict(deleted_at="2026-01-01"),
                                   dict(archived_at="2026-01-01"), dict(source_type="menu_item_stub")])
def test_menu_excludes_unavailable_recipes(dishes, rules_app, flags):
    url = staged_url("i6")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        save_dish(url, **flags)
    assert dishes.post(API + "user-a", json={"urls": [url]}).json["recipes"][url] is None


def test_menu_saved_choice_and_manual_item(dishes, rules_app):
    url = dishes.get(LINKS + "user-a").json["links"]["i6"]
    state = dishes.post(API + "user-a", json={"urls": [url]}).json["recipes"][url]
    assert state["has_choices"] and not state["cart"]["direct"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.add_items(["lemon juice"])
    change(dishes, dict(url=state["url"], action="add", quantity=1))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        items = shopping.load_items()
        assert "lemon juice" in items and "buttermilk" not in items
        assert shopping.load_recipe_option_selections(url) == {"ingredient-buttermilk": "milk-lemon"}
    change(dishes, dict(url=url, action="remove"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert "lemon juice" in shopping.load_items()


def test_menu_actions(dishes, rules_app):
    cookie = dishes.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_membership.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []


def test_scoped_menu_checks_and_moves(dishes, rules_app):
    body = dict(menu_key="menu:lunch", urls=[URLS[0], URLS[4], staged_url("i6")])
    checked = dishes.post(API + "user-a", json=body).json["recipes"]
    assert checked[URLS[0]] and checked[staged_url("i6")] and checked[URLS[4]] is None
    scoped = dishes.post(API + "user-a", json=dict(body, menu_key="book:supper")).json["recipes"]
    assert scoped[URLS[0]] and scoped[staged_url("i6")] is None
    assert not any(dishes.post(API + "user-a", json=dict(body, menu_key="menu:missing")).json["recipes"].values())
    assert dishes.post(API + "user-a", json=dict(body, menu_key=[])).status_code == 400
    move = "/api/cookbooks/move_recipes"
    form = dict(source_menu_key="menu:lunch", cookbook_id="soups", viewer_user_id="user-a",
                recipe_urls=body["urls"])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        initial = books.load_cookbooks()
        store = menus.load_menu_store()
    assert dishes.post(move, data=form).status_code == 400
    form["recipe_urls"] = [URLS[0], staged_url("i6")]
    assert dishes.post(move, data=dict(form, viewer_user_id="user-b")).status_code == 403
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert books.load_cookbooks() == initial
    assert dishes.post(move, data=form).json["ok"]
    assert not dishes.post(move, data=dict(form, overwrite_existing="1")).json["ok"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        now = books.load_cookbooks()
        assert menus.load_menu_store() == store
        assert books.find_cookbook(now, "supper") == books.find_cookbook(initial, "supper")
        assert [row["url"] for row in books.find_cookbook(now, "soups")["recipes"]] == [URLS[4], *form["recipe_urls"]]
    assert dishes.get(LINKS + "user-a").json["links"]["i6"] == staged_url("i6")


def test_menu_selection(dishes, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"].append(dict(id="greens", menu_title="Vegetables", restaurant_id="cafe"))
        store["sections"].append(dict(menu_id="greens", id="veg", section_name="Fresh"))
        links = []
        for i in range(56):
            url = f"https://example.com/greens{i}"
            name = f"Garden salad {i}" if i < 53 else f"Soup {i}"
            editor.save_recipe_output(url, dict(source_url=url, recipe_title=name,
                                                 ingredients=[{"ingredient": "potato", "quantity": "1"}]))
            links.append(url)
            store["items"].append(dict(menu_id="greens", id=f"g{i}", display_order=i, menu_section_id="veg",
                                       item_name=name, recipe_url=url, menu_price="$9"))
        urls.add_recipe_urls(links)
        menus.save_menu_store(store)
    cookie = dishes.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_selection.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
