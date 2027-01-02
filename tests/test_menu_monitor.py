"""Opt-in restaurant monitoring using local fixtures only."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import time

from flask import session
import pytest

from PushShoppingList.services import menu_monitor_service as monitor, menu_monitor_source as source
from PushShoppingList.services import menu_store_service as store, menu_service_hours as smart
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_menu_thumbnails import HEADERS, LINKED, card
from test_mobile_cookbooks import cookbook_client, rules_app
from test_notification_inbox import inbox, mark

API = "/api/menu-monitor?viewer_user_id=user-a"
URL = "https://harbor.example/menu"
HTML = """<h2>Lunch</h2><p>Weekdays 11 AM - 4 PM</p>
<div class="dish"><strong>Tomato soup</strong><span class="price">$9</span><p>Basil and cream</p></div>
<div class="dish"><strong>Grilled cheese</strong><span class="price">$11</span></div>
<div class="dish"><strong>Quiche</strong><span class="price">$13</span></div>
<div class="dish"><strong>Garden salad</strong><span class="price">$10</span></div>"""


def page(html=HTML):
    return source.parse(URL,html.encode(),time.monotonic()+15,{})


def seed(app):
    facts = dict(source_url=URL,source_input_type="menu_url",menu=dict(menu_title="Harbor Kitchen"),
                 restaurant=dict(restaurant_name="Harbor Kitchen"),extracted_text="Lunch weekdays 11 AM - 3 PM",
                 sections=[dict(section_name="Lunch",items=[
                     dict(item_name="Tomato soup",menu_price="$8",menu_description="Basil",recipe_url="https://example.com/my-soup", image_url="soup.jpg"),
                     dict(item_name="Grilled cheese",menu_price="$12"),dict(item_name="Garden salad",menu_price="$10"),
                     dict(item_name="Pasta",menu_price="$15")])])
    with app.test_request_context("/"):
        session["user_id"]="user-a"
        return store.upsert_menu_from_facts(facts,cookbook_id="supper")["menu"]["id"]


def read(client,mid):
    response = client.get(API+"&key=menu:"+mid)
    assert response.status_code==200 and response.cache_control.no_store, response.json
    return response.json


def write(client,row,action,expected=200,**kwargs):
    response = client.post(API,headers=HEADERS,json=dict(key=row["key"],token=row["token"],action=action,**kwargs))
    assert response.status_code==expected,response.json
    return response.json


@pytest.fixture
def setup_monitor(menu_client,rules_app,monkeypatch):
    client = menu_client
    mid = seed(rules_app)
    row = read(client,mid)
    clock = [datetime(2027,1,5,12,tzinfo=timezone.utc)]
    monkeypatch.setattr(monitor,"now",lambda:clock[0])
    calls=[]
    def fetch(url,cached):
        calls.append(url)
        return page()
    monkeypatch.setattr(source,"fetch",fetch)
    assert not row["status"] and row["settings"]["url"]==URL
    saved = write(client,row,"save",settings=row["settings"])
    return mid,saved,clock,calls


def test_automatic_monitor_and_single_inbox_event(menu_client,rules_app,setup_monitor):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    monitor.run_due(rules_app)
    monitor.run_due(rules_app)
    assert calls==[URL]
    row=read(client,mid)
    assert row["status"]["counts"]==dict(added=1,removed=1,prices=2,hours=1,details=1)
    assert card(client,mid)["monitor"]==card(client,mid,"/api/menu-library")["monitor"]
    assert row["stats"][0]["count"]==3 and len(row["prices"])==2
    notices=inbox(client,"&topic=menu_updates")
    assert len(notices["items"])==1 and notices["items"][0]["unread"]
    assert mark(client,notices,[notices["items"][0]["id"]]).status_code==200
    clock[0]+=timedelta(days=7)
    monitor.run_due(rules_app)
    assert len(calls)==2 and not inbox(client,"&topic=menu_updates")["items"][0]["unread"]
    assert len(read(client,mid)["prices"])==2
    write(client,saved,"pause",expected=409)
    write(client,read(client,mid),"pause")
    clock[0]+=timedelta(days=8)
    monitor.run_due(rules_app)
    assert len(calls)==2 and not inbox(client,"&topic=menu_updates")["items"]


def test_selective_apply_preserves_customizations_and_hours_are_drafts(menu_client,rules_app,setup_monitor):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    checked=write(client,saved,"check")
    with rules_app.test_request_context("/"):
        session["user_id"]="user-a"
        assert store.get_menu(mid)["items"][0]["menu_price"]=="$8.00"
    ids=[c["id"] for c in checked["changes"] if c["kind"] in ("increase","hours")]
    write(client,checked,"apply",ids=ids,expected=400)
    updated=write(client,checked,"apply",ids=ids,confirmed=True)
    assert updated["saved"]["hours"] and len(updated["changes"])==4
    with rules_app.test_request_context("/"):
        session["user_id"]="user-a"
        detail=store.get_menu(mid)
        soup=detail["items"][0]
        assert soup["menu_price"]=="$9.00" and soup["recipe_url"].endswith("my-soup")
        assert soup["menu_description"]=="Basil" and soup["image_url"]=="soup.jpg"
        lunch,=smart.detect(detail["menu"],detail["sections"])
        assert lunch["end"]=="16:00" and lunch["evidence"]["source"]=="Website"
    assert not client.get("/api/menu-schedules?viewer_user_id=user-a&book=supper").json["plan"]
    history=client.get(card(client,mid)["history"]).json["entries"]
    assert any(e["kind"]=="website" and len(e["decisions"])==6 for e in history)
    keep=write(client,updated,"ignore",ids=[c["id"] for c in updated["changes"]])
    assert not keep["changes"]
    clock[0]+=timedelta(minutes=5)
    assert not write(client,keep,"check")["changes"]


def test_copy_failure_and_digest(menu_client,rules_app,setup_monitor,monkeypatch):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    daily=write(client,saved,"save",settings=dict(saved["settings"],mode="digest",frequency="daily"))
    checked=write(client,daily,"check")
    assert not inbox(client,"&topic=menu_updates")["items"]
    clock[0]+=timedelta(days=1)
    assert "digest" in inbox(client,"&topic=menu_updates")["items"][0]["title"]
    result=write(client,checked,"copy",ids=[c["id"] for c in checked["changes"]],confirmed=True,name="Spring")
    assert not result["changes"]
    copy=card(client,result["saved"]["id"][5:])
    assert copy["versionName"]=="Spring" and copy["count"]==4
    with rules_app.test_request_context("/"):
        session["user_id"]="user-a"
        assert store.get_menu(mid)["items"][0]["menu_price"]=="$8.00"
    def fail(*a):
        raise source.Unavailable("Cannot read this page.")
    monkeypatch.setattr(source,"fetch",fail)
    failed=write(client,result,"check")
    assert failed["error"] and failed["lastSuccess"] and len(failed["history"])>=4


def test_mutes_snooze_and_partial_sources(menu_client,rules_app,setup_monitor,monkeypatch):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    saved=write(client,saved,"save",settings=dict(saved["settings"],mode="selected",topics=["issues"],frequency="manual"))
    monitor.run_due(rules_app)
    assert not calls
    checked=write(client,saved,"check")
    assert not inbox(client,"&topic=menu_updates")["items"]
    clock[0]+=timedelta(minutes=2)
    monkeypatch.setattr(source,"fetch",lambda *a:page(HTML.splitlines()[1]))
    partial=write(client,checked,"check")
    assert partial["warnings"] and not any(c["kind"]=="removed" for c in partial["changes"])
    assert len(inbox(client,"&topic=menu_updates")["items"])==1
    later=write(client,partial,"snooze")
    assert not inbox(client,"&topic=menu_updates")["items"]
    clock[0]+=timedelta(days=1)
    assert inbox(client,"&topic=menu_updates")["items"]
    write(client,later,"dismiss")
    assert not inbox(client,"&topic=menu_updates")["items"]


def test_permissions_and_stale_menu(menu_client,rules_app,setup_monitor):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    assert client.get(API.replace("user-a","user-b")+"&key=menu:"+mid).status_code==403
    assert client.post(API,json=dict(key="menu:"+mid,action="check")).status_code==403
    assert client.get(API+"&key=menu:missing").status_code==404
    for bad in ("file:///foo","http://127.0.0.1/","https://alice@host.example/","https://a.example:8080"):
        write(client,saved,"save",settings=dict(saved["settings"],url=bad),expected=400)
    checked=write(client,saved,"check")
    write(client,checked,"check",expected=400)
    with rules_app.test_request_context("/"):
        session["user_id"]="user-a"
        payload=store.load_menu_store()
        store.find_menu(payload,mid)["menu_title"]="My new name"
        store.save_menu_store(payload)
    write(client,checked,"apply",expected=409,confirmed=True,ids=[checked["changes"][0]["id"]])


def test_pdf_text_and_structured_page():
    from reportlab.pdfgen.canvas import Canvas
    out=BytesIO()
    pdf=Canvas(out)
    pdf.drawString(10,700,"LUNCH")
    pdf.drawString(10,674,"Soup .... $10.50")
    pdf.save()
    result=source.parse(URL,out.getvalue(),time.monotonic()+2,{})
    assert result["sections"][0]["items"][0]["menu_price"]=="$10.50"
    parsed=page('<script type="application/ld+json">{"@type":"MenuSection","name":"Drinks","hasMenuItem":[{"@type":"MenuItem","name":"Tea","offers":{"price":4}}]}</script>')
    assert parsed["sections"][0]["items"][0]["menu_price"]=="$4.00"


def test_public_page_access_and_redirects(monkeypatch):
    log=[]
    def read(url,deadline,**kwargs):
        log.append(url)
        if url.endswith("robots.txt"):
            return url,b"User-agent: *\nDisallow: /private"
        if url==URL:
            return "https://next.example/private",None
        pytest.fail("disallowed request")
    monkeypatch.setattr(source,"_request",read)
    with pytest.raises(source.Unavailable,match="does not allow"):
        source.fetch(URL,{})
    assert len(log)==3


def test_bell_and_sharing_are_scoped(menu_client, rules_app, setup_monitor):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    checked=write(client,saved,"check")
    notice=inbox(client,"&topic=menu_updates")["items"][0]
    body=dict(action="snooze",notice=notice["id"],key=notice["menu"])
    assert client.post(API,json=body,headers=HEADERS).status_code==200
    assert not inbox(client,"&topic=menu_updates")["items"]
    assert client.post(API,json=body,headers=HEADERS).status_code==409
    assert read(client,mid)["changes"]==checked["changes"]
    clock[0]+=timedelta(days=1)
    later=inbox(client,"&topic=menu_updates")["items"][0]
    assert later["id"]!=notice["id"]
    other=rules_app.test_client()
    with other.session_transaction() as current:
        current["user_id"]="user-b"
    assert other.get(API.replace("user-a","user-b")+"&key=menu:"+mid).status_code==404
    assert client.post(API,json=dict(body,action="dismiss",notice=later["id"]),headers=HEADERS).status_code==200
    assert not inbox(client,"&topic=menu_updates")["items"]


def test_hours_only_never_remove_dishes(menu_client, setup_monitor, monkeypatch):
    mid,saved,clock,calls=setup_monitor
    monkeypatch.setattr(source,"fetch",lambda *a:page("<h2>Lunch hours</h2><p>Weekdays 11 AM to 2 PM</p>"))
    result=write(menu_client,saved,"check")
    assert result["method"]=="Hours only" and result["warnings"]
    hours,=result["changes"]
    assert hours["kind"]=="hours" and "14:00" in hours["after"]
    assert card(menu_client,mid)["count"]==4


def test_deleting_menu_removes_due_checks_and_notifications(menu_client,rules_app,setup_monitor):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    write(client,saved,"check")
    row=card(client,mid)
    assert client.delete(row["delete"],json=dict(confirmed=True,revision=row["revision"])).status_code==200
    assert not inbox(client,"&topic=menu_updates")["items"]
    clock[0]+=timedelta(days=8)
    monitor.run_due(rules_app)
    assert calls==[URL]


def test_homepage_discovers_one_menu_in_navigation(monkeypatch):
    monkeypatch.setattr(source,"_read",lambda url,*args:(url,HTML.encode()))
    snapshot=source.parse("https://harbor.example/",b'<nav><a href="/menu">Menu</a></nav>',time.monotonic()+3,{})
    assert snapshot["url"]==URL and len(snapshot["sections"][0]["items"])==4


def test_changed_link_and_removed_monitor_discard_old_results(menu_client,setup_monitor):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    checked=write(client,saved,"check")
    settings=dict(checked["settings"],url="https://harbor.example/delivery",channel="delivery")
    write(client,checked,"save",expected=400,settings=settings)
    result=write(client,checked,"save",reset=True,settings=settings)
    assert not result["changes"] and not result["prices"] and not result["lastSuccess"]
    assert result["settings"]["channel"]=="delivery"
    write(client,result,"forget")
    assert not read(client,mid)["status"] and not card(client,mid)["monitor"]


def test_html_hash_cache(monkeypatch):
    links=[]
    def public(url,deadline,**kwargs):
        links.append(url)
        if url.endswith("robots.txt"):
            return url,b"User-agent: *\nAllow: /"
        return url,HTML.encode()
    monkeypatch.setattr(source,"_request",public)
    snapshot=source.fetch(URL,{})
    assert len(snapshot["sections"][0]["items"])==4
    monkeypatch.setattr(source,"parse",lambda *a:pytest.fail("unchanged page re-parsed"))
    assert source.fetch(URL,snapshot)==snapshot
    assert len(links)==4


def test_favorites_compare_successive_web_prices_and_returns(menu_client,setup_monitor,monkeypatch):
    mid,saved,clock,calls=setup_monitor
    client=menu_client
    s=dict(saved["settings"],mode="favorites",favorites=["Grilled cheese","Pasta"])
    ready=write(client,saved,"save",settings=s)
    initial=write(client,ready,"check")
    assert initial["watched"]==["Grilled cheese dropped from $12.00 to $11.00","Pasta is no longer listed"]
    clock[0]+=timedelta(days=1)
    html=HTML.replace("$11","$10").replace("Quiche","Pasta")
    monkeypatch.setattr(source,"fetch",lambda *args:page(html))
    updated=write(client,initial,"check")
    assert updated["watched"]==["Grilled cheese dropped from $11.00 to $10.00","Pasta is back on the menu"]
    assert "Pasta is back" in inbox(client,"&topic=menu_updates")["items"][0]["subject"]


def test_monitor_library_and_linked_browser(menu_client,rules_app,monkeypatch):
    seed(rules_app)
    monkeypatch.setattr(source,"fetch",lambda *args:page())
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_monitor.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name":cookie.key, "value":cookie.value,
    }, timeout=260)
    assert result["errors"] == []
