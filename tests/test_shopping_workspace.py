"""Workspace integration with only local, account-scoped product choices."""
import json
from pathlib import Path

import pytest
from PushShoppingList.services import recipe_edit_service as editor
from flask import session

from test_package_checks import sample, save, matrix, label, packages, kitchen, studio, wheat_recipe, rules_app, reviewed, recipe_client, run_browser, URL
from PushShoppingList.services import product_selection_service as products, shopping_list_service as shopping
from PushShoppingList.services import meal_plan_shopping_service as plans, meal_plan_service as meals
from PushShoppingList.services import recipe_ingredient_service as ingredients, pantry_service as pantry

API = '/api/shopping/workspace?viewer_user_id=user-a'


def choices(price):
    def package(store, size, cost):
        return dict(id=store+size, product_name="Chicken broth", brand="Sample", package_size=size, variant="Original",
                    barcode="036000291452" if size=="48 fl oz" else "042100005264",
                    product_id=store+size, store_key=store, store_name=store.title(), currency="USD",
                    price=cost, store_address="Market Street", available=store!="closed",
                    image_url="https://example.invalid/front.png", nutrition_image_url="https://example.invalid/back.png")
    first=package("market", "48 fl oz",price)
    return dict(items={"chicken broth":dict(selected_product=first,candidates=[
        first,package("grocer","48 fl oz","4.59"),package("closed","48 fl oz","4.65"),
        package("market","32 fl oz","2.75")])})


@pytest.fixture
def shop(packages, monkeypatch, tmp_path):
    from PushShoppingList.services import feedback_service
    monkeypatch.setattr(feedback_service, "FEEDBACK_FILE", tmp_path/"support-fixture.json")
    k=packages
    with k.app.test_request_context("/"):
        session["user_id"]="user-a"
        recipe = editor.load_recipe_output(URL)
        editor.save_recipe_output(URL, dict(recipe, equipment=["Large pot", "Blender", "Mixing bowl"],
            instructions=["Boil the potatoes until tender, then drain.", "Blend the sauce until smooth.", "Spoon the sauce over the potatoes."],
            servings="4", prep_time="25 min", cook_time="30 min",
            description="A Peruvian appetizer of tender potatoes with a creamy, mildly spicy cheese sauce."))
        products.save_product_choices(choices("5.00"))
        products.save_product_choices(choices("4.25"))
        shopping.save_items(["Onion"])
        extra = dict(id="bulk-recipe", recipe_name="Test recipe", recipe_url=URL, servings=4,
                     items=[dict(id=str(i), name=f"Ingredient {i} " + "longname" * 10, quantity="1 oz")
                            for i in range(150)])
        plans._save(dict(lists=[
            dict(id="second", name="Weekly", contributions=[], checked={}),
            dict(id="large", name="Family shopping list " * 6, contributions=[extra], checked={}),
        ]))
        meals.save_meal_plan(dict(meals=[dict(id="lunch",date="2027-02-09",meal_type="dinner",
            recipe_name="Papas a la Huancaína",recipe_url=URL,created_at="2026-12-25T06:00:01Z")]))
        from PushShoppingList.services import recipe_url_service, home_address_service
        recipe_url_service.save_recipe_urls([URL])
        home_address_service.save_home_address_history_entry(dict(street="South Lane",label="Work",full_address="South Lane"))
        ingredients.save_recipe_ingredients({URL:dict(name="Papas a la Huancaína",url=URL,ingredients=["Chicken broth"])})
        pantry.save_receipt_history({"receipts":[dict(receipt_id="receipt1",pasted_text="Test purchase",store_name="Market",added_count=1,
            status="added",purchase_date="2026-12-18",currency_code="USD",receipt_total="8.50")]})
    return k


def test_purchase_history_recipe_badges(shop):
    from PushShoppingList.services import shopping_trip_service as trips

    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        editor.save_recipe_output(URL, dict(editor.load_recipe_output(URL), source_type="menu_item_inferred"))
        soup_url = "https://example.com/soup"
        ingredients.save_recipe_ingredients({**ingredients.load_recipe_ingredients(), soup_url: {"ai_inferred": True}})
        sources = [dict(recipe_name="Potatoes", recipe_url=URL), dict(recipe_name="Potatoes", recipe_url=URL),
                   dict(recipe_name="Soup", recipe_url=soup_url), dict(recipe_name="Salad", recipe_url="saved:salad")]
        trips._save({"trips": [dict(id="trip", date="2026-12-19", list_name="Weekend", status="completed",
                                    purchases=[dict(name="Onions")], sources=sources)]})

    history = shop.client.get(API + "&view=history").json["history"]
    assert history[0]["recipes"] == [{"name": "Potatoes", "ai_inferred": True},
                                      {"name": "Soup", "ai_inferred": True},
                                      {"name": "Salad", "ai_inferred": False}]
    assert history[1]["text"] == "Test purchase" and not history[1].get("recipes")
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), purchaseHistory=True))
    assert result == {"errors": []}


def test_packages_and_inbox(shop):
    c=shop.client
    assert c.get(API.replace('user-a','user-b')).status_code==403
    assert c.get(API.replace('user-a','user-b')+'&view=history').status_code==403
    assert c.get(API+'&view=history').json['history'][0]['text']=='Test purchase'
    ws=c.get(API).json
    assert ws["ok"], ws
    assert len(ws['offers'])==4
    assert len({o['package'] for o in ws['offers']})==2
    headers={"X-CSRF-Token":ws['csrf']}
    add=dict(action="quantity",list="current",revision=ws["revision"],quantity=2,offer=ws["offers"][0]["id"])
    assert c.post(API,json=add).status_code==403
    def save(body):
        return c.post(API,json=body,headers=headers)
    assert save(dict(add,offer='other')).status_code==400
    assert save(dict(add,list='other')).status_code==400
    assert save(dict(add,offer=ws["offers"][2]["id"])).status_code==400
    new=save(add).json
    assert new["rows"][0]["quantity"]==2
    with shop.app.test_request_context("/"):
        from PushShoppingList.services.shopping_workspace import full_list_rows
        session["user_id"] = "user-a"
        full = full_list_rows(shopping.load_items(), {})
        assert len(full) == 2 and "2 pkg" in full[0]["name"]
        assert "qualification" not in full[0]
    assert save(add).status_code==409
    updated=save(dict(add,revision=new["revision"],quantity=3)).json
    assert len(updated["rows"])==2
    removed=save(dict(add,revision=updated["revision"],quantity=0)).json
    assert removed['rows']==[dict(name="Onion")]
    switched=save(dict(revision=removed['revision'],action="preferences",list="second",method="delivery")).json
    assert switched['rows']==[]
    assert save(dict(add,revision=switched['revision'],list="second")).json['rows'][0]['quantity']==2
    with shop.app.test_request_context("/"):
        session["user_id"]="user-a"
        assert shopping.load_items()==["Onion"]
        assert plans.shopping_plan_detail("second")["item_count"]==1
    events=c.get('/api/notifications').json
    assert {e['category'] for e in events['drawer']}=={'meal','price'}
    assert c.post('/api/notifications',json={'ids':events['unread_ids']},headers=headers).status_code==200
    assert c.get('/api/notifications').json['unread_count']==0


def test_new_shopping_event_survives_mark_all(shop):
    client = shop.client
    old = client.get('/api/notifications').json
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        plan = meals.load_meal_plan()
        plan["meals"].append(dict(plan["meals"][0], id="later", date="2027-02-10"))
        meals.save_meal_plan(plan)
    result = client.post('/api/notifications', json={'ids': old['unread_ids']},
                         headers={"X-CSRF-Token": old["csrf"]})
    assert result.status_code == 200
    latest = client.get('/api/notifications').json
    assert [row['date'] for row in latest['drawer'] if row['unread']] == ['2027-02-10']


def test_current_amounts_match_source_names_even_in_a_shared_purchase_group(monkeypatch):
    from PushShoppingList.services import shopping_workspace
    rows = [{"name": name} for name in ("Lemon", "Lemon juice", "Lemon slice")]
    sources = [{"item_key": "lemon", "quantity": "2"}, {"item_key": "lemon juice", "quantity": "1 tbsp"}]
    monkeypatch.setattr(products, "load_item_quantity_context", lambda names, **kwargs: {"lemon": {"sources": sources}})
    shopping_workspace.include_current_amounts(rows)
    assert [row.get("amount") for row in rows] == ["2", "1 tbsp", None]


def test_current_drawer_projects_only_items_and_preserves_original_lines(shop):
    from PushShoppingList.services import item_state_service
    lines = ["Olive oil", "=== PRODUCE ===", "Lemon", "Lemon juice", "=== DAIRY ===", "Crema"]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(lines)
        item_state_service.save_item_manual_qty("crema", "2 cups")
        assert plans.list_shopping_plans()[0]["item_count"] == 4
    data = shop.client.get(API + "&view=cart").json
    assert shop.client.get(API.replace("user-a", "user-b") + "&view=cart").status_code == 403
    assert all("sources" not in row for row in shop.client.get(API).json["rows"])
    assert [row["name"] for row in data["rows"]] == ["Olive oil", "Lemon", "Lemon juice", "Crema"]
    assert [row.get("section") for row in data["rows"]] == [None, "PRODUCE", "PRODUCE", "DAIRY"]
    assert data["rows"][-1]["amount"] == "2 cups"
    assert "amount" not in data["rows"][1]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == lines


@pytest.mark.parametrize("field,value", [
    ("store_address", "Another street"), ("currency", "CAD"), ("package_size", "16 fl oz"),
    ("variant", "Reduced sodium"), ("barcode", "999999999999"), ("available", False),
])
def test_different_or_unavailable_offer_cannot_trigger_drop(field, value):
    from PushShoppingList.services.shopping_workspace import update_drops
    newer = choices("2.00")
    newer["items"]["chicken broth"]["selected_product"][field] = value
    update_drops(choices("5.00"), newer)
    assert not newer.get("price_drops")


def test_scan_only_matches_exact_package_in_live_session(shop):
    shop.make=lambda group: dict(label(group),size="48 fl oz")
    save(shop,sample(shop))
    row=matrix(shop)["rows"][0]
    offers=shop.client.get(API).json["offers"]
    assert set(row["scan_links"][0]["offers"])=={o["id"] for o in offers if o["size"]=="48 fl oz"}
    assert "scan_links" not in matrix(shop,"a"*32)["rows"][0]
    assert "scan_links" not in str(shop.client.get(API).json)
    from test_personal_profiles import change
    member=change(shop.client,"create",name="Avery")["people"][-1]["id"]
    change(shop.client,"select",people=[member])
    assert "scan_links" not in matrix(shop)["rows"][0]
    change(shop.client,"select",people=["me"])
    assert matrix(shop)["rows"][0]["scan_links"]


def test_shopping_browser(shop, monkeypatch):
    from uuid import UUID
    from test_package_checks import SESSION
    from PushShoppingList.routes import recipe_routes
    from PushShoppingList.services import user_account_service
    # The initial streamed preview creates its session on the server, before
    # the browser can supply the ID of the fixture's pre-staged scan.
    monkeypatch.setattr(recipe_routes, "uuid4", lambda: UUID(hex=SESSION))
    monkeypatch.setattr(user_account_service, "ADMIN_EMAIL", "user-a@example.com")
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["=== PRODUCE ===", "Lemon", "Lemon juice", "=== DAIRY ===", "Crema"])
        dinner = dict(meals.load_meal_plan()["meals"][0], plan_id="week")
        meals.save_meal_plan(dict(meals=[
            dinner, dict(dinner, id="more", date="2027-02-10", created_at="2026-12-25T06:00:02Z"),
            dict(dinner, id="other", meal_type="lunch"),
            dict(dinner, id="different", plan_id="weekend", date="2027-02-11"),
        ]))
    shop.make=lambda group: dict(label(group, "may_contain", "May contain wheat"),size="48 fl oz")
    save(shop,sample(shop))
    cookie=shop.client.get_cookie(shop.app.config['SESSION_COOKIE_NAME'])
    script=Path(__file__).parent/'browser'/'shopping_workspace.cjs'
    result=run_browser(shop.app,f"require({json.dumps(str(script.resolve()))})",
                       dict(cookie=dict(name=cookie.key,value=cookie.value)))
    assert result=={"errors":[]}


def test_detailed_saved_recipe_update_browser(shop, monkeypatch):
    from PushShoppingList.services import recipe_url_service
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    other = "https://example.com/dressing"
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = editor.load_recipe_output(URL)
        records = {}
        for url, title, amount, scale in [(URL, "Lemon chicken", "1/4", 2), (other, "Garden dressing", "1/2", 1)]:
            items = [dict(ingredient="lemon juice", quantity=amount, unit="cup", preparation="fresh",
                          recipe_ingredient_id="juice"), dict(ingredient="salt", quantity="1", unit="tsp",
                                                             recipe_ingredient_id="salt")]
            editor.save_recipe_output(url, dict(original, source_url=url, recipe_id=title, recipe_title=title,
                                                ingredients=items, servings="4"))
            records[url] = dict(name=title, url=url, quantity=scale, ingredients=["lemon juice", "salt"])
        recipe_url_service.save_recipe_urls([URL, other])
        ingredients.save_recipe_ingredients(records)
        shopping.save_items(["=== PRODUCE ===", "fresh lemon juice", "lemon juice", "salt"])
        saved = dict(id="meal:week", recipe_name="Garden dressing", recipe_url=other, servings=2,
                     items=[dict(id="juice", name="lemon juice", quantity="2 tsp")])
        plans._save(dict(lists=[dict(id="second", name="Weekly", contributions=[saved], checked={})]))
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals="recipe_update"))
    assert result == {"errors": []}
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        juice, salt = editor.load_recipe_output(URL)["ingredients"]
        assert (juice["quantity"], juice["unit"], juice["preparation"]) == ("2", "tablespoon", "fresh")
        assert salt["quantity"] == "1"
        other_juice = editor.load_recipe_output(other)["ingredients"][0]
        assert (other_juice["quantity"], other_juice["unit"]) == ("1/3", "cup")
        weekly = next(r for r in plans.load_shopping_plans()["lists"] if r["id"] == "second")
        assert weekly["contributions"][0]["items"][0]["quantity"] == "1/6 cup"


def test_detailed_recipe_quantities_browser(shop):
    from PushShoppingList.services import recipe_url_service

    other = "https://example.com/dressing"
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["=== PRODUCE ===", "fresh lemon juice", "lemon juice", "basil", "lime juice", "stock"])
        records = {}
        for url, title, amount in [(URL, "Lemon chicken", "1/4"), (other, "Garden dressing", "1/2")]:
            items = [dict(ingredient="lemon juice", quantity=amount, unit="cup", preparation="fresh")]
            if url == other:
                items.append(dict(ingredient="lime juice", quantity="", unit="tbsp"))
            records[url] = dict(name=title, url=url, ingredients=[i["ingredient"] for i in items],
                                shopping_preview_recipe=dict(recipe_title=title, ingredients=items))
        recipe_url_service.save_recipe_urls([URL, other])
        ingredients.save_recipe_ingredients(records)
        saved = dict(id="meal:week", recipe_name="Garden dressing", recipe_url=other, servings=2,
                     items=[dict(id="juice", name="lemon juice", quantity="2 tsp")])
        meals_in_cart = [dict(id=f"meal:{day}", recipe_name="Soup", recipe_url="https://example.com/soup",
                              servings=2, items=[dict(id="stock", name="stock", quantity=amount)])
                         for day, amount in [("monday", "1 cup"), ("tuesday", "2 cups")]]
        plans._save(dict(lists=[dict(id="second", name="Weekly", contributions=[saved], checked={}),
                                dict(id="current", name="Current", contributions=meals_in_cart, checked={})]))

    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals="sources"))
    assert result == {"errors": []}
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert ingredients.load_recipe_ingredients() == records
        assert shopping.load_items().count("fresh lemon juice") == 1
        current = next(r for r in plans.load_shopping_plans()["lists"] if r["id"] == "current")
        assert [c["items"][0]["quantity"] for c in current["contributions"] if c["id"].startswith("meal:")] == [
            "1 cup", "3 cups"]


def test_shopping_totals_browser(shop, monkeypatch, tmp_path):
    from PIL import Image
    from PushShoppingList.routes import recipe_routes
    from PushShoppingList.services.item_state_service import save_item_manual_qty
    # Exercise the real private thumbnail URL and WebP response without a user upload.
    photo = tmp_path / "potatoes.png"
    Image.new("RGB", (320, 200), "#e8ae48").save(photo)
    monkeypatch.setattr(recipe_routes, "recipe_cover_image_file_path",
                        lambda cover: photo if (cover or {}).get("path") == "potatoes.png" else None)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        records = ingredients.load_recipe_ingredients()
        records[URL]["cover_image"] = {"path": "potatoes.png"}
        ingredients.save_recipe_ingredients(records)
        shopping.save_items([
            "=== PRODUCE ===", "Large onion", "Large onions", "Garlic", "Lemon juice",
            "Red onion", "Lemon", "Medium onion", "Green onions", "=== DAIRY ===",
            "Crema", "Butter", "=== PANTRY ===", "Olive oil", "Chicken broth",
        ])
        for key, qty in [
            ("large onion", "2"), ("large onions", "5"), ("red onion", "1 medium"), ("medium onion", "1"),
            ("green onions", "2 bunches"), ("olive oil", "2 tablespoons"), ("butter", "100 g"),
        ]:
            save_item_manual_qty(key, qty)
        doc = plans.load_shopping_plans()
        data = [
            ("Roasted potatoes", ["3 cloves", "1 3/4 cups", "2 cups"]),
            ("Lemon chicken", ["2 cloves", "1 tablespoon", "1/2 cup"]),
            ("Garden salad", ["10 g", ""]),
        ]
        contributions = []
        for i, (label, amounts) in enumerate(data):
            items = [dict(name=n, id=n.lower(), quantity=q, amount_unspecified=not q)
                     for n, q in zip(["Garlic", "Lemon juice", "Crema"], amounts)]
            count, prep = [("2", "juiced and zested"), ("1", "sliced"), ("2", "juiced and strained")][i]
            items.append(dict(name="Lemon", id="lemon", quantity=count, quantity_parts=[
                dict(ingredient="Lemon", value=count, unit="", quantity=count, preparation=prep)]))
            contributions.append(dict(id=f"meal:{i}", recipe_name=label, recipe_url=f"https://example.com/dish{i}",
                                      servings=4, items=items))
        doc["lists"].append(dict(id="current", name="Current shopping list", checked={}, contributions=contributions))
        doc["lists"][0].update(checked={"a": True}, contributions=[
            dict(id="meal:weekly", recipe_name="Weekly soup", recipe_url=URL, servings=4, items=[
                dict(id="a", name="Large onion", quantity="2"),
                dict(id="b", name="Large onions", quantity="5"),
                dict(id="c", name="Salt", quantity="to taste"),
            ])])
        plans._save(doc)

    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals=True))
    assert result == {"errors": []}
