"""A comparison is a private, read-only projection of two saved menus."""
import json
from pathlib import Path

from flask import session

from PushShoppingList.services import menu_comparison_service as diff, menu_store_service as menus
from PushShoppingList.services.menu_studio_service import saved_draft
from PushShoppingList.services.menu_thumbnail_service import preview_document
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_menu_thumbnails import HEADERS, STUDIO, card, save_design
from test_mobile_cookbooks import cookbook_client, rules_app


def dish(name, category="Main", price="$10", recipe="", description=""):
    return dict(name=name, key=diff.fold(name), category=category, group=diff.fold(category), code="",
                price=price, recipe=recipe, spicy=False, estimate=False, description=description,
                text=diff.fold(description))


def test_matching_handles_moves_repeated_names_and_manual_renames():
    old = [dish("Soup", "Lunch"), dish("Soup", "Dinner"), dish("Trout", recipe="id"),
           dish("Mint tea"), dish("Bread"), dish("Carrot cake")]
    new = [dish("Baked trout", "Lunch", "$13.50", "id", "Served with lemon"),
           dish("Soup", "Dinner", "$8"), dish("Soup", "Lunch", "10.00"),
           dish("Mint tea", "Drinks"), dish("Tart"), dish("Carrot cakes")]
    changes = diff.content_changes(old, new, [], [])
    assert [c["kind"] for c in changes] == ["decrease", "increase", "renamed", "category", "description",
                                           "category", "removed", "review", "added"]
    assert changes[0]["percent"] == "-20.0%" and changes[1]["percent"] == "+35.0%"
    assert diff._price("$0", "$8") == ("increase", None)
    assert diff._price("€10", "$15") == ("price", None)
    assert diff._price("Market price", "$15") == ("price", None)
    assert not diff.content_changes(new, new[::-1], [], [])


def test_no_style_noise_or_private_artwork_in_results():
    old = dict(theme="source", font="source", brand=dict(body="Georgia", logo="data:secret", showLogo=True))
    new = dict(old, brand=dict(body="Arial", logo="data:replacement"))
    changes = diff.metadata_changes(old, new)
    assert {row["name"] for row in changes} == {"Logo", "Body font"}
    assert all(row["kind"] == "design" for row in changes)
    assert "data:" not in json.dumps(changes)
    assert not diff.metadata_changes(old, dict(old, model="other", mode="design"))


def versions(client, app):
    first = save_design(client)
    with app.test_request_context("/"):
        session["user_id"] = "user-a"
        draft = saved_draft(menus.get_menu(first["id"]))
    draft["theme"] = "parchment"
    rows = draft["dishes"]
    rows[0].update(name="House potatoes", description="Yellow peppers and a creamy cheese sauce")
    rows[1]["price"] = "$6"
    rows[2]["section"] = "Mains"
    rows.pop(3)
    fish = rows.pop()
    fish["price"] = "$35"
    rows.insert(4, fish)
    rows.append(dict(fish, name="Mushroom pie", price="$18"))
    result = client.post(STUDIO + "save", json={"draft":draft}, headers=HEADERS)
    assert result.status_code == 200, result.json
    second = result.json
    with app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"] = [m for m in store["menus"] if m["id"] in (first["id"], second["id"])]
        for i, record in enumerate(store["menus"]):
            record["created_at"] = record["updated_at"] = f"2026-12-{15+i}T18:00:00Z"
            record["version_name"] = ["Original", "Winter Edition"][i]
        menus.save_menu_store(store)
    return first["id"], second["id"]


def test_comparison_api_and_print_locations(menu_client, rules_app):
    first, second = versions(menu_client, rules_app)
    left, right = card(menu_client, first), card(menu_client, second)
    url = left["compare"]
    params = dict(other=second, v=left["preview"].split("v=")[1], other_v=right["preview"].split("v=")[1])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        initial = menus.load_menu_store()
    response = menu_client.get(url, query_string=params)
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    changes = {c["kind"]:c for c in response.json["changes"]}
    assert {"increase", "decrease", "category", "added", "removed", "description", "renamed", "design"} <= changes.keys()
    fish = changes["increase"]
    assert fish["left"]["page"] == 2 and fish["right"]["page"] == 1 and fish["percent"] == "+25.0%"
    assert changes["added"]["left"] is None and changes["removed"]["right"] is None
    for change in changes.values():
        for anchor in (change["left"], change["right"]):
            if anchor:
                assert all(0 <= n <= 1 for n in anchor["box"])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert initial == menus.load_menu_store()
        detail = menus.get_menu(first)
        content, layout = preview_document(detail, params["v"], "")
        existing_pdf = diff._pdf_positions(content, diff.dishes(detail))
        assert existing_pdf[-1]["page"] == layout[-1]["page"] == 2
        assert abs(existing_pdf[-1]["price"][1] - layout[-1]["price"][1]) < .025
    assert menu_client.get(url, query_string=dict(params, v="old")).status_code == 409
    assert menu_client.get(url, query_string=dict(params, other="missing")).status_code == 404
    other = rules_app.test_client()
    with other.session_transaction() as user:
        user["user_id"] = "user-b"
    assert other.get(url, query_string=params).status_code == 404


def test_comparison_browser(menu_client, rules_app):
    versions(menu_client, rules_app)
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_comparison.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=360)
    assert result["errors"] == []
