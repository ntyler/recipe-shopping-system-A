"""Related Recipes ranks only the current workspace, using the reader's category and choice data."""
from copy import deepcopy

import pytest

from PushShoppingList.services import related_recipes as rr
from test_mobile_recipes import recipe_client, rules_app


def link(name):
    return "https://menu.example.test/" + name


def recipe(name, **fields):
    return dict(source_url=link(name), display_name=name, **fields)


@pytest.fixture
def library(monkeypatch):
    rows, stored, calls = {}, [], []
    monkeypatch.setattr(rr.menu_store_service, "load_menu_store", rr.menu_store_service.empty_store)
    monkeypatch.setattr(rr.urls, "load_recipe_urls_for_owner", lambda user_id:
                        [link(n) for n in rows if n != "foreign"] + [link("a")] if user_id == "user" else [])
    monkeypatch.setattr(rr.recipe_edit_service, "recipe_output_index",
                        lambda: {rr.urls.normalize_recipe_url_key(link(name)): row for name, row in rows.items()})
    monkeypatch.setattr(rr.books, "load_cookbooks_raw_payload", lambda:
                        {"cookbooks": [{"name": "Holiday", "recipes": stored}]})

    def catalog(items, user_id):
        calls.append(user_id)
        carrots = {"id": 123, "name": "Carrots"}
        return {"by_id": {123: carrots}, "by_normalized_name": {"carrots": carrots, "carotte": carrots}}

    monkeypatch.setattr(rr.master, "ingredient_master_records_for_items", catalog)
    return rows, stored, calls


def test_editor_precedence_aliases_explanation_and_ownership(library):
    rows, stored, calls = library
    for i, name in enumerate(("a", "b", "foreign", "duplicate", "wrong-source")):
        rows[name] = recipe(name, ingredients=[{"ingredient": "carotte"}] if i else
                            [{"ingredient": "orange", "ingredient_id": "123", "buy_as": "salt"}],
                            cuisine="Mexican" if i else "", prep_time="10 min", recipe_notes=["private"])
        stored.append(dict(url=link(name), name=name, cuisine="🇵🇪 Peruvian" if i else "peruvian",
                           main_ingredient="Carrot" if i else "🥕 Carrots", meal_type="Appetizer",
                           dietary_preference="Vegan", cooking_method="One Pot", custom_categories=["Spicy"]))
    rows["wrong-source"]["source_url"] = link("b")
    rows["duplicate"]["canonical_url"] = link("a")
    before = deepcopy(rows)
    data = rr.recommendations(link("a"), "user")
    assert [row["title"] for row in data["related"]] == ["b"]
    row = data["related"][0]
    assert row["score"] == sum(row["points"].values()) == sum(rr.WEIGHTS.values()) == 100
    assert row["band"] == "Excellent"
    assert row["shared"]["ingredients"] == ["Carrots"] and row["cookbook"] == "Holiday"
    assert "private" not in str(data)
    assert calls == ["user"] and rows == before
    assert rr.recommendations(link("foreign"), "user")["related"] == []
    assert rr.recommendations(link("a"), "")["related"] == []
    assert calls == ["user"]


def test_no_spurious_matches_and_selected_bundles(library):
    rows, _, _ = library
    rows["a"] = recipe("a", ingredients=[dict(ingredient="cream", requirement_id="choice", original_is_default=True,
                            substitutions=[dict(ingredient=name, alternative_id="bundle") for name in ("lime", "cumin")])],
                       cuisine="Peruvian", meal_type="Starter")
    rows["b"] = recipe("b", ingredients=["cumin", "lime", "lime"], cuisine="peruvian", meal_type="Appetizer")
    rows["c"] = recipe("c", ingredients=[{"ingredient": "oil", "buy_as": "lime"}], cuisine="Peruvian",
                       meal_type="Appetizer")
    assert not rr.recommendations(link("a"), "user")["related"]
    req = rr.choices.ingredient_requirements(rows["a"])[0]["id"]
    matches = rr.recommendations(link("a"), "user", {req: "bundle"})["related"]
    assert [(r["title"], r["score"]) for r in matches] == [("b", 55)]
    assert matches[0]["shared"]["ingredients"] == ["cumin", "lime"]
    assert set(matches[0]["missing"]) == {"main", "tags", "method", "diet", "time"}
    for row in rows.values():
        row.update(main_ingredient="Misc", cooking_method="Unknown", ingredients=["water", "salt", "olive oil"],
                   tags=["Unclassified"], prep_time="10", dietary_preference="Vegan")
    assert not rr.recommendations(link("a"), "user")["related"]


def test_partial_coverage_ranking_ties_and_fallback(library):
    rows, _, _ = library
    for n in ["a", "z", "c", "b", "top"]:
        rows[n] = recipe(n, ingredients=["chicken", "lime", "cumin"] if n == "a" else ["lime", "cumin", "rice"],
                         main_ingredient="Chicken", cuisine="Peruvian", custom_tags=["hot","fast"] if n == "a" else ["hot"],
                         prep_time="10 min" if n == "a" else "25 min", rating=5 if n == "c" else 0, favorite=n == "z")
    rows["top"]["ingredients"] = rows["a"]["ingredients"]
    rows["partial"] = recipe("partial", ingredients=["chicken", "thyme", "rice", "carrots"],
                             main_ingredient="Chicken", cuisine="Peruvian", prep_time="10 min")
    results = rr.recommendations(link("a"), "user")["related"]
    assert [r["title"] for r in results] == ["top", "z", "c", "b"]
    assert results[0]["band"] == "Strong"
    assert results[1]["points"]["ingredients"] == 15
    assert 0 < results[1]["points"]["tags"] < 5
    assert results[1]["points"]["time"] == 3
    for name in ["top", "z", "c", "b"]:
        del rows[name]
    row, = rr.recommendations(link("a"), "user")["related"]
    assert row["score"] == 45 and row["band"] == "Partial"


def test_pairings_and_menu_identity_are_independent(library):
    rows, _, _ = library
    restaurant = dict(restaurant_id="r1", restaurant_name="North", restaurant_address="123 High St")
    rows["a"] = recipe("a", meal_type="Soup", cuisine="Peruvian", **restaurant)
    rows["b"] = recipe("b", meal_type="Salad", cuisine="Peruvian", menu_section="Salads",
                       menu_price_amount="12.50", menu_price_currency="USD", **restaurant)
    rows["c"] = recipe("c", meal_type="Soup", restaurant_name="NORTH", restaurant_address="123 high st")
    rows["d"] = recipe("d", meal_type="Bread", restaurant_name="North")
    rows["e"] = recipe("e", meal_type="Soup", restaurant_name="North", restaurant_id="r2")
    result = rr.recommendations(link("a"), "user")
    assert [r["title"] for r in result["pairings"]] == ["b", "d"]
    assert result["pairings"][0]["reasons"] == ["Salad with soup", "Peruvian"]
    menu = {r["title"]: r for r in result["restaurant"]["recipes"]}
    assert set(menu) == {"b", "c"}
    assert menu["b"]["price"] == "12.50 USD" and menu["b"]["section"] == "Salads"
    assert all("score" not in r for r in [*menu.values(), *result["pairings"]])
    assert not rr.recommendations(link("d"), "user")["restaurant"]["available"]
    rows["e"]["restaurant_address"] = "123 High St"
    assert not rr.recommendations(link("c"), "user")["restaurant"]["available"]


def test_menu_association_record_identity_and_owner(library, monkeypatch):
    rows, _, _ = library
    monkeypatch.setattr(rr.menu_store_service, "load_menu_store", lambda: {
        "restaurants": [{"id": "live", "restaurant_name": "Current name"},
                        {"id": "old", "merged_into": "live"}, {"id": "closed", "archived_at": "yesterday"}],
        "menus": [{"id": "menu1", "restaurant_id": "live"}],
    })
    rows["a"] = recipe("a", restaurant_id="live", restaurant_name="Former name")
    rows["b"] = recipe("b", menu_id="menu1", recipe_record_url=link("b"))
    rows["b"]["source_url"] = link("a")
    rows["c"] = recipe("c", restaurant_id="old")
    rows["d"] = recipe("d", restaurant_id="live", owner_user_id="someone-else")
    rows["e"] = recipe("e", restaurant_id="closed")
    data = rr.recommendations(link("a"), "user")["restaurant"]
    assert data["name"] == "Current name"
    assert [r["title"] for r in data["recipes"]] == ["b", "c"]


def test_recommendations_and_reviews_are_private_and_scoped(recipe_client, monkeypatch):
    endpoint = "/api/recipe_preview/related"
    payload = {"url": "https://example.com/dish0", "recommendations": True, "tags": []}
    assert recipe_client.post(endpoint + "?viewer_user_id=user-b", json=payload).status_code == 403
    response = recipe_client.post(endpoint + "?viewer_user_id=user-a", json=payload)
    assert response.cache_control.private and response.cache_control.no_store
    assert len(response.json["pairings"]) == 7
    assert not response.json["related"]
    assert recipe_client.post(endpoint+"?viewer_user_id=user-a",
                              json=dict(payload, ingredient_option_selections=["bad"])).status_code == 400
    url = "https://example.com/dish1"
    post = endpoint + "/reviews?viewer_user_id="
    body = dict(urls=[url, "https://example.com/other"])
    assert recipe_client.post(post + "user-b", json=body).status_code == 403
    assert recipe_client.post(post + "user-a", json={"urls": [url]*13}).status_code == 400
    monkeypatch.setattr(rr.recipe_edit_service, "recipe_output_index",
                        lambda: {rr.urls.normalize_recipe_url_key(url): dict(source_url=url, ingredients=["citric acid"])})
    response = recipe_client.post(post + "user-a", json=body)
    assert response.cache_control.private and response.cache_control.no_store
    assert response.json["reviews"] == {url: "confirmed_conflict"}
