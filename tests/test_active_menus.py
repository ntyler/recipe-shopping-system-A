"""A cookbook selects its own revision independently of recipes and library links."""
import json
from pathlib import Path

from flask import session

from PushShoppingList.services import cookbook_service as books, menu_store_service as menus
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_menu_merge import read, plan
from test_menu_comparison import versions
from test_menu_thumbnails import HEADERS, STUDIO, card
from test_menu_versions import prepare
from test_mobile_cookbooks import cookbook_client, rules_app

API = "/api/active-menus?viewer_user_id=user-a"


def check(client,mid,book="supper",key=""):
    query = dict(book=book,menu="menu:"+mid,key=key)
    response = client.get(API+"&book="+book+"&menu=menu:"+mid+"&key="+key)
    assert response.status_code == 200 and response.cache_control.no_store, response.json
    return response.json,dict(query,token=response.json["token"])


def change(client,mid,book="supper",key="",action="activate",mode="fixed",**extra):
    _,body = check(client,mid,book,key)
    result = client.post(API,json=dict(body,action=action,mode=mode,**extra),headers=HEADERS)
    assert result.status_code == 200, result.json


def detail(client,book="supper"):
    return client.get("/sections/cookbooks?view=cards&id="+book).json


def price(client,book="supper"):
    return next(r["price"] for r in detail(client,book)["menuRows"] if r["name"]=="Sea bass")


def test_modes_and_rollback(menu_client,rules_app):
    client = menu_client
    first, second = prepare(client,rules_app)
    before = detail(client)["book"]["count"]
    info, stale = check(client,first)
    change(client,first)
    change(client,first,book="bread",mode="auto")
    assert price(client) == price(client,"bread") == "$30"
    assert client.post(API,json=dict(stale,action="activate",mode="auto"),headers=HEADERS).status_code == 409
    draft = read(rules_app,first)
    draft["dishes"][-1]["price"] = "$40"
    draft["dishes"][-1]["spicy"] = True
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        revision = menus.get_menu(first)["menu"]["revision"]
    assert client.post(STUDIO+"save",json=dict(id=first,revision=revision,draft=draft),headers=HEADERS).status_code == 200
    assert price(client) == "$30" and price(client,"bread") == "$40"
    assert detail(client,"bread")["menuRows"][-1]["spicy"]
    active = detail(client)["book"]["publication"]["active"]
    assert active["newer"] and active["key"] == info["selected"]["key"]
    assert len(card(client,first)["activations"]) == 2
    data, _ = check(client,second)
    assert any(c["kind"]=="increase" and c["name"]=="Sea bass" for c in data["changes"])
    change(client,second)
    assert price(client) == "$35"
    change(client,second,action="rollback")
    assert price(client) == "$30" and price(client,"bread") == "$40"
    assert detail(client)["book"]["count"] == before
    events = client.get(card(client,first)["history"]).json["events"]
    assert {e["kind"] for e in events} == {"activated","deactivated"}


def test_schedule_permissions_and_protection(menu_client,rules_app,monkeypatch):
    client = menu_client
    first, second = prepare(client,rules_app)
    info,body = check(client,first)
    for path in (API.replace("user-a","user-b"),API.split("?")[0]):
        assert client.get(path).status_code == 403
        assert client.post(path,json=body,headers=HEADERS).status_code == 403
    assert client.post(API,json=body).status_code == 403
    earliest = info["selected"]["versions"][-1]["key"]
    change(client,first,key=earliest)
    assert price(client) == "$28"
    change(client,second,action="schedule",at="2098-01-01T00:00:00Z")
    assert price(client) == "$28"
    for mid in (first,second):
        url = "/api/cookbooks/supper/linked-menus?viewer_user_id=user-a"
        assert client.delete(url,json={"menu_id":"menu:"+mid}).status_code == 409
        row = card(client,mid)
        assert client.delete(row["delete"],json=dict(confirmed=True,revision=row["revision"]),headers=HEADERS).status_code == 409
    change(client,first,action="cancel")
    assert not detail(client)["book"]["publication"]["scheduled"]
    change(client,second,action="schedule",at="2098-01-01T00:00:00Z")
    monkeypatch.setattr(menus,"utc_now_iso",lambda:"2098-01-01T00:01:00Z")
    assert price(client) == "$35"
    assert not detail(client)["book"]["publication"]["scheduled"]
    change(client,second,action="rollback")
    assert price(client) == "$28"
    change(client,first,action="clear")
    assert not detail(client)["book"]["menu"]
    assert client.delete(url,json={"menu_id":"menu:"+first}).status_code == 200


def test_active_menus_browser(menu_client,rules_app):
    prepare(menu_client,rules_app)
    cookie=menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script=Path(__file__).with_name("browser") / "active_menus.cjs"
    result=run_browser(rules_app,f"require({json.dumps(str(script.resolve()))})",{
        "name":cookie.key,"value":cookie.value,
    },timeout=570)
    assert result["errors"] == []


def test_activate_on_merge_with_stale_choice_protection(menu_client,rules_app,monkeypatch):
    client = menu_client
    first,second = versions(client,rules_app)
    send = plan(client,(first,second),monkeypatch)
    token = send("increase").json["activation"]["token"]
    change(client,first)
    result=send("increase",action="copy",activationToken=token)
    assert result.status_code == 409
    token = send("increase").json["activation"]["token"]
    merged = send("increase",action="copy",name="Spring",activationToken=token)
    assert merged.json["activated"] == "supper"
    active = detail(client)["book"]["publication"]["active"]
    assert active["id"] == "menu:"+merged.json["id"] and active["mode"]=="fixed"
    assert price(client) == "$35"
    change(client,first,action="rollback")
    assert price(client) == "$28"


def test_invalid_revisions_and_dates(menu_client,rules_app):
    client = menu_client
    first,second = prepare(client,rules_app)
    info,body = check(client,first)
    key = info["selected"]["key"]
    assert client.get(API+"&book=supper&menu=menu:"+second+"&key="+key).status_code == 404
    for date in ("yesterday","2020-01-01T00:00:00Z","2099-01-01"):
        result = client.post(API,json=dict(body,action="schedule",mode="fixed",at=date),headers=HEADERS)
        assert result.status_code == 409
    assert not detail(client)["book"]["publication"]["scheduled"]
