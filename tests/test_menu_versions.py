"""History is private, revision-bound and shared between menu cards and cookbooks."""
import json
from pathlib import Path

from flask import session

from PushShoppingList.services import menu_store_service as menus, menu_comparison_service as diff
from PushShoppingList.services import menu_version_service as history
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_menu_comparison import versions
from test_menu_merge import plan, read
from test_menu_thumbnails import HEADERS, STUDIO, card
from test_mobile_cookbooks import cookbook_client, rules_app


def prepare(client,app):
    first, second = versions(client,app)
    draft = read(app,first)
    draft["dishes"][-1]["price"] = "$30"
    with app.test_request_context("/"):
        session["user_id"] = "user-a"
        rev = menus.get_menu(first)["menu"]["revision"]
    result = client.post(STUDIO+"save",json=dict(id=first,revision=rev,draft=draft),headers=HEADERS)
    assert result.status_code == 200, result.json
    return first,second


def test_private_history_and_recovery(menu_client, rules_app):
    client = menu_client
    first, second = prepare(client, rules_app)
    url = card(client, first)["history"]
    assert url == card(client,first,"/api/menu-library")["history"]
    before = read(rules_app)
    response = client.get(url)
    assert response.status_code == 200 and response.cache_control.no_store
    data = response.json
    assert len(data["entries"]) == 3
    current = next(r for r in data["entries"] if r["current"])
    old = next(r for r in data["entries"] if r["key"] == current["base"])
    assert current["changes"][0]["after"] == "$30"
    assert "Sea bass" in old["dishNames"]
    dish_url = url+"&key="+current["key"]
    dish = client.get(dish_url).json["dishes"][-1]
    assert dish["name"] == "Sea bass"
    history_data = client.get(dish_url+"&dish=16").json
    prices = history_data["prices"]
    assert (history_data["delta"], history_data["total"]) == ("+$2.00", "+7.1%")
    assert {row["price"] for row in prices} == {"$28","$30","$35"}
    assert before == read(rules_app)
    other = rules_app.test_client()
    with other.session_transaction() as user:
        user["user_id"] = "user-b"
    assert other.get(url).status_code == 403
    assert other.get(old["preview"]).status_code == 404
    assert "data:image/" not in json.dumps(data)
    def post(**values):
        return client.post(url,json=dict(key=old["key"],current=current["key"],**values),headers=HEADERS)
    assert post(action="organize",name="Launch",note="Opening night",tags="winter, launch",
                protected=True,pinned=True,archived=True).status_code == 200
    result = post(action="copy",name="New edition")
    assert result.status_code == 200, result.json
    assert read(rules_app,result.json["id"])["dishes"][-1]["price"] == "$28"
    assert read(rules_app,first)["dishes"][-1]["price"] == "$30"
    assert post(action="restore").status_code == 400
    assert post(action="restore",confirmed=True).status_code == 200
    assert post(action="restore",confirmed=True).status_code == 409
    assert read(rules_app,first)["dishes"][-1]["price"] == "$28"
    refreshed = client.get(url).json
    restored = next(r for r in refreshed["entries"] if r["current"])
    assert restored["kind"] == "restore" and restored["base"] == current["key"] and restored["source"] == old["key"]
    assert read(rules_app)["pdf_logs"] == before["pdf_logs"]
    item = card(client,first)
    denied = client.delete(item["delete"],json=dict(revision=item["revision"],confirmed=True),headers=HEADERS)
    assert denied.status_code == 409 and "protected" in denied.json["error"] and read(rules_app,first)


def test_historical_compare_and_selective_restore(menu_client, rules_app, monkeypatch):
    client = menu_client
    first, second = prepare(client,rules_app)
    monkeypatch.setattr(diff,"_positions",lambda *args: [])
    data = client.get(card(client,first)["history"]).json
    old = next(r for r in data["entries"] if not r["latest"])
    current = data["target"]
    with rules_app.test_request_context("/"):
        from PushShoppingList.services.menu_thumbnail_service import preview_version
        session["user_id"] = "user-a"
        payload = menus.load_menu_store()
        pair = [history.resolve(payload,mid) for mid in (first,old["key"])]
        stamps = [preview_version(r["menu"], r["pdf_logs"]) for r in pair]
    compare = client.get(current["compare"],query_string=dict(other=old["key"],v=stamps[0],other_v=stamps[1]))
    assert compare.status_code == 200 and compare.json["immutable"] == [False,True]
    body = dict(action="update",source="left",selected=[0],snapshot=compare.json["snapshot"],
                versions=stamps,other=old["key"],confirmUpdate=True)
    assert client.post(compare.json["merge"],json=body,headers=HEADERS).status_code == 400
    body["source"] = "right"
    result = client.post(compare.json["merge"],json=body,headers=HEADERS)
    assert result.status_code == 200, result.json
    assert read(rules_app,first)["dishes"][-1]["price"] == "$28"


def test_ancestry_and_exports(menu_client, rules_app, monkeypatch):
    client = menu_client
    pair = versions(client,rules_app)
    result = plan(client,pair,monkeypatch)("increase","description",action="copy",name="Spring")
    mid = result.json["id"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        revision = menus.get_menu(mid)["menu"]["revision"]
        menus.record_menu_pdf_generated(mid,"Release PDF","",menu_revision=revision)
    url = card(client,mid)["history"]
    data = client.get(url).json
    merged = next(r for r in data["entries"] if r["current"])
    assert merged["kind"] == "merge" and merged["base"] != merged["source"]
    assert {d["kind"] for d in merged["decisions"] if d["applied"]} == {"increase","description"}
    assert any(not d["applied"] for d in merged["decisions"])
    assert data["exports"][0]["base"] == merged["key"]
    draft = read(rules_app,mid)
    copy = client.post(STUDIO+"save",json=dict(parent=mid,revision=revision,draft=draft),headers=HEADERS)
    child = next(r for r in client.get(url).json["entries"] if r["mid"] == copy.json["id"])
    assert child["kind"] == "copy" and child["base"] == merged["key"]
    version = next(r for r in data["entries"] if r["key"] == merged["source"])
    previous = read(rules_app, version["mid"])
    restored = client.post(url, json=dict(action="restore", confirmed=True, current=merged["key"],
                                         key=version["key"]), headers=HEADERS)
    assert restored.status_code == 200 and restored.json["id"] == mid
    assert read(rules_app,mid) == read(rules_app,version["mid"]) == previous
    assert client.get(url).json["exports"][0]["base"] == merged["key"]


def test_version_timeline_browser(menu_client, rules_app):
    prepare(menu_client,rules_app)
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_versions.cjs"
    result = run_browser(rules_app,f"require({json.dumps(str(script.resolve()))})",{
        "name":cookie.key,"value":cookie.value,
    },timeout=540)
    assert result["errors"] == []
