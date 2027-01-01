"""Real, temporary workspace and cookie sessions. No writes to the live application."""
import pytest

from PushShoppingList.app import create_app
from PushShoppingList.services import cookbook_service
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID as USER, configure_recipe_save_storage, seed_recipe, editable_payload
from test_recipe_preview_quick_edit import run_quick_edit

URL = "https://example.test/history"
API = "/api/edit-history"
HEADERS = {"X-Viewer-User-Id": USER, "X-CSRF-Token": "test-token", "X-Edit-Receipt": "1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    monkeypatch.setattr(cookbook_service, "COOKBOOKS_FILE", tmp_path / "cookbooks.json")
    admin = create_app({"TESTING": True}).test_client()
    with admin.session_transaction() as session:
        session.update(user_id=USER, admin_csrf="test-token")
    return admin


def entries(client, area, record=None):
    query = {"area":area}
    if record is not None:
        query["record"] = record
    result = client.get(API, query_string=query, headers=HEADERS)
    assert result.status_code == 200, result.data
    return result.json


def move(client, area, direction="undo", record=None, status=200):
    data = entries(client, area, record)
    body = dict(record=data["record"], id=data[direction][0]["id"], direction=direction)
    response = client.post(API+"?area="+area, headers=HEADERS, json=body)
    assert response.status_code == status, response.data
    return response.json


def test_cookbooks_order_branch_and_bounds(client):
    result = client.post("/api/cookbooks", data={"name":"Soup"})
    assert result.status_code in (200,201), result.data
    key = entries(client,"cookbooks")["record"]
    path = "/api/cookbooks/"+key+"/rename"
    for n in range(53):
        assert client.post(path, data={"name":"New "+str(n)}).status_code == 200
    assert len(entries(client,"cookbooks")["undo"]) == 50
    for _ in range(10):
        move(client,"cookbooks")
    assert next(x for x in cookbook_service.load_cookbooks()["cookbooks"] if x["id"]==key)["name"] == "New 42"
    for _ in range(10):
        move(client,"cookbooks","redo")
    move(client,"cookbooks")
    client.post(path, data={"name":"Branch"})
    assert not entries(client,"cookbooks")["redo"]


def test_scope_auth_conflict_and_wrong_direction(client):
    client.post("/api/cookbooks", data={"name":"Tea"})
    key = entries(client,"cookbooks")["record"]
    client.post("/api/cookbooks/"+key+"/rename", data={"name":"Coffee"})
    data = entries(client,"cookbooks",key)
    body = dict(record=key,id=data["undo"][0]["id"],direction="redo")
    assert client.post(API+"?area=cookbooks",headers=HEADERS,json=body).status_code == 409
    body["direction"] = "undo"
    assert client.post(API+"?area=cookbooks",headers={**HEADERS,"X-CSRF-Token":"bad"},json=body).status_code == 403
    assert client.post(API+"?area=cookbooks",headers={**HEADERS,"X-Viewer-User-Id":"other"},json=body).status_code == 403
    cookbook_service.rename_cookbook(key,"External")
    move(client,"cookbooks",status=409)
    assert entries(client,"cookbooks",key)["undo"] == data["undo"]
    with client.session_transaction() as session:
        session["admin_csrf"]="new"
    assert not entries(client,"cookbooks",key)["undo"]


def test_expired_entry_cannot_be_replayed_from_an_open_menu(client, monkeypatch):
    from types import SimpleNamespace
    from PushShoppingList.services import workspace_history as journal

    client.post("/api/cookbooks", data={"name": "Breakfast"})
    saved = entries(client, "cookbooks")
    item = saved["undo"][0]
    body = dict(record=saved["record"], id=item["id"], direction="undo")
    future = item["time"] / 1000 + 24 * 3600 + 1
    monkeypatch.setattr(journal, "time", SimpleNamespace(time=lambda: future))
    assert not entries(client, "cookbooks")["undo"]
    assert client.post(API+"?area=cookbooks", headers=HEADERS, json=body).status_code == 409
    assert any(row["id"] == saved["record"] for row in cookbook_service.load_cookbooks()["cookbooks"])


def test_recipe_saved_round_trip(client):
    seed_recipe(URL,description="Original",**editable_payload(URL))
    current = client.get("/api/recipe",query_string={"url":URL}).json["recipe"]
    response = client.post("/api/recipe", headers=HEADERS,
        json={"original_url":URL,"recipe":{**current,"description":"Changed"}})
    assert response.status_code==200, response.data
    assert not entries(client,"recipe","different")["undo"]
    restored = move(client,"recipe",record=URL)["result"]["recipe"]
    assert restored["description"]=="Original"
    for key in ("servings","display_name","quantity"):
        assert restored[key] == current[key]
    assert move(client,"recipe","redo",URL)["result"]["recipe"]["description"]=="Changed"


def test_favorite_undo_is_scoped_and_checks_other_tabs(client):
    seed_recipe(URL, favorite=False, **editable_payload(URL))
    path = "/api/recipe_favorite"
    response = client.post(path, headers={**HEADERS, "X-Edit-Receipt":"home"},
                           json={"url":URL, "favorite":True, "expected":False})
    assert response.json["ok"]
    assert not entries(client,"favorites","library")["undo"]
    assert move(client,"favorites",record="home")["result"]["favorite"] is False
    assert move(client,"favorites","redo","home")["result"]["favorite"] is True
    client.post(path,json={"url":URL, "favorite":False})
    move(client,"favorites",record="home",status=409)


def test_saved_ingredient_quantity(client):
    seed_recipe(URL, **editable_payload(URL))
    response = client.post("/api/recipe/ingredient", headers=HEADERS, json={
        "original_url": URL, "ingredient_ref": {"index": 0, "ingredient": "broth"},
        "ingredient": {"ingredient":"broth", "quantity":"3", "base_quantity":"3", "unit":"cups"}})
    assert response.status_code==200, response.data
    for direction, expected in (("undo", "2"), ("redo", "3")):
        result = move(client,"recipe",direction,URL)["result"]["recipe"]
        assert result["ingredients"][0]["quantity"] == expected


def test_item_state_does_not_overwrite_unrelated_changes(client):
    from PushShoppingList.services import item_state_service as items
    client.post("/save_item_store",data={"item_key":"tea","store_key":"local"})
    with client.application.test_request_context():
        from flask import session
        session["user_id"]=USER
        items.save_item_store("coffee","other")
    move(client,"shopping",record="current")
    with client.application.test_request_context():
        session["user_id"]=USER
        assert items.load_item_state()=={"coffee":{"store":"other"}}


def test_pantry_add_and_edit(client):
    from PushShoppingList.services import pantry_service as service
    with client:
        client.post("/pantry/items/add", data={"ingredient_name":"Apples","quantity":"3"})
        item = service.load_pantry_inventory()["items"][0]
        client.post("/pantry/items/"+item["id"]+"/update",data={"quantity":"4"})
        assert float(service.load_pantry_inventory()["items"][0]["quantity"])==4
        move(client,"pantry")
        assert float(service.load_pantry_inventory()["items"][0]["quantity"])==3
        move(client,"pantry")
        assert not service.load_pantry_inventory()["items"]
        move(client,"pantry","redo")
        assert service.load_pantry_inventory()["items"][0]["id"]==item["id"]


def test_planner_move_and_remove(client):
    from PushShoppingList.services import meal_plan_service as service
    with client:
        client.get(API+"?area=planner",headers=HEADERS)
        meal = service.add_meal(dict(recipe_url=URL,recipe_name="Soup",date="2026-06-19",meal_type="Dinner"))
        url = "/api/meal-plan/"+meal["id"]
        result=client.patch(url,json={"date":"2026-06-20"})
        assert result.status_code == 200, result.data
        client.delete(url)
        assert not service.load_meal_plan()["meals"]
        move(client,"planner")
        assert service.load_meal_plan()["meals"][0]["date"]=="2026-06-20"
        move(client,"planner")
        assert service.load_meal_plan()["meals"][0]["date"]=="2026-06-19"


def test_stores_enabled_and_preferences(client):
    stores = client.get("/api/stores").json
    key = stores["stores"][0]
    active = key in stores["enabled_stores"]
    client.post("/api/stores/"+key+"/enabled",data={"enabled":int(not active)})
    move(client,"stores")
    assert client.get("/api/stores").json["enabled_stores"]==stores["enabled_stores"]
    settings = client.get("/account/preferences").json
    original = settings["preferences"]
    client.post("/account/preferences",headers={"X-CSRF-Token":settings["csrf"]},
                json={"revision":original["revision"],"changes":{"time":"24"}})
    assert move(client,"preferences")["result"]["preferences"]["time"]==original["time"]
    assert move(client,"preferences","redo")["result"]["preferences"]["time"]=="24"


def test_menu_and_restaurant_independent(client):
    from PushShoppingList.services import menu_store_service as service
    with client:
        client.get(API+"?area=menus",headers=HEADERS)
        service.save_menu_store(dict(menus=[dict(id="offering",restaurant_id="restaurant",menu_title="Lunch")],
                                     restaurants=[dict(id="restaurant",restaurant_name="Kitchen")]))
        response=client.post("/menus/offering/edit",data={"menu_title":"Dinner","restaurant_name":"Kitchen"})
        assert response.status_code in (200,302),response.data
        path="/api/master-data/restaurant-sources"
        detail=client.post(path,json=dict(action="detail",id="restaurant")).json
        result=client.post(path,json=dict(action="edit",id="restaurant",revision=detail["revision"],
                                         values={"restaurant_name":"Garden"}))
        assert result.json["ok"]
        move(client,"restaurants")
        assert service.load_menu_store()["restaurants"][0]["restaurant_name"]=="Kitchen"
        move(client,"menus")
        assert service.load_menu_store()["menus"][0]["menu_title"]=="Lunch"


def test_add_from_recipe_goes_to_shopping_history(client):
    seed_recipe(URL, **editable_payload(URL))
    add=client.post("/api/recipe_preview/shopping-list",headers=HEADERS,
                    json=dict(url=URL,options={"scale":1},with_history=True))
    assert add.status_code==200,add.data
    assert not entries(client,"recipe",URL)["undo"]
    assert move(client,"shopping",record="current")["result"]["list_count"]==0
    assert move(client,"shopping","redo","current")["result"]["list_count"]>0


def test_saved_recipe_history_from_header(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch,tmp_path,r"""
        page.setDefaultTimeout(11000);
        await page.route(/\/api\/edit-history\?/,route=>route.continue());
        await page.goto(base+'/test-quick-edit#recipe-editor');
        await page.locator('#recipeEditIngredientCount').filter({hasText:/\(10\)/}).waitFor();
        const description = page.locator('#recipeEditDescription');
        const save = await page.evaluate(async()=>{
            const url=new URL(location.href).searchParams.get('url');
            const {recipe}=await (await fetch('/api/recipe?url='+encodeURIComponent(url))).json();
            const response=await fetch('/api/recipe',{method:'POST',headers:{'Content-Type':'application/json'},
                body:JSON.stringify({original_url:url,recipe:{...recipe,description:'Changed soup'}})});
            return [response.status,response.headers.get('X-Edit-History')];
        });
        assert.equal(save[0],200);
        assert.match(save[1],/recipe/);
        await page.reload();
        await page.locator('#recipeEditIngredientCount').filter({hasText:/\(10\)/}).waitFor();
        assert.equal(await description.inputValue(),'Changed soup');
        for (const [dir,text] of [['undo','Original'],['redo','Changed soup']]) {
            const res=page.waitForResponse(r=>r.url().includes('/api/edit-history')&&r.request().method()==='POST');
            await page.locator('[data-history-step='+dir+']').click();
            assert.equal((await res).status(),200);
            await page.waitForFunction(s=>!workspaceHistory.busy && document.querySelector('#recipeEditDescription').value===s,text);
            assert.equal(await page.evaluate(()=>recipeEditorHasUnsavedChanges()),false);
        }
    """,direct_preview=True)


def test_header_and_mobile_sheet(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch,tmp_path,r"""
        page.setDefaultTimeout(7000);
        const group=page.locator('[data-edit-history]');
        const panel=page.locator('#editHistoryPanel');
        const shots=process.env.HISTORY_SCREENSHOTS;
        assert.match(page.url(),/recipe/);
        assert.match(await page.title(),/Recipe|Corn Spoon Bread/);
        await group.locator('[data-history-toggle]').click();
        await panel.getByText(/Corn Spoon Bread/).first().waitFor();
        await page.keyboard.press('Escape');
        assert(await group.locator('[data-history-toggle]').evaluate(el=>el===document.activeElement));
        await render('Cancel',preview);
        await render('3x');
        await group.locator('[data-history-toggle]').click();
        await panel.getByText(/24 servings/).waitFor();
        await panel.getByText(/36 servings/).waitFor();
        if (shots) await page.screenshot({path:shots+'/history-desktop.png'});
        await panel.getByText(/24 servings/).hover();
        assert.equal(await panel.locator('.eh-range').count(),2);
        assert.equal(await panel.locator('footer').innerText(),'Undo 2 changes');
        if (shots) await panel.screenshot({path:shots+'/history-range.png'});
        await panel.getByText(/24 servings/).click();
        await page.waitForFunction(()=>document.querySelector('#recipePreviewServings').value==='12');
        await group.locator('[data-history-step="redo"]').click();
        await page.waitForFunction(()=>document.querySelector('#recipePreviewServings').value==='24');
        await page.setViewportSize({width:390,height:844});
        await group.locator('[data-history-toggle]').click();
        await panel.getByText(/24 servings/).waitFor();
        if (shots) await page.screenshot({path:shots+'/history-mobile.png'});
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        assert(await panel.locator('button').evaluateAll(buttons=>buttons.every(button=>
            button.getBoundingClientRect().height>=44)));
        await panel.getByText(/24 servings/).click();
        await page.waitForFunction(()=>document.querySelector('#recipePreviewServings').value==='12');
    """)
