"""Multi-item actions use the user's own list snapshot and one history entry."""
import json
from pathlib import Path

from flask import session
from test_shopping_purchases import (shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed,
    recipe_client, CART, post, shopping, plans, run_browser, recipe_list, NAME, EXTRA, seed)


def index(client, list_id="current"):
    return post(client, client.get(CART).json, action="selection_index", list=list_id)


def apply(client, view, ids, operation, **options):
    body = dict(ids=ids, list=view["active"], version=view["version"], operation=operation, options=options)
    review = post(client, view, action="selection_review", **body)
    assert review["preview"]
    body.update(action="selection_apply", token=review["token"])
    response = client.post(CART, headers={"X-CSRF-Token": view["csrf"]}, json=body)
    assert response.status_code == 200, response.data
    post(client, view, 409, **body)
    return json.loads(response.headers["X-Edit-History"])[2]


def vinegar(shop):
    return post(shop.client, recipe_list(shop), additions=[EXTRA])


def test_mixed_sources(shop):
    client = shop.client
    vinegar(shop)
    view = index(client)
    recipe, manual = view["groups"][0]["parts"]
    assert not recipe["manual"] and manual["manual"]
    apply(client, view, [manual["id"]], "quantity", mode="increase", value="3 tsp")
    assert client.get(CART).json["purchases"][0]["primary"]["display"] == "13 tbsp"
    apply(client, index(client), [recipe["id"]], "quantity", mode="multiply", value="2")
    assert client.get(CART).json["purchases"][0]["primary"]["display"] == "19 tbsp"
    apply(client, index(client), [manual["id"]], "remove")
    assert client.get(CART).json["rows"][0]["primary"]["display"] == "12 tbsp"


def test_move_undo(shop):
    client = shop.client
    vinegar(shop)
    view = index(client)
    ids = [p["id"] for p in view["groups"][0]["parts"]]
    uid = apply(client, view, ids, "move", destination="new", name="Weekend", duplicates="combine")
    for direction in ("undo", "redo"):
        resp = client.post("/api/edit-history?area=shopping",
                           headers={"X-Viewer-User-Id":"user-a","X-CSRF-Token":view["csrf"]},
                           json=dict(record="current", direction=direction, id=uid))
        assert resp.status_code == 200, resp.data
        assert bool(client.get(CART).json["rows"]) == (direction == "undo")
    other = next(r["id"] for r in index(client)["lists"] if r["name"] == "Weekend")
    dest = index(client, other)
    apply(client, dest, [p["id"] for group in dest["groups"] for p in group["parts"]], "check")
    assert all(p["checked"] for group in index(client, other)["groups"] for p in group["parts"])

def test_browser(shop):
    partial_saved_list(shop)
    post(shop.client, shop.client.get(CART).json, action="preferences", list="current")
    ws = vinegar(shop)
    post(shop.client, ws, additions=[dict(name=n, amount="2", unit="each", section="PRODUCE") for n in
                                    ("lemons", "large onions", "limes", "garlic", "strawberries", "apples", "carrots")])
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_selection.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(name=cookie.key, value=cookie.value))
    assert result == {"ok": True}

def test_section_store_and_stale_review(shop):
    c = shop.client
    seed(shop)
    view = index(c)
    ids = [p["id"] for g in view["groups"] for p in g["parts"]][:2]
    apply(c, view, ids, "section", section="PRODUCE")
    view = index(c)
    assert all(g["section"] == "PRODUCE" for g in view["groups"] if g["parts"][0]["id"] in ids)
    store = view["stores"][0]["key"]
    apply(c, view, ids, "store", store=store)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert sum(s.get("store") == store for s in plans.load_item_state().values()) >= 2
    view = index(c)
    body = dict(operation="remove", ids=ids, version=view["version"])
    stage = post(c, view, action="selection_review", **body)
    post(c, view, 409, action="selection_apply", token=stage["token"], **dict(body,ids=ids[:1]))
    post(c, view, 400, action="selection_review", **dict(body,ids=["not-a-member"]))
    post(c, view, 400, action="selection_review", operation="quantity", ids=ids, version=view["version"],
         options=dict(mode="decrease", value="1 kg"))
    post(c, view, additions=[dict(name="apples")])
    post(c, view, 409, action="selection_apply", token=stage["token"], **body)
    assert len(index(c)["groups"]) == 4


def test_selected_pantry_review_and_replay(shop):
    from test_pantry_reconciliation import request, operation, review
    c = shop.client
    seed(shop)
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    view = index(c)
    ctx = dict(list="current", selected=[view["groups"][0]["key"]])
    preview = review(shop, ctx)
    assert len(preview["lines"]) == 1
    purchase = operation(preview, "purchase", context=ctx, amount="1", unit="tbsp")
    request(shop, purchase)
    assert request(shop, purchase)["replay"]
    request(shop, dict(action="review", context=ctx), 409)
    assert sum(row["purchased"] for row in review(shop)["lines"]) == 1


def partial_saved_list(shop):
    c = shop.client
    state = seed(shop, selected="second")
    post(c, state, additions=[dict(EXTRA,mode="combine")])
    view = index(c, "second")
    parts = next(g["parts"] for g in view["groups"] if g["name"] == NAME)
    manual = next(p for p in parts if p["manual"])
    apply(c, view, [manual["id"]], "check")
    store = view["stores"][0]
    apply(c, index(c, "second"), [p["id"] for p in parts], "store", store=store["key"])
    return parts, store


def test_saved_partial_check_and_filter(shop):
    c = shop.client
    parts, store = partial_saved_list(shop)
    row = next(r for r in c.get(CART).json["rows"] if r["name"] == NAME)
    assert row["mixed"] and not row["checked"]
    apply(c, index(c,"second"), [p["id"] for p in parts], "check")
    row = next(r for r in c.get(CART).json["rows"] if r["name"] == NAME)
    assert row["checked"] and not row["mixed"]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        detail = plans.shopping_plan_detail("second", include_groups=True)
        group = next(g for g in detail["groups"] if g["name"] == NAME)
        assert group["preferred_store_label"] == store["label"]

def test_move_round_trip_stays_additive(shop):
    client = shop.client
    post(client, recipe_list(shop), additions=[dict(EXTRA, mode="combine")])
    view = index(client)
    parts = view["groups"][0]["parts"]
    assert len(parts) == 2
    apply(client, view, [p["id"] for p in parts], "move", destination="second", duplicates="skip")
    assert not client.get(CART).json["rows"]
    saved = index(client, "second")
    ids = [p["id"] for g in saved["groups"] for p in g["parts"]]
    assert len(ids) == 2
    apply(client, saved, ids, "move", destination="current", duplicates="skip")
    row, = client.get(CART).json["rows"]
    assert row["primary"]["display"] == "12 tbsp"
    assert len(row["sources"]) == 2


def test_packages_and_access(shop):
    client = shop.client
    state = client.get(CART).json
    retail = next(o for o in state["offers"] if not o["disabled"])
    post(client, state, action="quantity", offer=retail["id"], quantity=2)
    view = index(client)
    part = next(p for g in view["groups"] for p in g["parts"] if p.get("retail"))
    ids = [part["id"]]
    post(client, view, 400, action="selection_review", operation="quantity", ids=ids, version=view["version"],
         options=dict(mode="set", value="1/2"))
    apply(client, view, ids, "quantity", mode="multiply", value="2")
    assert client.get(CART).json["rows"][0]["quantity"] == 4
    assert client.post(CART, json={"action":"selection_index", "list":"current"}).status_code == 403
    assert client.post(CART.replace("user-a", "other"), json={"action":"selection_index", "list":"current"},
                       headers={"X-CSRF-Token":view["csrf"]}).status_code == 403
