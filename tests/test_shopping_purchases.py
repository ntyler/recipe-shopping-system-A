"""Combined is a read model. Writes always target the original ingredients."""
import json
from pathlib import Path
from uuid import uuid4

import pytest
from flask import session

from test_shopping_editor import (shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed,
                                  recipe_client, URL, CART, post, change, shopping, plans,
                                  recipe_ingredient_service, run_browser)
from test_shopping_sections import seed
from PushShoppingList.services import shopping_workspace as workspace, shopping_sections, shopping_totals


NAME = "red wine vinegar"
EXTRA = dict(name=NAME, amount="6", unit="tbsp", mode="separate")


def recipe_list(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["=== OILS & VINEGARS ===", NAME])
        recipe_ingredient_service.save_recipe_ingredients({URL: dict(
            name="Garden salad", url=URL, ingredients=[NAME], shopping_preview_recipe=dict(
                recipe_title="Garden salad", ingredients=[dict(ingredient=NAME, quantity="6", unit="tbsp")]))})
    return shop.client.get(CART).json


def test_native_edit_and_removal(shop):
    c = shop.client
    initial = recipe_list(shop)
    assert initial["rows"][0]["primary"]["display"] == "6 tbsp"
    state = post(c, initial, freehand=True, additions=[EXTRA])
    original, extra = state["rows"]
    combined, = state["purchases"]
    assert combined["primary"] == dict(display="12 tbsp", status="exact")
    assert combined["name"] == NAME and "quantity_id" not in combined
    assert "quantity_requirements" not in combined
    assert combined["sources"][0]["url"] == URL
    assert combined["sources"][1]["ingredient"] == NAME
    # The two native rows share review targets only while the top-up exists.
    targets = [initial["rows"][0]["quantity_id"], extra["quantity_id"]]
    assert original == dict(initial["rows"][0], quantity_group=targets, shopping_item_id=targets[0])
    assert extra["quantity_group"] == targets
    assert extra["shopping_item_id"] == targets[0]
    assert c.get(CART).json["revision"] == state["revision"]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert plans.list_shopping_plans()[0]["item_count"] == 1
        full, = workspace.full_list_rows(shopping.load_items(), {})
        assert full["primary"] == combined["primary"]
        assert len(full["members"]) == 2
    manual = extra["sources"][0]["addition"]
    updated = post(c, state, freehand=True, changes=[change(extra, "manual", source=manual["source"],
                                                           item=dict(manual, amount="8"))])
    assert updated["purchases"][0]["primary"]["display"] == "14 tbsp"
    assert updated["rows"][0] == original
    assert updated["rows"][1]["quantity_id"] == extra["quantity_id"]
    post(c, state, 409, changes=[change(extra, "remove")])
    removed = post(c, updated, changes=[change(updated["rows"][1], "remove_additions", sources=[manual["source"]])])
    assert not removed.get("purchases") and removed["rows"] == initial["rows"]
    again = post(c, removed, freehand=True, additions=[EXTRA])
    result = post(c, again, changes=[change(again["rows"][0], "remove")])
    remaining, = result["rows"]
    assert remaining["manual_added"] and remaining["display_name"] == NAME
    assert remaining["primary"]["display"] == "6 tbsp" and not result.get("purchases")


def test_cart_review_and_link_check_share_purchase_counts(shop):
    from test_shopping_estimates import ENDPOINT
    names = ["green onions", "scallions", NAME]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(names)
        parts = [dict(ingredient=n, quantity=q, unit=u) for n, q, u in
                 zip(names, ("4", "2", "3"), ("stalk", "each", "tbsp"))]
        recipe_ingredient_service.save_recipe_ingredients({URL:dict(
            name="Salad", url=URL, ingredients=names,
            shopping_preview_recipe=dict(recipe_title="Salad", ingredients=parts))})
    c = shop.client
    state = post(c, c.get(CART).json, freehand=True, additions=[EXTRA])
    assert len(state["rows"]) == 4 and len(state["purchases"]) == 2
    repair = post(c, state, action="repair_index")
    assert (repair["ingredient_count"], repair["checked_count"], repair["package_count"]) == (4, 2, 0)
    response = c.post(ENDPOINT, json=dict(action="review", list="current"),
                      headers={"X-CSRF-Token": state["csrf"]})
    assert response.status_code == 200
    for rows in (state["rows"], response.json["rows"]):
        assert len(rows) == 4 and len({r["shopping_item_id"] for r in rows}) == 2
        assert len({r["quantity_id"] for r in rows}) == 4
        assert {r["name"] for r in rows if not r.get("quantity_group")} == set(names[:2])


@pytest.mark.parametrize("selected", ["current", "second"])
def test_meal_plus_multiple_additions(shop, selected):
    c = shop.client
    state = seed(shop, selected=selected)
    result = post(c, state, additions=[EXTRA, dict(EXTRA, amount="3", unit="tsp")])
    group, = result["purchases"]
    assert group["primary"]["display"] == "8 tbsp"
    assert [s["kind"] for s in group["sources"]] == ["meal_plan", "manual", "manual"]
    assert len(set(s["addition"]["source"] for s in group["sources"][1:])) == 2
    if selected == "second":
        with shop.app.test_request_context("/"):
            session["user_id"] = "user-a"
            plans.set_shopping_plan_item_checked(selected, NAME, True)
            detail = plans.shopping_plan_detail(selected, include_groups=True)
            assert detail["item_count"] == 3 and len(detail["items"]) == 5
            saved = next(r for r in detail["groups"] if r.get("positions"))
            assert saved["mixed"] and not saved["checked"] and len(saved["ids"]) == 3
            assert saved["primary"] == group["primary"]
    else:
        with shop.app.test_request_context("/"):
            session["user_id"] = "user-a"
            assert len(workspace.full_list_groups(shopping.load_items(), {})) == 3


def test_incompatible_unknown_and_distinct_placements(shop):
    c = shop.client
    state = recipe_list(shop)
    state = post(c, state, additions=[dict(EXTRA, unit="gram"), dict(name=NAME, mode="separate"),
                dict(EXTRA, section="Camping"), dict(name="rice vinegar", amount="1", unit="tbsp"),
                dict(name="red wine vinegar (extra strength)", amount="6", unit="tbsp")])
    assert not state.get("purchases") and len(state["rows"]) == 6
    assert any(r["primary"]["status"] == "review" for r in state["rows"])
    assert all(not r.get("display_name") for r in state["rows"] if "strength" in r["name"])


def test_fractions_and_separate_decisions(shop):
    c = shop.client
    state = recipe_list(shop)
    state = post(c, state, additions=[dict(name="milk", amount="1", unit="cup"),
                                      dict(name="milk", amount="1/2", unit="cup", mode="separate")])
    group, = state["purchases"]
    assert group["primary"]["display"] == "1½ cups"
    assert all(s["kind"] == "manual" for s in group["sources"])
    assert not group.get("has_linked")
    first = state["rows"][group["positions"][0]]
    override = post(c, state, changes=[change(first, "total", entry="2 cups")])
    assert not override.get("purchases")
    assert next(r for r in override["rows"] if r["name"] == "milk")["primary"]["status"] == "manual"


def test_legacy_duplicate_and_history(shop):
    c = shop.client
    state = recipe_list(shop)
    post(c, state, freehand=True, additions=[EXTRA])
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        doc = plans.load_shopping_plans()
        row = next(r for r in doc["lists"] if r["id"] == "current")["contributions"][0]["items"][0]
        for field in ("display_name", "extra_number", "section_source"):
            del row[field]
        plans._save(doc)
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    before = c.get(CART).json
    assert before["purchases"][0]["primary"]["display"] == "12 tbsp"
    assert before["rows"][1]["display_name"] == NAME
    extra = before["rows"][1]
    item = extra["sources"][0]["addition"]
    after = post(c, before, freehand=True, changes=[change(extra, "manual", source=item["source"],
                                                           item=dict(item, amount="8"))])
    assert after["purchases"][0]["primary"]["display"] == "14 tbsp"
    endpoint = "/api/edit-history?area=shopping"
    headers = {"X-Viewer-User-Id": "user-a", "X-CSRF-Token": "test"}
    for direction, snapshot in (("undo", before), ("redo", after)):
        history = c.get(endpoint+"&record=current", headers=headers).json
        entry = history[direction][0]
        assert c.post(endpoint, headers=headers, json=dict(record="current", id=entry["id"],
                                                         direction=direction)).status_code == 200
        restored = c.get(CART).json
        assert restored["purchases"] == snapshot["purchases"]
        assert restored["rows"] == snapshot["rows"]


def test_only_recognize_supported_legacy_keys():
    def old(name, **kwargs):
        uid = uuid4().hex
        return dict(id=uid, recipe_name="Added by you", added_by_user=True,
                    items=[dict(name=name, id=uid, **kwargs)])
    record = dict(contributions=[old(NAME+" (extra)"), old(NAME+" (extra 2)"),
                                 old("salt (extra)", section_source="manual"), old("milk (extra)"),
                                 old("apple (extra large)"), old("pepper (extra)")])
    record["contributions"][-1]["added_by_user"] = False
    rows = [dict(name=n) for n in (NAME, "salt", "apple", "pepper")]
    rows.extend(dict(name=c["items"][0]["name"]) for c in record["contributions"])
    shopping_sections.decorate(rows, record)
    assert [r["display_name"] for r in rows if "display_name" in r] == [NAME, NAME]
    group, = shopping_totals.purchase_groups(rows)
    assert group["positions"] == [0, 4, 5]
    assert not shopping_totals.purchase_groups(rows[:5], state={NAME: {"buy_as": "vinegar concentrate"}})
    assert not shopping_totals.purchase_groups(rows[:5], state={NAME: {"store": "Market"}})


def test_purchase_browser(shop):
    state = recipe_list(shop)
    post(shop.client, state, freehand=True, additions=[
        EXTRA, dict(name="olive oil", amount="2", unit="tbsp"), dict(name="rice vinegar", amount="1", unit="tbsp"),
        dict(name="lemon", amount="3"), dict(name="tomatoes", amount="2"),
        dict(name="milk", amount="1/2", unit="cup")])
    second = seed(shop, selected="second")
    # Every shopping item in this list is a group. Review must still be available.
    second = post(shop.client, second, freehand=True, additions=[
        EXTRA, dict(EXTRA, name="olive oil"), dict(EXTRA, name="lemon")])
    post(shop.client, second, action="preferences", list="current")
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_purchases.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), url=URL))
    assert result == {"ok": True}
