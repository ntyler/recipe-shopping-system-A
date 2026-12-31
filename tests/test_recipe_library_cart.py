import json
from datetime import datetime, timezone
from pathlib import Path
from flask import session

from PushShoppingList.services import recipe_ingredient_service as ingredients
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import meal_plan_shopping_service as plans
from PushShoppingList.services import pantry_service as pantry
from PushShoppingList.services import recipe_url_service as urls
from PushShoppingList.services import shopping_list_service as shopping
from PushShoppingList.services import shopping_workspace
from PushShoppingList.services.recipe_preview_history_service import reverse_shopping_action
from test_recipe_library_servings import library, recipe_client, reviewed, rules_app, URL
from test_ingredient_image_lightbox import run_browser
from test_recipe_library_index import cards as library_cards


CART = "/api/recipe-library/cart"
OTHER = "https://example.com/dish1"


def change(client, *recipes):
    payload = dict(recipes=recipes)
    response = client.post(CART + "/review", json=payload)
    assert response.status_code == 200, response.get_json()
    payload["token"] = response.get_json()["token"]
    saved = client.post(CART + "/apply", json=payload)
    assert saved.status_code == 200, saved.get_json()
    return saved.get_json()


def test_cart_review_add_adjust_remove_and_history(rules_app, library):
    requests = [dict(url=URL, action="add", quantity=2), dict(url=OTHER, action="add")]
    response = library.post(CART + "/review", json=dict(recipes=requests))
    assert response.status_code == 200, response.get_json()
    review = response.get_json()
    assert review["added"] == 3
    assert {line["name"] for line in review["lines"]} == {"potato", "crema", "milk"}
    assert next(line for line in review["lines"] if line["name"] == "potato")["need"].startswith("12")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not shopping.load_items()
        original = edit.load_recipe_output_metadata(URL)
    added = change(library, *requests)
    assert library.post(CART + "/apply", json=dict(recipes=requests, token=review["token"])).status_code == 409
    assert library.get(CART).get_json()["recipes"][URL]["direct"]
    adjusted = change(library, dict(url=URL, action="adjust", quantity=0.5))
    assert adjusted["changes"][0]["servings"] == "2 servings"
    removed = change(library, dict(url=URL, action="remove"))
    assert not library.get(CART).get_json()["recipes"][URL]["direct"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert set(shopping.load_items()) == {"potato", "milk"}
        assert URL in urls.load_recipe_urls()
        assert edit.load_recipe_output_metadata(URL) == original
        for operation in [removed, adjusted, added]:
            reverse_shopping_action(dict(operation_id=operation["operation_id"], direction="undo"))
        assert shopping.load_items() == []
        reverse_shopping_action(dict(operation_id=added["operation_id"], direction="redo"))
        assert set(shopping.load_items()) == {"potato", "milk", "crema"}


def test_plain_manual_line_survives_removing_two_overlapping_recipes(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "crema (extra)"])
    change(library, dict(url=URL, action="add"))
    change(library, dict(url=OTHER, action="add"))
    change(library, dict(url=URL, action="remove"))
    change(library, dict(url=OTHER, action="remove"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["potato", "crema (extra)"]


def test_cleared_recipe_does_not_return_with_a_shared_ingredient(rules_app, library):
    change(library, dict(url=URL, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items([])
    projection = change(library, dict(url=OTHER, action="add"))
    assert next(line for line in projection["lines"] if line["name"] == "potato")["need"] == "4"
    assert not library.get(CART).get_json()["recipes"][URL]["direct"]


def test_cart_scope_and_stale_review(rules_app, library):
    request = dict(recipes=[dict(url=URL, action="add")])
    review = library.post(CART + "/review", json=request).get_json()
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.add_items(["bread"])
    assert library.post(CART + "/apply", json=dict(request, token=review["token"])).status_code == 409
    with library.session_transaction() as user:
        user["user_id"] = "user-b"
    assert library.post(CART + "/review", json=request).status_code == 404
    assert not library.get(CART).get_json()["recipes"]


def test_direct_remove_keeps_manual_and_planned_contributions(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "crema"])
        manual = dict(id="by-hand", recipe_url="", recipe_name="Added by you", added_by_user=True,
                      items=[dict(id="extra", name="crema", quantity="1 cup")])
        meal = dict(id="dinner", recipe_url=URL, recipe_name="Papas", servings=1,
                    items=[dict(id="planned", name="potato", quantity="2")])
        document = dict(lists=[dict(id="current", name="Current", checked={}, contributions=[manual, meal])])
        plans._save(document)
    status = library.get(CART).get_json()["recipes"][URL]
    assert status["planned"] and not status["direct"]
    projection = change(library, dict(url=URL, action="add"))
    assert {line["name"]:line["need"] for line in projection["lines"]} == {"potato":"6", "crema":"2 cups"}
    potato = next(line for line in projection["lines"] if line["name"] == "potato")
    assert {s["planned"] for s in potato["sources"]} == {True, False}
    crema = next(line for line in projection["lines"] if line["name"] == "crema")
    assert [s["quantity"] for s in crema["sources"]] == ["1 cup"]
    change(library, dict(url=URL, action="remove"))
    status = library.get(CART).get_json()["recipes"][URL]
    assert status["planned"] and not status["direct"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["potato", "crema"]
        assert plans.load_shopping_plans() == document


def test_library_includes_older_cookbook_entries_without_registration(rules_app, library):
    from PushShoppingList.services.openai_usage_service import record_app_activity
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls.remove_recipe_url(URL)
        event = record_app_activity("recipe-import", metadata={"recipeUrl": URL})
    collection = library_cards(library.get("/recipes"))
    assert len(collection) == 14
    assert next(card for card in collection if card["url"] == URL)["imported"] == event["createdAt"]
    cards = library.get("/sections/current-recipes?view=cards").get_json()["cards"]
    assert len(cards) == 14
    assert next(card for card in cards if card["url"] == URL)["book"] == "Pisco Mar"
    order = library.post("/api/recipe_urls/reorder", json={"urls": [URL, OTHER]}).get_json()["urls"]
    assert order[0] == URL
    assert not library.get(CART).get_json()["recipes"][URL]["direct"]
    change(library, dict(url=URL, action="add"))
    assert library.get(CART).get_json()["recipes"][URL]["direct"]


def _mixed_cart_recipe(rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        data = ingredients.load_recipe_ingredients()
        data[urls.normalize_recipe_url_key(OTHER)]["library_imported_at"] = datetime.now(timezone.utc).isoformat()
        ingredients.save_recipe_ingredients(data)
        # Exercise uncertain units, covered stock and ordinary purchases in one dialog.
        url = "https://example.com/dish5"
        urls.save_recipe_url_name(url, "Vuelve a la Vida")
        edit.save_recipe_output(url, dict(edit.load_recipe_output_metadata(url),
            recipe_title="Vuelve a la Vida", display_name="Vuelve a la Vida", servings="8 servings",
            cover_image={"url": "/static/images/ai-pantry-home-hero.png"},
            ingredients=[
                dict(ingredient="Onion", quantity="1/4", unit="cup"),
                dict(ingredient="Shrimp", quantity="4", unit="ounce"),
                dict(ingredient="Calamari rings", quantity="4", unit="ounce"),
                dict(ingredient="Lemon juice", quantity="1", unit="cup"),
                dict(ingredient="Fresh orange juice", quantity="2", unit="cup"),
                dict(ingredient="Salt", quantity="1", unit="teaspoon"),
            ]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name=name, quantity=2, unit=unit))
            for name, unit in [("onion","each"), ("shrimp","cup"), ("calamari rings","each"), ("salt","tablespoon")]
        ]))
    return url


def test_library_cart_browser(rules_app, library):
    _mixed_cart_recipe(rules_app)
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_library_cart.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []


def test_cart_preferences_follow_account_and_recipe(rules_app, library):
    def load(client, url=URL):
        return client.get(CART, query_string=dict(recipe_url=url)).get_json()

    def device(user):
        client = rules_app.test_client()
        with client.session_transaction() as state:
            state["user_id"] = user
        return client

    tablet, other = device("user-a"), device("user-b")
    initial = load(library)
    assert initial["reset_preferences"] == {}
    headers = {"X-CSRF-Token": initial["quantity_csrf"]}
    endpoint = CART + "/preferences"
    checks = [["a" * 32, "changed"], ["b" * 32, "removed"]]
    body = dict(url=URL, changes=dict(expanded=["added"], selected=checks))
    assert library.post(endpoint, json=body).status_code == 403
    assert library.post(endpoint + "?viewer_user_id=user-b", json=body, headers=headers).status_code == 403
    for invalid in ({"expanded":["bad"]}, {"selected":[["bad", "added"]]},
                    {"selected":[["c" * 32, "other"]]}, {"selected":checks * 2}, {"user_id":"user-b"}):
        assert library.post(endpoint, json=dict(url=URL, changes=invalid), headers=headers).status_code == 400
    assert library.post(endpoint, json=body, headers=headers).status_code == 200
    assert load(tablet)["reset_preferences"] == body["changes"]
    assert load(tablet, URL + "/")["reset_preferences"] == body["changes"]
    assert load(tablet, OTHER)["reset_preferences"] == {}
    assert load(other)["reset_preferences"] == {}
    params = {"recipe_url": URL + "/"}
    snapshot = tablet.get(endpoint, query_string=params)
    assert snapshot.json == dict(ok=True, reset_preferences=body["changes"])
    assert snapshot.cache_control.private and snapshot.cache_control.no_store
    assert tablet.get(endpoint, query_string=dict(params, viewer_user_id="user-b")).status_code == 403
    assert tablet.get(endpoint).status_code == 400
    assert other.get(endpoint, query_string=params).json["reset_preferences"] == {}
    assert tablet.get(endpoint, query_string=dict(recipe_url=OTHER)).json["reset_preferences"] == {}
    conditional = {"If-None-Match": snapshot.headers["ETag"]}
    unchanged = tablet.get(endpoint, query_string=params, headers=conditional)
    assert unchanged.status_code == 304 and not unchanged.data
    # An old browser's defaults cannot replace a newer choice, including a clear.
    cleared = tablet.post(endpoint, json=dict(url=URL, changes=dict(selected=[])),
                          headers={"X-CSRF-Token":load(tablet)["quantity_csrf"]})
    assert cleared.status_code == 200
    fresh = library.get(endpoint, query_string=params, headers=conditional)
    assert fresh.json["reset_preferences"]["selected"] == []
    assert fresh.headers["ETag"] != snapshot.headers["ETag"]
    assert library.post(endpoint, json=dict(url=URL, defaults=body["changes"]), headers=headers).status_code == 200
    assert load(library)["reset_preferences"] == dict(expanded=["added"], selected=[])
    assert library.post(endpoint, json=dict(url=URL, changes=dict(expanded=[])), headers=headers).status_code == 200
    assert load(tablet)["reset_preferences"] == dict(expanded=[], selected=[])
    assert not load(library)["cart"]["direct"]


def test_combined_cart_preferences_follow_account_and_recipe_set(rules_app, library):
    def preview(*urls, skipped=()):
        payload = dict(recipes=[dict(url=url, action="add") for url in urls],
                       include_reset_preferences=True, skipped_urls=list(skipped))
        response = library.post(CART + "/review", json=payload)
        assert response.status_code == 200, response.json
        return response.json

    initial = preview(URL, OTHER)
    scope = dict(preview_id=initial["preview_id"])
    assert preview(OTHER, URL)["preview_id"] == initial["preview_id"]
    assert preview(OTHER, skipped=[URL + "/"])["preview_id"] == initial["preview_id"]
    endpoint = CART + "/preferences"
    before = library.get(endpoint, query_string=scope)
    assert before.json == dict(ok=True, reset_preferences={})
    headers = {"X-CSRF-Token": initial["quantity_csrf"]}
    first, second = "a" * 32, "b" * 32
    body = dict(scope, changes=dict(open_rows=[first]), base=dict(open_rows=[]))
    assert library.post(endpoint, json=body).status_code == 403
    for invalid in (dict(url=URL), dict(preview_id="bad"), dict(changes=dict(selected=[])),
                    dict(defaults=dict(open_rows=[]))):
        assert library.post(endpoint, json={**body, **invalid}, headers=headers).status_code == 400
    for invalid in (dict(recipe_url=URL), dict(cart_revision="bad"), dict(preview_id="bad")):
        assert library.get(endpoint, query_string={**scope, **invalid}).status_code == 400
    # Two devices start from the same closed rows and expand different sections.
    for row in (first, second):
        body["changes"]["open_rows"] = [row]
        assert library.post(endpoint, json=body, headers=headers).status_code == 200
    fresh = library.get(endpoint, query_string=scope, headers={"If-None-Match": before.headers["ETag"]})
    assert fresh.json == dict(ok=True, reset_preferences=dict(open_rows=[first, second]))
    assert fresh.cache_control.private and fresh.cache_control.no_store
    assert preview(OTHER, URL)["reset_preferences"] == fresh.json["reset_preferences"]
    assert preview(URL, "https://example.com/dish2")["reset_preferences"] == {}
    assert preview(URL)["reset_preferences"] == {}
    other = rules_app.test_client()
    with other.session_transaction() as state:
        state["user_id"] = "user-b"
    assert other.get(endpoint, query_string=scope).json["reset_preferences"] == {}


def test_combined_cart_scroll_is_temporary_and_scoped(rules_app, library, monkeypatch):
    from PushShoppingList.services import recipe_cart_preferences as preferences

    def preview(*urls):
        return library.post(CART + "/review", json=dict(include_reset_preferences=True,
            recipes=[dict(url=url, action="add") for url in urls])).json

    initial = preview(URL, OTHER)
    scope = dict(preview_id=initial["preview_id"])
    endpoint = CART + "/preferences"
    headers = {"X-CSRF-Token": initial["quantity_csrf"]}
    first = library.get(endpoint, query_string=scope)
    row = "a" * 32
    position = dict(top=241, max=840, anchor="line:" + row, offset=13)
    body = dict(scope, scroll=position)
    assert library.post(endpoint, json=body).status_code == 403
    for bad in (None, {}, dict(position, top=True), dict(position, top=841), dict(position, offset=-1),
                dict(position, anchor=URL), dict(position, anchor="recipe:-1"), dict(position, extra=True)):
        assert library.post(endpoint, json=dict(scope, scroll=bad), headers=headers).status_code == 400
    assert library.post(endpoint, json=dict(url=URL, scroll=position), headers=headers).status_code == 400
    saved = library.post(endpoint, json=body, headers=headers).json
    assert saved["reset_preferences"] == {}
    assert all(saved["scroll"][k] == v for k, v in position.items())
    assert library.post(endpoint, json=body, headers=headers).json == saved
    latest = library.get(endpoint, query_string=scope, headers={"If-None-Match": first.headers["ETag"]})
    assert latest.json == saved
    assert latest.headers["ETag"] != first.headers["ETag"]
    assert preview(OTHER, URL)["scroll"] == saved["scroll"]
    assert "scroll" not in preview(URL, "https://example.com/dish2")
    assert library.get(CART, query_string=dict(recipe_url=URL)).json["scroll"] is None
    other = rules_app.test_client()
    with other.session_transaction() as state:
        state["user_id"] = "user-b"
    assert "scroll" not in other.get(endpoint, query_string=scope).json
    rows = dict(open_rows=[row])
    assert library.post(endpoint, json=dict(scope, changes=rows), headers=headers).json["scroll"] == saved["scroll"]
    move = dict(position, anchor="recipe:0")
    updated = library.post(endpoint, json=dict(scope, scroll=move), headers=headers).json
    assert updated["reset_preferences"] == rows
    assert updated["scroll"]["id"] != saved["scroll"]["id"]
    assert updated["scroll"]["anchor"] == move["anchor"]
    monkeypatch.setattr(preferences, "time", lambda: updated["scroll"]["expires"] + 1)
    assert library.get(endpoint, query_string=scope).json == dict(ok=True, reset_preferences=rows)


def test_cart_preferences_simultaneous_toggles(rules_app, library):
    endpoint = CART + "/preferences"
    csrf = library.get(CART, query_string=dict(recipe_url=URL)).json["quantity_csrf"]
    headers = {"X-CSRF-Token": csrf}
    first, second = ["a" * 32, "added"], ["b" * 32, "changed"]
    base = dict(expanded=["removed"], selected=[])
    for group, item in (("added", first), ("changed", second)):
        changes = dict(expanded=["removed", group], selected=[item])
        result = library.post(endpoint, json=dict(url=URL, changes=changes, base=base), headers=headers)
        assert result.status_code == 200
    assert result.json["reset_preferences"] == dict(expanded=["added", "removed", "changed"], selected=[first, second])
    # A stale device unchecks one item without clearing a newer selection.
    result = library.post(endpoint, json=dict(url=URL, changes=dict(selected=[]),
                          base=dict(selected=[first])), headers=headers)
    assert result.json["reset_preferences"]["selected"] == [second]
    a, b = first[0], second[0]
    for saved, opened in (([], [a]), ([], [b]), ([a], [])):
        result = library.post(endpoint, json=dict(url=URL, changes=dict(open_rows=opened),
                              base=dict(open_rows=saved)), headers=headers)
        assert result.status_code == 200
    assert result.json["reset_preferences"]["open_rows"] == [b]
    assert result.json["reset_preferences"]["selected"] == [second]
    for rows in ([a, a], ["Shrimp"], [True], "bad", {}, [f"{n:032x}" for n in range(1025)]):
        invalid = dict(url=URL, changes=dict(open_rows=rows))
        assert library.post(endpoint, json=invalid, headers=headers).status_code == 400
    for bad in (dict(selected=[["bad", "removed"]]), dict(expanded=[]), "bad"):
        assert library.post(endpoint, json=dict(url=URL, changes=dict(selected=[]), base=bad),
                            headers=headers).status_code == 400


def test_cart_preferences_new_database_workspace(rules_app, tmp_path, monkeypatch):
    from PushShoppingList.services import durable_document_runtime_service as runtime
    from PushShoppingList.services import recipe_cart_preferences as preferences
    from PushShoppingList.services import recipe_master_data_service as master
    from PushShoppingList.services.recipe_library_cart import cart_revision
    from test_durable_document_runtime_service import installed_database

    database = installed_database(tmp_path)
    monkeypatch.setattr(master, "recipe_master_db_path", lambda: database)
    monkeypatch.setenv(runtime.DURABLE_BACKEND_ENV, "db_only")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert preferences.read(URL) == {}
        before = cart_revision()
        preferences.update(dict(url=URL, changes=dict(expanded=["added", "changed"])))
        preferences.update(dict(url=URL, changes=dict(selected=[])))
        cursor = dict(field="total", item="1" * 32, start=2, end=3, direction="backward")
        move = dict(url=URL, basis="0" * 32, cart_revision=before, previous=None, cursor=cursor,
                    scroll=dict(top=62, max=480, anchor="line:" + cursor["item"], offset=4))
        saved = preferences.update_draft(move)
        assert saved["draft"] is None and saved["cursor"]["item"] == cursor["item"]
        assert preferences.update_draft(move) == saved
        assert preferences.read_dialog(URL)["cursor"] == saved["cursor"]
        assert preferences.read_dialog(URL)["scroll"] == saved["scroll"]
        assert preferences.read(URL) == dict(expanded=["added", "changed"], selected=[])
        assert not preferences._FILE.exists()
        assert cart_revision() == before
        plans._save({"lists": []})
        assert cart_revision() != before
        assert preferences.update_draft(move) == {"outdated": True}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-b"
        assert preferences.read(URL) == {}
        assert preferences.read_dialog(URL)["cursor"] is None
        assert preferences.read_dialog(URL)["scroll"] is None


def test_live_cart_snapshot_tracks_commits_and_shared_totals(rules_app, library):
    change(library, dict(url=URL, action="add"))
    tablet = rules_app.test_client()
    with tablet.session_transaction() as state:
        state["user_id"] = "user-a"
    initial = tablet.get(CART, query_string=dict(recipe_url=URL)).json
    endpoint = CART + "/preferences"
    params = dict(recipe_url=URL, cart_revision=initial["cart_revision"])
    first = tablet.get(endpoint, query_string=params)
    assert first.json["cart_revision"] == initial["cart_revision"]
    assert "lines" not in first.json
    headers = {"If-None-Match":first.headers["ETag"]}
    library.post(CART + "/review", json=dict(recipes=[dict(url=URL, action="adjust", quantity=2)]))
    assert tablet.get(endpoint, query_string=params, headers=headers).status_code == 304
    change(library, dict(url=OTHER, action="add"))
    shared = tablet.get(endpoint, query_string=params, headers=headers).json
    assert shared["cart_revision"] != params["cart_revision"]
    assert shared["lines"] != initial["lines"]
    assert shared["lines"] == tablet.get(CART, query_string=dict(recipe_url=URL)).json["lines"]
    params["cart_revision"] = shared["cart_revision"]
    change(library, dict(url=URL, action="adjust", quantity=2))
    adjusted = tablet.get(endpoint, query_string=params).json
    assert adjusted["cart"]["quantity"] == 2
    params["cart_revision"] = adjusted["cart_revision"]
    removed = change(library, dict(url=URL, action="remove"))
    empty = tablet.get(endpoint, query_string=params).json
    assert not empty["cart"]["direct"] and empty["lines"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        reverse_shopping_action(dict(operation_id=removed["operation_id"], direction="undo"))
    params["cart_revision"] = empty["cart_revision"]
    assert tablet.get(endpoint, query_string=params).json["lines"] == adjusted["lines"]
    with tablet.session_transaction() as state:
        state["user_id"] = "user-b"
    assert tablet.get(endpoint, query_string=dict(params, viewer_user_id="user-a")).status_code == 403
    assert tablet.get(endpoint, query_string=params).json["lines"] == []


def test_live_drafts_are_private_temporary_and_never_apply(rules_app, library, monkeypatch):
    from PushShoppingList.services import recipe_cart_preferences as preferences
    change(library, dict(url=URL, action="add"))
    device = rules_app.test_client()
    with device.session_transaction() as state:
        state["user_id"] = "user-a"

    def details(client, url=URL):
        return client.get(CART, query_string=dict(recipe_url=url)).json

    before = details(library)
    headers = {"X-CSRF-Token": before["quantity_csrf"]}
    endpoint = CART + "/draft"
    selection = dict(action="adjust", quantity=1.5, edits=[dict(operation="add", name="Mint", value="1 cup")],
                     field=dict(kind="add", name="Basil", value="1/"))
    body = dict(url=URL, cart_revision=before["cart_revision"], basis=before["cart_basis"],
                previous=None, state=selection)
    assert library.post(endpoint, json=body).status_code == 403
    assert library.post(endpoint + "?viewer_user_id=user-b", json=body, headers=headers).status_code == 403
    for bad in (dict(quantity=-1), dict(edits=[dict(operation="apply")]), dict(field={"kind":"total"}),
                dict(field=dict(kind="add", name="A" * 141, value="")), dict(token="bad"),
                dict(field=dict(kind="servings", value="invalid"))):
        invalid = dict(body, state={**selection, **bad})
        assert library.post(endpoint, json=invalid, headers=headers).status_code == 400
    position = dict(field="servings", start=0, end=1, direction="forward")
    move = {key: value for key, value in body.items() if key != "state"}
    for bad in (dict(start=-1), dict(end=61), dict(start=True), dict(start=2), dict(end=1.5),
                dict(field="password"), dict(direction="left"), dict(field="total", item="bad"),
                dict(item="0" * 32), dict(value="unrelated text")):
        invalid = dict(move, cursor={**position, **bad})
        assert library.post(endpoint, json=invalid, headers=headers).status_code == 400
    focus = library.post(endpoint, json=dict(move, cursor=position), headers=headers).json
    assert focus["draft"] is None and focus["cursor"]["draft_id"] is None
    assert details(device)["cursor"] == focus["cursor"]
    for bad in (dict(top=-1), dict(top=81), dict(top=True), dict(max=0), dict(max=10**10), dict(top=2.5),
                dict(anchor="bad", offset=2), dict(offset=1), dict(anchor="added", offset=21)):
        invalid = dict(move, scroll={"top": 20, "max": 80, **bad})
        assert library.post(endpoint, json=invalid, headers=headers).status_code == 400
    scrolling = dict(move, scroll=dict(top=60, max=100, anchor="removed", offset=5))
    scrolled = library.post(endpoint, json=scrolling, headers=headers).json
    assert scrolled["draft"] is None and scrolled["cursor"] == focus["cursor"]
    assert details(device)["scroll"] == scrolled["scroll"]
    body["cursor"] = dict(field="ingredient", start=1, end=4, direction="backward")
    body["scroll"] = dict(top=3, max=40)
    saved = library.post(endpoint, json=body, headers=headers).json
    draft = saved["draft"]
    assert draft["state"] == selection
    assert saved["cursor"]["draft_id"] == draft["id"]
    assert details(device)["cursor"] == saved["cursor"]
    moved = library.post(endpoint, json=dict(move, previous=draft["id"],
                         cursor=dict(field="amount", start=1, end=1, direction="none")), headers=headers).json
    assert moved["draft"] == draft and moved["cursor"]["id"] != saved["cursor"]["id"]
    assert moved["scroll"] == saved["scroll"]
    scrolling["previous"] = draft["id"]
    scrolled = library.post(endpoint, json=scrolling, headers=headers).json
    assert scrolled["draft"] == draft and scrolled["cursor"] == moved["cursor"]
    assert scrolled["scroll"]["id"] != saved["scroll"]["id"]
    # A delayed position referring to an older version cannot move the new caret.
    assert library.post(endpoint, json=dict(move, cursor=position, scroll=body["scroll"]), headers=headers).status_code == 200
    assert details(device)["draft"] == draft
    assert details(device)["cursor"] == moved["cursor"]
    assert details(device, OTHER)["draft"] is None
    assert details(device, OTHER)["cursor"] is None
    assert details(device, OTHER)["scroll"] is None
    watch = device.get(CART + "/preferences", query_string=dict(recipe_url=URL, cart_revision=body["cart_revision"]))
    assert watch.json["draft"] == draft and "lines" not in watch.json
    assert watch.json["cursor"] == moved["cursor"]
    assert watch.json["scroll"] == scrolled["scroll"]
    assert library.post(CART + "/preferences", json=dict(url=URL, changes=dict(expanded=["added"])),
                        headers=headers).status_code == 200
    after = details(device)
    for name in ("cart_revision", "cart", "lines", "ingredient_resets", "cart_basis"):
        assert after[name] == before[name]
    assert after["draft"] == draft
    stale = library.post(endpoint, json=dict(body, state=dict(selection, quantity=2)), headers=headers).json
    assert stale["conflict"] and stale["draft"] == draft
    with device.session_transaction() as state:
        state["user_id"] = "user-b"
    assert details(device)["draft"] is None
    assert details(device)["cursor"] is None
    assert details(device)["scroll"] is None
    cleared = library.post(endpoint, json=dict(move, previous=draft["id"], state=None), headers=headers).json
    assert cleared["draft"] is None and details(library)["draft"] is None
    assert details(library)["cursor"] is None
    assert details(library)["scroll"] is None
    assert library.post(endpoint, json=body, headers=headers).json["draft"]
    request = dict(recipes=[dict(url=URL, action="adjust", quantity=1.5)],
                   ingredient_changes=selection["edits"])
    review = library.post(CART + "/review", json=request, headers=headers).json
    # The cart token is still valid, but the user cleared and restarted the draft.
    save = dict(request, token=review["token"], draft_id=draft["id"])
    assert library.post(CART + "/apply", json=save, headers=headers).status_code == 409
    assert details(library)["cart"] == before["cart"]
    monkeypatch.setattr(preferences, "time", lambda: draft["expires"] + 60)
    assert details(library)["draft"] is None
    assert details(library)["cursor"] is None
    assert details(library)["scroll"] is None


def _cart_with_changes(rules_app, library, extra=()):
    url = "https://example.com/dish5"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls.save_recipe_url_name(url, "Vuelve a la Vida")
        edit.save_recipe_output(url, dict(edit.load_recipe_output_metadata(url),
            recipe_title="Vuelve a la Vida", display_name="Vuelve a la Vida", servings="8 servings",
            ingredients=[dict(ingredient=name, quantity=amount, unit=unit) for name, amount, unit in [
                ("Onion","1/4","cup"), ("Calamari rings","4","ounce"), ("Shrimp","4","ounce"),
                ("Lemon juice","1","cup"), ("Fresh orange juice","2","cup"), *extra]]))
        original = edit.load_recipe_output(url)
    recipe = dict(url=url, action="add", quantity=0.5)
    preview = library.post(CART + "/review", json=dict(recipes=[recipe])).json
    headers = {"X-CSRF-Token": preview["quantity_csrf"]}
    rows = {line["name"]: line["edit"] for line in preview["lines"]}
    changes = [dict(operation="remove", id=rows[name]["id"], version=rows[name]["version"])
               for name in ("Onion", "Calamari rings")]
    changes.extend([dict(operation="add", name="Cilantro", value="1/2 cup"),
                    dict(operation="add", name="Avocado", value="1 each")])
    quantities = [dict(id=rows[name]["id"], version=rows[name]["version"], entry=value)
                  for name, value in [("Shrimp","6 oz"), ("Lemon juice","3/4 cup")]]
    body = dict(recipes=[recipe], ingredient_changes=changes, quantity_changes=quantities)
    proposal = library.post(CART + "/review", json=body, headers=headers)
    assert proposal.status_code == 200, proposal.json
    saved = library.post(CART + "/apply", json=dict(body, token=proposal.json["token"]), headers=headers)
    assert saved.status_code == 200, saved.json
    return url, original


def _two_cart_devices(rules_app, library, url, **options):
    phone = rules_app.test_client()
    with phone.session_transaction() as state:
        state["user_id"] = "user-a"
    def credentials(client):
        cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
        return {"name": cookie.key, "value": cookie.value}
    script = Path(__file__).with_name("browser") / "recipe_cart_preferences.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "desktop": credentials(library), "phone": credentials(phone), "url": url, **options,
    })
    assert not result["errors"]


def test_live_cart_changes_between_devices(rules_app, library):
    url, original = _cart_with_changes(rules_app, library)
    _two_cart_devices(rules_app, library, url, liveCart=True)
    after = library.get(CART, query_string=dict(recipe_url=url)).json
    assert after["draft"] is None
    assert after["cursor"] is None
    assert after["scroll"] is None
    assert after["cart"]["quantity"] == 1.5
    assert {row["name"] for row in after["lines"]} == {
        "Shrimp", "Mint", "Fresh orange juice", "Calamari rings", "Lemon juice"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(url) == original


def test_live_cart_ingredient_rows_between_devices(rules_app, library):
    url = _mixed_cart_recipe(rules_app)
    change(library, dict(url=url, action="add"))
    before = library.get(CART, query_string=dict(recipe_url=url)).json
    _two_cart_devices(rules_app, library, url, liveRows=True)
    after = library.get(CART, query_string=dict(recipe_url=url)).json
    ids = {line["name"]: line["edit"]["id"] for line in before["lines"]}
    assert set(after["reset_preferences"]["open_rows"]) == {ids["Lemon juice"], ids["Salt"]}
    for field in ("cart_revision", "cart", "lines", "ingredient_resets", "draft"):
        assert after[field] == before[field]
    assert "open_rows" not in library.get(CART, query_string=dict(recipe_url=OTHER)).json["reset_preferences"]


def test_combined_cart_rows_between_devices(rules_app, library):
    url = _mixed_cart_recipe(rules_app)
    before = library.get(CART, query_string=dict(recipe_url=url)).json
    _two_cart_devices(rules_app, library, url, combined=OTHER)
    after = library.get(CART, query_string=dict(recipe_url=url)).json
    for field in ("cart_revision", "cart", "lines", "reset_preferences", "draft", "cursor", "scroll"):
        assert after[field] == before[field]
    recipes = [dict(url=member, action="add") for member in (OTHER, url)]
    result = library.post(CART + "/review", json=dict(recipes=recipes, include_reset_preferences=True)).json
    assert set(result["reset_preferences"]["open_rows"]) == {row["edit"]["id"] for row in result["lines"] if not row["buy"]}


def test_combined_cart_scroll_between_devices(rules_app, library):
    url = _mixed_cart_recipe(rules_app)
    before = library.get(CART, query_string=dict(recipe_url=url)).json
    _two_cart_devices(rules_app, library, url, combined=OTHER, liveScroll=True)
    after = library.get(CART, query_string=dict(recipe_url=url)).json
    for field in ("cart_revision", "cart", "lines", "reset_preferences", "draft", "cursor", "scroll"):
        assert after[field] == before[field]
    recipes = [dict(url=member, action="add") for member in (OTHER, url)]
    result = library.post(CART + "/review", json=dict(recipes=recipes, include_reset_preferences=True)).json
    assert result["scroll"]["top"] == 0
    assert len(result["reset_preferences"]["open_rows"]) == len(result["lines"])


def test_live_cart_bulk_rows_between_devices(rules_app, library):
    url = _mixed_cart_recipe(rules_app)
    change(library, dict(url=url, action="add"))
    before = library.get(CART, query_string=dict(recipe_url=url)).json
    _two_cart_devices(rules_app, library, url, bulkRows=True)
    after = library.get(CART, query_string=dict(recipe_url=url)).json
    assert after["reset_preferences"] == {"open_rows": []}
    for field in ("cart_revision", "cart", "lines", "ingredient_resets", "draft"):
        assert after[field] == before[field]


def test_live_cart_scroll_between_devices(rules_app, library):
    extra = [(name, "2", "ounce") for name in (
        "Garlic", "Bell pepper", "Cucumber", "Tomato", "Spinach", "Cabbage", "Celery", "Parsley")]
    url, _ = _cart_with_changes(rules_app, library, extra)
    before = library.get(CART, query_string=dict(recipe_url=url)).json
    _two_cart_devices(rules_app, library, url, liveScroll=True)
    after = library.get(CART, query_string=dict(recipe_url=url)).json
    assert after["scroll"]["top"] == 0
    assert after["cursor"]["field"] == "servings"
    for field in ("cart", "lines", "ingredient_resets", "cart_revision", "draft"):
        assert before[field] == after[field]


def test_cart_preferences_sync_between_devices(rules_app, library):
    url, _ = _cart_with_changes(rules_app, library)
    before = library.get(CART, query_string=dict(recipe_url=url)).json
    cilantro = next(item for item in before["ingredient_resets"] if item["name"] == "Cilantro")
    _two_cart_devices(rules_app, library, url, legacy=[[cilantro["quantity_id"], cilantro["status"]]])
    after = library.get(CART, query_string=dict(recipe_url=url)).json
    assert after["reset_preferences"] == dict(expanded=[], selected=[])
    for field in ("cart", "lines", "ingredient_resets"):
        assert before[field] == after[field]


def test_cart_group_resets_browser(rules_app, library):
    url, original = _cart_with_changes(rules_app, library)
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_cart_group_resets.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    details = library.get(CART, query_string=dict(recipe_url=url)).json
    assert details["cart"]["quantity"] == 0.5 and not details["ingredient_resets"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(url) == original


def test_inline_quantity_review_apply_and_history(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        # The recipe needs cups, while the pantry counts packages.
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="crema", quantity=2, unit="each"))
        ]))
        original = edit.load_recipe_output_metadata(URL)
    recipe = dict(url=URL, action="add")
    preview = library.post(CART + "/review", json=dict(recipes=[recipe])).json
    row = next(line for line in preview["lines"] if line["name"] == "crema")
    assert row["edit"]["value"] == "1 cup"
    headers = {"X-CSRF-Token": preview["quantity_csrf"]}
    change_total = dict(id=row["edit"]["id"], version=row["edit"]["version"], entry="1 1/2 cups")
    body = dict(recipes=[recipe], quantity_changes=[change_total])
    assert library.post(CART + "/review", json=body).status_code == 403
    proposed = library.post(CART + "/review", json=body, headers=headers).json
    assert next(line for line in proposed["lines"] if line["name"] == "crema")["buy"] == "1½ cups"
    assert not library.get(CART, query_string=dict(recipe_url=URL)).json["lines"]
    saved = library.post(CART + "/apply", json=dict(body, token=proposed["token"]), headers=headers).json
    assert saved["ok"]
    details = library.get(CART, query_string=dict(recipe_url=URL)).json
    crema = next(line for line in details["lines"] if line["name"] == "crema")
    assert crema["buy"] == "1½ cups" and crema["edit"]["confirmed"]
    assert crema["sources"][0]["quantity"] == "1 cup"
    body["recipes"] = [dict(url=URL, action="quantities")]
    assert library.post(CART + "/review", json=body, headers=headers).status_code == 409
    change_total.update(version=crema["edit"]["version"], entry="0 cups")
    assert library.post(CART + "/review", json=body, headers=headers).status_code == 400
    change_total.update(entry="2 cups")
    preview = library.post(CART + "/review", json=body, headers=headers).json
    changed = library.post(CART + "/apply", json=dict(body, token=preview["token"]), headers=headers).json

    def total():
        return plans.load_shopping_plans()["quantity_decisions"]["current"][change_total["id"]]["primary"]["display"]

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert total() == "2 cups"
        assert edit.load_recipe_output_metadata(URL) == original
        reverse_shopping_action(dict(operation_id=changed["operation_id"], direction="undo"))
        assert total() == "1½ cups"
        reverse_shopping_action(dict(operation_id=saved["operation_id"], direction="undo"))
        assert not shopping.load_items()
        assert not plans.load_shopping_plans()["quantity_decisions"]["current"]
        reverse_shopping_action(dict(operation_id=saved["operation_id"], direction="redo"))
        assert total() == "1½ cups"


def test_inline_missing_total_uses_matching_stock_and_updates_list(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, dict(edit.load_recipe_output_metadata(URL),
                                         ingredients=[dict(ingredient="milk")]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="milk", quantity=1, unit="cup"))
        ]))
    change(library, dict(url=URL, action="add"))
    details = library.get(CART, query_string=dict(recipe_url=URL)).json
    milk, = details["lines"]
    assert not milk["buy"] and milk["edit"]["value"] == ""
    headers = {"X-CSRF-Token": details["quantity_csrf"]}
    change_total = dict(id=milk["edit"]["id"], version=milk["edit"]["version"], entry="3 cups")
    body = dict(recipes=[dict(url=URL, action="quantities")], quantity_changes=[change_total])
    proposal = library.post(CART + "/review", json=body, headers=headers).json
    assert proposal["lines"][0]["buy"] == "2 cups"
    saved = library.post(CART + "/apply", json=dict(body, token=proposal["token"]), headers=headers)
    assert saved.status_code == 200, saved.json
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = shopping_workspace.full_list_rows(shopping.load_items(), {})
        assert row["primary"]["display"] == "3 cups"
        assert row["pantry"]["buy"] == "2 cups"
        assert row["pantry"]["have"] == "1 cup"


def test_inline_edits_move_purchases_and_covered_items_together(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, dict(edit.load_recipe_output_metadata(URL), ingredients=[
            dict(ingredient="milk", quantity="3", unit="cup"),
            dict(ingredient="butter", quantity="4", unit="ounce"),
        ]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="milk", quantity=1, unit="cup")),
            pantry.normalize_pantry_item(dict(ingredient_name="butter", quantity=6, unit="ounce")),
        ]))
    change(library, dict(url=URL, action="add"))

    def details():
        return library.get(CART, query_string=dict(recipe_url=URL)).json

    def lines(data):
        return {row["name"]: row for row in data["lines"]}

    original = details()
    rows = lines(original)
    assert rows["milk"]["buy"] == "2 cups" and rows["milk"]["edit"]["value"] == "3 cups"
    assert rows["butter"]["covered"] and rows["butter"]["edit"]["value"] == "4 oz"
    headers = {"X-CSRF-Token": original["quantity_csrf"]}
    edits = [dict(id=row["edit"]["id"], version=row["edit"]["version"], entry=entry)
             for row, entry in [(rows["milk"], "1 cup"), (rows["butter"], "8 oz")]]
    body = dict(recipes=[dict(url=URL, action="quantities")], quantity_changes=edits)
    proposal = library.post(CART + "/review", json=body, headers=headers).json
    assert lines(proposal)["milk"]["covered"] and lines(proposal)["butter"]["buy"] == "2 oz"
    assert lines(details()) == rows
    saved = library.post(CART + "/apply", json=dict(body, token=proposal["token"]), headers=headers).json
    updated = lines(details())
    assert updated["milk"]["covered"] and updated["butter"]["buy"] == "2 oz"
    assert updated["milk"]["sources"] == rows["milk"]["sources"]
    assert updated["butter"]["sources"] == rows["butter"]["sources"]
    assert library.post(CART + "/review", json=body, headers=headers).status_code == 409
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        reverse_shopping_action(dict(operation_id=saved["operation_id"], direction="undo"))
    assert lines(details()) == rows


def test_inline_shared_total_keeps_meal_plan_contributions(rules_app, library):
    contributions = [
        dict(id="dinner", recipe_url=URL, recipe_name="Papas", servings=1,
             items=[dict(id="planned", name="potato", quantity="2")]),
        dict(id="lunch", recipe_url=OTHER, recipe_name="Lunch", servings=1,
             items=[dict(id="second", name="potato", quantity="3")]),
    ]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato"])
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=contributions)]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="potato", quantity=1, unit="cup"))
        ]))
    details = library.get(CART, query_string=dict(recipe_url=URL)).json
    potato, = details["lines"]
    assert potato["sources"] == [dict(planned=True, quantity="2")]
    assert potato["edit"]["shared"] and potato["edit"]["value"].startswith("5")
    headers = {"X-CSRF-Token": details["quantity_csrf"]}
    total = dict(id=potato["edit"]["id"], version=potato["edit"]["version"], entry=potato["edit"]["value"])
    body = dict(recipes=[dict(url=URL, action="quantities")], quantity_changes=[total])
    proposal = library.post(CART + "/review", json=body, headers=headers).json
    assert proposal["lines"][0]["buy"].startswith("5")
    saved = library.post(CART + "/apply", json=dict(body, token=proposal["token"]), headers=headers)
    assert saved.status_code == 200, saved.json
    for url in (URL, OTHER):
        details = library.get(CART, query_string=dict(recipe_url=url)).json
        assert details["cart"]["planned"] and not details["cart"]["direct"]
        assert details["lines"][0]["edit"]["confirmed"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert plans.load_shopping_plans()["lists"][0]["contributions"] == contributions


def test_inline_ingredient_changes_staged_shared_scaled_and_reversible(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)

    def cart(url=URL):
        return library.get(CART, query_string=dict(recipe_url=url)).json

    def items(url=URL):
        return {row["name"]: row["need"] for row in cart(url)["lines"]}

    initial = cart()
    headers = {"X-CSRF-Token": initial["quantity_csrf"]}
    potato = next(row["edit"] for row in initial["lines"] if row["name"] == "potato")
    changes = [dict(operation="remove", id=potato["id"], version=potato["version"]),
               dict(operation="add", name="mint", value="1/2 cup"),
               dict(operation="add", name="milk", value="2 cups")]
    body = dict(recipes=[dict(url=URL, action="quantities")], ingredient_changes=changes)
    assert library.post(CART + "/review", json=body).status_code == 403
    result = library.post(CART + "/review", json=body, headers=headers)
    assert result.status_code == 200, result.json
    assert len(result.json["added_ingredients"]) == 2
    assert items() == {"potato": "8", "crema": "1 cup"}
    assert items(OTHER) == {"potato": "8", "milk": "1 cup"}
    saved = library.post(CART + "/apply", json=dict(body, token=result.json["token"]), headers=headers)
    assert saved.status_code == 200, saved.json
    assert items() == {"mint": "½ cup", "milk": "3 cups", "crema": "1 cup"}
    assert items(OTHER) == {"potato": "4", "milk": "3 cups"}
    assert library.post(CART + "/review", json=body, headers=headers).status_code in (400, 409)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        reverse_shopping_action(dict(operation_id=saved.json["operation_id"], direction="undo"))
    assert items() == {"potato": "8", "crema": "1 cup"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        reverse_shopping_action(dict(operation_id=saved.json["operation_id"], direction="redo"))
    change(library, dict(url=URL, action="adjust", quantity=2))
    assert items() == {"mint": "1 cup", "milk": "5 cups", "crema": "2 cups"}
    change(library, dict(url=URL, action="remove"))
    assert items(OTHER) == {"potato": "4", "milk": "1 cup"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert "mint" not in shopping.load_items()
        assert edit.load_recipe_output(URL) == original


def test_ingredient_changes_on_first_add_keep_saved_recipe_and_confirmations(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    recipe = dict(url=URL, action="add", quantity=2)
    preview = library.post(CART + "/review", json=dict(recipes=[recipe])).json
    headers = {"X-CSRF-Token": preview["quantity_csrf"]}
    rows = {row["name"]: row["edit"] for row in preview["lines"]}
    remove = dict(operation="remove", id=rows["crema"]["id"], version=rows["crema"]["version"])
    add = dict(operation="add", name="mint", value="1/2 cup")
    body = dict(recipes=[recipe], ingredient_changes=[remove, add])
    for invalid in [dict(add, name="potatoes"), dict(add, value="0"), dict(add, name="=== BAD ===")]:
        assert library.post(CART + "/review", json=dict(body, ingredient_changes=[invalid]), headers=headers).status_code == 400
    assert library.post(CART + "/review", json=dict(body, ingredient_changes=[dict(remove, version="old")]),
                        headers=headers).status_code == 409
    proposal = library.post(CART + "/review", json=body, headers=headers)
    assert proposal.status_code == 200, proposal.json
    added = next(row["edit"] for row in proposal.json["lines"] if row["name"] == "mint")
    body["quantity_changes"] = [dict(id=added["id"], version=added["version"], entry="1 cup")]
    proposal = library.post(CART + "/review", json=body, headers=headers)
    assert proposal.status_code == 200, proposal.json
    assert not library.get(CART, query_string=dict(recipe_url=URL)).json["lines"]
    result = library.post(CART + "/apply", json=dict(body, token=proposal.json["token"]), headers=headers)
    assert result.status_code == 200, result.json
    details = library.get(CART, query_string=dict(recipe_url=URL)).json
    assert {row["name"]: row["need"] for row in details["lines"]} == {"potato": "8", "mint": "1 cup"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original
        reverse_shopping_action(dict(operation_id=result.json["operation_id"], direction="undo"))
        assert not shopping.load_items()
        reverse_shopping_action(dict(operation_id=result.json["operation_id"], direction="redo"))
        assert "mint" in shopping.load_items()
        assert "crema" not in shopping.load_items()


def test_ingredient_changes_current_plan_only_and_last_ingredient(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato"])
        meal = dict(id="meal:first", recipe_url=URL, recipe_name="Soup", servings=2,
                    items=[dict(id="potato", name="potato", quantity="2")])
        weekend = dict(id="weekend", name="Weekend", contributions=[meal], checked={})
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, contributions=[meal]), weekend]))

    def replace(additions):
        details = library.get(CART, query_string=dict(recipe_url=URL)).json
        assert details["cart"]["planned"] and not details["cart"]["direct"]
        item = details["lines"][0]["edit"]
        headers = {"X-CSRF-Token": details["quantity_csrf"]}
        changes = [dict(operation="remove", id=item["id"], version=item["version"]), *additions]
        body = dict(recipes=[dict(url=URL, action="quantities")], ingredient_changes=changes)
        preview = library.post(CART + "/review", json=body, headers=headers)
        assert preview.status_code == 200, preview.json
        saved = library.post(CART + "/apply", json=dict(body, token=preview.json["token"]), headers=headers)
        assert saved.status_code == 200, saved.json
        return saved.json["operation_id"]

    operation = replace([dict(operation="add", name="mint", value="1 cup")])
    last = replace([])
    assert not library.get(CART, query_string=dict(recipe_url=URL)).json["lines"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not shopping.load_items()
        assert plans.load_shopping_plans()["lists"][1] == weekend
        for op in (last, operation):
            reverse_shopping_action(dict(operation_id=op, direction="undo"))
        assert shopping.load_items() == ["potato"]
        assert plans.load_shopping_plans()["lists"][0]["contributions"] == [meal]


def test_inline_resets_restore_saved_and_shared_sources_at_selected_servings(rules_app, library):
    from test_cart_recipe_ingredients import ingredient

    def details(url=URL):
        return library.get(CART, query_string=dict(recipe_url=url)).json

    def amounts(view):
        return {line["name"]: line["need"] for line in view["lines"]}

    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    ingredient(library, URL, "mint", "add", value="1 cup")
    ingredient(library, URL, "crema", "remove")
    ingredient(library, URL, "potato", "quantity", value="2")
    ingredient(library, OTHER, "potato", "quantity", value="3")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    current = details()
    headers = {"X-CSRF-Token": current["quantity_csrf"]}
    initial = {c["name"]: c for c in current["ingredient_resets"]}
    assert {name:c["status"] for name,c in initial.items()} == {
        "crema":"removed", "mint":"added", "potato":"changed"}
    body = dict(recipes=[dict(url=URL, action="adjust", quantity=2)])

    def preview(**action):
        body["ingredient_changes"] = [action]
        response = library.post(CART + "/review", json=body, headers=headers)
        assert response.status_code == 200, response.json
        return response.json

    def save(view):
        saved = library.post(CART + "/apply", json=dict(body, token=view["token"]), headers=headers)
        assert saved.status_code == 200, saved.json
        return saved.json

    proposed = preview(operation="reset_ingredient", change=initial["crema"]["id"])
    assert amounts(proposed) == {"crema":"2 cups", "mint":"2 cups", "potato":"5"}
    assert amounts(details()) == {"mint":"1 cup", "potato":"5"}
    save(proposed)
    assert details()["cart"]["quantity"] == 2
    assert amounts(details()) == amounts(proposed)
    body["recipes"] = [dict(url=URL, action="quantities")]
    save(preview(operation="reset_ingredient", change=initial["potato"]["id"]))
    assert amounts(details()) == {"crema":"2 cups", "mint":"2 cups", "potato":"11"}
    assert amounts(details(OTHER))["potato"] == "11"
    save(preview(operation="reset_ingredient", change=initial["mint"]["id"]))
    assert not details()["ingredient_resets"]
    ingredient(library, URL, "mint", "add", value="1 cup")
    ingredient(library, URL, "crema", "remove")
    saved = save(preview(operation="reset"))
    assert amounts(details()) == {"crema":"2 cups", "potato":"11"}
    assert details()["cart"]["quantity"] == 2
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original
        reverse_shopping_action(dict(operation_id=saved["operation_id"], direction="undo"))
    assert amounts(details()) == {"mint":"1 cup", "potato":"11"}


def test_inline_reset_totals_at_new_servings_and_undo(rules_app, library):
    change(library, dict(url=URL, action="add"))

    def view():
        return library.get(CART, query_string=dict(recipe_url=URL)).json

    headers = {"X-CSRF-Token": view()["quantity_csrf"]}

    def apply(body):
        preview = library.post(CART + "/review", json=body, headers=headers)
        assert preview.status_code == 200, preview.json
        saved = library.post(CART + "/apply", json=dict(body, token=preview.json["token"]), headers=headers)
        assert saved.status_code == 200, saved.json
        return saved.json["operation_id"]

    recipe = dict(url=URL, action="quantities")
    quantities = {"potato":"9", "crema":"3 cups"}
    apply(dict(recipes=[recipe], quantity_changes=[
        dict(id=row["edit"]["id"], version=row["edit"]["version"], entry=quantities[row["name"]])
        for row in view()["lines"]]))
    options = {option["name"]: option["id"] for option in view()["ingredient_resets"]}
    assert set(options) == set(quantities)
    body = dict(recipes=[recipe], ingredient_changes=[dict(operation="reset_ingredient", change=options["crema"])])
    apply(body)
    assert {row["name"]:row["need"] for row in view()["lines"]} == {"potato":"9", "crema":"1 cup"}
    assert library.post(CART + "/review", json=body, headers=headers).status_code == 409
    operation = apply(dict(recipes=[dict(url=URL, action="adjust", quantity=2)],
                           ingredient_changes=[dict(operation="reset")]))
    assert view()["cart"]["quantity"] == 2 and not view()["ingredient_resets"]
    assert {row["name"]:row["need"] for row in view()["lines"]} == {"potato":"8", "crema":"2 cups"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        reverse_shopping_action(dict(operation_id=operation, direction="undo"))
    assert {row["name"]:row["need"] for row in view()["lines"]} == {"potato":"9", "crema":"1 cup"}
