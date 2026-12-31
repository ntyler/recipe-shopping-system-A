"""New cookbook memberships inherit explicit restaurant links, never inferred matches."""

import pytest
from flask import session

from PushShoppingList.routes.recipe_routes import save_import_cookbook_assignment
from PushShoppingList.services import cookbook_service as books, menu_store_service as menus
from PushShoppingList.services import recipe_edit_service as editor
from test_mobile_cookbooks import cookbook_client, rules_app


@pytest.fixture
def linked_book(cookbook_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        menus.save_menu_store({"restaurants": [
            {"id": "cafe", "restaurant_name": "Harbor Cafe"},
            {"id": "bistro", "restaurant_name": "Harbor Bistro"},
        ]})
    banner = cookbook_client.get("/sections/cookbooks?view=cards&id=supper").json["banner"]
    assert cookbook_client.put(banner["restaurantUrl"], json=dict(restaurant_id="cafe", previous_id="")).status_code == 200
    return banner["restaurantUrl"]


def test_auto_assignment_is_per_cookbook_and_only_affects_future_additions(cookbook_client, linked_book, rules_app):
    client = cookbook_client
    assert client.get(linked_book).json["autoAssignRestaurant"] is True
    off = client.patch(linked_book, json=dict(previous_id="cafe", auto_assign=False)).json
    assert off["linkedId"] == "cafe" and off["autoAssignRestaurant"] is False
    banner = client.get("/sections/cookbooks?view=cards&id=supper").json["banner"]
    assert banner["autoAssignRestaurant"] is False
    other = linked_book.replace("supper", "bread")
    assert client.put(other, json=dict(restaurant_id="cafe", previous_id="")).json["autoAssignRestaurant"] is True

    # Explicit bulk assignment is independent of the preference.
    endpoint = banner["applyRestaurantUrl"] + "&id=cafe"
    revision = client.get(endpoint).json["revision"]
    applied = client.post(endpoint, json=dict(confirmed=True, revision=revision)).json
    assert applied["autoAssignRestaurant"] is False
    url = "https://example.com/dish2"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert editor.load_recipe_output_metadata("https://example.com/dish0")["restaurant_id"] == "cafe"
        assert editor.assign_editable_restaurant_to_recipe(url, "bistro")["ok"]
        original = editor.load_recipe_output_metadata(url)
        books.move_recipes_to_cookbook("supper", [url], source_cookbook_id="bread")
        assert editor.load_recipe_output_metadata(url) == original
        assert books.cookbook_recipe_record_for_url(url).get("restaurant_id") != "cafe"
        books.move_recipes_to_cookbook("bread", ["https://example.com/other"])
        assert books.cookbook_recipe_record_for_url("https://example.com/other")["restaurant_id"] == "cafe"

    preview = client.get(endpoint).json
    summary = preview["summary"]
    assert (summary["unchanged"], summary["total"]) == (2, 3)
    assert preview["unlinked"] == [
        dict(id=preview["unlinked"][0]["id"], name="Challah", section="", reason="replace",
             restaurant="Harbor Bistro", shared=False, entryOnly=False)
    ]
    assert client.patch(linked_book, json=dict(previous_id="cafe", auto_assign=True)).status_code == 200
    assert client.get(linked_book).json["autoAssignRestaurant"] is True
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        books.move_recipes_to_cookbook("supper", ["https://example.com/new"])
        assert books.cookbook_recipe_record_for_url("https://example.com/new")["restaurant_id"] == "cafe"
        assert editor.load_recipe_output_metadata(url) == original
    after = client.get(endpoint).json
    summary = after["summary"]
    assert (summary["unchanged"], summary["total"]) == (3, 4)
    assert after["unlinked"] == preview["unlinked"]


def test_auto_assignment_requires_current_link_and_preserves_opt_out(cookbook_client, linked_book):
    client = cookbook_client
    off = dict(previous_id="cafe", auto_assign=False)
    assert client.patch(linked_book.replace("user-a", "user-b"), json=off).status_code == 403
    assert client.patch(linked_book, json=dict(off, auto_assign="false")).status_code == 400
    assert client.patch(linked_book, json=dict(off, previous_id="")).status_code == 400
    assert client.patch(linked_book, json=off).status_code == 200
    client.delete(linked_book, json=dict(previous_id="cafe"))
    assert client.patch(linked_book, json=off).status_code == 409
    relinked = client.put(linked_book, json=dict(previous_id="", restaurant_id="bistro")).json
    assert relinked["linkedId"] == "bistro" and relinked["autoAssignRestaurant"] is False
    assert client.patch(linked_book, json=dict(off, auto_assign=True)).status_code == 409
    assert client.get(linked_book).json["autoAssignRestaurant"] is False


def test_move_inherits_only_for_new_members(cookbook_client, linked_book, rules_app):
    url = "https://example.com/dish2"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = books.find_cookbook(books.load_cookbooks(), "supper")["recipes"]
        original = editor.load_recipe_output_metadata(url)
    form = dict(cookbook_id="supper", source_cookbook_id="bread", recipe_urls=[url])
    assert cookbook_client.post("/api/cookbooks/move_recipes", data=form).json["ok"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        catalog = books.load_cookbooks()
        rows = books.find_cookbook(catalog, "supper")["recipes"]
        assert rows[:-1] == before and rows[-1]["restaurant_id"] == "cafe"
        assert not books.find_cookbook(catalog, "bread")["recipes"]
        assert editor.load_recipe_output_metadata(url) == dict(
            original, restaurant_id="cafe", explicit_restaurant_association=True)
        assert not editor.load_recipe_output_metadata(before[0]["url"]).get("restaurant_id")


def test_import_uses_current_link_and_preserves_individual_edits(cookbook_client, linked_book, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        selected = books.find_cookbook(books.load_cookbooks(), "supper")
    assert cookbook_client.put(linked_book, json=dict(restaurant_id="bistro", previous_id="cafe")).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        url = "https://example.com/menu?menu_item=chips"
        item = dict(source_url=url, restaurant_id="cafe", display_name="Chips", menu_price="$6.00",
                    menu_item_url=url, source_metadata={"restaurant_id": "cafe", "price": "$6.00"})
        editor.save_recipe_output(url, item)
        save_import_cookbook_assignment(url, item, selected)
        saved = editor.load_recipe_output_metadata(url)
        assert saved["restaurant_id"] == saved["source_metadata"]["restaurant_id"] == "bistro"
        assert saved["menu_item_url"] == url and saved["source_metadata"]["price"] == "$6.00"
        assert books.cookbook_recipe_record_for_url(url)["restaurant_id"] == "bistro"
        assert editor.assign_editable_restaurant_to_recipe(url, "cafe")["ok"]
        books.move_recipes_to_cookbook("supper", [url], overwrite_existing=True,
                                       insert_before_recipe_url="https://example.com/dish0")
        assert editor.load_recipe_output_metadata(url)["restaurant_id"] == "cafe"


def test_unlink_stops_future_inheritance_even_when_menu_matches(cookbook_client, linked_book, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"].append(dict(id="lunch", cookbook_id="supper", restaurant_id="cafe"))
        menus.save_menu_store(store)
        books.move_recipes_to_cookbook("supper", ["https://example.com/stub"])
        assert books.cookbook_recipe_record_for_url("https://example.com/stub")["restaurant_id"] == "cafe"
        assert editor.load_recipe_output_metadata("https://example.com/stub") is None
    automatic = cookbook_client.delete(linked_book, json=dict(previous_id="cafe")).json
    assert automatic["restaurantId"] == "cafe" and not automatic["linkedId"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        url = "https://example.com/dish2"
        books.move_recipes_to_cookbook("supper", [url])
        assert not editor.load_recipe_output_metadata(url).get("restaurant_id")
        assert not books.cookbook_recipe_record_for_url(url).get("restaurant_id")


def test_assignment_failure_restores_recipe_and_membership(linked_book, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        url = "https://example.com/dish2"
        before = books.load_cookbooks()
        saved = editor.load_recipe_output_metadata(url)

        def fail(_):
            raise OSError("Simulated write failure")

        monkeypatch.setattr(books, "save_cookbooks", fail)
        with pytest.raises(ValueError, match="No changes were kept"):
            books.move_recipes_to_cookbook("supper", [url])
        assert books.load_cookbooks() == before
        assert editor.load_recipe_output_metadata(url) == saved
